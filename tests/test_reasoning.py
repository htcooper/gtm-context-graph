"""Step 4: ICP fit, contested fits, play triggers, next-best action, outcomes."""

import sqlite3
from datetime import date, timedelta
from pathlib import Path
from typing import Any

import pytest

from gtm_graph.arbitration import settle_account
from gtm_graph.reasoning import (
    check_trigger,
    match_icps,
    next_best_action,
    record_outcome,
)
from gtm_graph.store import GraphError, Provenance, Store
from gtm_graph.strategy import Trigger, load_strategy, sync_strategy

TODAY = date(2026, 12, 7)
MID = "icp:modern_stack_midmarket"
ENT = "icp:regulated_enterprise"
ACCT = "account:acme"


@pytest.fixture
def graph(store: Store, strategy_path: Path) -> Store:
    sync_strategy(store, load_strategy(strategy_path), "strategy.toml")
    store.upsert_node("account", "Acme", "Acme")
    return store


def prov(conf: float = 0.7, published: str | None = None, url: str = "") -> Provenance:
    return Provenance(
        source_url=url or "https://news.example/acme",
        source_title="Acme news",
        source_kind="web_research",
        retrieved_at="2026-12-01T00:00:00+00:00",
        extractor="test",
        confidence=conf,
        published_on=published,
    )


def add(store: Store, predicate: str, value: Any, **kw: Any) -> str:
    fid = store.add_fact(ACCT, predicate, prov(**kw), value=value)
    settle_account(store, ACCT)
    return fid


def days_ago(n: int) -> str:
    return (TODAY - timedelta(days=n)).isoformat()


def signal(
    kind: str, n_days: int, function: str | None = None, count: int = 0
) -> dict[str, Any]:
    return {
        "kind": kind,
        "function": function,
        "observed_on": days_ago(n_days),
        "summary": f"{kind} event",
        "count": count,
    }


def fit_of(store: Store, icp: str) -> Any:
    return next(f for f in match_icps(store, ACCT).icps if f.icp_id == icp)


def midmarket_account(store: Store, headcount: int = 1200) -> None:
    add(store, "employee_count", headcount)
    add(store, "industry", "fintech")
    add(store, "uses_tech", "snowflake")


# ICP fit


@pytest.mark.parametrize(
    ("headcount", "mid", "ent"),
    [
        (199, "no_fit", "no_fit"),
        (200, "fits", "no_fit"),
        (4999, "fits", "no_fit"),
        (5000, "fits", "fits"),  # the ranges overlap on purpose
        (5001, "no_fit", "fits"),
    ],
)
def test_headcount_boundaries_are_inclusive(
    graph: Store, headcount: int, mid: str, ent: str
) -> None:
    midmarket_account(graph, headcount)
    assert fit_of(graph, MID).status == mid
    assert fit_of(graph, ENT).status == ent


def test_missing_data_is_unknown_not_missed(graph: Store) -> None:
    add(graph, "industry", "fintech")
    fit = fit_of(graph, MID)
    assert fit.status == "possible"
    assert {c.name: c.status for c in fit.criteria} == {
        "employees": "unknown",
        "industry": "met",
        "tech": "unknown",
    }


def test_tool_absence_is_never_a_miss(graph: Store) -> None:
    midmarket_account(graph)
    graph_tool = graph.facts_for(ACCT, "uses_tech")[0]
    graph.supersede(graph_tool.id, "removed for test")
    add(graph, "uses_tech", "tableau")
    tech = next(c for c in fit_of(graph, MID).criteria if c.name == "tech")
    assert tech.status == "unknown"


def test_criteria_cite_their_facts(graph: Store) -> None:
    hc = add(graph, "employee_count", 1200)
    tool = add(graph, "uses_tech", "dbt")
    crit = {c.name: c for c in fit_of(graph, MID).criteria}
    assert crit["employees"].fact_ids == (hc,)
    assert crit["tech"].fact_ids == (tool,)


def test_wrong_industry_is_no_fit(graph: Store) -> None:
    midmarket_account(graph)
    graph.supersede(graph.facts_for(ACCT, "industry")[0].id, "test")
    add(graph, "industry", "insurance")
    assert fit_of(graph, MID).status == "no_fit"


