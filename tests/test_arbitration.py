from dataclasses import replace
from pathlib import Path

from gtm_graph.arbitration import arbitrate_account
from gtm_graph.store import Provenance, Store
from gtm_graph.vendor import load_vendor_file


def vendor_prov(as_of: str, confidence: float) -> Provenance:
    return Provenance(
        source_url="vendor://enrich.csv",
        source_title="Vendor file",
        source_kind="vendor",
        retrieved_at=as_of,
        extractor="csv import",
        confidence=confidence,
    )


def test_higher_confidence_wins(store: Store, web_prov: Provenance) -> None:
    acct = store.upsert_node("account", "acme", "Acme")
    web = store.add_fact(acct, "employee_count", web_prov, value=1200)  # 0.8
    old = vendor_prov("2026-12-06", 0.5)
    vend = store.add_fact(acct, "employee_count", old, value=900)
    assert arbitrate_account(store, acct) == [vend]
    loser = store.get_fact(vend)
    assert loser is not None and loser.status_reason is not None
    assert web in loser.status_reason and "higher confidence" in loser.status_reason


def test_newer_wins_when_confidence_is_close(
    store: Store, web_prov: Provenance
) -> None:
    acct = store.upsert_node("account", "acme", "Acme")
    stale = replace(web_prov, retrieved_at="2025-01-01T00:00:00+00:00")
    old = store.add_fact(acct, "industry", stale, value="software")
    store.add_fact(acct, "industry", vendor_prov("2026-11-01", 0.7), value="fintech")
    assert arbitrate_account(store, acct) == [old]
    [winner] = store.facts_for(acct, "industry")
    assert winner.value == "fintech"


def test_same_day_web_beats_vendor(store: Store, web_prov: Provenance) -> None:
    acct = store.upsert_node("account", "acme", "Acme")
    store.add_fact(acct, "industry", web_prov, value="fintech")
    vend = store.add_fact(
        acct, "industry", vendor_prov("2026-12-06", 0.75), value="software"
    )
    assert arbitrate_account(store, acct) == [vend]


def test_agreeing_duplicate_is_marked_as_such(
    store: Store, web_prov: Provenance
) -> None:
    acct = store.upsert_node("account", "acme", "Acme")
    store.add_fact(acct, "industry", web_prov, value="fintech")
    dup = store.add_fact(
        acct, "industry", vendor_prov("2026-12-06", 0.75), value="fintech"
    )
    arbitrate_account(store, acct)
    fact = store.get_fact(dup)
    assert fact is not None and fact.status_reason is not None
    assert fact.status_reason.startswith("same value")


def test_multi_valued_facts_are_not_arbitrated(
    store: Store, web_prov: Provenance
) -> None:
    acct = store.upsert_node("account", "acme", "Acme")
    store.add_fact(acct, "uses_tech", web_prov, value="snowflake")
    store.add_fact(acct, "uses_tech", web_prov, value="dbt")
    assert arbitrate_account(store, acct) == []


def test_vendor_file_loads_and_arbitrates(
    store: Store, web_prov: Provenance, tmp_path: Path
) -> None:
    acct = store.upsert_node("account", "Acme", "Acme")
    store.add_fact(acct, "employee_count", web_prov, value=1200)
    csv_path = tmp_path / "enrich.csv"
    csv_path.write_text(
        "company,field,value,as_of,confidence\n"
        "Acme,employee_count,800,2025-06-01,0.7\n"
        "Acme,tech,Redshift,2025-06-01,0.6\n"
        "Acme,revenue,10,2025-06-01,0.6\n"
        "Acme,employee_count,lots,2025-06-01,0.6\n",
        encoding="utf-8",
    )
    report = load_vendor_file(store, csv_path, "DemoVendor")
    assert len(report.written) == 2
    assert len(report.dropped) == 2
    [count] = store.facts_for(acct, "employee_count")
    assert count.value == 1200  # newer web fact beats the 2025 vendor row
    [tech] = store.facts_for(acct, "uses_tech")
    assert tech.provenance.source_url == "vendor://enrich.csv"
