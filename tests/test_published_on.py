import sqlite3
from dataclasses import replace
from datetime import date
from pathlib import Path

import pytest

from gtm_graph.arbitration import arbitrate_account
from gtm_graph.ingest import write_extracted
from gtm_graph.research import Findings, Source
from gtm_graph.store import GraphError, Provenance, Store

TODAY = date(2026, 12, 6)


def test_as_of_prefers_publication_date(web_prov: Provenance) -> None:
    assert web_prov.as_of == "2026-12-06"
    assert replace(web_prov, published_on="2021-03-01").as_of == "2021-03-01"


def test_bad_published_on_is_rejected(store: Store, web_prov: Provenance) -> None:
    acct = store.upsert_node("account", "acme", "Acme")
    with pytest.raises(GraphError, match="published_on"):
        store.add_fact(
            acct, "industry", replace(web_prov, published_on="spring"), value="x"
        )


def test_old_case_study_loses_to_newer_source(
    store: Store, web_prov: Provenance
) -> None:
    """Read today, published in 2021: arbitration should treat it as 2021."""
    acct = store.upsert_node("account", "acme", "Acme")
    old = store.add_fact(
        acct,
        "employee_count",
        replace(web_prov, published_on="2021-05-01", confidence=0.7),
        value=400,
    )
    store.add_fact(
        acct,
        "employee_count",
        replace(web_prov, published_on="2026-09-01", confidence=0.6),
        value=1200,
    )
    assert arbitrate_account(store, acct) == [old]


def test_ingest_keeps_fact_but_drops_bad_publication_date(store: Store) -> None:
    findings = Findings("Acme", "notes", (Source("https://a.example/x", "X"),))
    extracted = {
        "industry": [
            {"value": "fintech", "source": 0, "confidence": 0.9, "published_on": ""}
        ],
        "employee_count": [],
        "tech": [
            {
                "value": "dbt",
                "source": 0,
                "confidence": 0.5,
                "published_on": "2023-04-01",
            },
            {
                "value": "snowflake",
                "source": 0,
                "confidence": 0.5,
                "published_on": "2031-01-01",
            },
        ],
        "signals": [],
    }
    report = write_extracted(store, findings, extracted, "fake", today=TODAY)
    assert len(report.written) == 3
    assert len(report.notes) == 1 and "2031-01-01" in report.notes[0]
    dates = {
        f.value: f.provenance.published_on
        for f in store.facts_for("account:acme", "uses_tech")
    }
    assert dates == {"dbt": "2023-04-01", "snowflake": None}


def test_old_database_gets_the_new_column(tmp_path: Path) -> None:
    path = tmp_path / "old.db"
    conn = sqlite3.connect(path)
    conn.execute(
        "CREATE TABLE facts (id TEXT PRIMARY KEY, subject_id TEXT, predicate TEXT,"
        " value TEXT, object_id TEXT, source_url TEXT, source_title TEXT,"
        " source_kind TEXT, retrieved_at TEXT, extractor TEXT, confidence REAL,"
        " status TEXT DEFAULT 'active', status_reason TEXT)"
    )
    conn.commit()
    conn.close()
    store = Store(path)
    cols = {r["name"] for r in store.conn.execute("PRAGMA table_info(facts)")}
    store.close()
    assert "published_on" in cols


def test_vendor_as_of_becomes_published_on(store: Store, tmp_path: Path) -> None:
    from gtm_graph.vendor import load_vendor_file

    csv_path = tmp_path / "v.csv"
    csv_path.write_text(
        "company,field,value,as_of,confidence\nAcme,industry,Fintech,2025-06-01,0.7\n",
        encoding="utf-8",
    )
    load_vendor_file(store, csv_path, "Demo")
    [fact] = store.facts_for("account:acme", "industry")
    assert fact.provenance.published_on == "2025-06-01"
    assert fact.provenance.retrieved_at[:4] == str(date.today().year)
