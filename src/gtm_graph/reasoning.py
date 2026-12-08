"""Reasoning over the graph: ICP fit, play triggers, next-best action, outcomes.

Fit and triggers are computed when asked, from current facts and strategy, and
never stored: a stored fit would go stale the moment a new headcount or a
strategy edit arrived. Only outcomes are written, because they record what
happened in the world.

Every conclusion carries the fact ids behind it, so an agent can cite them and
a person can check them.
"""

from dataclasses import dataclass
from datetime import UTC, date, datetime
from typing import Any, Literal

from gtm_graph.arbitration import SINGLE_VALUED, rank_key
from gtm_graph.ontology import OUTCOMES
from gtm_graph.store import Fact, GraphError, Store
from gtm_graph.strategy import ICP, Play, Trigger
from gtm_graph.validate import utc_today

Status = Literal["met", "missed", "unknown"]
FitStatus = Literal["fits", "possible", "no_fit"]

# rank_key's first three parts are evidence: trust tier, has a date, the date.
# The rest are tiebreakers. A value that lost only on a tiebreaker was a coin
# flip. One that lost on evidence usually wasn't, with one exception (see
# _contests).
EVIDENCE_PARTS = 3
_FAR = 1e9  # sort key for "no matching signal at all"
# Below this, the research itself called the value an outlier or stale
# (extraction gives those 0.3), so it never challenges the graph's pick.
CONTEST_FLOOR = 0.5


@dataclass(frozen=True)
class Criterion:
    name: str  # employees | industry | tech
    status: Status
    detail: str
    fact_ids: tuple[str, ...] = ()


@dataclass(frozen=True)
class Contest:
    """An equally trusted, equally dated value that would change the fit."""

    criterion: str
    chosen_fact: str
    chosen_value: Any
    alternative_fact: str
    alternative_value: Any
    fit_if_alternative: FitStatus
    reason: str  # "tiebreaker" | "mixed_evidence" | "newer_is_smaller"


@dataclass(frozen=True)
class IcpFit:
    icp_id: str
    name: str
    status: FitStatus
    criteria: tuple[Criterion, ...]
    constraints: tuple[str, ...]
    contests: tuple[Contest, ...] = ()


@dataclass(frozen=True)
class AccountFit:
    account_id: str
    icps: tuple[IcpFit, ...]
    needs_review: tuple[str, ...]


@dataclass(frozen=True)
class TriggerCheck:
    fired: bool
    detail: str
    fact_ids: tuple[str, ...]
    latest: str  # newest matching signal date in the window, '' if none
    distance: float  # 0 when fired; otherwise how far off, for sorting


@dataclass(frozen=True)
class IcpOption:
    """One way to run a play: as this ICP, with its constraints and track record."""

    icp_id: str
    fit: FitStatus
    contested: bool
    weight: float
    successes: int
    attempts: int
    constraints: tuple[str, ...]


@dataclass(frozen=True)
class Recommendation:
    play_id: str
    name: str
    objective_id: str
    action: str
    evidence: str
    triggered_on: str  # newest triggering signal's date
    fact_ids: tuple[str, ...]
    weight: float
    options: tuple[IcpOption, ...]
    constraints: tuple[str, ...]
    confirm_first: tuple[str, ...]


@dataclass(frozen=True)
class NearMiss:
    play_id: str
    name: str
    gap: str
    fact_ids: tuple[str, ...]


@dataclass(frozen=True)
class NextBestAction:
    account_id: str
    recommendations: tuple[Recommendation, ...]
    near_misses: tuple[NearMiss, ...]
    needs_review: tuple[str, ...]
    note: str


# Strategy, read back from the graph (so retired plays and ICPs drop out)


def _require(store: Store, nid: str, kind: str) -> None:
    node = store.get_node(nid)
    if node is None or node.type != kind:
        raise GraphError(f"no {kind} {nid!r} in the graph")


