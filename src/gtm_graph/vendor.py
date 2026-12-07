"""Load a vendor enrichment file (a stand-in for a provider like Clay).

Vendor rows pass the same checks as research facts (validate.py): the shared
vocabularies, no future dates, headcount above zero, non-empty tool names. A
lower-trust source gets the same gate, not a back door. Its as_of column is the
vendor's own date for the data, stored as published_on.

A malformed row is dropped and reported; it never aborts the rest of the file.
"""

import csv
from dataclasses import dataclass, field
from datetime import UTC, date, datetime
from pathlib import Path

from gtm_graph.arbitration import settle_account
from gtm_graph.research import sanitize_company
from gtm_graph.store import GraphError, Provenance, Store
from gtm_graph.validate import (
    Checked,
    check_confidence,
    check_date,
    check_headcount,
    check_industry,
    check_tech,
    utc_today,
)

COLUMNS = ("company", "field", "value", "as_of", "confidence")
CHECKS = {
    "industry": ("industry", check_industry),
    "employee_count": ("employee_count", check_headcount),
    "tech": ("uses_tech", check_tech),
}


@dataclass
class VendorReport:
    written: list[str] = field(default_factory=list)
    dropped: list[str] = field(default_factory=list)
    superseded: list[str] = field(default_factory=list)


def _cell(row: dict[str | None, object], key: str) -> str:
    """Missing columns (a short row) read as '' instead of None."""
    value = row.get(key)
    return value.strip() if isinstance(value, str) else ""


def load_vendor_file(
    store: Store, path: Path, vendor_name: str, *, today: date | None = None
) -> VendorReport:
    """Columns: company, field, value, as_of, confidence."""
    today = today or utc_today()
    report = VendorReport()
    touched: set[str] = set()
    loaded_at = datetime.now(UTC).isoformat(timespec="seconds")
    # utf-8-sig strips the byte-order mark Excel adds to "CSV UTF-8" files;
    # without it the first header reads '﻿company' and every row fails.
    with store.transaction(), path.open(newline="", encoding="utf-8-sig") as fh:
        reader = csv.DictReader(fh)
        missing = [c for c in COLUMNS if c not in (reader.fieldnames or [])]
        if missing:
            report.dropped.append(f"{path.name}: missing columns {missing}")
            return report
        for row in reader:
            where = f"{path.name} line {reader.line_num}"
            if not any(_cell(row, c) for c in COLUMNS):
                continue  # blank line
            problem = _row_problem(row, today)
            if problem:
                report.dropped.append(f"{where}: {problem}")
                continue
            predicate, check = CHECKS[_cell(row, "field").lower()]
            value, _ = check(_cell(row, "value"))
            as_of, _ = check_date(_cell(row, "as_of"), today)
            confidence, _ = _confidence(row)
            company = sanitize_company(_cell(row, "company"))
            acct = store.upsert_node("account", company, company)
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
            report.superseded.extend(settle_account(store, acct))
    return report


def _confidence(row: dict[str | None, object]) -> Checked:
    try:
        return check_confidence(float(_cell(row, "confidence")))
    except ValueError:
        return None, f"confidence {_cell(row, 'confidence')!r} is not a number"


def _row_problem(row: dict[str | None, object], today: date) -> str | None:
    """Every reason a row can't be loaded, checked before anything is written."""
    try:
        sanitize_company(_cell(row, "company"))
    except ValueError as exc:
        return f"company: {exc}"
    field_name = _cell(row, "field").lower()
    if field_name not in CHECKS:
        return f"unknown field {field_name!r}"
    _, problem = CHECKS[field_name][1](_cell(row, "value"))
    if problem:
        return problem
    _, problem = check_date(_cell(row, "as_of"), today)
    if problem:
        return f"as_of: {problem}"
    _, problem = _confidence(row)
    return problem
