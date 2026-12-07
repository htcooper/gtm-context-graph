"""Load the strategic layer from strategy.toml, check it, and write it to the graph."""

import tomllib
from dataclasses import asdict, dataclass, field
from datetime import UTC, datetime
from pathlib import Path
from typing import Any

from gtm_graph.ontology import FUNCTIONS, INDUSTRIES, SIGNAL_KINDS
from gtm_graph.store import Provenance, Store, node_id


class StrategyError(ValueError):
    """strategy.toml breaks a rule; the message names the item and the rule."""


@dataclass(frozen=True)
class Objective:
    id: str
    name: str
    metric: str


@dataclass(frozen=True)
class ICP:
    id: str
    name: str
    employees_min: int
    employees_max: int | None
    industries: tuple[str, ...]
    tech_any: tuple[str, ...]
    constraints: tuple[str, ...] = ()


@dataclass(frozen=True)
class Trigger:
    kind: str
    within_days: int
    function: str | None = None
    min_count: int = 1


@dataclass(frozen=True)
class Play:
    id: str
    name: str
    objective: str
    icps: tuple[str, ...]
    trigger: Trigger
    action: str
    constraints: tuple[str, ...] = ()


@dataclass(frozen=True)
class Strategy:
    seller: str
    description: str
    objectives: tuple[Objective, ...]
    icps: tuple[ICP, ...]
    plays: tuple[Play, ...] = field(default=())


def _req(item: dict[str, Any], key: str, where: str) -> Any:
    if key not in item:
        raise StrategyError(f"{where}: missing {key!r}")
    return item[key]


def load_strategy(path: Path) -> Strategy:
    """Parse and validate. Every cross-reference must point at something defined."""
    data = tomllib.loads(path.read_text(encoding="utf-8"))
    seller = _req(data, "seller", "strategy")

    objectives = tuple(
        Objective(_req(o, "id", "objective"), o["name"], o["metric"])
        for o in data.get("objectives", [])
    )
    icps = tuple(
        ICP(
            id=_req(i, "id", "icp"),
            name=i["name"],
            employees_min=int(i.get("employees_min", 0)),
            employees_max=i.get("employees_max"),
            industries=tuple(i.get("industries", [])),
            tech_any=tuple(i.get("tech_any", [])),
            constraints=tuple(i.get("constraints", [])),
        )
        for i in data.get("icps", [])
    )
    plays = tuple(
        Play(
            id=_req(p, "id", "play"),
            name=p["name"],
            objective=_req(p, "objective", f"play {p['id']}"),
            icps=tuple(_req(p, "icps", f"play {p['id']}")),
            trigger=Trigger(**_req(p, "trigger", f"play {p['id']}")),
            action=_req(p, "action", f"play {p['id']}"),
            constraints=tuple(p.get("constraints", [])),
        )
        for p in data.get("plays", [])
    )

    strategy = Strategy(seller["name"], seller["description"], objectives, icps, plays)
    _validate(strategy)
    return strategy


def _validate(s: Strategy) -> None:
    for kind, items in (
        ("objective", s.objectives),
        ("icp", s.icps),
        ("play", s.plays),
    ):
        ids = [i.id for i in items]
        dupes = {i for i in ids if ids.count(i) > 1}
        if dupes:
            raise StrategyError(f"duplicate {kind} ids: {sorted(dupes)}")
    objective_ids = {o.id for o in s.objectives}
    icp_ids = {i.id for i in s.icps}
    for p in s.plays:
        if p.objective not in objective_ids:
            raise StrategyError(f"play {p.id}: unknown objective {p.objective!r}")
        unknown = set(p.icps) - icp_ids
        if unknown:
            raise StrategyError(f"play {p.id}: unknown icps {sorted(unknown)}")
        if p.trigger.kind not in SIGNAL_KINDS:
            raise StrategyError(f"play {p.id}: unknown signal kind {p.trigger.kind!r}")
        if p.trigger.function is not None and p.trigger.function not in FUNCTIONS:
            raise StrategyError(
                f"play {p.id}: unknown function {p.trigger.function!r}; "
                f"use one of {', '.join(FUNCTIONS)}"
            )
        if p.trigger.within_days <= 0 or p.trigger.min_count <= 0:
            raise StrategyError(f"play {p.id}: within_days and min_count must be > 0")
    for i in s.icps:
        unknown_ind = set(i.industries) - set(INDUSTRIES)
        if unknown_ind:
            raise StrategyError(
                f"icp {i.id}: unknown industries {sorted(unknown_ind)}; "
                f"use {', '.join(INDUSTRIES)}"
            )
        if i.employees_max is not None and i.employees_max < i.employees_min:
            raise StrategyError(f"icp {i.id}: employees_max is below employees_min")


def sync_strategy(store: Store, strategy: Strategy, source: str) -> None:
    """Replace the strategy layer in the graph with what the file says now."""
    prov = Provenance(
        source_url=source,
        source_title=f"{strategy.seller} GTM strategy",
        source_kind="strategy",
        retrieved_at=datetime.now(UTC).isoformat(timespec="seconds"),
        extractor="manual",
        confidence=1.0,
    )
    with store.transaction():
        store.delete_facts_by_kind("strategy")
        for o in strategy.objectives:
            store.upsert_node("objective", o.id, o.name, {"metric": o.metric})
        for i in strategy.icps:
            props = asdict(i)
            props.pop("id")
            props.pop("name")
            store.upsert_node("icp", i.id, i.name, props)
        for p in strategy.plays:
            props = asdict(p)
            for key in ("id", "name", "objective", "icps"):
                props.pop(key)
            pid = store.upsert_node("play", p.id, p.name, props)
            store.add_fact(
                pid,
                "serves_objective",
                prov,
                object_id=node_id("objective", p.objective),
            )
            for icp in p.icps:
                store.add_fact(
                    pid, "applies_to_icp", prov, object_id=node_id("icp", icp)
                )