def _icps(store: Store) -> list[ICP]:
    out = []
    for node in store.nodes_of_type("icp"):
        p = node.props
        out.append(
            ICP(
                id=node.id,
                name=node.name,
                employees_min=int(p.get("employees_min") or 0),
                employees_max=p.get("employees_max"),
                industries=tuple(p.get("industries", [])),
                tech_any=tuple(p.get("tech_any", [])),
                constraints=tuple(p.get("constraints", [])),
            )
        )
    return out


def _play_icps(store: Store, play_id: str) -> tuple[str, ...]:
    facts = store.facts_for(play_id, "applies_to_icp")
    return tuple(sorted(f.object_id for f in facts if f.object_id))


def _plays(store: Store) -> list[Play]:
    out = []
    for node in store.nodes_of_type("play"):
        p = node.props
        objective = next(
            (f.object_id for f in store.facts_for(node.id, "serves_objective")), ""
        )
        out.append(
            Play(
                id=node.id,
                name=node.name,
                objective=objective or "",
                icps=_play_icps(store, node.id),
                trigger=Trigger(**p["trigger"]),
                action=p["action"],
                constraints=tuple(p.get("constraints", [])),
            )
        )
    return out


# ICP fit


def _fmt(value: Any) -> str:
    return f"{value:,}" if isinstance(value, int) else str(value)


def _criteria(
    icp: ICP, chosen: dict[str, Fact | None], tech: list[Fact]
) -> tuple[Criterion, ...]:
    out = []
    upper = f"-{icp.employees_max:,}" if icp.employees_max is not None else "+"
    needs = f"needs {icp.employees_min:,}{upper}"
    hc = chosen.get("employee_count")
    if hc is None or isinstance(hc.value, bool) or not isinstance(hc.value, int):
        out.append(Criterion("employees", "unknown", f"no headcount on file ({needs})"))
    else:
        inside = icp.employees_min <= hc.value and (
            icp.employees_max is None or hc.value <= icp.employees_max
        )
        out.append(
            Criterion(
                "employees",
                "met" if inside else "missed",
                f"{hc.value:,} employees ({needs})",
                (hc.id,),
            )
        )
    if icp.industries:
        ind = chosen.get("industry")
        wanted = f"needs one of {', '.join(icp.industries)}"
        if ind is None:
            out.append(
                Criterion("industry", "unknown", f"no industry on file ({wanted})")
            )
        else:
            ok = ind.value in icp.industries
            out.append(
                Criterion(
                    "industry",
                    "met" if ok else "missed",
                    f"{ind.value} ({wanted})",
                    (ind.id,),
                )
            )
    if icp.tech_any:
        hits = [f for f in tech if f.value in icp.tech_any]
        if hits:
            names = ", ".join(sorted({f.value for f in hits}))
            out.append(
                Criterion("tech", "met", f"uses {names}", tuple(f.id for f in hits))
            )
        else:
            # Research finds tools a company mentions publicly. Not finding
            # Snowflake is not evidence they don't use it, so this is never
            # "missed".
            out.append(
                Criterion(
                    "tech",
                    "unknown",
                    f"none of {', '.join(icp.tech_any)} found (absence isn't evidence)",
                )
            )
    return tuple(out)


def _status(criteria: tuple[Criterion, ...]) -> FitStatus:
    if any(c.status == "missed" for c in criteria):
        return "no_fit"
    if all(c.status == "met" for c in criteria):
        return "fits"
    return "possible"


def _contests(predicate: str, winner: Fact, loser: Fact) -> str | None:
    """Why a losing value still challenges the winner, or None if it doesn't.

    - tiebreaker: equally trusted and equally dated, so the pick was a coin flip.
    - mixed_evidence: the winner is one trust tier higher but older, and the
      loser is newer (both dated). The evidence points both ways. A two-tier
      gap (a filing against a newer job-board estimate) is not flagged.
    - newer_is_smaller: an older headcount lost to a newer one, but the newer
      one is smaller. An older, smaller figure means the company grew; an
      older, larger one means the sources disagree or the company shrank, and
      either way a person should look before relying on it.
    """
    if round(loser.provenance.confidence, 6) < CONTEST_FLOOR:
        return None
    w, lo = rank_key(winner), rank_key(loser)
    if lo[:EVIDENCE_PARTS] == w[:EVIDENCE_PARTS]:
        return "tiebreaker"
    both_dated = w[1] == lo[1] == 1
    if both_dated and w[0] - lo[0] == 1 and lo[2] > w[2]:
        return "mixed_evidence"
    if (
        predicate == "employee_count"
        and lo[:2] == w[:2]  # same trust tier, both dated: lost on the date
        and isinstance(loser.value, int)
        and isinstance(winner.value, int)
        and loser.value > winner.value
    ):
        return "newer_is_smaller"
    return None


