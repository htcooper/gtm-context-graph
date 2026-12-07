from dataclasses import replace
from datetime import date
from pathlib import Path
from typing import Any

import pytest

from gtm_graph.arbitration import dedupe_repeats
from gtm_graph.ingest import write_extracted
from gtm_graph.research import EXTRACT_SCHEMA, Findings, Source
from gtm_graph.store import Provenance, Store
from gtm_graph.strategy import StrategyError, load_strategy

TODAY = date(2026, 12, 6)
FINDINGS = Findings("Acme", "notes", (Source("https://a.example/x", "X"),))


def signal(kind: str, function: str, observed_on: str) -> dict[str, Any]:
    return {
        "kind": kind,
        "function": function,
        "observed_on": observed_on,
        "summary": "s",
        "count": 0,
        "source": 0,
        "confidence": 0.7,
        "published_on": "",
    }


def extract(*signals: dict[str, Any]) -> dict[str, Any]:
    return {"industry": [], "employee_count": [], "tech": [], "signals": list(signals)}


def test_schema_offers_only_the_shared_functions() -> None:
    fn = EXTRACT_SCHEMA["properties"]["signals"]["items"]["properties"]["function"]
    assert "data_engineering" in fn["enum"] and "none" in fn["enum"]
    assert "engineering_technology" not in fn["enum"]


def test_strategy_rejects_a_function_outside_the_vocabulary(
    tmp_path: Path, strategy_path: Path
) -> None:
    text = strategy_path.read_text(encoding="utf-8").replace(
        'function = "data_engineering"', 'function = "engineering_technology"'
    )
    bad = tmp_path / "strategy.toml"
    bad.write_text(text, encoding="utf-8")
    with pytest.raises(StrategyError, match="unknown function"):
        load_strategy(bad)


def test_none_function_is_stored_as_company_wide(store: Store) -> None:
    write_extracted(
        store, FINDINGS, extract(signal("funding", "none", "2026-10-15")), "f"
    )
    [fact] = store.facts_for("account:acme", "signal")
    assert fact.value["function"] is None


def test_unknown_function_is_dropped(store: Store) -> None:
    report = write_extracted(
        store,
        FINDINGS,
        extract(signal("hiring", "engineering_technology", "2026-10-01")),
        "f",
        today=TODAY,
    )
    assert any("shared vocabulary" in d for d in report.dropped)


def test_reports_of_one_event_a_week_apart_collapse(store: Store) -> None:
    write_extracted(
        store,
        FINDINGS,
        extract(
            signal("funding", "none", "2026-10-09"),  # the scoop
            signal("funding", "none", "2026-10-15"),  # the press release
            signal("funding", "none", "2026-06-04"),  # an earlier round
        ),
        "f",
        today=TODAY,
    )
    dates = sorted(
        f.value["observed_on"] for f in store.facts_for("account:acme", "signal")
    )
    assert len(dates) == 2
    assert dates[0] == "2026-06-04"


def test_same_dates_different_function_stay_separate(store: Store) -> None:
    write_extracted(
        store,
        FINDINGS,
        extract(
            signal("leadership_change", "data", "2026-07-01"),
            signal("leadership_change", "engineering", "2026-07-01"),
        ),
        "f",
        today=TODAY,
    )
    assert len(store.facts_for("account:acme", "signal")) == 2


def test_confidence_gap_of_point_two_counts_despite_float_error(
    store: Store, web_prov: Provenance
) -> None:
    acct = store.upsert_node("account", "acme", "Acme")
    value = {
        "kind": "funding",
        "function": None,
        "observed_on": "2026-10-15",
        "summary": "s",
        "count": 0,
    }
    strong = store.add_fact(
        acct, "signal", replace(web_prov, confidence=0.9), value=value
    )
    weak = store.add_fact(
        acct,
        "signal",
        replace(web_prov, confidence=0.7, published_on="2026-11-01"),
        value={**value, "observed_on": "2026-10-09"},
    )
    assert dedupe_repeats(store, acct) == [weak]
    kept = store.get_fact(strong)
    assert kept is not None and kept.status == "active"


def test_schema_requires_an_integer_headcount() -> None:
    count = EXTRACT_SCHEMA["properties"]["employee_count"]["items"]
    assert count["properties"]["value"] == {"type": "integer"}


def test_integer_headcount_is_written(store: Store) -> None:
    item = {"value": 2900, "source": 0, "confidence": 0.5, "published_on": ""}
    data = {"industry": [], "employee_count": [item], "tech": [], "signals": []}
    write_extracted(store, FINDINGS, data, "f", today=TODAY)
    [fact] = store.facts_for("account:acme", "employee_count")
    assert fact.value == 2900
