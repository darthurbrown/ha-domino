"""SQLite storage for the map.

Discovery writes nodes, edges, snapshots and changes. It never writes
manual_fields: purchase and warranty details stay put across refreshes.
"""

from __future__ import annotations

import json
import sqlite3
import threading
from datetime import datetime, timedelta, timezone
from pathlib import Path

from .display import decode_text, is_self_identical_rename, names_equivalent
from .graph import Edge, Node

USER_ATTR_LABELS = {
    "area_id": "area",
    "sw_version": "firmware",
    "hw_version": "hardware version",
    "disabled_by": "disabled/enabled",
    "manufacturer": "manufacturer",
    "model": "model",
}
RETENTION_DAYS = {30, 90, 365, 0}
DEFAULT_RETENTION_DAYS = 90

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
CREATE TABLE IF NOT EXISTS dismissed_inventory (
    node_id TEXT PRIMARY KEY,
    dismissed_at TEXT NOT NULL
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

    def database_size(self) -> int:
        total = 0
        for suffix in ("", "-wal", "-shm"):
            path = Path(str(self.path) + suffix)
            if path.is_file():
                total += path.stat().st_size
        return total

    def retention_days(self) -> int:
        raw = self.get_setting("snapshot_retention_days", str(DEFAULT_RETENTION_DAYS))
        try:
            value = int(raw)
        except (TypeError, ValueError):
            return DEFAULT_RETENTION_DAYS
        if value not in RETENTION_DAYS:
            return DEFAULT_RETENTION_DAYS
        return value

    def prune_snapshots(self, keep_days: int | None = None, *, vacuum: bool = True) -> dict:
        """Drop snapshots older than the retention window. Always keep the latest."""
        days = self.retention_days() if keep_days is None else keep_days
        removed = 0
        with self._lock:
            latest = self._conn.execute("SELECT id, taken_at FROM snapshots ORDER BY id DESC LIMIT 1").fetchone()
            if latest is None:
                return {"removed": 0, "kept": 0, "database_bytes": self.database_size()}
            if days and days > 0:
                cutoff = utcnow() - timedelta(days=int(days))
                cutoff_stamp = iso(cutoff)
                old = [
                    row["id"]
                    for row in self._conn.execute(
                        "SELECT id, taken_at FROM snapshots WHERE id != ? AND taken_at < ?",
                        (latest["id"], cutoff_stamp),
                    )
                ]
                for snapshot_id in old:
                    self._conn.execute("DELETE FROM changes WHERE snapshot_id = ?", (snapshot_id,))
                    self._conn.execute("DELETE FROM snapshots WHERE id = ?", (snapshot_id,))
                    removed += 1
            kept = int(self._conn.execute("SELECT COUNT(*) AS n FROM snapshots").fetchone()["n"])
            self._conn.commit()
            if vacuum:
                self._conn.execute("PRAGMA wal_checkpoint(TRUNCATE)")
                self._conn.execute("VACUUM")
        return {"removed": removed, "kept": kept, "database_bytes": self.database_size()}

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
                changed_fields = _user_facing_changes(previous, node)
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
                if came_back:
                    self._conn.execute("DELETE FROM dismissed_inventory WHERE node_id = ?", (node.node_id,))
                if not record_changes:
                    continue
                if came_back:
                    changes.append(("added", "node", node.node_id, f"{node.name} came back"))
                elif "state" in changed_fields and node.state_summary == "unavailable":
                    changes.append(
                        ("unavailable", "node", node.node_id, f"{node.name} is unavailable")
                    )
                elif changed_fields:
                    summary = _update_summary(node.name, previous, node, changed_fields)
                    if not (changed_fields == ["name"] and is_self_identical_rename(summary)):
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
            pruned = self.prune_snapshots(vacuum=True)
            return {
                "snapshot_id": snapshot_id,
                "taken_at": stamp,
                "counts": counts,
                "changes": len(changes),
                "warnings": warnings,
                "pruned": pruned,
            }


def _ensure_snapshot_time_zone(conn: sqlite3.Connection) -> None:
    columns = {row[1] for row in conn.execute("PRAGMA table_info(snapshots)")}
    if "ha_time_zone" not in columns:
        conn.execute("ALTER TABLE snapshots ADD COLUMN ha_time_zone TEXT")


def _attrs_json(attrs: dict) -> str:
    return json.dumps(attrs, sort_keys=True, ensure_ascii=False, separators=(",", ":"))


def _decode_attrs(raw: str | None) -> dict:
    try:
        value = json.loads(raw or "{}")
    except json.JSONDecodeError:
        return {}
    return value if isinstance(value, dict) else {}


def _user_facing_changes(previous, node: Node) -> list[str]:
    """Fields a person would recognise. New Domino metadata keys are ignored."""
    changed: list[str] = []
    if not names_equivalent(previous["name"], node.name):
        changed.append("name")
    before_state = previous["state_summary"] or ""
    after_state = node.state_summary or ""
    if before_state != after_state:
        disabled_flip = {before_state, after_state} <= {"disabled", "available", ""} or (
            "disabled" in {before_state, after_state}
        )
        changed.append("disabled/enabled" if disabled_flip and "disabled" in {before_state, after_state} else "state")
    old_attrs = _decode_attrs(previous["attrs_json"])
    new_attrs = node.attrs or {}
    for key, label in USER_ATTR_LABELS.items():
        if key not in old_attrs and key not in new_attrs:
            continue
        # A key that appears for the first time after a Domino upgrade is
        # schema metadata unless it is one of the user-facing fields above
        # and the previous snapshot already stored device attributes.
        if key not in old_attrs:
            if not old_attrs:
                continue
            # Empty values were omitted. A newly stored area or firmware is
            # a real change; a brand-new metadata key is not in this map.
            if new_attrs.get(key) in (None, "", []):
                continue
        if (old_attrs.get(key) or "") != (new_attrs.get(key) or ""):
            if label not in changed:
                changed.append(label)
    if (previous["domain"] or "") != (node.domain or "") or (previous["platform"] or "") != (node.platform or ""):
        if "integration" not in changed:
            changed.append("integration")
    return changed


def _update_summary(name: str, previous, node: Node, fields: list[str]) -> str:
    labels = ", ".join(fields)
    if fields == ["name"]:
        before = decode_text(previous["name"])
        after = decode_text(node.name)
        return f"{before} is now called {after}"
    if fields == ["state"]:
        before = previous["state_summary"] or "unknown"
        after = node.state_summary or "unknown"
        return f"{decode_text(name)}: state changed from {before} to {after}"
    return f"{decode_text(name)}: {labels} changed"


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