# Contested fits


def test_tiebreak_across_a_boundary_is_flagged(graph: Store) -> None:
    add(graph, "industry", "fintech")
    add(graph, "uses_tech", "snowflake")
    a = add(graph, "employee_count", 5000, conf=0.5)
    b = add(graph, "employee_count", 3100, conf=0.5)
    fit = match_icps(graph, ACCT)
    ent = next(f for f in fit.icps if f.icp_id == ENT)
    mid = next(f for f in fit.icps if f.icp_id == MID)
    assert mid.contests == ()  # both values are mid-market
    [contest] = ent.contests
    assert {contest.chosen_fact, contest.alternative_fact} == {a, b}
    [line] = fit.needs_review
    assert a in line and b in line and "security review" in line


def test_older_value_across_boundary_is_growth_not_ambiguity(graph: Store) -> None:
    add(graph, "industry", "fintech")
    add(graph, "employee_count", 5200, conf=0.7, published="2026-11-01")
    add(graph, "employee_count", 3100, conf=0.7, published="2024-01-01")
    fit = match_icps(graph, ACCT)
    assert fit.needs_review == ()
    assert all(f.contests == () for f in fit.icps)


def test_newer_smaller_value_across_boundary_is_flagged(graph: Store) -> None:
    """Ramp's real shape: an older 5,000 and a newer 3,100 from equal sources."""
    add(graph, "industry", "fintech")
    old = add(graph, "employee_count", 5000, conf=0.5, published="2026-03-03")
    new = add(graph, "employee_count", 3100, conf=0.5, published="2026-08-01")
    fit = match_icps(graph, ACCT)
    ent = next(f for f in fit.icps if f.icp_id == ENT)
    assert ent.status == "no_fit"  # the newer figure wins
    [contest] = ent.contests
    assert (contest.chosen_fact, contest.alternative_fact) == (new, old)
    assert contest.reason == "newer_is_smaller"
    [line] = fit.needs_review
    assert "not growth" in line


def test_newer_smaller_from_stronger_source_is_not_flagged(graph: Store) -> None:
    add(graph, "industry", "fintech")
    add(graph, "employee_count", 5000, conf=0.5, published="2026-03-03")
    add(graph, "employee_count", 3100, conf=0.9, published="2026-08-01")
    assert match_icps(graph, ACCT).needs_review == ()


def test_older_stronger_vs_newer_weaker_is_flagged(graph: Store) -> None:
    """Ramp after dates were extracted: Forbes 0.7 (March) vs LeadIQ 0.5 (August)."""
    add(graph, "industry", "fintech")
    add(graph, "employee_count", 5000, conf=0.7, published="2026-03-03")
    add(graph, "employee_count", 3100, conf=0.5, published="2026-08-01")
    fit = match_icps(graph, ACCT)
    [contest] = next(f for f in fit.icps if f.icp_id == ENT).contests
    assert contest.reason == "mixed_evidence"
    assert "points both ways" in fit.needs_review[0]


def test_value_research_called_an_outlier_never_contests(graph: Store) -> None:
    add(graph, "industry", "fintech")
    add(graph, "employee_count", 5000, conf=0.7, published="2026-03-03")
    add(graph, "employee_count", 8474, conf=0.3, published="2026-09-01")
    assert match_icps(graph, ACCT).needs_review == ()


def test_two_tier_gap_is_not_flagged(graph: Store) -> None:
    add(graph, "industry", "fintech")
    add(graph, "employee_count", 5200, conf=0.9, published="2026-02-17")
    add(graph, "employee_count", 3100, conf=0.5, published="2026-08-01")
    assert match_icps(graph, ACCT).needs_review == ()


def test_weaker_source_across_boundary_is_not_ambiguity(graph: Store) -> None:
    add(graph, "industry", "fintech")
    add(graph, "employee_count", 5200, conf=0.9)
    add(graph, "employee_count", 3100, conf=0.5)
    assert match_icps(graph, ACCT).needs_review == ()


# Triggers


