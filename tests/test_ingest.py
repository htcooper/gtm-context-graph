import json
from datetime import date
from pathlib import Path
from typing import Any

import pytest

from gtm_graph.ingest import ingest_company
from gtm_graph.research import (
    Findings,
    ResearchError,
    Source,
    clean_url,
    sanitize_company,
)
from gtm_graph.store import Store
from gtm_graph.validate import check_headcount

TODAY = date(2026, 12, 6)
SOURCES = (
    Source("https://acme.example/about", "About Acme"),
    Source("https://news.example/acme-cdo", "Acme names new CDO"),
)


class FakeResearcher:
    extractor_name = "fake-research+fake-extract"

    def __init__(self, extracted: dict[str, Any]) -> None:
        self.extracted = extracted

    def research(self, company: str) -> Findings:
        return Findings(company, "notes", SOURCES)

    def extract(self, findings: Findings) -> dict[str, Any]:
        return self.extracted


def good_extract() -> dict[str, Any]:
    return {
        "industry": [{"value": "Fintech", "source": 0, "confidence": 0.9}],
        "employee_count": [{"value": "1,200", "source": 0, "confidence": 0.9}],
        "tech": [{"value": "Snowflake", "source": 0, "confidence": 0.5}],
        "signals": [
            {
                "kind": "leadership_change",
                "function": "data",
                "observed_on": "2026-10-01",
                "summary": "New Chief Data Officer",
                "count": 0,
                "source": 1,
                "confidence": 0.7,
            }
        ],
    }


def test_facts_are_written_with_the_cited_source(store: Store) -> None:
    report = ingest_company(store, "Acme", FakeResearcher(good_extract()), today=TODAY)
    assert report.dropped == []
    assert len(report.written) == 4
    [signal] = store.facts_for("account:acme", "signal")
    assert signal.value["kind"] == "leadership_change"
    assert signal.provenance.source_url == "https://news.example/acme-cdo"
    assert signal.provenance.extractor == "fake-research+fake-extract"
    [tech] = store.facts_for("account:acme", "uses_tech")
    assert tech.value == "snowflake"
    [count] = store.facts_for("account:acme", "employee_count")
    assert count.value == 1200


def test_citation_outside_the_source_list_is_dropped(store: Store) -> None:
    data = good_extract()
    data["tech"][0]["source"] = 7
    report = ingest_company(store, "Acme", FakeResearcher(data), today=TODAY)
    assert any("cites source 7" in d for d in report.dropped)
    assert store.facts_for("account:acme", "uses_tech") == []


@pytest.mark.parametrize(
    ("observed_on", "problem"),
    [("2027-01-01", "future"), ("last spring", "bad date")],
)
def test_bad_signal_dates_are_dropped(
    store: Store, observed_on: str, problem: str
) -> None:
    data = good_extract()
    data["signals"][0]["observed_on"] = observed_on
    report = ingest_company(store, "Acme", FakeResearcher(data), today=TODAY)
    assert any(problem in d for d in report.dropped)
    assert store.facts_for("account:acme", "signal") == []


def test_range_headcount_is_dropped(store: Store) -> None:
    data = good_extract()
    data["employee_count"][0]["value"] = "1,000-5,000"
    report = ingest_company(store, "Acme", FakeResearcher(data), today=TODAY)
    assert any("employee_count" in d for d in report.dropped)


def test_identical_rerun_collapses_repeats(store: Store) -> None:
    ingest_company(store, "Acme", FakeResearcher(good_extract()), today=TODAY)
    ingest_company(store, "Acme", FakeResearcher(good_extract()), today=TODAY)
    active = store.facts_for("account:acme")
    everything = store.facts_for("account:acme", include_superseded=True)
    assert len(active) == 4
    assert len(everything) == 8


def test_thin_rerun_does_not_erase_earlier_facts(store: Store) -> None:
    """The bug this replaces: a run that finds less wiped out a run that found more."""
    ingest_company(store, "Acme", FakeResearcher(good_extract()), today=TODAY)
    thin = {
        "industry": [{"value": "fintech", "source": 0, "confidence": 0.7}],
        "employee_count": [],
        "tech": [],
        "signals": [],
    }
    ingest_company(store, "Acme", FakeResearcher(thin), today=TODAY)
    active = store.facts_for("account:acme")
    assert {f.predicate for f in active} == {
        "industry",
        "employee_count",
        "uses_tech",
        "signal",
    }


def test_same_event_reworded_counts_as_a_repeat(store: Store) -> None:
    ingest_company(store, "Acme", FakeResearcher(good_extract()), today=TODAY)
    again = good_extract()
    again["signals"][0]["summary"] = "Acme hires its first CDO"
    ingest_company(store, "Acme", FakeResearcher(again), today=TODAY)
    assert len(store.facts_for("account:acme", "signal")) == 1


class FailedSearchResearcher(FakeResearcher):
    def research(self, company: str) -> Findings:
        return Findings(company, "search failed", SOURCES, ("web_search: unavailable",))


def test_failed_search_raises_and_writes_nothing(store: Store, tmp_path: Path) -> None:
    empty: dict[str, Any] = {
        "industry": [],
        "employee_count": [],
        "tech": [],
        "signals": [],
    }
    with pytest.raises(ResearchError, match="search failed"):
        ingest_company(
            store, "Acme", FailedSearchResearcher(empty), today=TODAY, runs_dir=tmp_path
        )
    assert store.facts_for("account:acme") == []
    assert len(list(tmp_path.glob("acme-*.json"))) == 1  # still saved


def test_partial_search_errors_become_notes(store: Store, tmp_path: Path) -> None:
    report = ingest_company(
        store,
        "Acme",
        FailedSearchResearcher(good_extract()),
        today=TODAY,
        runs_dir=tmp_path,
    )
    assert len(report.written) == 4
    assert report.notes == ["search error: web_search: unavailable"]


def test_each_run_is_saved_for_diagnosis(store: Store, tmp_path: Path) -> None:
    ingest_company(
        store, "Acme", FakeResearcher(good_extract()), today=TODAY, runs_dir=tmp_path
    )
    [saved] = list(tmp_path.glob("acme-*.json"))
    record = json.loads(saved.read_text(encoding="utf-8"))
    assert record["notes"] == "notes"
    assert record["sources"][1]["url"] == "https://news.example/acme-cdo"
    assert record["extracted"]["tech"][0]["value"] == "Snowflake"


@pytest.mark.parametrize(
    ("raw", "expected"),
    [
        ("1,200", 1200),
        ("about 1200", 1200),
        ("~1,200 employees", 1200),
        ("1,200+", 1200),
        ("about 1,200 (2025)", 1200),
        ("1,000-5,000", None),
        ("unknown", None),
        ("0", None),
    ],
)
def test_parse_count(raw: str, expected: int | None) -> None:
    assert check_headcount(raw)[0] == expected


def test_sanitize_company() -> None:
    assert sanitize_company("  Acme   Corp ") == "Acme Corp"
    with pytest.raises(ValueError):
        sanitize_company("x" * 101)
    with pytest.raises(ValueError):
        sanitize_company("Acme\x00")


def test_clean_url_drops_tracking_only() -> None:
    url = "https://a.example/p?id=3&utm_source=x"
    assert clean_url(url) == "https://a.example/p?id=3"
