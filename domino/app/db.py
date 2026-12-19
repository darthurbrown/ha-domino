"""SQLite storage for the map.

Discovery writes nodes, edges, snapshots and changes. It never writes
manual_fields: purchase and warranty details stay put across refreshes.
"""

from __future__ import annotations

import json
import sqlite3
import threading
from datetime import datetime, timezone
from pathlib import Path

from .graph import Edge, Node

SCHEMA = """
CREATE TABLE IF NOT EXISTS nodes (
    node_id TEXT PRIMARY KEY,
    kind TEXT NOT NULL,
    name TEXT,
    domain TEXT,
    platform TEXT,
    state_summary TEXT,
    attrs_json TEXT NOT NULL DEFAULT '{}',
    first_seen TEXT NOT NULL,
    last_seen TEXT NOT NULL,
    present INTEGER NOT NULL DEFAULT 1
);
CREATE TABLE IF NOT EXISTS edges (
    src TEXT NOT NULL,
    dst TEXT NOT NULL,
    rel TEXT NOT NULL,
    where_found TEXT NOT NULL DEFAULT '',
    confidence TEXT NOT NULL DEFAULT 'explicit',
    detail TEXT NOT NULL DEFAULT ''
);
CREATE TABLE IF NOT EXISTS snapshots (
    id INTEGER PRIMARY KEY,
    taken_at TEXT NOT NULL,
    ha_version TEXT,
    ha_time_zone TEXT,
    duration_ms INTEGER,
    counts_json TEXT NOT NULL DEFAULT '{}',
    warnings_json TEXT NOT NULL DEFAULT '[]'
);
CREATE TABLE IF NOT EXISTS changes (
    id INTEGER PRIMARY KEY,
    snapshot_id INTEGER NOT NULL,
    change_type TEXT NOT NULL,
    object_type TEXT NOT NULL,
    node_id TEXT,
    summary TEXT NOT NULL,
    FOREIGN KEY (snapshot_id) REFERENCES snapshots(id)
);
CREATE TABLE IF NOT EXISTS manual_fields (
    node_id TEXT PRIMARY KEY,
    purchase_date TEXT NOT NULL DEFAULT '',
    store TEXT NOT NULL DEFAULT '',
    order_number TEXT NOT NULL DEFAULT '',
    price TEXT NOT NULL DEFAULT '',
    warranty_end TEXT NOT NULL DEFAULT '',
    notes TEXT NOT NULL DEFAULT '',
    updated_at TEXT NOT NULL
);
CREATE TABLE IF NOT EXISTS settings (
    key TEXT PRIMARY KEY,
    value TEXT NOT NULL
);
CREATE INDEX IF NOT EXISTS idx_nodes_kind ON nodes(kind);
CREATE INDEX IF NOT EXISTS idx_edges_src ON edges(src);
CREATE INDEX IF NOT EXISTS idx_edges_dst ON edges(dst);
CREATE INDEX IF NOT EXISTS idx_edges_rel ON edges(rel);
CREATE INDEX IF NOT EXISTS idx_changes_snapshot ON changes(snapshot_id);
"""

DEPENDS_VIEW = """
CREATE VIEW IF NOT EXISTS depends AS
SELECT src AS depender, dst AS dependency, rel, where_found, confidence, detail
FROM edges
WHERE rel IN (
    'triggers', 'checks', 'controls', 'calls', 'reads_in_template',
    'listens_event', 'navigates_to', 'based_on', 'related_app', 'depends_on'
)
UNION ALL
SELECT dst AS depender, src AS dependency, rel, where_found, confidence, detail
FROM edges
WHERE rel IN ('shown_on', 'member_of')
"""


def utcnow() -> datetime:
    return datetime.now(timezone.utc)


def iso(moment: datetime) -> str:
    return moment.astimezone(timezone.utc).isoformat(timespec="seconds")


