"""Turn extracted research into graph facts, dropping anything that breaks the rules.

Every drop is recorded with its reason, so a run reports what it refused and why.
"""

import json
import re
from dataclasses import asdict, dataclass, field
from datetime import UTC, date, datetime
from pathlib import Path
from typing import Any

from gtm_graph.arbitration import settle_account
from gtm_graph.research import (
    Findings,
    Researcher,
    ResearchError,
    Source,
    sanitize_company,
)
from gtm_graph.store import Provenance, Store, default_runs_dir
from gtm_graph.trust import cap_confidence
from gtm_graph.validate import (
    check_confidence,
    check_date,
    check_headcount,
    check_industry,
    check_signal,
    check_tech,
    utc_today,
)

EXTRACTED_KEYS = ("industry", "employee_count", "tech", "signals")


@dataclass
class IngestReport:
    account_id: str
    sources: int
    written: list[str] = field(default_factory=list)
    dropped: list[str] = field(default_factory=list)
    superseded: list[str] = field(default_factory=list)
    notes: list[str] = field(default_factory=list)


def ingest_company(
    store: Store,
    company: str,
    researcher: Researcher,
    *,
    today: date | None = None,
    runs_dir: Path | None = None,
) -> IngestReport:
    """Research one company and write its sourced facts, all in one transaction.

    The raw notes, source list and extraction are saved first, so a thin or odd
    run can be diagnosed afterwards: did search miss it, or did extraction?
    """
    name = sanitize_company(company)
    findings = researcher.research(name)
    extracted = researcher.extract(findings)
    saved = save_run(runs_dir or default_runs_dir(), findings, extracted)
    found = sum(len(extracted.get(k, [])) for k in EXTRACTED_KEYS)
    if findings.search_errors and found == 0:
        raise ResearchError(
            f"{name}: search failed ({', '.join(findings.search_errors[:3])}); "
            f"nothing written. Run saved to {saved}"
        )
    report = write_extracted(
        store, findings, extracted, researcher.extractor_name, today=today
    )
    report.notes.extend(f"search error: {e}" for e in findings.search_errors)
    return report


def save_run(
    runs_dir: Path,
    findings: Findings,
    extracted: dict[str, Any],
    *,
    researched_at: str | None = None,
    replayed_from: str | None = None,
) -> Path:
    runs_dir.mkdir(parents=True, exist_ok=True)
    now = datetime.now(UTC)
    path = (
        runs_dir / f"{file_slug(findings.company)}-{now.strftime('%Y%m%dT%H%M%S')}.json"
    )
    record = {
        "company": findings.company,
        "researched_at": researched_at or now.isoformat(timespec="seconds"),
        "replayed_from": replayed_from,
        "notes": findings.text,
        "sources": [asdict(s) for s in findings.sources],
        "search_errors": list(findings.search_errors),
        "extracted": extracted,
    }
    path.write_text(json.dumps(record, indent=2), encoding="utf-8")
    return path


def file_slug(company: str) -> str:
    """Letters, digits and hyphens only. 'Acme: Labs' as a Windows file name
    writes to a hidden alternate data stream; 'Foo/Bar' becomes a folder. The
    run would be lost after the API calls were already paid for."""
    return re.sub(r"[^a-z0-9]+", "-", company.lower()).strip("-") or "company"


def latest_runs(runs_dir: Path) -> dict[str, Path]:
    """The newest saved run per company slug (file names sort by timestamp)."""
    latest: dict[str, Path] = {}
    for path in sorted(runs_dir.glob("*.json")):
        latest[path.stem.rsplit("-", 1)[0]] = path
    return latest


