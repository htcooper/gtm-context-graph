"""SQLite storage for the graph: typed nodes, and facts that each carry provenance.

A fact is one statement: subject, predicate, and either a value or another
node. Facts are edges with their own source, date and confidence attached,
which is why provenance lives on the fact and not on the node.
"""

import json
import os
import sqlite3
import uuid
from collections.abc import Iterator
from contextlib import contextmanager
from dataclasses import dataclass
from datetime import date, datetime
from pathlib import Path
from typing import Any, Literal, cast

from gtm_graph.ontology import (
    NODE_TYPES,
    OUTCOMES,
    RELATIONS,
    SOURCE_KINDS,
    SourceKind,
)

FactStatus = Literal["active", "superseded"]

SCHEMA = """
CREATE TABLE IF NOT EXISTS nodes (
    id    TEXT PRIMARY KEY,
    type  TEXT NOT NULL,
    name  TEXT NOT NULL,
    props TEXT NOT NULL DEFAULT '{}'
);
CREATE TABLE IF NOT EXISTS facts (
    id             TEXT PRIMARY KEY,
    subject_id     TEXT NOT NULL REFERENCES nodes(id),
    predicate      TEXT NOT NULL,
    value          TEXT,
    object_id      TEXT REFERENCES nodes(id),
    source_url     TEXT NOT NULL,
    source_title   TEXT NOT NULL,
    source_kind    TEXT NOT NULL,
    retrieved_at   TEXT NOT NULL,
    published_on   TEXT,
    extractor      TEXT NOT NULL,
    confidence     REAL NOT NULL CHECK (confidence BETWEEN 0 AND 1),
    status         TEXT NOT NULL DEFAULT 'active'
                   CHECK (status IN ('active', 'superseded')),
    status_reason  TEXT,
    CHECK ((value IS NULL) <> (object_id IS NULL))
);
CREATE INDEX IF NOT EXISTS facts_subject ON facts(subject_id, predicate);
CREATE TABLE IF NOT EXISTS outcomes (
    id          TEXT PRIMARY KEY,
    account_id  TEXT NOT NULL REFERENCES nodes(id),
    play_id     TEXT NOT NULL REFERENCES nodes(id),
    icp_id      TEXT REFERENCES nodes(id),
    outcome     TEXT NOT NULL,
    recorded_at TEXT NOT NULL,
    note        TEXT
);
"""


class GraphError(ValueError):
    """A write that would break the graph's rules."""


@dataclass(frozen=True)
class Provenance:
    """Where a fact came from and how much to trust it.

    retrieved_at is when we read the source; published_on is when the source
    itself is dated, if known. A 2021 case study read today is still 2021 news.
    """

    source_url: str
    source_title: str
    source_kind: SourceKind
    retrieved_at: str
    extractor: str
    confidence: float
    published_on: str | None = None

    @property
    def as_of(self) -> str:
        """The best date for 'how fresh is this': published if known, else read.

        An unknown publication date falls back to the retrieval date, which
        overstates freshness; callers that care can check published_on.
        """
        return self.published_on or self.retrieved_at[:10]


@dataclass(frozen=True)
class Node:
    id: str
    type: str
    name: str
    props: dict[str, Any]


@dataclass(frozen=True)
class Fact:
    id: str
    subject_id: str
    predicate: str
    value: Any
    object_id: str | None
    provenance: Provenance
    status: FactStatus
    status_reason: str | None


def node_id(node_type: str, key: str) -> str:
    """Readable, stable ids like 'account:snowflake' so agents can quote them."""
    slug = "-".join(key.lower().split())
    return f"{node_type}:{slug}"


def default_db_path() -> Path:
    """Outside OneDrive by default; sync can lock or mark synced files read-only."""
    override = os.environ.get("GTM_GRAPH_DB")
    if override:
        return Path(override)
    base = os.environ.get("LOCALAPPDATA") or str(Path.home() / ".local" / "share")
    return Path(base) / "gtm-graph" / "graph.db"


def default_runs_dir() -> Path:
    """Raw research runs, saved next to the graph database for diagnosis."""
    return default_db_path().parent / "runs"


def _check_provenance(p: Provenance) -> None:
    if p.source_kind not in SOURCE_KINDS:
        raise GraphError(f"unknown source kind: {p.source_kind!r}")
    if p.source_kind in ("web_research", "vendor") and not p.source_url.startswith(
        ("https://", "http://", "vendor://")
    ):
        raise GraphError(f"{p.source_kind} fact needs a source URL: {p.source_url!r}")
    if not p.source_url or not p.source_title or not p.extractor:
        raise GraphError("source_url, source_title and extractor are required")
    try:
        datetime.fromisoformat(p.retrieved_at)
    except ValueError as exc:
        raise GraphError(
            f"retrieved_at is not an ISO date: {p.retrieved_at!r}"
        ) from exc
    if not 0.0 <= p.confidence <= 1.0:
        raise GraphError(f"confidence must be between 0 and 1: {p.confidence}")
    if p.published_on is not None:
        try:
            date.fromisoformat(p.published_on)
        except ValueError as exc:
            raise GraphError(
                f"published_on is not an ISO date: {p.published_on!r}"
            ) from exc


