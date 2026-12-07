"""Pick one value when sources disagree, and record why the others lost.

Applies to single-valued predicates (an account has one industry, one headcount).
Multi-valued ones (uses_tech, signal) accumulate; only exact repeats of the
same tool or event are collapsed, using the same rule to pick the copy kept.

The rule, in order:
1. A clearly more confident fact wins (confidence gap of 0.2 or more).
2. Otherwise the newer fact wins, by the source's own date when known
   (published_on), else by when we read it.
3. Same day: web research beats the vendor file, because it cites a specific page.
"""

from gtm_graph.store import Fact, Store

SINGLE_VALUED = ("industry", "employee_count")
CONFIDENCE_GAP = 0.2
_KIND_RANK = {"manual": 3, "web_research": 2, "vendor": 1, "strategy": 0}


def _day(f: Fact) -> str:
    return f.provenance.as_of


def pick_winner(a: Fact, b: Fact) -> tuple[Fact, Fact, str]:
    """Return (winner, loser, rule applied)."""
    pa, pb = a.provenance, b.provenance
    if abs(pa.confidence - pb.confidence) >= CONFIDENCE_GAP:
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


def _repeat_key(f: Fact) -> str:
    """Two facts say the same thing if their keys match.

    A tool is the same tool by name. A signal is the same event by kind,
    function and date; summaries are reworded run to run, so they don't count.
    """
    if f.predicate == "signal":
        v = f.value
        return f"signal|{v['kind']}|{v.get('function')}|{v['observed_on']}"
    return f"{f.predicate}|{f.value}"


def dedupe_repeats(store: Store, account_id: str) -> list[str]:
    """Keep one copy of each repeated tool or signal, chosen by the same rule."""
    losers: list[str] = []
    for predicate in ("uses_tech", "signal"):
        groups: dict[str, list[Fact]] = {}
        for f in store.facts_for(account_id, predicate):
            groups.setdefault(_repeat_key(f), []).append(f)
        for copies in groups.values():
            keep = copies[0]
            for other in copies[1:]:
                keep, drop, rule = pick_winner(keep, other)
                store.supersede(drop.id, f"repeats {keep.id} ({rule})")
                losers.append(drop.id)
    return losers
