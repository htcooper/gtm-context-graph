"""Load the strategic layer from strategy.toml, check it, and write it to the graph."""

import re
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


ID_PATTERN = re.compile(r"^[a-z][a-z0-9_]*$")
TRIGGER_KEYS = {"kind", "within_days", "function", "min_count"}


def _typed(item: dict[str, Any], key: str, kind: type, where: str) -> Any:
    """Read a required key and check its type, with a message a strategy owner
    can act on ('within_days must be int, got str') instead of a TypeError."""
    value = _req(item, key, where)
    if isinstance(value, bool) or not isinstance(value, kind):
        raise StrategyError(
            f"{where}: {key} must be {kind.__name__}, got {type(value).__name__}"
        )
    return value


def _opt_int(item: dict[str, Any], key: str, where: str) -> int | None:
    if key not in item:
        return None
    return int(_typed(item, key, int, where))


def _strings(item: dict[str, Any], key: str, where: str) -> tuple[str, ...]:
    values = item.get(key, [])
    if not isinstance(values, list) or not all(isinstance(v, str) for v in values):
        raise StrategyError(f"{where}: {key} must be a list of strings")
    return tuple(values)


def _id(item: dict[str, Any], kind: str) -> str:
    """Ids are lowercase letters, digits and underscores, so two spellings of one
    id ('New Pipeline', 'new pipeline') can't pass validation and then land on
    the same graph node."""
    value = _typed(item, "id", str, kind)
    if not ID_PATTERN.match(value):
        raise StrategyError(f"{kind} id {value!r}: use lowercase letters, digits, _")
    return str(value)


def _trigger(raw: Any, where: str) -> Trigger:
    if not isinstance(raw, dict):
        raise StrategyError(f"{where}: trigger must be a table")
    unknown = set(raw) - TRIGGER_KEYS
    if unknown:
        raise StrategyError(f"{where}: unknown trigger keys {sorted(unknown)}")
    function = raw.get("function")
    if function is not None and not isinstance(function, str):
        raise StrategyError(f"{where}: trigger function must be a string")
    return Trigger(
        kind=_typed(raw, "kind", str, where),
        within_days=_typed(raw, "within_days", int, where),
        function=function,
        min_count=_opt_int(raw, "min_count", where) or 1,
    )


def load_strategy(path: Path) -> Strategy:
    """Parse and validate. Every cross-reference must point at something defined."""
    data = tomllib.loads(path.read_text(encoding="utf-8"))
    seller = _req(data, "seller", "strategy")

    objectives = []
    for o in data.get("objectives", []):
        oid = _id(o, "objective")
        objectives.append(
            Objective(
                oid,
                _typed(o, "name", str, f"objective {oid}"),
                _typed(o, "metric", str, f"objective {oid}"),
            )
        )
    icps = []
    for i in data.get("icps", []):
        iid = _id(i, "icp")
        where = f"icp {iid}"
        icps.append(
            ICP(
                id=iid,
                name=_typed(i, "name", str, where),
                employees_min=_opt_int(i, "employees_min", where) or 0,
                employees_max=_opt_int(i, "employees_max", where),
                industries=_strings(i, "industries", where),
                # Stored tool names are lowercase; "Snowflake" here would
                # silently never match.
                tech_any=tuple(t.lower() for t in _strings(i, "tech_any", where)),
                constraints=_strings(i, "constraints", where),
            )
        )
    plays = []
    for p in data.get("plays", []):
        pid = _id(p, "play")
        where = f"play {pid}"
        plays.append(
            Play(
                id=pid,
                name=_typed(p, "name", str, where),
                objective=_typed(p, "objective", str, where),
                icps=_strings(p, "icps", where),
                trigger=_trigger(_req(p, "trigger", where), where),
                action=_typed(p, "action", str, where),
                constraints=_strings(p, "constraints", where),
            )
        )

    strategy = Strategy(
        _typed(seller, "name", str, "seller"),
        _typed(seller, "description", str, "seller"),
        tuple(objectives),
        tuple(icps),
        tuple(plays),
    )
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
    """Replace the strategy layer in the graph with what the file says now.

    A play, ICP or objective removed from the file is retired, not deleted:
    outcomes recorded against an old play still need it for the learning loop,
    but nothing that lists current plays will see it.
    """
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
        current = {
            "objective": {node_id("objective", o.id) for o in strategy.objectives},
            "icp": {node_id("icp", i.id) for i in strategy.icps},
            "play": {node_id("play", p.id) for p in strategy.plays},
        }
        for kind, keep in current.items():
            for node in store.nodes_of_type(kind):
                if node.id not in keep:
                    store.retire_node(node.id)