class Store:
    """The graph database. Every write is checked against the ontology."""

    def __init__(self, path: Path | str) -> None:
        if str(path) != ":memory:":
            Path(path).parent.mkdir(parents=True, exist_ok=True)
        self.conn = sqlite3.connect(str(path))
        self.conn.row_factory = sqlite3.Row
        self.conn.execute("PRAGMA foreign_keys = ON")
        self.conn.executescript(SCHEMA)
        self._migrate()

    def _migrate(self) -> None:
        """Add columns introduced after a database was first created."""
        cols = {r["name"] for r in self.conn.execute("PRAGMA table_info(facts)")}
        if "published_on" not in cols:
            self.conn.execute("ALTER TABLE facts ADD COLUMN published_on TEXT")
            self.conn.commit()
        cols = {r["name"] for r in self.conn.execute("PRAGMA table_info(outcomes)")}
        if "icp_id" not in cols:
            self.conn.execute(
                "ALTER TABLE outcomes ADD COLUMN icp_id TEXT REFERENCES nodes(id)"
            )
            self.conn.commit()

    def close(self) -> None:
        self.conn.close()

    @contextmanager
    def transaction(self) -> Iterator[None]:
        """All-or-nothing writes: a failed batch leaves the graph unchanged."""
        with self.conn:
            yield

    # Nodes

    def upsert_node(
        self, node_type: str, key: str, name: str, props: dict[str, Any] | None = None
    ) -> str:
        if node_type not in NODE_TYPES:
            raise GraphError(f"unknown node type: {node_type!r}")
        nid = node_id(node_type, key)
        self.conn.execute(
            "INSERT INTO nodes (id, type, name, props) VALUES (?, ?, ?, ?) "
            "ON CONFLICT(id) DO UPDATE SET "
            "name = excluded.name, props = excluded.props",
            (nid, node_type, name, json.dumps(props or {}, sort_keys=True)),
        )
        return nid

    def get_node(self, nid: str) -> Node | None:
        row = self.conn.execute("SELECT * FROM nodes WHERE id = ?", (nid,)).fetchone()
        if row is None:
            return None
        return Node(row["id"], row["type"], row["name"], json.loads(row["props"]))

    def nodes_of_type(
        self, node_type: str, *, include_retired: bool = False
    ) -> list[Node]:
        """Retired nodes (a play removed from strategy.toml) are hidden by default
        but kept, because recorded outcomes still point at them."""
        rows = self.conn.execute(
            "SELECT * FROM nodes WHERE type = ? ORDER BY id", (node_type,)
        ).fetchall()
        nodes = [
            Node(r["id"], r["type"], r["name"], json.loads(r["props"])) for r in rows
        ]
        return [n for n in nodes if include_retired or not n.props.get("retired")]

    def retire_node(self, nid: str) -> None:
        node = self.get_node(nid)
        if node is None:
            raise GraphError(f"no such node: {nid!r}")
        props = {**node.props, "retired": True}
        self.conn.execute(
            "UPDATE nodes SET props = ? WHERE id = ?",
            (json.dumps(props, sort_keys=True), nid),
        )

    # Facts

    def add_fact(
        self,
        subject_id: str,
        predicate: str,
        provenance: Provenance,
        *,
        value: Any = None,
        object_id: str | None = None,
    ) -> str:
        """Write one fact after checking it against the ontology and provenance."""
        relation = RELATIONS.get(predicate)
        if relation is None:
            raise GraphError(f"unknown predicate: {predicate!r}")
        subject = self.get_node(subject_id)
        if subject is None:
            raise GraphError(f"no such subject node: {subject_id!r}")
        if subject.type != relation.subject_type:
            raise GraphError(
                f"{predicate!r} needs a {relation.subject_type} subject, "
                f"got {subject.type}"
            )
        if relation.object_type is None:
            if value is None or object_id is not None:
                raise GraphError(f"{predicate!r} takes a value, not a node")
        else:
            obj = self.get_node(object_id) if object_id else None
            if obj is None or obj.type != relation.object_type:
                raise GraphError(
                    f"{predicate!r} needs a {relation.object_type} object node"
                )
            if value is not None:
                raise GraphError(f"{predicate!r} takes a node, not a value")
        _check_provenance(provenance)

        fid = uuid.uuid4().hex[:12]
        self.conn.execute(
            "INSERT INTO facts (id, subject_id, predicate, value, object_id, "
            "source_url, source_title, source_kind, retrieved_at, published_on, "
            "extractor, confidence) VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?)",
            (
                fid,
                subject_id,
                predicate,
                None if value is None else json.dumps(value, sort_keys=True),
                object_id,
                provenance.source_url,
                provenance.source_title,
                provenance.source_kind,
                provenance.retrieved_at,
                provenance.published_on,
                provenance.extractor,
                provenance.confidence,
            ),
        )
        return fid

    def get_fact(self, fid: str) -> Fact | None:
        row = self.conn.execute("SELECT * FROM facts WHERE id = ?", (fid,)).fetchone()
        return None if row is None else _row_to_fact(row)

    def facts_for(
        self,
        subject_id: str,
        predicate: str | None = None,
        *,
        include_superseded: bool = False,
    ) -> list[Fact]:
        sql = "SELECT * FROM facts WHERE subject_id = ?"
        args: list[Any] = [subject_id]
        if predicate is not None:
            sql += " AND predicate = ?"
            args.append(predicate)
        if not include_superseded:
            sql += " AND status = 'active'"
        sql += " ORDER BY predicate, retrieved_at DESC, id"
        return [_row_to_fact(r) for r in self.conn.execute(sql, args).fetchall()]

    def facts_by_kind(self, source_kind: SourceKind) -> list[Fact]:
        rows = self.conn.execute(
            "SELECT * FROM facts WHERE source_kind = ? ORDER BY id", (source_kind,)
        ).fetchall()
        return [_row_to_fact(r) for r in rows]

    def supersede(self, fid: str, reason: str) -> None:
        """Keep the losing fact for audit, marked with why it lost."""
        cur = self.conn.execute(
            "UPDATE facts SET status = 'superseded', status_reason = ? WHERE id = ?",
            (reason, fid),
        )
        if cur.rowcount != 1:
            raise GraphError(f"no such fact: {fid!r}")

    def reactivate(self, fid: str) -> None:
        """Undo a supersede, e.g. after a bad merge policy. Clears the reason."""
        cur = self.conn.execute(
            "UPDATE facts SET status = 'active', status_reason = NULL WHERE id = ?",
            (fid,),
        )
        if cur.rowcount != 1:
            raise GraphError(f"no such fact: {fid!r}")

    # Outcomes

    def add_outcome(
        self,
        account_id: str,
        play_id: str,
        icp_id: str,
        outcome: str,
        recorded_at: str,
        note: str | None = None,
    ) -> str:
        """One attempt of a play on an account, under the ICP it was run as."""
        for nid, kind in ((account_id, "account"), (play_id, "play"), (icp_id, "icp")):
            node = self.get_node(nid)
            if node is None or node.type != kind:
                raise GraphError(f"{nid!r} is not a {kind} node")
        if outcome not in OUTCOMES:
            raise GraphError(f"outcome must be one of {', '.join(OUTCOMES)}")
        oid = uuid.uuid4().hex[:12]
        self.conn.execute(
            "INSERT INTO outcomes (id, account_id, play_id, icp_id, outcome, "
            "recorded_at, note) VALUES (?, ?, ?, ?, ?, ?, ?)",
            (oid, account_id, play_id, icp_id, outcome, recorded_at, note),
        )
        return oid

    def outcome_counts(self) -> dict[tuple[str, str], tuple[int, int]]:
        """(icp_id, play_id) -> (successes, attempts). Rows without an ICP
        (recorded before ICPs were tracked) can't be attributed and are skipped."""
        rows = self.conn.execute(
            "SELECT icp_id, play_id, SUM(outcome = 'success') AS wins, "
            "COUNT(*) AS n FROM outcomes WHERE icp_id IS NOT NULL "
            "GROUP BY icp_id, play_id"
        ).fetchall()
        return {(r["icp_id"], r["play_id"]): (r["wins"], r["n"]) for r in rows}

    def delete_facts_by_kind(self, source_kind: SourceKind) -> int:
        cur = self.conn.execute(
            "DELETE FROM facts WHERE source_kind = ?", (source_kind,)
        )
        return cur.rowcount


def _row_to_fact(row: sqlite3.Row) -> Fact:
    return Fact(
        id=row["id"],
        subject_id=row["subject_id"],
        predicate=row["predicate"],
        value=None if row["value"] is None else json.loads(row["value"]),
        object_id=row["object_id"],
        provenance=Provenance(
            source_url=row["source_url"],
            source_title=row["source_title"],
            source_kind=cast(SourceKind, row["source_kind"]),
            retrieved_at=row["retrieved_at"],
            extractor=row["extractor"],
            confidence=row["confidence"],
            published_on=row["published_on"],
        ),
        status=cast(FactStatus, row["status"]),
        status_reason=row["status_reason"],
    )


def today_iso() -> str:
    return date.today().isoformat()