def replay_run(
    store: Store,
    path: Path,
    researcher: Researcher,
    *,
    runs_dir: Path | None = None,
    today: date | None = None,
) -> IngestReport:
    """Re-extract a saved run's notes with the current rules; no new web research.

    Used when extraction rules change (a new vocabulary, a new exclusion). Facts
    keep the original research time as retrieved_at.
    """
    record = json.loads(path.read_text(encoding="utf-8"))
    findings = Findings(
        company=record["company"],
        text=record["notes"],
        sources=tuple(Source(**s) for s in record["sources"]),
        search_errors=tuple(record.get("search_errors", [])),
    )
    if record.get("researched_at"):
        researched_at = record["researched_at"]
    elif record.get("run_at"):
        researched_at = _stamp_to_iso(record["run_at"])
    else:
        raise ValueError(f"{path.name}: no research timestamp; can't date its facts")
    extracted = researcher.extract(findings)
    save_run(
        runs_dir or default_runs_dir(),
        findings,
        extracted,
        researched_at=researched_at,
        replayed_from=path.name,
    )
    return write_extracted(
        store,
        findings,
        extracted,
        researcher.extractor_name,
        today=today,
        retrieved_at=researched_at,
    )


def _stamp_to_iso(stamp: str) -> str:
    """Older run files stored '20261206T234921' (UTC)."""
    parsed = datetime.strptime(stamp, "%Y%m%dT%H%M%S").replace(tzinfo=UTC)
    return parsed.isoformat(timespec="seconds")


def write_extracted(
    store: Store,
    findings: Findings,
    extracted: dict[str, Any],
    extractor: str,
    *,
    today: date | None = None,
    retrieved_at: str | None = None,
) -> IngestReport:
    """retrieved_at defaults to now; a replay passes the original research time,
    because that's when the pages were read, not when they were re-extracted."""
    today = today or utc_today()
    retrieved_at = retrieved_at or datetime.now(UTC).isoformat(timespec="seconds")

    with store.transaction():
        acct = store.upsert_node("account", findings.company, findings.company)
        report = IngestReport(acct, sources=len(findings.sources))

        # A new run ADDS facts; it never replaces the last run wholesale. Research
        # varies run to run, and not finding a fact again is not evidence it
        # stopped being true. Conflicts and repeats are settled after writing.

        def provenance(item: dict[str, Any], what: str) -> Provenance | None:
            idx = item.get("source")
            if (
                isinstance(idx, bool)
                or not isinstance(idx, int)
                or not 0 <= idx < len(findings.sources)
            ):
                report.dropped.append(f"{what}: cites source {idx!r}, not in the list")
                return None
            conf, problem = check_confidence(item.get("confidence"))
            if problem:
                report.dropped.append(f"{what}: {problem}")
                return None
            src = findings.sources[idx]
            raw_pub = item.get("published_on")
            published, pub_problem = (
                check_date(raw_pub, today) if raw_pub else (None, None)
            )
            if pub_problem:  # a bad date costs the date, not the fact
                report.notes.append(f"{what}: ignored publication date ({pub_problem})")
            return Provenance(
                source_url=src.url,
                source_title=src.title,
                source_kind="web_research",
                retrieved_at=retrieved_at,
                extractor=extractor,
                confidence=cap_confidence(conf, src.url, findings.company),
                published_on=published,
            )

        checks = (
            ("industry", "industry", check_industry),
            ("employee_count", "employee_count", check_headcount),
            ("tech", "uses_tech", check_tech),
        )
        for key, predicate, check in checks:
            for item in extracted.get(key, []):
                p = provenance(item, key)
                if p is None:
                    continue
                value, problem = check(item.get("value"))
                if problem:
                    report.dropped.append(f"{key}: {problem}")
                    continue
                report.written.append(store.add_fact(acct, predicate, p, value=value))

        for item in extracted.get("signals", []):
            what = f"signal {item.get('kind')!r}"
            p = provenance(item, what)
            if p is None:
                continue
            signal, problem = check_signal(item, today)
            if problem:
                report.dropped.append(f"{what}: {problem}")
                continue
            report.written.append(store.add_fact(acct, "signal", p, value=signal))

        report.superseded = settle_account(store, acct)
    return report