def _rivals(
    store: Store, account_id: str, predicate: str, winner: Fact | None
) -> list[tuple[Fact, str]]:
    """Superseded values that still challenge the winner, with the reason."""
    if winner is None:
        return []
    seen = {winner.value}
    out = []
    for f in store.facts_for(account_id, predicate, include_superseded=True):
        if f.status != "superseded" or not (f.status_reason or "").startswith(
            "lost to "
        ):
            continue
        reason = _contests(predicate, winner, f)
        if f.value in seen or reason is None:
            continue
        seen.add(f.value)
        out.append((f, reason))
    return out


_WHY = {
    "tiebreaker": "The sources are equally trusted and equally dated, so the "
    "graph's pick was a tiebreaker.",
    "mixed_evidence": "The more trusted source is older and a less trusted "
    "one is newer, so the evidence points both ways.",
    "newer_is_smaller": "The newer source gives the smaller figure, so the "
    "sources disagree or the company shrank; this is not growth.",
}


def match_icps(store: Store, account_id: str) -> AccountFit:
    """Fit against every current ICP, criterion by criterion, with fact ids.

    An account can fit more than one ICP (the strategy's ranges overlap on
    purpose). When a fit depends on a coin flip between equally good sources,
    the fit is reported as the graph's pick plus a contest, and the account is
    flagged for a person to decide instead of the system deciding silently.
    """
    _require(store, account_id, "account")
    chosen: dict[str, Fact | None] = {}
    rivals: dict[str, list[tuple[Fact, str]]] = {}
    for predicate in SINGLE_VALUED:
        active = store.facts_for(account_id, predicate)
        winner = max(active, key=rank_key) if active else None
        chosen[predicate] = winner
        rivals[predicate] = _rivals(store, account_id, predicate, winner)
    tech = store.facts_for(account_id, "uses_tech")

    fits: list[IcpFit] = []
    review: list[str] = []
    for icp in _icps(store):
        criteria = _criteria(icp, chosen, tech)
        status = _status(criteria)
        contests = []
        for predicate, alternatives in rivals.items():
            picked = chosen[predicate]
            if picked is None:  # nothing on file, so nothing to contest
                continue
            for alt, reason in alternatives:
                alt_status = _status(_criteria(icp, {**chosen, predicate: alt}, tech))
                if alt_status == status:
                    continue
                contests.append(
                    Contest(
                        predicate,
                        picked.id,
                        picked.value,
                        alt.id,
                        alt.value,
                        alt_status,
                        reason,
                    )
                )
                extra = (
                    f" Treating the account as {icp.id} adds: "
                    f"{'; '.join(icp.constraints)}."
                    if icp.constraints
                    else ""
                )
                review.append(
                    f"{icp.id} depends on {predicate}: {_fmt(picked.value)} "
                    f"(fact {picked.id}) gives '{status}', {_fmt(alt.value)} "
                    f"(fact {alt.id}) gives '{alt_status}'. {_WHY[reason]} "
                    f"Confirm {predicate} before choosing a motion.{extra}"
                )
        fits.append(
            IcpFit(icp.id, icp.name, status, criteria, icp.constraints, tuple(contests))
        )
    order = {"fits": 0, "possible": 1, "no_fit": 2}
    fits.sort(key=lambda f: (order[f.status], f.icp_id))
    return AccountFit(account_id, tuple(fits), tuple(review))


# Play triggers


def _label(trigger: Trigger) -> str:
    return trigger.kind + (f" ({trigger.function})" if trigger.function else "")


