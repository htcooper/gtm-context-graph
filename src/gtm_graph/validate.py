"""One gate for every source: research extraction, vendor files, anything later.

Each function returns (clean value, None) or (None, reason it was refused). A
lower-trust source gets the same checks as research, not fewer.
"""

import re
from datetime import UTC, date, datetime
from typing import Any

from gtm_graph.ontology import FUNCTIONS, INDUSTRIES, SIGNAL_KINDS

MAX_TECH_LEN = 60

Checked = tuple[Any, str | None]


def utc_today() -> date:
    """Dates are compared in UTC, matching retrieved_at. A local date would make
    a source dated 'today' in UTC look like the future on a US evening."""
    return datetime.now(UTC).date()


def is_number(x: Any) -> bool:
    """int or float, but not bool (True is an int in Python)."""
    return isinstance(x, int | float) and not isinstance(x, bool)


def check_confidence(raw: Any) -> Checked:
    if not is_number(raw) or not 0 <= raw <= 1:
        return None, f"confidence {raw!r} out of range"
    return float(raw), None


def check_date(raw: Any, today: date) -> Checked:
    """Normalize to YYYY-MM-DD. fromisoformat also accepts '20260105' and
    '2026-W40-3'; storing those raw broke date sorting, so always re-format."""
    try:
        parsed = date.fromisoformat(str(raw).strip())
    except ValueError:
        return None, f"bad date {raw!r}"
    if parsed > today:
        return None, f"dated in the future ({parsed})"
    return parsed.isoformat(), None


def check_industry(raw: Any) -> Checked:
    value = str(raw or "").strip().lower()
    if value not in INDUSTRIES:
        return None, f"industry {value!r} is not in the vocabulary"
    return value, None


def check_tech(raw: Any) -> Checked:
    value = " ".join(str(raw or "").split()).lower()
    if not value:
        return None, "empty tool name"
    if len(value) > MAX_TECH_LEN:
        return None, f"tool name longer than {MAX_TECH_LEN} characters"
    return value, None


def check_headcount(raw: Any) -> Checked:
    """A whole number above zero. Integers are taken as-is (the schema asks for
    one); text is accepted only if it holds exactly one unsigned number
    ('1,200', 'about 1,200 (2025)'), so ranges and negatives are refused."""
    if isinstance(raw, bool):
        return None, f"headcount {raw!r} is not a number"
    if isinstance(raw, int):
        return (raw, None) if raw > 0 else (None, f"headcount {raw} is not > 0")
    text = re.sub(r"\([^)]*\)", " ", str(raw))
    if re.search(r"-\s*\d", text) and not re.search(r"\d\s*-\s*\d", text):
        return None, f"headcount {raw!r} is negative"
    numbers = re.findall(r"\d[\d,]*", text)
    if len(numbers) != 1:
        return None, f"headcount {raw!r} is not a single number"
    count = int(numbers[0].replace(",", ""))
    return (count, None) if count > 0 else (None, f"headcount {raw!r} is not > 0")


def check_function(raw: Any) -> Checked:
    """'none' or empty means company-wide (stored as None)."""
    if raw in (None, "", "none"):
        return None, None
    if raw not in FUNCTIONS:
        return None, f"function {raw!r} is not in the shared vocabulary"
    return raw, None


def check_signal(item: dict[str, Any], today: date) -> Checked:
    """Return the clean signal value to store, or the reason it was refused."""
    if item.get("kind") not in SIGNAL_KINDS:
        return None, "unknown kind"
    function, problem = check_function(item.get("function"))
    if problem:
        return None, problem
    observed_on, problem = check_date(item.get("observed_on"), today)
    if problem:
        return None, problem
    count = item.get("count", 0)
    if count is None:
        count = 0
    if isinstance(count, bool) or not isinstance(count, int) or count < 0:
        return None, f"count {count!r} is not a whole number >= 0"
    return {
        "kind": item["kind"],
        "function": function,
        "observed_on": observed_on,
        "summary": " ".join(str(item.get("summary", "")).split()),
        "count": count,
    }, None
