import json
from pathlib import Path
from typing import Any

import pytest

from gtm_graph.ingest import latest_runs, replay_run, write_extracted
from gtm_graph.research import Findings, Source
from gtm_graph.store import Store
from gtm_graph.strategy import StrategyError, load_strategy

SOURCES = (
    Source("https://jobs.example/de-1", "Data Engineer"),
    Source("https://jobs.example/de-2", "Senior Data Engineer"),
)
FINDINGS = Findings("Acme", "notes", SOURCES)


def post(source: int, observed_on: str) -> dict[str, Any]:
    return {
        "kind": "hiring",
        "function": "data_engineering",
        "observed_on": observed_on,
        "summary": "Data Engineer posted",
        "count": 1,
        "source": source,
        "confidence": 0.5,
        "published_on": "",
    }


def extract(**parts: list[dict[str, Any]]) -> dict[str, Any]:
    base: dict[str, Any] = {
        "industry": [],
        "employee_count": [],
        "tech": [],
        "signals": [],
    }
    return {**base, **parts}


def test_two_postings_in_one_week_both_count(store: Store) -> None:
    write_extracted(
        store,
        FINDINGS,
        extract(signals=[post(0, "2026-11-02"), post(1, "2026-11-04")]),
        "f",
    )
    assert len(store.facts_for("account:acme", "signal")) == 2


def test_the_same_posting_seen_twice_counts_once(store: Store) -> None:
    write_extracted(store, FINDINGS, extract(signals=[post(0, "2026-11-02")]), "f")
    write_extracted(store, FINDINGS, extract(signals=[post(0, "2026-11-03")]), "f")
    assert len(store.facts_for("account:acme", "signal")) == 1


def test_industry_outside_vocabulary_is_dropped(store: Store) -> None:
    item = {
        "value": "b2b wholesale marketplace",
        "source": 0,
        "confidence": 0.7,
        "published_on": "",
    }
    report = write_extracted(store, FINDINGS, extract(industry=[item]), "f")
    assert any("not in the vocabulary" in d for d in report.dropped)


def test_strategy_rejects_unknown_industry(tmp_path: Path, strategy_path: Path) -> None:
    text = strategy_path.read_text(encoding="utf-8").replace(
        '"ecommerce"]', '"b2b wholesale"]'
    )
    bad = tmp_path / "strategy.toml"
    bad.write_text(text, encoding="utf-8")
    with pytest.raises(StrategyError, match="unknown industries"):
        load_strategy(bad)


class ExtractOnly:
    extractor_name = "fake-extract"

    def research(self, company: str) -> Findings:
        raise AssertionError("replay must not research")

    def extract(self, findings: Findings) -> dict[str, Any]:
        return extract(
            industry=[
                {"value": "fintech", "source": 0, "confidence": 0.7, "published_on": ""}
            ]
        )


def write_run(path: Path, **extra: Any) -> None:
    record = {
        "company": "Acme",
        "notes": "saved notes",
        "sources": [{"url": s.url, "title": s.title} for s in SOURCES],
        "extracted": {},
        **extra,
    }
    path.write_text(json.dumps(record), encoding="utf-8")


def test_replay_reextracts_without_research_and_keeps_research_time(
    store: Store, tmp_path: Path
) -> None:
    run = tmp_path / "acme-20261206T234921.json"
    write_run(run, run_at="20261206T234921")  # older file format
    replay_run(store, run, ExtractOnly(), runs_dir=tmp_path)
    [fact] = store.facts_for("account:acme", "industry")
    assert fact.provenance.retrieved_at == "2026-12-06T23:49:21+00:00"
    assert fact.provenance.extractor == "fake-extract"
    replayed = [p for p in tmp_path.glob("acme-*.json") if p != run]
    assert json.loads(replayed[0].read_text())["replayed_from"] == run.name


def test_latest_runs_picks_the_newest_per_company(tmp_path: Path) -> None:
    for name in (
        "acme-20261206T010000.json",
        "acme-20261207T010000.json",
        "oscar-health-20261206T010000.json",
    ):
        write_run(tmp_path / name)
    latest = latest_runs(tmp_path)
    assert latest["acme"].name == "acme-20261207T010000.json"
    assert latest["oscar-health"].name == "oscar-health-20261206T010000.json"