def _day(f: Fact) -> date:
    return date.fromisoformat(f.value["observed_on"])


def _openings(f: Fact) -> int:
    """A job post with no stated count is one opening."""
    return max(int(f.value.get("count") or 0), 1)


def check_trigger(trigger: Trigger, signals: list[Fact], today: date) -> TriggerCheck:
    """Does a play's trigger fire, and if not, how close is it?

    The window is inclusive: a signal exactly within_days old still counts.
    Job posts are summed (openings); other kinds count distinct events.
    """
    label = _label(trigger)
    kind = [s for s in signals if s.value["kind"] == trigger.kind]
    if not kind:
        return TriggerCheck(False, f"no {trigger.kind} signals on file", (), "", _FAR)
    match = [
        s
        for s in kind
        if trigger.function is None or s.value.get("function") == trigger.function
    ]
    if not match:
        found = sorted({s.value.get("function") or "company-wide" for s in kind})
        return TriggerCheck(
            False,
            f"{trigger.kind} signals on file are {', '.join(found)}, "
            f"not {trigger.function}",
            tuple(s.id for s in kind),
            "",
            _FAR,
        )
    in_window = sorted(
        (s for s in match if 0 <= (today - _day(s)).days <= trigger.within_days),
        key=lambda s: (_day(s), s.id),
        reverse=True,
    )
    older = sorted(
        (s for s in match if (today - _day(s)).days > trigger.within_days),
        key=lambda s: (_day(s), s.id),
        reverse=True,
    )
    hiring = trigger.kind == "hiring"
    amount = sum(_openings(s) for s in in_window) if hiring else len(in_window)
    unit = "openings" if hiring else "events"
    ids = tuple(s.id for s in in_window)
    latest = in_window[0].value["observed_on"] if in_window else ""

    if amount >= trigger.min_count:
        if hiring or trigger.min_count > 1:
            detail = (
                f"{amount} {label} {unit} in the last {trigger.within_days} days "
                f"(needs {trigger.min_count})"
            )
        else:
            top = in_window[0]
            age = (today - _day(top)).days
            detail = (
                f"{label} on {latest} ({age} days ago, window {trigger.within_days}): "
                f"{top.value.get('summary', '')}"
            )
        return TriggerCheck(True, detail, ids, latest, 0.0)

    if hiring or trigger.min_count > 1:
        detail = (
            f"{amount} of {trigger.min_count} {label} {unit} in the last "
            f"{trigger.within_days} days"
        )
        distance = (trigger.min_count - amount) / trigger.min_count
    else:
        distance = 0.0  # set below; there's always an older one here
        detail = ""
    if older:
        last = older[0]
        age = (today - _day(last)).days
        if detail:
            detail += (
                f"; the latest before that was {last.value['observed_on']} "
                f"({age} days ago)"
            )
        else:
            detail = (
                f"latest {label} was {last.value['observed_on']} ({age} days ago); "
                f"window is {trigger.within_days} days"
            )
            distance = (age - trigger.within_days) / trigger.within_days
        ids = ids + (last.id,)
    return TriggerCheck(False, detail, ids, latest, distance)


# Next-best action


def _eligible(fit: IcpFit) -> bool:
    """Fits, might fit, or would fit if a contested value were the right one.
    The last case matters: which side of a tie wins comes down to fact ids, so
    leaving a contested ICP out would make the answer depend on a coin flip."""
    return fit.status != "no_fit" or bool(fit.contests)


def _weight(successes: int, attempts: int) -> float:
    """(successes + 1) / (attempts + 2): starts every play at 0.5 and moves it
    as outcomes arrive, without one early result swinging it to 0 or 1."""
    return round((successes + 1) / (attempts + 2), 4)