@pytest.mark.parametrize(("age", "fired"), [(0, True), (180, True), (181, False)])
def test_window_is_inclusive(graph: Store, age: int, fired: bool) -> None:
    sig = graph.add_fact(ACCT, "signal", prov(), value=signal("funding", age))
    check = check_trigger(
        Trigger("funding", 180), graph.facts_for(ACCT, "signal"), TODAY
    )
    assert check.fired is fired
    assert sig in check.fact_ids


def test_hiring_sums_openings_and_unstated_count_is_one(graph: Store) -> None:
    trig = Trigger("hiring", 60, "data_engineering", 3)
    for n_days, count in ((5, 1), (20, 0)):
        graph.add_fact(
            ACCT,
            "signal",
            prov(),
            value=signal("hiring", n_days, "data_engineering", count),
        )
    check = check_trigger(trig, graph.facts_for(ACCT, "signal"), TODAY)
    assert not check.fired and check.detail.startswith("2 of 3")
    graph.add_fact(
        ACCT, "signal", prov(), value=signal("hiring", 59, "data_engineering", 1)
    )
    assert check_trigger(trig, graph.facts_for(ACCT, "signal"), TODAY).fired


def test_wrong_function_is_explained(graph: Store) -> None:
    graph.add_fact(
        ACCT, "signal", prov(), value=signal("leadership_change", 10, "executive")
    )
    check = check_trigger(
        Trigger("leadership_change", 120, "data"),
        graph.facts_for(ACCT, "signal"),
        TODAY,
    )
    assert not check.fired
    assert "executive, not data" in check.detail


def test_stale_event_reports_how_stale(graph: Store) -> None:
    graph.add_fact(ACCT, "signal", prov(), value=signal("funding", 201))
    check = check_trigger(
        Trigger("funding", 180), graph.facts_for(ACCT, "signal"), TODAY
    )
    assert "(201 days ago); window is 180 days" in check.detail


# Next-best action


def test_recommendation_carries_evidence_and_options(graph: Store) -> None:
    midmarket_account(graph)
    sig = add(graph, "signal", signal("funding", 53))
    nba = next_best_action(graph, ACCT, today=TODAY)
    [rec] = nba.recommendations
    assert rec.play_id == "play:post_funding"
    assert rec.fact_ids == (sig,)
    assert [o.icp_id for o in rec.options] == [MID]
    assert rec.weight == 0.5


def test_nothing_triggered_lists_nearest_misses(graph: Store) -> None:
    midmarket_account(graph)
    add(graph, "signal", signal("funding", 201))
    add(graph, "signal", signal("hiring", 5, "data_engineering", 1))
    nba = next_best_action(graph, ACCT, today=TODAY)
    assert nba.recommendations == ()
    assert nba.note.startswith("no play triggered")
    # 21 days over a 180-day window is closer than 1 of 3 job posts.
    assert [m.play_id for m in nba.near_misses][:2] == [
        "play:post_funding",
        "play:hiring_surge",
    ]


def test_no_icp_explains_why(graph: Store) -> None:
    add(graph, "employee_count", 2900)
    add(graph, "industry", "insurance")
    nba = next_best_action(graph, ACCT, today=TODAY)
    assert nba.recommendations == () and nba.near_misses == ()
    assert "fits no ICP" in nba.note and "insurance" in nba.note


def test_retired_play_is_not_recommended(
    graph: Store, strategy_path: Path, tmp_path: Path
) -> None:
    midmarket_account(graph)
    add(graph, "signal", signal("funding", 10))
    text = strategy_path.read_text(encoding="utf-8")
    start = text.index('[[plays]]\nid = "post_funding"')
    end = text.index('[[plays]]\nid = "data_incident"')
    trimmed = tmp_path / "s.toml"
    trimmed.write_text(text[:start] + text[end:], encoding="utf-8")
    sync_strategy(graph, load_strategy(trimmed), "s.toml")
    nba = next_best_action(graph, ACCT, today=TODAY)
    assert all(r.play_id != "play:post_funding" for r in nba.recommendations)


