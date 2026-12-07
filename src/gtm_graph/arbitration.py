"""Pick one value when sources disagree, and record why the others lost.

Applies to single-valued predicates (an account has one industry, one headcount).
Multi-valued ones (uses_tech, signal) accumulate; only repeats of the same tool,
or reports of the same event, are collapsed, using the same rule to pick the
copy kept.

The rule ranks every candidate at once, so the answer never depends on the
order facts arrived in. Highest wins on the first step where they differ:
1. Trust tier: filings and company sites (confidence 0.8+), press and vendor
   (0.6-0.79), indirect evidence (below 0.6).
2. A known publication date beats an unknown one. An unknown date never wins a
   freshness contest; "undated" usually means "stale and nobody said so".
3. The newer publication date.
4. Web research beats the vendor file, because it cites a specific page.
5. Then exact confidence, then the more recent read, then id (so ties resolve
   the same way every time).
"""

from collections.abc import Sequence
from datetime import date

from gtm_graph.store import Fact, Store

SINGLE_VALUED = ("industry", "employee_count")
_KIND_RANK = {"manual": 3, "web_research": 2, "vendor": 1, "strategy": 0}
RULE_STEPS = (
    "higher trust tier",
    "has a publication date",
    "newer publication date",
    "web research beats vendor file",
    "higher confidence",
    "read more recently",
    "tie broken by id",
)


def trust_tier(confidence: float) -> int:
    c = round(confidence, 6)  # 0.8 must not land in a lower tier as 0.7999...
    return 2 if c >= 0.8 else 1 if c >= 0.6 else 0


def rank_key(f: Fact) -> tuple[int, int, str, int, float, str, str]:
    p = f.provenance
    return (
        trust_tier(p.confidence),
        1 if p.published_on else 0,
        p.published_on or "",
        _KIND_RANK[p.source_kind],
        p.confidence,
        p.retrieved_at,
        f.id,
    )


def resolve(facts: Sequence[Fact]) -> tuple[Fact, list[tuple[Fact, str]]]:
    """Return the winner and, for each loser, the rule step it lost on."""
    winner = max(facts, key=rank_key)
    wk = rank_key(winner)
    losers = []
    for f in facts:
        if f is winner:
            continue
        fk = rank_key(f)
        step = next(i for i, (a, b) in enumerate(zip(wk, fk, strict=True)) if a != b)
        losers.append((f, RULE_STEPS[step]))
    return winner, losers


def arbitrate_account(store: Store, account_id: str) -> list[str]:
    """Resolve every single-valued conflict for one account. Returns loser ids."""
    loser_ids: list[str] = []
    for predicate in SINGLE_VALUED:
        facts = store.facts_for(account_id, predicate)
        if len(facts) < 2:
            continue
        winner, losers = resolve(facts)
        for loser, rule in losers:
            if loser.value == winner.value:
                reason = f"same value as {winner.id}"
            else:
                reason = (
                    f"lost to {winner.id} ({winner.value!r} from "
                    f"{winner.provenance.source_kind}): {rule}"
                )
            store.supersede(loser.id, reason)
            loser_ids.append(loser.id)
    return loser_ids


ARBITRATION_PREFIXES = ("lost to ", "same value as ", "repeats ")


def rearbitrate(store: Store, account_id: str) -> tuple[int, list[str]]:
    """Re-run the current rule over an account's full history.

    Reactivates every fact that arbitration or de-duplication retired (other
    supersedes, if any, stay put), then resolves again. Returns (reactivated,
    newly superseded ids). This is what makes the rule changeable: history is
    kept, so a better rule can be applied to it without new research.
    """
    reactivated = 0
    for f in store.facts_for(account_id, include_superseded=True):
        if f.status == "superseded" and (f.status_reason or "").startswith(
            ARBITRATION_PREFIXES
        ):
            store.reactivate(f.id)
            reactivated += 1
    return reactivated, dedupe_repeats(store, account_id) + arbitrate_account(
        store, account_id
    )


def settle_account(store: Store, account_id: str) -> list[str]:
    """Settle an account after any write, from its full history every time.

    Settling only the new facts against the survivors made the result depend on
    arrival order: an event window anchored on whichever report happened to win
    earlier. Re-resolving everything makes a run-by-run graph identical to one
    built in a single batch. Returns ids that end up superseded by this pass.
    """
    before = {
        f.id
        for f in store.facts_for(account_id, include_superseded=True)
        if f.status == "superseded"
    }
    _, now_out = rearbitrate(store, account_id)
    return sorted(set(now_out) - before)


EVENT_WINDOW_DAYS = 14


def _event_clusters(signals: list[Fact]) -> list[list[Fact]]:
    """Group reports of the same event: same kind and function, dated within
    EVENT_WINDOW_DAYS of the first report. Outlets date one event differently
    (Bloomberg's scoop vs the press release a week later), and summaries are
    reworded run to run, so neither exact dates nor text can be the key.
    """
    by_type: dict[tuple[str, str | None], list[Fact]] = {}
    for f in signals:
        by_type.setdefault((f.value["kind"], f.value.get("function")), []).append(f)
    clusters: list[list[Fact]] = []
    for group in by_type.values():
        # Sort by the parsed date and then id, never by raw text: '20260105'
        # sorts after '2026-10-01' as a string. Ids make ties deterministic.
        group.sort(key=lambda f: (date.fromisoformat(f.value["observed_on"]), f.id))
        current: list[Fact] = []
        for f in group:
            day = date.fromisoformat(f.value["observed_on"])
            start = (
                date.fromisoformat(current[0].value["observed_on"]) if current else day
            )
            if current and (day - start).days > EVENT_WINDOW_DAYS:
                clusters.append(current)
                current = []
            current.append(f)
        clusters.append(current)
    return clusters


def dedupe_repeats(store: Store, account_id: str) -> list[str]:
    """Keep one copy of each repeated tool or event, chosen by the same rule.

    Job posts are the exception to the date window: two Data Engineer posts in
    the same week are two openings, and a hiring surge is exactly their sum. A
    job post repeats only if it cites the same posting URL, whatever function a
    given run labeled it with (the winning copy's label is kept).
    """
    signals = store.facts_for(account_id, "signal")
    hiring = [f for f in signals if f.value["kind"] == "hiring"]
    events = [f for f in signals if f.value["kind"] != "hiring"]

    keyed: dict[str, list[Fact]] = {}
    for f in store.facts_for(account_id, "uses_tech"):
        keyed.setdefault(f"tech|{f.value}", []).append(f)
    for f in hiring:
        key = f"hiring|{f.provenance.source_url}"
        keyed.setdefault(key, []).append(f)
    groups = list(keyed.values()) + _event_clusters(events)

    loser_ids: list[str] = []
    for copies in groups:
        if len(copies) < 2:
            continue
        keep, losers = resolve(copies)
        for drop, rule in losers:
            store.supersede(drop.id, f"repeats {keep.id} ({rule})")
            loser_ids.append(drop.id)
    return loser_ids
