"""MCP server, called in-process through the SDK's client, as an agent would."""

import asyncio
from datetime import timedelta
from pathlib import Path
from typing import Any

import pytest
from mcp import Client
from mcp_types import CallToolResult

from gtm_graph.arbitration import settle_account
from gtm_graph.server import server
from gtm_graph.store import Provenance, Store, default_db_path
from gtm_graph.strategy import load_strategy, sync_strategy
from gtm_graph.validate import utc_today

ACCT = "account:acme"


def prov(conf: float = 0.7) -> Provenance:
    return Provenance(
        source_url="https://news.example/acme",
        source_title="Acme news",
        source_kind="web_research",
        retrieved_at="2026-12-01T00:00:00+00:00",
        extractor="test",
        confidence=conf,
    )


@pytest.fixture
def graph(strategy_path: Path) -> dict[str, str]:
    """A graph at the path the server opens (conftest points it at tmp)."""
    store = Store(default_db_path())
    sync_strategy(store, load_strategy(strategy_path), "strategy.toml")
    store.upsert_node("account", "Acme", "Acme")
    ids = {
        "industry": store.add_fact(ACCT, "industry", prov(), value="fintech"),
        "hc_a": store.add_fact(ACCT, "employee_count", prov(0.5), value=5000),
        "hc_b": store.add_fact(ACCT, "employee_count", prov(0.5), value=3100),
        "tool": store.add_fact(ACCT, "uses_tech", prov(), value="snowflake"),
        "funding": store.add_fact(
            ACCT,
            "signal",
            prov(),
            value={
                "kind": "funding",
                "function": None,
                "observed_on": (utc_today() - timedelta(days=20)).isoformat(),
                "summary": "Raised a round",
                "count": 0,
            },
        ),
    }
    settle_account(store, ACCT)
    store.conn.commit()
    store.close()
    return ids


async def _call(name: str, args: dict[str, Any]) -> CallToolResult:
    async with Client(server) as client:
        return await client.call_tool(name, args)


def call(name: str, args: dict[str, Any] | None = None) -> CallToolResult:
    return asyncio.run(_call(name, args or {}))


def data(result: CallToolResult) -> Any:
    assert not result.is_error, result.content
    return result.structured_content


def error_text(result: CallToolResult) -> str:
    assert result.is_error
    return str(result.content[0].text)  # type: ignore[union-attr]


async def _tools() -> dict[str, Any]:
    async with Client(server) as client:
        return {t.name: t for t in (await client.list_tools()).tools}


def test_only_record_outcome_writes() -> None:
    tools = asyncio.run(_tools())
    assert len(tools) == 7
    writers = {n for n, t in tools.items() if not t.annotations.read_only_hint}
    assert writers == {"record_outcome"}


def test_instructions_ask_agents_to_share_track_record() -> None:
    """Outcome weights only reach a rep if the agent mentions them."""
    assert server.instructions is not None
    assert "track record" in server.instructions


def test_unknown_account_lists_known_ones(graph: dict[str, str]) -> None:
    assert "Known accounts: Acme" in error_text(call("match_icp", {"company": "Nope"}))


def test_invisible_characters_are_refused(graph: dict[str, str]) -> None:
    result = call("match_icp", {"company": "Acme​"})
    assert "invisible" in error_text(result)


def test_account_id_form_is_accepted(graph: dict[str, str]) -> None:
    assert data(call("match_icp", {"company": ACCT}))["account_id"] == ACCT


def test_context_lists_active_facts_with_sources(graph: dict[str, str]) -> None:
    ctx = data(call("get_account_context", {"company": "acme"}))
    [hc] = ctx["facts"]["employee_count"]
    assert hc["source_url"] == "https://news.example/acme"
    assert ctx["superseded_count"] == 1


def test_next_best_action_cites_facts_that_exist(graph: dict[str, str]) -> None:
    nba = data(call("next_best_action", {"company": "Acme"}))
    [rec] = nba["recommendations"]
    assert rec["play_id"] == "play:post_funding"
    assert rec["fact_ids"] == [graph["funding"]]
    assert nba["needs_review"]  # 5,000 vs 3,100 is a tiebreaker
    for fid in rec["fact_ids"]:
        assert data(call("explain_fact", {"fact_id": fid}))["fact"]["fact_id"] == fid


def test_explain_fact_shows_the_other_source(graph: dict[str, str]) -> None:
    out = data(call("explain_fact", {"fact_id": graph["hc_a"]}))
    assert [r["fact_id"] for r in out["related"]] == [graph["hc_b"]]
    assert out["ranking_rule"][0] == "higher trust tier"


@pytest.mark.parametrize("bad", ["abc", "'; DROP TABLE facts;--", "0" * 13])
def test_explain_fact_checks_the_id(graph: dict[str, str], bad: str) -> None:
    assert "12 hex" in error_text(call("explain_fact", {"fact_id": bad}))


def test_strategy_lists_current_plays(graph: dict[str, str]) -> None:
    plays = data(call("get_strategy"))["plays"]
    assert {p["play_id"] for p in plays} == {
        "play:new_data_leader",
        "play:hiring_surge",
        "play:post_funding",
        "play:data_incident",
    }


def test_outcome_needs_icp_when_ambiguous(graph: dict[str, str]) -> None:
    args = {"company": "Acme", "play": "new_data_leader", "outcome": "success"}
    assert "name the ICP" in error_text(call("record_outcome", args))
    out = data(call("record_outcome", {**args, "icp": "regulated_enterprise"}))
    assert out["outcome_id"]


def test_outcome_changes_rankings(graph: dict[str, str]) -> None:
    out = data(
        call(
            "record_outcome",
            {
                "company": "Acme",
                "play": "play:post_funding",
                "outcome": "failure",
                "icp": "icp:modern_stack_midmarket",
            },
        )
    )
    assert out["rankings_now"] == [
        {"play_id": "play:post_funding", "weight": pytest.approx(1 / 3, abs=1e-4)}
    ]


@pytest.mark.parametrize(
    ("args", "message"),
    [
        ({"play": "../etc", "outcome": "success"}, "not a valid id"),
        ({"play": "post_funding", "outcome": "won"}, "outcome must be"),
        ({"play": "post_funding", "outcome": "success", "note": "x" * 501}, "500"),
    ],
)
def test_bad_outcome_input(
    graph: dict[str, str], args: dict[str, Any], message: str
) -> None:
    result = call("record_outcome", {"company": "Acme", **args})
    assert message in error_text(result)
