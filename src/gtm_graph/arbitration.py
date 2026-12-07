"""Pick one value when sources disagree, and record why the others lost.

Applies to single-valued predicates (an account has one industry, one headcount).
Multi-valued ones (uses_tech, signal) accumulate; only repeats of the same tool,
or reports of the same event, are collapsed, using the same rule to pick the
copy kept.

The rule, in order:
1. A clearly more confident fact wins (confidence gap of 0.2 or more).
2. Otherwise the newer fact wins, by the source's own date when known
   (published_on), else by when we read it.
3. Same day: web research beats the vendor file, because it cites a specific page.
"""

from datetime import date

from gtm_graph.store import Fact, Store

SINGLE_VALUED = ("industry", "employee_count")
CONFIDENCE_GAP = 0.2
_KIND_RANK = {"manual": 3, "web_research": 2, "vendor": 1, "strategy": 0}


def _day(f: Fact) -> str:
    return f.provenance.as_of


def pick_winner(a: Fact, b: Fact) -> tuple[Fact, Fact, str]:
    """Return (winner, loser, rule applied)."""
    pa, pb = a.provenance, b.provenance
    # round() so 0.9 vs 0.7 counts as a 0.2 gap despite float error (0.1999...).
    if round(abs(pa.confidence - pb.confidence), 6) >= CONFIDENCE_GAP:
        win, lose = (a, b) if pa.confidence > pb.confidence else (b, a)
        return win, lose, "higher confidence"
    if _day(a) != _day(b):
        win, lose = (a, b) if _day(a) > _day(b) else (b, a)
        return win, lose, "newer source"
    if _KIND_RANK[pa.source_kind] != _KIND_RANK[pb.source_kind]:
        win, lose = (
            (a, b)
            if _KIND_RANK[pa.source_kind] > _KIND_RANK[pb.source_kind]
            else (b, a)
        )
        return win, lose, "cited page beats vendor file"
    win, lose = (a, b) if pa.confidence >= pb.confidence else (b, a)
    return win, lose, "tie: kept the more confident"


def arbitrate_account(store: Store, account_id: str) -> list[str]:
    """Resolve every single-valued conflict for one account. Returns loser ids."""
    losers: list[str] = []
    for predicate in SINGLE_VALUED:
        facts = store.facts_for(account_id, predicate)
        if len(facts) < 2:
            continue
        winner = facts[0]
        for challenger in facts[1:]:
            winner, loser, rule = pick_winner(winner, challenger)
            if loser.value == winner.value:
                reason = f"same value as {winner.id}"
            else:
                reason = (
                    f"lost to {winner.id} ({winner.value!r} from "
                    f"{winner.provenance.source_kind}): {rule}"
                )
            store.supersede(loser.id, reason)
            losers.append(loser.id)
    return losers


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
        group.sort(key=lambda f: f.value["observed_on"])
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
    job post repeats only if it cites the same posting URL.
    """
    signals = store.facts_for(account_id, "signal")
    hiring = [f for f in signals if f.value["kind"] == "hiring"]
    events = [f for f in signals if f.value["kind"] != "hiring"]

    keyed: dict[str, list[Fact]] = {}
    for f in store.facts_for(account_id, "uses_tech"):
        keyed.setdefault(f"tech|{f.value}", []).append(f)
    for f in hiring:
        key = f"hiring|{f.value.get('function')}|{f.provenance.source_url}"
        keyed.setdefault(key, []).append(f)
    groups = list(keyed.values()) + _event_clusters(events)

    losers: list[str] = []
    for copies in groups:
        keep = copies[0]
        for other in copies[1:]:
            keep, drop, rule = pick_winner(keep, other)
            store.supersede(drop.id, f"repeats {keep.id} ({rule})")
            losers.append(drop.id)
    return losers
