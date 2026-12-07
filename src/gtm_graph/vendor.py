"""Load a vendor enrichment file (a stand-in for a provider like Clay).

The demo file is fictional and disagrees with web research on purpose, so
arbitration has something to decide. Its as_of column is the vendor's own
freshness date, which is what arbitration compares.
"""

import csv
from dataclasses import dataclass, field
from datetime import UTC, date, datetime
from pathlib import Path

from gtm_graph.arbitration import arbitrate_account
from gtm_graph.store import GraphError, Provenance, Store

PREDICATE_FOR = {
    "industry": "industry",
    "employee_count": "employee_count",
    "tech": "uses_tech",
}


@dataclass
class VendorReport:
    written: list[str] = field(default_factory=list)
    dropped: list[str] = field(default_factory=list)
    superseded: list[str] = field(default_factory=list)


def load_vendor_file(store: Store, path: Path, vendor_name: str) -> VendorReport:
    """Columns: company, field, value, as_of, confidence."""
    report = VendorReport()
    touched: set[str] = set()
    # The vendor's as_of is the data's own date (published_on); retrieved_at is
    # when we loaded the file.
    loaded_at = datetime.now(UTC).isoformat(timespec="seconds")
    with store.transaction():
        with path.open(newline="", encoding="utf-8") as fh:
            for n, row in enumerate(csv.DictReader(fh), start=2):
                where = f"{path.name} line {n}"
                predicate = PREDICATE_FOR.get(row.get("field", ""))
                if predicate is None:
                    report.dropped.append(
                        f"{where}: unknown field {row.get('field')!r}"
                    )
                    continue
                raw = row.get("value", "").strip()
                try:
                    as_of = date.fromisoformat(row["as_of"]).isoformat()
                    confidence = float(row["confidence"])
                    value: object = (
                        int(raw) if predicate == "employee_count" else raw.lower()
                    )
                except (KeyError, ValueError) as exc:
                    report.dropped.append(f"{where}: {exc}")
                    continue
                acct = store.upsert_node("account", row["company"], row["company"])
                prov = Provenance(
                    source_url=f"vendor://{path.name}",
                    source_title=f"{vendor_name} enrichment file",
                    source_kind="vendor",
                    retrieved_at=loaded_at,
                    extractor="csv import",
                    confidence=confidence,
                    published_on=as_of,
                )
                try:
                    report.written.append(
                        store.add_fact(acct, predicate, prov, value=value)
                    )
                except GraphError as exc:
                    report.dropped.append(f"{where}: {exc}")
                    continue
                touched.add(acct)
        for acct in sorted(touched):
            report.superseded.extend(arbitrate_account(store, acct))
    return report