def test_possible_fit_asks_for_confirmation(graph: Store) -> None:
    add(graph, "industry", "fintech")
    add(graph, "signal", signal("funding", 10))
    [rec] = next_best_action(graph, ACCT, today=TODAY).recommendations
    assert "employees" in rec.confirm_first[0]


def test_outcomes_reorder_plays(graph: Store) -> None:
    midmarket_account(graph)
    add(graph, "signal", signal("funding", 30))
    add(graph, "signal", signal("leadership_change", 20, "data"))
    first = next_best_action(graph, ACCT, today=TODAY).recommendations
    # Equal weights: the fresher trigger (leadership change, 20 days) leads.
    assert first[0].play_id == "play:new_data_leader"
    record_outcome(graph, ACCT, "play:post_funding", "success")
    after = next_best_action(graph, ACCT, today=TODAY).recommendations
    assert after[0].play_id == "play:post_funding"
    assert after[0].weight == pytest.approx(2 / 3, abs=1e-4)


# Outcomes


def test_outcome_icp_is_inferred_only_when_unambiguous(graph: Store) -> None:
    midmarket_account(graph, 5000)  # fits both ICPs
    record_outcome(graph, ACCT, "play:post_funding", "failure")  # mid-market only
    with pytest.raises(GraphError, match="name the ICP"):
        record_outcome(graph, ACCT, "play:new_data_leader", "success")
    record_outcome(graph, ACCT, "play:new_data_leader", "success", icp_id=ENT)
    assert graph.outcome_counts() == {
        (MID, "play:post_funding"): (0, 1),
        (ENT, "play:new_data_leader"): (1, 1),
    }


def test_contested_fit_requires_explicit_icp(graph: Store) -> None:
    add(graph, "industry", "fintech")
    add(graph, "employee_count", 5000, conf=0.5)
    add(graph, "employee_count", 6000, conf=0.5)  # 6000 would exclude mid-market
    with pytest.raises(GraphError, match="contested"):
        record_outcome(graph, ACCT, "play:post_funding", "success")


def test_contested_icp_stays_an_option_whichever_side_wins(
    strategy_path: Path,
) -> None:
    """Which tied value wins depends on random fact ids; the options must not."""
    strategy = load_strategy(strategy_path)
    seen = set()
    for _ in range(12):
        s = Store(":memory:")
        sync_strategy(s, strategy, "strategy.toml")
        s.upsert_node("account", "Acme", "Acme")
        add(s, "industry", "fintech")
        add(s, "employee_count", 5000, conf=0.5)
        add(s, "employee_count", 6000, conf=0.5)
        add(s, "signal", signal("leadership_change", 10, "data"))
        [rec] = next_best_action(s, ACCT, today=TODAY).recommendations
        seen.add(tuple(sorted(o.icp_id for o in rec.options)))
        assert any("contested" in c for c in rec.confirm_first)
        s.close()
    assert seen == {(MID, ENT)}


@pytest.mark.parametrize(
    ("play", "outcome", "message"),
    [
        ("play:post_funding", "won", "outcome must be"),
        ("play:nope", "success", "no play"),
        ("icp:regulated_enterprise", "success", "no play"),
    ],
)
def test_bad_outcomes_are_refused(
    graph: Store, play: str, outcome: str, message: str
) -> None:
    midmarket_account(graph)
    with pytest.raises(GraphError, match=message):
        record_outcome(graph, ACCT, play, outcome)


def test_old_outcomes_table_gains_icp_column(tmp_path: Path) -> None:
    path = tmp_path / "old.db"
    conn = sqlite3.connect(path)
    conn.execute(
        "CREATE TABLE outcomes (id TEXT PRIMARY KEY, account_id TEXT NOT NULL, "
        "play_id TEXT NOT NULL, outcome TEXT NOT NULL, recorded_at TEXT NOT NULL, "
        "note TEXT)"
    )
    conn.execute("INSERT INTO outcomes VALUES ('o1', 'a', 'p', 'success', 'x', NULL)")
    conn.commit()
    conn.close()
    store = Store(path)
    cols = {r["name"] for r in store.conn.execute("PRAGMA table_info(outcomes)")}
    assert "icp_id" in cols
    assert store.outcome_counts() == {}  # the old row can't be attributed
    store.close()
