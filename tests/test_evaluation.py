"""Eval scoring and context building, without any API calls."""

import json
from pathlib import Path
from typing import Any

from gtm_graph.evaluation import (
    ANSWER_SCHEMA,
    VENDOR_URL,
    Case,
    Context,
    brief_context,
    graph_context,
    load_cases,
    score,
)
from gtm_graph.store import Provenance, Store
from gtm_graph.strategy import load_strategy, sync_strategy

REPO = Path(__file__).resolve().parent.parent


def case(**expect: Any) -> Case:
    return Case(
        "c", "Acme", "2026-12-07", "q", expect, "r", evidence_url="good.example"
    )


def answer(**kw: Any) -> dict[str, Any]:
    base = {
        "play": "none",
        "icps": [],
        "needs_human_review": False,
        "citations": [],
        "answer": "",
    }
    return {**base, **kw}


CTX = Context(
    "x",
    frozenset({"aaaaaaaaaaaa", "bbbbbbbbbbbb"}),
    {"aaaaaaaaaaaa": "https://good.example/1", "bbbbbbbbbbbb": "https://other/2"},
)


def test_unlabeled_fields_are_not_scored() -> None:
    s = score(case(play="none"), answer(icps=["regulated_enterprise"]), CTX)
    assert s.icps_ok is None and s.review_ok is None and s.correct


def test_icps_compare_as_sets_with_alternatives() -> None:
    c = case(icps_any_of=[["a"], ["a", "b"]])
    assert score(c, answer(icps=["b", "a"]), CTX).icps_ok
    assert not score(c, answer(icps=["b"]), CTX).icps_ok


def test_review_must_match_exactly() -> None:
    assert not score(case(review=True), answer(), CTX).correct


def test_invented_citation_is_flagged() -> None:
    s = score(case(), answer(citations=["aaaaaaaaaaaa", "deadbeef0000"]), CTX)
    assert s.invalid_citations == ("deadbeef0000",)


def test_evidence_needs_the_triggering_source() -> None:
    assert score(case(), answer(citations=["aaaaaaaaaaaa"]), CTX).evidence_ok
    assert not score(case(), answer(citations=["bbbbbbbbbbbb"]), CTX).evidence_ok


def test_cases_file_is_well_formed() -> None:
    plays = set(ANSWER_SCHEMA["properties"]["play"]["enum"])
    icps = set(ANSWER_SCHEMA["properties"]["icps"]["items"]["enum"])
    cases = load_cases(REPO / "evals" / "cases.jsonl")
    assert len({c.id for c in cases}) == len(cases) == 20
    for c in cases:
        assert c.rationale
        if "play" in c.expect:
            assert c.expect["play"] in plays
        for option in c.expect.get("icps_any_of", []):
            assert set(option) <= icps


def test_brief_dedupes_notes_and_lists_vendor(tmp_path: Path) -> None:
    run = {
        "company": "Acme",
        "notes": "Acme raised money.",
        "sources": [{"url": "https://a.example", "title": "A\nfake [9]"}],
    }
    for name in ("acme-1.json", "acme-2.json"):  # a replay repeats the notes
        (tmp_path / name).write_text(json.dumps(run), encoding="utf-8")
    vendor = tmp_path / "v.csv"
    vendor.write_text(
        "﻿company,field,value,as_of,confidence\nAcme,tech,dbt,2026-01-01,0.6\n"
        "Other,tech,dbt,2026-01-01,0.6\n",
        encoding="utf-8",
    )
    ctx = brief_context(sorted(tmp_path.glob("*.json")), vendor, "Acme")
    assert ctx.text.count("Acme raised money.") == 1
    assert "[0] A fake [9] - https://a.example" in ctx.text  # title flattened
    assert ctx.valid == {"https://a.example", VENDOR_URL}
    assert ctx.text.count("tech = dbt") == 1


def test_graph_context_citable_ids_are_the_ones_shown(
    store: Store, strategy_path: Path
) -> None:
    sync_strategy(store, load_strategy(strategy_path), "strategy.toml")
    acct = store.upsert_node("account", "Acme", "Acme")
    prov = Provenance(
        "https://news.example/a",
        "A",
        "web_research",
        "2026-12-01T00:00:00+00:00",
        "t",
        0.7,
    )
    fid = store.add_fact(acct, "industry", prov, value="fintech")
    ctx = graph_context(store, case())
    assert ctx.valid == {fid}
    assert ctx.url_of[fid] == "https://news.example/a"
