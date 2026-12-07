"""Regression tests for the edge-case review (2026-12-07). Each names its finding."""

from datetime import date
from pathlib import Path
from typing import Any

import pytest

from gtm_graph.arbitration import rearbitrate
from gtm_graph.ingest import write_extracted
from gtm_graph.research import Findings, Source
from gtm_graph.store import Store
from gtm_graph.trust import cap_confidence, is_official_source
from gtm_graph.validate import check_date, check_headcount
from gtm_graph.vendor import load_vendor_file

TODAY = date(2026, 12, 7)
HEADER = "company,field,value,as_of,confidence\n"
SRC = (
    Source("https://news.example/a", "A"),
    Source("https://jobs.example/de", "Data Engineer"),
)


def findings(company: str = "Acme") -> Findings:
    return Findings(company, "notes", SRC)


def signal(observed_on: str, conf: float = 0.7, **kw: Any) -> dict[str, Any]:
    base = {
        "kind": "funding",
        "function": "none",
        "observed_on": observed_on,
        "summary": "s",
        "count": 0,
        "source": 0,
        "confidence": conf,
        "published_on": "",
    }
    return {**base, **kw}


def extract(**parts: Any) -> dict[str, Any]:
    base: dict[str, Any] = {
        "industry": [],
        "employee_count": [],
        "tech": [],
        "signals": [],
    }
    return {**base, **parts}


def csv_file(tmp_path: Path, body: str, *, bom: bool = False) -> Path:
    path = tmp_path / "v.csv"
    text = HEADER + body
    path.write_bytes(("﻿" if bom else "").encode() + text.encode("utf-8"))
    return path


def active(store: Store, predicate: str) -> list[Any]:
    return [f.value for f in store.facts_for("account:acme", predicate)]


# Finding 1: BOM
def test_vendor_file_with_bom_loads(store: Store, tmp_path: Path) -> None:
    path = csv_file(tmp_path, "Acme,tech,dbt,2026-01-01,0.6\n", bom=True)
    report = load_vendor_file(store, path, "V", today=TODAY)
    assert report.dropped == [] and active(store, "uses_tech") == ["dbt"]


# Finding 2: short rows, blank lines, case and whitespace
def test_vendor_ragged_rows_are_dropped_not_fatal(store: Store, tmp_path: Path) -> None:
    path = csv_file(
        tmp_path,
        "Acme,tech\n"
        "Acme,tech,Redshift\n"
        "\n"
        " Acme , TECH , Snowflake ,2026-01-01, 0.6 \n",
    )
    report = load_vendor_file(store, path, "V", today=TODAY)
    assert len(report.dropped) == 2
    assert active(store, "uses_tech") == ["snowflake"]


def test_vendor_file_missing_a_column_is_reported(store: Store, tmp_path: Path) -> None:
    path = tmp_path / "v.csv"
    path.write_text("company,field,value\nAcme,tech,dbt\n", encoding="utf-8")
    report = load_vendor_file(store, path, "V", today=TODAY)
    assert "missing columns" in report.dropped[0]


# Finding 3: vendor rows get the same checks as research
@pytest.mark.parametrize(
    ("row", "reason"),
    [
        ("Acme,industry,B2B Wholesale Marketplace,2026-01-01,0.7", "vocabulary"),
        ("Acme,employee_count,1200,2099-01-01,0.7", "future"),
        ("Acme,employee_count,-5,2026-01-01,0.7", "negative"),
        ("Acme,employee_count,0,2026-01-01,0.7", "not > 0"),
        ("Acme,tech, ,2026-01-01,0.7", "empty tool"),
        ("Acme,tech,dbt,2026-01-01,1.5", "out of range"),
        ("Acme​,tech,dbt,2026-01-01,0.6", "company"),
    ],
)
def test_vendor_rows_pass_the_same_gate(
    store: Store, tmp_path: Path, row: str, reason: str
) -> None:
    report = load_vendor_file(store, csv_file(tmp_path, row + "\n"), "V", today=TODAY)
    assert report.written == []
    assert reason in report.dropped[0]


# Finding 12: reloading the same file doesn't duplicate tools
def test_vendor_reload_is_idempotent(store: Store, tmp_path: Path) -> None:
    path = csv_file(tmp_path, "Acme,tech,dbt,2026-01-01,0.6\n")
    load_vendor_file(store, path, "V", today=TODAY)
    load_vendor_file(store, path, "V", today=TODAY)
    assert active(store, "uses_tech") == ["dbt"]


