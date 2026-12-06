from dataclasses import replace
from pathlib import Path

import pytest

from gtm_graph.store import GraphError, Provenance, Store, default_db_path, node_id


def test_node_ids_are_readable_and_stable(store: Store) -> None:
    nid = store.upsert_node("account", "Acme Corp", "Acme Corp")
    assert nid == "account:acme-corp"
    assert store.upsert_node("account", "Acme Corp", "Acme Corporation") == nid
    node = store.get_node(nid)
    assert node is not None and node.name == "Acme Corporation"


def test_unknown_node_type_is_rejected(store: Store) -> None:
    with pytest.raises(GraphError, match="unknown node type"):
        store.upsert_node("person", "jane", "Jane")


def test_value_fact_round_trips_with_provenance(
    store: Store, web_prov: Provenance
) -> None:
    acct = store.upsert_node("account", "acme", "Acme")
    fid = store.add_fact(acct, "employee_count", web_prov, value=1200)
    fact = store.get_fact(fid)
    assert fact is not None
    assert fact.value == 1200
    assert fact.provenance == web_prov
    assert fact.status == "active"


def test_unknown_predicate_is_rejected(store: Store, web_prov: Provenance) -> None:
    acct = store.upsert_node("account", "acme", "Acme")
    with pytest.raises(GraphError, match="unknown predicate"):
        store.add_fact(acct, "revenue", web_prov, value=10)


def test_relation_domain_is_enforced(store: Store, web_prov: Provenance) -> None:
    play = store.upsert_node("play", "p1", "Play 1")
    with pytest.raises(GraphError, match="needs a account subject"):
        store.add_fact(play, "employee_count", web_prov, value=10)


def test_relation_range_is_enforced(store: Store, web_prov: Provenance) -> None:
    play = store.upsert_node("play", "p1", "Play 1")
    icp = store.upsert_node("icp", "i1", "ICP 1")
    with pytest.raises(GraphError, match="needs a objective object"):
        store.add_fact(play, "serves_objective", web_prov, object_id=icp)
    with pytest.raises(GraphError, match="takes a value"):
        acct = store.upsert_node("account", "acme", "Acme")
        store.add_fact(acct, "industry", web_prov, object_id=icp)


def test_web_fact_without_url_is_rejected(store: Store, web_prov: Provenance) -> None:
    acct = store.upsert_node("account", "acme", "Acme")
    with pytest.raises(GraphError, match="needs a source URL"):
        store.add_fact(
            acct, "industry", replace(web_prov, source_url="acme.com"), value="x"
        )


def test_bad_provenance_is_rejected(store: Store, web_prov: Provenance) -> None:
    acct = store.upsert_node("account", "acme", "Acme")
    for bad in (
        replace(web_prov, retrieved_at="last week"),
        replace(web_prov, confidence=1.5),
        replace(web_prov, extractor=""),
    ):
        with pytest.raises(GraphError):
            store.add_fact(acct, "industry", bad, value="x")


def test_superseded_facts_are_hidden_but_kept(
    store: Store, web_prov: Provenance
) -> None:
    acct = store.upsert_node("account", "acme", "Acme")
    old = store.add_fact(acct, "employee_count", web_prov, value=900)
    new = store.add_fact(acct, "employee_count", web_prov, value=1200)
    store.supersede(old, "older source")
    assert [f.id for f in store.facts_for(acct)] == [new]
    everything = store.facts_for(acct, include_superseded=True)
    assert {f.id for f in everything} == {old, new}
    kept = store.get_fact(old)
    assert kept is not None and kept.status_reason == "older source"


def test_failed_transaction_leaves_graph_unchanged(
    store: Store, web_prov: Provenance
) -> None:
    acct = store.upsert_node("account", "acme", "Acme")
    with pytest.raises(GraphError), store.transaction():
        store.add_fact(acct, "industry", web_prov, value="software")
        store.add_fact(acct, "made_up", web_prov, value="x")
    assert store.facts_for(acct) == []


def test_default_db_path_respects_override(
    monkeypatch: pytest.MonkeyPatch, tmp_path: Path
) -> None:
    monkeypatch.setenv("GTM_GRAPH_DB", str(tmp_path / "g.db"))
    assert default_db_path() == tmp_path / "g.db"


def test_default_db_path_is_outside_onedrive(monkeypatch: pytest.MonkeyPatch) -> None:
    monkeypatch.delenv("GTM_GRAPH_DB", raising=False)
    assert "onedrive" not in str(default_db_path()).lower()


def test_node_id_helper() -> None:
    assert node_id("icp", "Regulated  enterprise") == "icp:regulated-enterprise"
