"""Turn extracted research into graph facts, dropping anything that breaks the rules.

Every drop is recorded with its reason, so a run reports what it refused and why.
"""

import json
import re
from dataclasses import asdict, dataclass, field
from datetime import UTC, date, datetime
from pathlib import Path
from typing import Any

from gtm_graph.arbitration import arbitrate_account, dedupe_repeats
from gtm_graph.ontology import FUNCTIONS, INDUSTRIES, SIGNAL_KINDS
from gtm_graph.research import (
    Findings,
    Researcher,
    ResearchError,
    Source,
    sanitize_company,
)
from gtm_graph.store import Provenance, Store, default_runs_dir, node_id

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
    slug = node_id("account", findings.company).split(":", 1)[1]
    path = runs_dir / f"{slug}-{now.strftime('%Y%m%dT%H%M%S')}.json"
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
    researched_at = record.get("researched_at") or _stamp_to_iso(record["run_at"])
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
    today = today or date.today()
    retrieved_at = retrieved_at or datetime.now(UTC).isoformat(timespec="seconds")

    with store.transaction():
        acct = store.upsert_node("account", findings.company, findings.company)
        report = IngestReport(acct, sources=len(findings.sources))

        # A new run ADDS facts; it never replaces the last run wholesale. Research
        # varies run to run, and not finding a fact again is not evidence it
        # stopped being true. Conflicts and repeats are settled after writing.

        def provenance(item: dict[str, Any], what: str) -> Provenance | None:
            idx = item.get("source")
            if not isinstance(idx, int) or not 0 <= idx < len(findings.sources):
                report.dropped.append(f"{what}: cites source {idx!r}, not in the list")
                return None
            conf = item.get("confidence")
            if not isinstance(conf, int | float) or not 0 <= conf <= 1:
                report.dropped.append(f"{what}: confidence {conf!r} out of range")
                return None
            src = findings.sources[idx]
            published = _published_on(item.get("published_on"), today)
            if item.get("published_on") and published is None:
                report.notes.append(
                    f"{what}: ignored publication date {item['published_on']!r}"
                )
            return Provenance(
                source_url=src.url,
                source_title=src.title,
                source_kind="web_research",
                retrieved_at=retrieved_at,
                extractor=extractor,
                confidence=float(conf),
                published_on=published,
            )

        for item in extracted.get("industry", []):
            p = provenance(item, "industry")
            value = str(item.get("value", "")).strip().lower()
            if p and value not in INDUSTRIES:
                report.dropped.append(f"industry {value!r}: not in the vocabulary")
            elif p:
                report.written.append(store.add_fact(acct, "industry", p, value=value))

        for item in extracted.get("employee_count", []):
            p = provenance(item, "employee_count")
            count = _parse_count(item.get("value"))
            if p and count is None:
                report.dropped.append(f"employee_count: {item.get('value')!r}")
            elif p and count is not None:
                report.written.append(
                    store.add_fact(acct, "employee_count", p, value=count)
                )

        for item in extracted.get("tech", []):
            p = provenance(item, "tech")
            value = str(item.get("value", "")).strip().lower()
            if p and value:
                report.written.append(store.add_fact(acct, "uses_tech", p, value=value))

        for item in extracted.get("signals", []):
            what = f"signal {item.get('kind')!r}"
            p = provenance(item, what)
            if p is None:
                continue
            problem = _signal_problem(item, today)
            if problem:
                report.dropped.append(f"{what}: {problem}")
                continue
            signal = {
                "kind": item["kind"],
                "function": _function(item.get("function")),
                "observed_on": item["observed_on"],
                "summary": item.get("summary", ""),
                "count": int(item.get("count") or 0),
            }
            report.written.append(store.add_fact(acct, "signal", p, value=signal))

        report.superseded = dedupe_repeats(store, acct) + arbitrate_account(store, acct)
    return report


def _parse_count(raw: Any) -> int | None:
    """Accept a value with exactly one number: '1,200', 'about 1200', '1,200+'.

    Parenthetical notes are ignored first ('about 1,200 (2025)'). Two numbers
    left over ('1,000-5,000') is a range, not a headcount, so it's refused.
    """
    text = re.sub(r"\([^)]*\)", " ", str(raw))
    numbers = re.findall(r"\d[\d,]*", text)
    if len(numbers) != 1:
        return None
    count = int(numbers[0].replace(",", ""))
    return count if count > 0 else None


def _published_on(raw: Any, today: date) -> str | None:
    """A source date we can trust, or None. A bad date costs the date, not the fact."""
    if not raw:
        return None
    try:
        published = date.fromisoformat(str(raw))
    except ValueError:
        return None
    return None if published > today else published.isoformat()


def _function(raw: Any) -> str | None:
    """'none' or empty means company-wide; anything else must be in FUNCTIONS."""
    return None if raw in (None, "", "none") else str(raw)


def _signal_problem(item: dict[str, Any], today: date) -> str | None:
    if item.get("kind") not in SIGNAL_KINDS:
        return "unknown kind"
    fn = _function(item.get("function"))
    if fn is not None and fn not in FUNCTIONS:
        return f"function {fn!r} is not in the shared vocabulary"
    try:
        observed = date.fromisoformat(str(item.get("observed_on")))
    except ValueError:
        return f"bad date {item.get('observed_on')!r}"
    if observed > today:
        return f"dated in the future ({observed})"
    return None