# Finding 4: compact and week dates are normalized, and don't merge events
def test_compact_dates_are_normalized() -> None:
    assert check_date("20260105", TODAY) == ("2026-01-05", None)
    assert check_date("2026-W40-3", TODAY)[0] == "2026-09-30"


def test_compact_date_events_stay_separate(store: Store) -> None:
    data = extract(signals=[signal("20260105"), signal("2026-10-01")])
    write_extracted(store, findings(), data, "x", today=TODAY)
    dates = sorted(v["observed_on"] for v in active(store, "signal"))
    assert dates == ["2026-01-05", "2026-10-01"]


# Finding 5: run-by-run settles the same as one batch
def test_incremental_events_match_rearbitrate(store: Store) -> None:
    write_extracted(
        store,
        findings(),
        extract(signals=[signal("2026-10-01", 0.7), signal("2026-10-12", 0.75)]),
        "x",
        today=TODAY,
    )
    write_extracted(
        store,
        findings(),
        extract(signals=[signal("2026-10-20", 0.7)]),
        "x",
        today=TODAY,
    )
    incremental = sorted(v["observed_on"] for v in active(store, "signal"))
    rearbitrate(store, "account:acme")
    batch = sorted(v["observed_on"] for v in active(store, "signal"))
    assert incremental == batch


# Finding 13: one posting, two function labels, counts once
def test_same_posting_with_different_labels_counts_once(store: Store) -> None:
    post: dict[str, Any] = {"kind": "hiring", "count": 1, "source": 1}
    write_extracted(
        store,
        findings(),
        extract(signals=[signal("2026-11-02", function="data_engineering", **post)]),
        "x",
        today=TODAY,
    )
    write_extracted(
        store,
        findings(),
        extract(signals=[signal("2026-11-02", function="data", **post)]),
        "x",
        today=TODAY,
    )
    assert len(active(store, "signal")) == 1


# Findings 9, 10, 19: numbers from the model
def test_negative_integer_headcount_is_refused() -> None:
    assert check_headcount(-5)[0] is None
    assert check_headcount(True)[0] is None
    assert check_headcount(2900) == (2900, None)


def test_bad_signal_count_drops_only_that_signal(store: Store) -> None:
    data = extract(
        signals=[
            signal("2026-10-01", kind="hiring", count="several"),
            signal("2026-10-02", kind="hiring", count=-4),
            signal("2026-10-15"),
        ]
    )
    report = write_extracted(store, findings(), data, "x", today=TODAY)
    assert len(report.dropped) == 2
    assert [v["kind"] for v in active(store, "signal")] == ["funding"]


def test_bool_is_not_a_source_index_or_confidence(store: Store) -> None:
    data = extract(
        tech=[
            {"value": "dbt", "source": True, "confidence": 0.5, "published_on": ""},
            {"value": "hex", "source": 0, "confidence": True, "published_on": ""},
        ]
    )
    report = write_extracted(store, findings(), data, "x", today=TODAY)
    assert len(report.dropped) == 2


# Finding 14 (option A): trust comes from the URL, not the model's claim
@pytest.mark.parametrize(
    ("url", "company", "official"),
    [
        ("https://engineering.ramp.com/post", "Ramp", True),
        ("https://www.sec.gov/Archives/x", "SoFi", True),
        ("https://ramp.substack.com/p/x", "Ramp", False),
        ("https://www.hioscar.com/about", "Oscar Health", False),
        ("https://oscar.example/about", "Oscar Health", True),
        ("https://news.example/ramp", "Ramp", False),
    ],
)
def test_official_source_detection(url: str, company: str, official: bool) -> None:
    assert is_official_source(url, company) is official


def test_unofficial_confidence_is_capped(store: Store) -> None:
    assert cap_confidence(0.9, "https://news.example/x", "Acme") == 0.7
    assert cap_confidence(0.9, "https://acme.com/about", "Acme") == 0.9
    data = extract(
        industry=[
            {"value": "fintech", "source": 0, "confidence": 0.9, "published_on": ""}
        ]
    )
    write_extracted(store, findings(), data, "x", today=TODAY)
    [fact] = store.facts_for("account:acme", "industry")
    assert fact.provenance.confidence == 0.7
