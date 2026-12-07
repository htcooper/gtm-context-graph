import itertools
from dataclasses import replace
from pathlib import Path

from gtm_graph.arbitration import arbitrate_account, rearbitrate, trust_tier
from gtm_graph.store import Provenance, Store
from gtm_graph.vendor import load_vendor_file


def vendor_prov(as_of: str, confidence: float) -> Provenance:
    return Provenance(
        source_url="vendor://enrich.csv",
        source_title="Vendor file",
        source_kind="vendor",
        retrieved_at="2026-12-06T00:00:00+00:00",
        extractor="csv import",
        confidence=confidence,
        published_on=as_of,
    )


def reason(store: Store, fid: str) -> str:
    fact = store.get_fact(fid)
    assert fact is not None and fact.status_reason is not None
    return fact.status_reason


def test_trust_tiers() -> None:
    assert [trust_tier(c) for c in (0.9, 0.8, 0.79, 0.7, 0.6, 0.5)] == [
        2,
        2,
        1,
        1,
        1,
        0,
    ]


def test_higher_tier_wins(store: Store, web_prov: Provenance) -> None:
    acct = store.upsert_node("account", "acme", "Acme")
    web = store.add_fact(acct, "employee_count", web_prov, value=1200)  # 0.8
    vend = store.add_fact(
        acct, "employee_count", vendor_prov("2026-12-01", 0.5), value=900
    )
    assert arbitrate_account(store, acct) == [vend]
    assert web in reason(store, vend) and "higher trust tier" in reason(store, vend)


def test_undated_never_wins_a_freshness_contest(
    store: Store, web_prov: Provenance
) -> None:
    """The Faire case: an undated, likely stale profile was beating a dated one,
    because 'no date' fell back to today's retrieval date."""
    acct = store.upsert_node("account", "acme", "Acme")
    undated = store.add_fact(
        acct, "employee_count", replace(web_prov, confidence=0.5), value=945
    )
    dated = store.add_fact(
        acct,
        "employee_count",
        replace(web_prov, confidence=0.5, published_on="2026-11-21"),
        value=900,
    )
    assert arbitrate_account(store, acct) == [undated]
    assert dated in reason(store, undated)
    assert "has a publication date" in reason(store, undated)


def test_newer_date_wins_within_a_tier(store: Store, web_prov: Provenance) -> None:
    """The SoFi case: a June vendor figure should beat a February filing-era one
    of the same tier."""
    acct = store.upsert_node("account", "acme", "Acme")
    older = store.add_fact(
        acct,
        "employee_count",
        replace(web_prov, confidence=0.6, published_on="2026-02-17"),
        value=6100,
    )
    store.add_fact(acct, "employee_count", vendor_prov("2026-06-30", 0.6), value=6597)
    assert arbitrate_account(store, acct) == [older]
    assert "newer publication date" in reason(store, older)


def test_same_date_web_beats_vendor(store: Store, web_prov: Provenance) -> None:
    acct = store.upsert_node("account", "acme", "Acme")
    store.add_fact(
        acct,
        "industry",
        replace(web_prov, confidence=0.7, published_on="2026-11-01"),
        value="fintech",
    )
    vend = store.add_fact(
        acct, "industry", vendor_prov("2026-11-01", 0.75), value="software"
    )
    assert arbitrate_account(store, acct) == [vend]
    assert "web research beats vendor file" in reason(store, vend)


def test_winner_does_not_depend_on_arrival_order(web_prov: Provenance) -> None:
    candidates = [
        (replace(web_prov, confidence=0.5), 945),
        (replace(web_prov, confidence=0.5, published_on="2026-11-21"), 900),
        (replace(web_prov, confidence=0.65, published_on="2026-03-01"), 1100),
        (vendor_prov("2026-10-31", 0.7), 1289),
        (replace(web_prov, confidence=0.8), 1500),
    ]
    winners = set()
    for order in itertools.permutations(candidates):
        s = Store(":memory:")
        acct = s.upsert_node("account", "acme", "Acme")
        for prov, value in order:
            s.add_fact(acct, "employee_count", prov, value=value)
        arbitrate_account(s, acct)
        [winner] = s.facts_for(acct, "employee_count")
        winners.add(winner.value)
        s.close()
    assert winners == {1500}


def test_rearbitrate_applies_the_current_rule_to_history(
    store: Store, web_prov: Provenance
) -> None:
    acct = store.upsert_node("account", "acme", "Acme")
    undated = store.add_fact(
        acct, "employee_count", replace(web_prov, confidence=0.5), value=945
    )
    dated = store.add_fact(
        acct,
        "employee_count",
        replace(web_prov, confidence=0.5, published_on="2026-11-21"),
        value=900,
    )
    # Simulate the old rule's verdict, then re-run the current one.
    store.supersede(dated, f"lost to {undated} (945 from web_research): newer")
    other = store.add_fact(acct, "industry", web_prov, value="fintech")
    store.supersede(other, "removed by hand")  # not arbitration: must stay put
    reconsidered, out = rearbitrate(store, acct)
    assert reconsidered == 1
    assert out == [undated]
    [winner] = store.facts_for(acct, "employee_count")
    assert winner.id == dated
    kept = store.get_fact(other)
    assert kept is not None and kept.status == "superseded"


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