def next_best_action(
    store: Store, account_id: str, *, today: date | None = None
) -> NextBestAction:
    """Triggered plays for this account, best first, with the evidence and the
    ICP options for each; the closest untriggered plays; and anything a person
    should confirm first."""
    today = today or utc_today()
    fit = match_icps(store, account_id)
    eligible = {f.icp_id: f for f in fit.icps if _eligible(f)}
    if not eligible:
        reasons = [
            f"{f.icp_id}: "
            + "; ".join(c.detail for c in f.criteria if c.status == "missed")
            for f in fit.icps
        ]
        return NextBestAction(
            account_id, (), (), fit.needs_review, "fits no ICP. " + " | ".join(reasons)
        )

    signals = store.facts_for(account_id, "signal")
    counts = store.outcome_counts()
    recs: list[Recommendation] = []
    misses: list[tuple[float, NearMiss]] = []
    for play in _plays(store):
        icp_fits = [eligible[i] for i in play.icps if i in eligible]
        if not icp_fits:
            continue
        check = check_trigger(play.trigger, signals, today)
        if not check.fired:
            misses.append(
                (
                    check.distance,
                    NearMiss(play.id, play.name, check.detail, check.fact_ids),
                )
            )
            continue
        options = []
        confirm = []
        for f in icp_fits:
            wins, n = counts.get((f.icp_id, play.id), (0, 0))
            options.append(
                IcpOption(
                    f.icp_id,
                    f.status,
                    bool(f.contests),
                    _weight(wins, n),
                    wins,
                    n,
                    f.constraints,
                )
            )
            if f.status == "possible":
                unknown = [c.name for c in f.criteria if c.status == "unknown"]
                confirm.append(
                    f"{f.icp_id}: fit unconfirmed ({', '.join(unknown)} unknown)"
                )
            if f.contests:
                confirm.append(f"{f.icp_id}: fit is contested (see needs_review)")
        options.sort(key=lambda o: (-o.weight, o.icp_id))
        recs.append(
            Recommendation(
                play.id,
                play.name,
                play.objective,
                play.action,
                check.detail,
                check.latest,
                check.fact_ids,
                options[0].weight,
                tuple(options),
                play.constraints,
                tuple(confirm),
            )
        )

    # Best weight first; among equals, the freshest trigger; then id.
    recs.sort(key=lambda r: r.play_id)
    recs.sort(key=lambda r: (r.weight, r.triggered_on), reverse=True)
    misses.sort(key=lambda m: (m[0], m[1].play_id))
    note = "" if recs else "no play triggered; nearest misses are listed"
    return NextBestAction(
        account_id,
        tuple(recs),
        tuple(m for _, m in misses),
        fit.needs_review,
        note,
    )


# Outcomes


def record_outcome(
    store: Store,
    account_id: str,
    play_id: str,
    outcome: str,
    *,
    icp_id: str | None = None,
    note: str | None = None,
) -> str:
    """Record one attempt of a play. The ICP it ran under must be clear: an
    outcome credited to the wrong ICP teaches the wrong lesson, so when the
    account could be more than one (or its fit is contested) the caller has to
    name it."""
    if outcome not in OUTCOMES:
        raise GraphError(f"outcome must be one of {', '.join(OUTCOMES)}")
    _require(store, account_id, "account")
    _require(store, play_id, "play")
    if icp_id is None:
        icp_id = _infer_icp(store, account_id, play_id)
    with store.transaction():
        return store.add_outcome(
            account_id,
            play_id,
            icp_id,
            outcome,
            datetime.now(UTC).isoformat(timespec="seconds"),
            note,
        )


def _infer_icp(store: Store, account_id: str, play_id: str) -> str:
    play_icps = set(_play_icps(store, play_id))
    fits = [
        f
        for f in match_icps(store, account_id).icps
        if _eligible(f) and f.icp_id in play_icps
    ]
    if len(fits) == 1 and not fits[0].contests:
        return fits[0].icp_id
    if not fits:
        raise GraphError(
            f"{account_id} fits none of {play_id}'s current ICPs; "
            "name the ICP it ran as"
        )
    names = ", ".join(f.icp_id for f in fits)
    raise GraphError(
        f"{account_id} could be run as {names} for {play_id}"
        + (" and the fit is contested" if any(f.contests for f in fits) else "")
        + "; name the ICP it ran as"
    )