class Database:
    def __init__(self, path: str | Path):
        self.path = Path(path)
        self.path.parent.mkdir(parents=True, exist_ok=True)
        self._lock = threading.RLock()
        self._conn = sqlite3.connect(self.path, check_same_thread=False, timeout=10)
        self._conn.row_factory = sqlite3.Row
        self._conn.execute("PRAGMA journal_mode=WAL")
        self._conn.execute("PRAGMA foreign_keys=ON")

    def migrate(self) -> None:
        with self._lock:
            self._conn.executescript(SCHEMA)
            from .physical import migrate as migrate_physical
            from .physical import sync_physical

            migrate_physical(self._conn)
            _ensure_snapshot_time_zone(self._conn)
            self._conn.execute("DROP VIEW IF EXISTS depends")
            self._conn.executescript(DEPENDS_VIEW)
            sync_physical(self._conn)
            self._conn.commit()

    def close(self) -> None:
        with self._lock:
            self._conn.close()

    def snapshot_count(self) -> int:
        with self._lock:
            row = self._conn.execute("SELECT COUNT(*) AS n FROM snapshots").fetchone()
            return int(row["n"])

    def get_setting(self, key: str, default: str | None = None) -> str | None:
        with self._lock:
            row = self._conn.execute("SELECT value FROM settings WHERE key = ?", (key,)).fetchone()
            return default if row is None else row["value"]

    def set_setting(self, key: str, value: str) -> None:
        with self._lock:
            self._conn.execute(
                "INSERT INTO settings(key, value) VALUES(?, ?) "
                "ON CONFLICT(key) DO UPDATE SET value = excluded.value",
                (key, value),
            )
            self._conn.commit()

    def manual_for(self, node_id: str) -> dict | None:
        with self._lock:
            row = self._conn.execute("SELECT * FROM manual_fields WHERE node_id = ?", (node_id,)).fetchone()
            return dict(row) if row else None

    def upsert_manual(self, node_id: str, fields: dict) -> None:
        now = iso(utcnow())
        with self._lock:
            self._conn.execute(
                """
                INSERT INTO manual_fields (
                    node_id, purchase_date, store, order_number, price,
                    warranty_end, notes, updated_at
                ) VALUES (?, ?, ?, ?, ?, ?, ?, ?)
                ON CONFLICT(node_id) DO UPDATE SET
                    purchase_date = excluded.purchase_date,
                    store = excluded.store,
                    order_number = excluded.order_number,
                    price = excluded.price,
                    warranty_end = excluded.warranty_end,
                    notes = excluded.notes,
                    updated_at = excluded.updated_at
                """,
                (
                    node_id,
                    fields.get("purchase_date", ""),
                    fields.get("store", ""),
                    fields.get("order_number", ""),
                    fields.get("price", ""),
                    fields.get("warranty_end", ""),
                    fields.get("notes", ""),
                    now,
                ),
            )
            self._conn.commit()

    def apply_snapshot(
        self,
        nodes: list[Node],
        edges: list[Edge],
        *,
        ha_version: str | None,
        duration_ms: int,
        warnings: list[str],
        taken_at: datetime | None = None,
        record_changes: bool = True,
        ha_time_zone: str | None = None,
    ) -> dict:
        moment = taken_at or utcnow()
        stamp = iso(moment)
        with self._lock:
            old_nodes = {
                row["node_id"]: row for row in self._conn.execute("SELECT * FROM nodes")
            }
            old_edges = {_edge_key(row) for row in self._conn.execute("SELECT * FROM edges")}
            changes: list[tuple] = []
            new_ids: set[str] = set()
            for node in nodes:
                new_ids.add(node.node_id)
                attrs = _attrs_json(node.attrs)
                previous = old_nodes.get(node.node_id)
                if previous is None:
                    self._conn.execute(
                        """
                        INSERT INTO nodes (
                            node_id, kind, name, domain, platform, state_summary,
                            attrs_json, first_seen, last_seen, present
                        ) VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, 1)
                        """,
                        (
                            node.node_id,
                            node.kind,
                            node.name,
                            node.domain,
                            node.platform,
                            node.state_summary,
                            attrs,
                            stamp,
                            stamp,
                        ),
                    )
                    if record_changes:
                        changes.append(("added", "node", node.node_id, f"{node.name} appeared"))
                    continue
                came_back = previous["present"] == 0
                state_changed = (previous["state_summary"] or "") != (node.state_summary or "")
                name_changed = (previous["name"] or "") != (node.name or "")
                attrs_changed = (previous["attrs_json"] or "{}") != attrs
                self._conn.execute(
                    """
                    UPDATE nodes
                    SET kind = ?, name = ?, domain = ?, platform = ?, state_summary = ?,
                        attrs_json = ?, last_seen = ?, present = 1
                    WHERE node_id = ?
                    """,
                    (
                        node.kind,
                        node.name,
                        node.domain,
                        node.platform,
                        node.state_summary,
                        attrs,
                        stamp,
                        node.node_id,
                    ),
                )
                if not record_changes:
                    continue
                if came_back:
                    changes.append(("added", "node", node.node_id, f"{node.name} came back"))
                elif state_changed and node.state_summary == "unavailable":
                    changes.append(
                        ("unavailable", "node", node.node_id, f"{node.name} is unavailable")
                    )
                elif state_changed or name_changed or attrs_changed:
                    before = previous["state_summary"] or "unknown"
                    after = node.state_summary or "unknown"
                    if state_changed and not name_changed:
                        summary = f"{node.name} changed from {before} to {after}"
                    elif name_changed:
                        summary = f"{previous['name']} is now called {node.name}"
                    else:
                        summary = f"{node.name} was updated"
                    changes.append(("updated", "node", node.node_id, summary))

            for node_id, previous in old_nodes.items():
                if previous["kind"] == "physical_device":
                    continue
                if node_id in new_ids or previous["present"] == 0:
                    continue
                self._conn.execute("UPDATE nodes SET present = 0 WHERE node_id = ?", (node_id,))
                if record_changes:
                    changes.append(
                        ("removed", "node", node_id, f"{previous['name']} disappeared")
                    )

            self._conn.execute("DELETE FROM edges")
            self._conn.executemany(
                "INSERT INTO edges (src, dst, rel, where_found, confidence, detail) VALUES (?, ?, ?, ?, ?, ?)",
                [
                    (edge.src, edge.dst, edge.rel, edge.where_found, edge.confidence, edge.detail)
                    for edge in edges
                ],
            )
            new_edges = {_edge_key(edge) for edge in edges}
            if record_changes:
                added_nodes = {node_id for kind, _obj, node_id, _s in changes if kind == "added"}
                removed_nodes = {node_id for kind, _obj, node_id, _s in changes if kind == "removed"}
                names = {node.node_id: node.name for node in nodes}
                names.update({node_id: row["name"] for node_id, row in old_nodes.items()})
                for key in sorted(new_edges - old_edges):
                    if key[0] in added_nodes or key[1] in added_nodes:
                        continue
                    changes.append(
                        (
                            "edge_added",
                            "edge",
                            key[0],
                            f"{names.get(key[0], key[0])} {_rel_phrase(key[2])} {names.get(key[1], key[1])}",
                        )
                    )
                for key in sorted(old_edges - new_edges):
                    if key[0] in removed_nodes or key[1] in removed_nodes or key[0] in added_nodes or key[1] in added_nodes:
                        continue
                    changes.append(
                        (
                            "edge_removed",
                            "edge",
                            key[0],
                            f"{names.get(key[0], key[0])} no longer {_rel_phrase(key[2])} {names.get(key[1], key[1])}",
                        )
                    )

            counts: dict[str, int] = {}
            for node in nodes:
                counts[node.kind] = counts.get(node.kind, 0) + 1
            cursor = self._conn.execute(
                """
                INSERT INTO snapshots (taken_at, ha_version, ha_time_zone, duration_ms, counts_json, warnings_json)
                VALUES (?, ?, ?, ?, ?, ?)
                """,
                (stamp, ha_version, ha_time_zone or "", duration_ms, json.dumps(counts), json.dumps(warnings)),
            )
            snapshot_id = int(cursor.lastrowid)
            self._conn.executemany(
                """
                INSERT INTO changes (snapshot_id, change_type, object_type, node_id, summary)
                VALUES (?, ?, ?, ?, ?)
                """,
                [(snapshot_id, kind, obj, node_id, summary) for kind, obj, node_id, summary in changes],
            )
            from .physical import sync_physical

            sync_physical(self._conn)
            self._conn.commit()
            return {
                "snapshot_id": snapshot_id,
                "taken_at": stamp,
                "counts": counts,
                "changes": len(changes),
                "warnings": warnings,
            }


def _ensure_snapshot_time_zone(conn: sqlite3.Connection) -> None:
    columns = {row[1] for row in conn.execute("PRAGMA table_info(snapshots)")}
    if "ha_time_zone" not in columns:
        conn.execute("ALTER TABLE snapshots ADD COLUMN ha_time_zone TEXT")


def _attrs_json(attrs: dict) -> str:
    return json.dumps(attrs, sort_keys=True, ensure_ascii=False, separators=(",", ":"))


def _edge_key(edge) -> tuple:
    if isinstance(edge, Edge):
        return (edge.src, edge.dst, edge.rel, edge.where_found, edge.confidence, edge.detail)
    return (
        edge["src"],
        edge["dst"],
        edge["rel"],
        edge["where_found"],
        edge["confidence"],
        edge["detail"],
    )


def _rel_phrase(rel: str) -> str:
    return {
        "triggers": "triggers",
        "checks": "checks",
        "controls": "controls",
        "calls": "calls",
        "reads_in_template": "reads",
        "shown_on": "is shown on",
    }.get(rel, rel.replace("_", " "))
