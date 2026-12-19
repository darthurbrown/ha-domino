"""Physical devices: one piece of hardware, one or more HA device records.

Home Assistant often represents the same hardware twice, once per
integration. A physical device groups those records. Groupings, names and
purchase notes live in their own tables so a refresh cannot wipe them.
Discovery still owns the HA device nodes; this module materialises the
physical-device nodes and the grouped_as edges after each snapshot.
"""

from __future__ import annotations

import hashlib
import json
import re
import sqlite3
import uuid
from datetime import datetime, timezone

from .display import (
    decode_text,
    is_disabled_record,
    is_service_device,
    preferred_member,
    present_name,
)

PHYSICAL_KIND = "physical_device"
GROUPED_REL = "grouped_as"
MANUAL_FIELDS = ("purchase_date", "store", "order_number", "price", "warranty_end", "notes")
_MAC_HEX = re.compile(r"[^0-9A-Fa-f]")
_SERIAL_OK = re.compile(r"^[A-Za-z0-9][A-Za-z0-9._:-]{2,79}$")

PHYSICAL_SCHEMA = """
CREATE TABLE IF NOT EXISTS physical_devices (
    physical_id TEXT PRIMARY KEY,
    name TEXT NOT NULL,
    name_locked INTEGER NOT NULL DEFAULT 0,
    created_at TEXT NOT NULL,
    updated_at TEXT NOT NULL
);
CREATE TABLE IF NOT EXISTS physical_members (
    ha_device_id TEXT PRIMARY KEY,
    physical_id TEXT NOT NULL,
    linked_by TEXT NOT NULL DEFAULT 'user',
    linked_at TEXT NOT NULL,
    FOREIGN KEY (physical_id) REFERENCES physical_devices(physical_id)
);
CREATE TABLE IF NOT EXISTS physical_suggestions (
    suggestion_id TEXT PRIMARY KEY,
    reason TEXT NOT NULL,
    identifier TEXT NOT NULL DEFAULT '',
    device_ids_json TEXT NOT NULL,
    physical_id TEXT,
    status TEXT NOT NULL DEFAULT 'pending',
    created_at TEXT NOT NULL,
    updated_at TEXT NOT NULL
);
CREATE INDEX IF NOT EXISTS idx_physical_members_group ON physical_members(physical_id);
CREATE INDEX IF NOT EXISTS idx_physical_suggestions_status ON physical_suggestions(status);
"""


class PhysicalError(ValueError):
    pass


def utcnow() -> datetime:
    return datetime.now(timezone.utc)


def iso(moment: datetime | None = None) -> str:
    stamp = moment or utcnow()
    return stamp.astimezone(timezone.utc).isoformat(timespec="seconds")


def migrate(conn: sqlite3.Connection) -> None:
    conn.executescript(PHYSICAL_SCHEMA)


def sync_physical(conn: sqlite3.Connection) -> None:
    """Refresh suggestions and rewrite physical-device nodes after a snapshot."""
    refresh_suggestions(conn)
    materialize(conn)


def refresh_suggestions(conn: sqlite3.Connection) -> None:
    devices = _device_nodes(conn, present_only=True)
    membership = _membership(conn)
    buckets: dict[tuple[str, str], list[str]] = {}
    for node_id, node in devices.items():
        for reason, identifier in hardware_keys(node.get("attrs") or {}):
            buckets.setdefault((reason, identifier), []).append(node_id)

    wanted: dict[str, dict] = {}
    for (reason, identifier), ids in buckets.items():
        unique = sorted(set(ids))
        if len(unique) < 2:
            continue
        groups = {membership.get(item) for item in unique}
        named = {item for item in groups if item}
        if len(named) == 1 and None not in groups:
            continue
        physical_id = next(iter(named)) if len(named) == 1 else None
        suggestion_id = _suggestion_id(reason, identifier, unique)
        wanted[suggestion_id] = {
            "suggestion_id": suggestion_id,
            "reason": reason,
            "identifier": identifier,
            "device_ids": unique,
            "physical_id": physical_id,
        }

    now = iso()
    existing = {
        row["suggestion_id"]: row
        for row in conn.execute("SELECT * FROM physical_suggestions")
    }
    for suggestion_id, item in wanted.items():
        previous = existing.get(suggestion_id)
        if previous is not None and previous["status"] == "dismissed":
            continue
        if previous is not None and previous["status"] == "accepted":
            groups = {membership.get(item) for item in item["device_ids"]}
            named = {group for group in groups if group}
            if len(named) == 1 and None not in groups:
                continue
        conn.execute(
            """
            INSERT INTO physical_suggestions (
                suggestion_id, reason, identifier, device_ids_json, physical_id,
                status, created_at, updated_at
            ) VALUES (?, ?, ?, ?, ?, 'pending', ?, ?)
            ON CONFLICT(suggestion_id) DO UPDATE SET
                reason = excluded.reason,
                identifier = excluded.identifier,
                device_ids_json = excluded.device_ids_json,
                physical_id = excluded.physical_id,
                status = 'pending',
                updated_at = excluded.updated_at
            """,
            (
                suggestion_id,
                item["reason"],
                item["identifier"],
                json.dumps(item["device_ids"]),
                item["physical_id"],
                previous["created_at"] if previous else now,
                now,
            ),
        )
    for suggestion_id, row in existing.items():
        if row["status"] == "pending" and suggestion_id not in wanted:
            conn.execute("DELETE FROM physical_suggestions WHERE suggestion_id = ?", (suggestion_id,))


def materialize(conn: sqlite3.Connection) -> None:
    """Write physical_device nodes and grouped_as edges from the persisted groups."""
    now = iso()
    groups = list(conn.execute("SELECT * FROM physical_devices"))
    members = _members_by_group(conn)
    live_ids = set()
    conn.execute("DELETE FROM edges WHERE rel = ?", (GROUPED_REL,))
    for group in groups:
        physical_id = group["physical_id"]
        live_ids.add(physical_id)
        member_ids = members.get(physical_id) or []
        member_nodes = [_node(conn, item) for item in member_ids]
        member_nodes = [item for item in member_nodes if item is not None]
        present = any(item["present"] for item in member_nodes) if member_nodes else 0
        name = group["name"]
        if not group["name_locked"]:
            suggested = _default_name(member_nodes)
            if suggested:
                name = suggested
                conn.execute(
                    "UPDATE physical_devices SET name = ?, updated_at = ? WHERE physical_id = ?",
                    (name, now, physical_id),
                )
        attrs = _group_attrs(physical_id, member_nodes)
        existing = conn.execute("SELECT first_seen FROM nodes WHERE node_id = ?", (physical_id,)).fetchone()
        first_seen = existing["first_seen"] if existing else group["created_at"]
        conn.execute(
            """
            INSERT INTO nodes (
                node_id, kind, name, domain, platform, state_summary,
                attrs_json, first_seen, last_seen, present
            ) VALUES (?, ?, ?, NULL, NULL, ?, ?, ?, ?, ?)
            ON CONFLICT(node_id) DO UPDATE SET
                kind = excluded.kind,
                name = excluded.name,
                state_summary = excluded.state_summary,
                attrs_json = excluded.attrs_json,
                last_seen = excluded.last_seen,
                present = excluded.present
            """,
            (
                physical_id,
                PHYSICAL_KIND,
                name,
                "available" if present else "missing",
                json.dumps(attrs, sort_keys=True, ensure_ascii=False, separators=(",", ":")),
                first_seen,
                now,
                1 if present else 0,
            ),
        )
        for member_id in member_ids:
            if _node(conn, member_id) is None:
                continue
            conn.execute(
                """
                INSERT INTO edges (src, dst, rel, where_found, confidence, detail)
                VALUES (?, ?, ?, 'physical', 'explicit', '')
                """,
                (member_id, physical_id, GROUPED_REL),
            )
    stale = [
        row["node_id"]
        for row in conn.execute("SELECT node_id FROM nodes WHERE kind = ?", (PHYSICAL_KIND,))
        if row["node_id"] not in live_ids
    ]
    for node_id in stale:
        conn.execute("DELETE FROM nodes WHERE node_id = ?", (node_id,))
        conn.execute("DELETE FROM edges WHERE src = ? OR dst = ?", (node_id, node_id))


def hardware_keys(attrs: dict) -> list[tuple[str, str]]:
    """Unambiguous hardware identifiers already stored from the HA registry."""
    found: list[tuple[str, str]] = []
    seen: set[tuple[str, str]] = set()

    def add(reason: str, identifier: str) -> None:
        key = (reason, identifier)
        if identifier and key not in seen:
            seen.add(key)
            found.append(key)

    for mac in attrs.get("macs") or ([] if not attrs.get("mac") else [attrs.get("mac")]):
        normalized = normalize_mac(str(mac))
        if normalized:
            add("mac", normalized)
    for item in attrs.get("hardware_ids") or []:
        if not isinstance(item, dict):
            continue
        kind = str(item.get("kind") or "").lower()
        value = str(item.get("value") or "").strip()
        if kind == "mac":
            normalized = normalize_mac(value)
            if normalized:
                add("mac", normalized)
        elif kind in {"zigbee", "bluetooth"}:
            normalized = normalize_mac(value) or value.upper()
            if normalized:
                add(kind, normalized)
    serial = str(attrs.get("serial_number") or "").strip()
    if serial and _SERIAL_OK.match(serial):
        add("serial", serial.upper())
    for pair in attrs.get("identifiers") or []:
        if not isinstance(pair, (list, tuple)) or len(pair) != 2:
            continue
        domain = str(pair[0]).strip()
        ident = str(pair[1]).strip()
        if domain and ident:
            add("identifier", f"{domain}:{ident}")
    return found


def normalize_mac(value: str) -> str:
    hexes = _MAC_HEX.sub("", value or "").upper()
    if len(hexes) not in {12, 16}:
        return ""
    return ":".join(hexes[index : index + 2] for index in range(0, len(hexes), 2))


def list_groups(conn: sqlite3.Connection) -> list[dict]:
    groups = []
    members = _members_by_group(conn)
    for row in conn.execute("SELECT * FROM physical_devices ORDER BY name COLLATE NOCASE"):
        groups.append(_group_payload(conn, row, members.get(row["physical_id"]) or []))
    return groups


def list_suggestions(conn: sqlite3.Connection, *, status: str = "pending") -> list[dict]:
    rows = conn.execute(
        "SELECT * FROM physical_suggestions WHERE status = ? ORDER BY reason, identifier",
        (status,),
    ).fetchall()
    found = []
    for row in rows:
        device_ids = json.loads(row["device_ids_json"] or "[]")
        found.append(
            {
                "suggestion_id": row["suggestion_id"],
                "reason": row["reason"],
                "identifier": row["identifier"],
                "physical_id": row["physical_id"],
                "status": row["status"],
                "devices": [_brief_node(conn, item) for item in device_ids],
            }
        )
    return found


def overview_counts(conn: sqlite3.Connection) -> dict:
    grouped_rows = list(conn.execute("SELECT physical_id FROM physical_devices"))
    grouped_active = 0
    grouped_stale = 0
    for row in grouped_rows:
        node = conn.execute(
            "SELECT present FROM nodes WHERE node_id = ?",
            (row["physical_id"],),
        ).fetchone()
        if node is not None and node["present"]:
            grouped_active += 1
        else:
            grouped_stale += 1
    membership = {
        row["ha_device_id"]
        for row in conn.execute("SELECT ha_device_id FROM physical_members")
    }
    ha_devices = 0
    ha_present = 0
    ungrouped = 0
    services = 0
    stale = grouped_stale
    for row in conn.execute("SELECT * FROM nodes WHERE kind = 'device'"):
        ha_devices += 1
        attrs = json.loads(row["attrs_json"] or "{}")
        service = is_service_device(attrs, name=decode_text(row["name"] or ""))
        if not row["present"]:
            stale += 1
            continue
        ha_present += 1
        if is_disabled_record({"state_summary": row["state_summary"], "attrs": attrs}):
            continue
        if service:
            services += 1
            continue
        if row["node_id"] not in membership:
            ungrouped += 1
    pending = conn.execute(
        "SELECT COUNT(*) AS n FROM physical_suggestions WHERE status = 'pending'"
    ).fetchone()["n"]
    hardware = grouped_active + ungrouped
    return {
        "grouped": grouped_active,
        "grouped_hardware": grouped_active,
        "ungrouped": ungrouped,
        "standalone_ha_devices": ungrouped,
        "hardware": hardware,
        "physical_devices": hardware,
        "ha_devices": ha_present,
        "ha_device_records": ha_devices,
        "services": services,
        "stale": stale,
        "pending_suggestions": int(pending),
    }


def physical_id_for(conn: sqlite3.Connection, node_id: str) -> str | None:
    if not node_id:
        return None
    if node_id.startswith("physical:"):
        row = conn.execute(
            "SELECT physical_id FROM physical_devices WHERE physical_id = ?",
            (node_id,),
        ).fetchone()
        return row["physical_id"] if row else None
    row = conn.execute(
        "SELECT physical_id FROM physical_members WHERE ha_device_id = ?",
        (node_id,),
    ).fetchone()
    return row["physical_id"] if row else None


def members_of(conn: sqlite3.Connection, physical_id: str) -> list[str]:
    return [
        row["ha_device_id"]
        for row in conn.execute(
            "SELECT ha_device_id FROM physical_members WHERE physical_id = ? ORDER BY ha_device_id",
            (physical_id,),
        )
    ]


def group_detail(conn: sqlite3.Connection, physical_id: str) -> dict | None:
    row = conn.execute("SELECT * FROM physical_devices WHERE physical_id = ?", (physical_id,)).fetchone()
    if row is None:
        return None
    return _group_payload(conn, row, members_of(conn, physical_id))


def link_devices(
    conn: sqlite3.Connection,
    device_ids: list[str],
    *,
    name: str | None = None,
    physical_id: str | None = None,
    linked_by: str = "user",
) -> dict:
    resolved = _require_devices(conn, device_ids)
    if physical_id:
        if physical_id_for(conn, physical_id) != physical_id:
            raise PhysicalError("That physical device was not found")
    existing_groups = {physical_id_for(conn, item) for item in resolved}
    existing_groups.discard(None)
    if physical_id:
        existing_groups.add(physical_id)
    if not existing_groups and len(resolved) < 2:
        raise PhysicalError("Link at least two HA devices")
    now = iso()
    if not existing_groups:
        physical_id = _new_physical_id()
        default = name.strip() if name and name.strip() else _default_name(
            [_node(conn, item) for item in resolved]
        )
        conn.execute(
            """
            INSERT INTO physical_devices (physical_id, name, name_locked, created_at, updated_at)
            VALUES (?, ?, ?, ?, ?)
            """,
            (physical_id, default or "Physical device", 1 if name and name.strip() else 0, now, now),
        )
    else:
        physical_id = physical_id or sorted(existing_groups)[0]
        for other in existing_groups:
            if other != physical_id:
                _merge_groups(conn, other, physical_id)
        if name and name.strip():
            conn.execute(
                "UPDATE physical_devices SET name = ?, name_locked = 1, updated_at = ? WHERE physical_id = ?",
                (name.strip(), now, physical_id),
            )
    for device_id in resolved:
        conn.execute(
            """
            INSERT INTO physical_members (ha_device_id, physical_id, linked_by, linked_at)
            VALUES (?, ?, ?, ?)
            ON CONFLICT(ha_device_id) DO UPDATE SET
                physical_id = excluded.physical_id,
                linked_by = excluded.linked_by,
                linked_at = excluded.linked_at
            """,
            (device_id, physical_id, linked_by, now),
        )
    if len(members_of(conn, physical_id)) < 2:
        raise PhysicalError("A physical device needs at least two HA device records")
    consolidate_manual(conn, physical_id)
    _accept_matching_suggestions(conn, physical_id)
    sync_physical(conn)
    detail = group_detail(conn, physical_id)
    if detail is None:
        raise PhysicalError("The physical device could not be stored")
    return detail


def unlink_device(conn: sqlite3.Connection, physical_id: str, device_id: str) -> dict | None:
    if physical_id_for(conn, physical_id) != physical_id:
        raise PhysicalError("That physical device was not found")
    members = members_of(conn, physical_id)
    if device_id not in members:
        raise PhysicalError("That HA device is not in this physical device")
    conn.execute("DELETE FROM physical_members WHERE ha_device_id = ?", (device_id,))
    remaining = members_of(conn, physical_id)
    if len(remaining) < 2:
        _dissolve(conn, physical_id, remaining)
        sync_physical(conn)
        return None
    sync_physical(conn)
    return group_detail(conn, physical_id)


def split_group(conn: sqlite3.Connection, physical_id: str) -> None:
    if physical_id_for(conn, physical_id) != physical_id:
        raise PhysicalError("That physical device was not found")
    remaining = members_of(conn, physical_id)
    conn.execute("DELETE FROM physical_members WHERE physical_id = ?", (physical_id,))
    _dissolve(conn, physical_id, remaining)
    sync_physical(conn)


def rename_group(conn: sqlite3.Connection, physical_id: str, name: str) -> dict:
    text = (name or "").strip()
    if not text:
        raise PhysicalError("Name is required")
    if len(text) > 120:
        raise PhysicalError("Name is too long")
    if physical_id_for(conn, physical_id) != physical_id:
        raise PhysicalError("That physical device was not found")
    conn.execute(
        "UPDATE physical_devices SET name = ?, name_locked = 1, updated_at = ? WHERE physical_id = ?",
        (text, iso(), physical_id),
    )
    sync_physical(conn)
    detail = group_detail(conn, physical_id)
    if detail is None:
        raise PhysicalError("That physical device was not found")
    return detail


def accept_suggestion(conn: sqlite3.Connection, suggestion_id: str, *, name: str | None = None) -> dict:
    row = conn.execute(
        "SELECT * FROM physical_suggestions WHERE suggestion_id = ?",
        (suggestion_id,),
    ).fetchone()
    if row is None:
        raise PhysicalError("That suggestion was not found")
    device_ids = json.loads(row["device_ids_json"] or "[]")
    detail = link_devices(
        conn,
        device_ids,
        name=name,
        physical_id=row["physical_id"],
        linked_by="auto",
    )
    conn.execute(
        "UPDATE physical_suggestions SET status = 'accepted', physical_id = ?, updated_at = ? WHERE suggestion_id = ?",
        (detail["physical_id"], iso(), suggestion_id),
    )
    return detail


def dismiss_suggestion(conn: sqlite3.Connection, suggestion_id: str) -> None:
    row = conn.execute(
        "SELECT suggestion_id FROM physical_suggestions WHERE suggestion_id = ?",
        (suggestion_id,),
    ).fetchone()
    if row is None:
        raise PhysicalError("That suggestion was not found")
    conn.execute(
        "UPDATE physical_suggestions SET status = 'dismissed', updated_at = ? WHERE suggestion_id = ?",
        (iso(), suggestion_id),
    )


def consolidate_manual(conn: sqlite3.Connection, physical_id: str) -> dict:
    """Copy purchase notes onto the physical device without dropping member rows."""
    records = []
    physical = _manual(conn, physical_id)
    if physical:
        records.append(physical)
    for device_id in members_of(conn, physical_id):
        row = _manual(conn, device_id)
        if row:
            records.append(row)
    merged = {field: "" for field in MANUAL_FIELDS}
    notes: list[str] = []
    for record in records:
        for field in MANUAL_FIELDS:
            if field == "notes":
                text = (record.get("notes") or "").strip()
                if text and text not in notes:
                    notes.append(text)
                continue
            if not merged[field] and record.get(field):
                merged[field] = record[field]
    merged["notes"] = "\n".join(notes)
    if any(merged[field] for field in MANUAL_FIELDS):
        _upsert_manual(conn, physical_id, merged)
    return merged


def inventory_target(conn: sqlite3.Connection, node_id: str) -> str:
    """Purchase notes for a grouped HA device live on the physical device."""
    physical_id = physical_id_for(conn, node_id)
    if physical_id and node_id != physical_id:
        return physical_id
    return node_id


def parent_device(conn: sqlite3.Connection, node_id: str) -> dict | None:
    node = _node(conn, node_id)
    if node is None:
        return None
    if node["kind"] == "device":
        return {"node_id": node["node_id"], "name": node["name"]}
    if node["kind"] == PHYSICAL_KIND:
        return {"node_id": node["node_id"], "name": node["name"]}
    row = conn.execute(
        "SELECT dst FROM edges WHERE src = ? AND rel = 'belongs_to_device' LIMIT 1",
        (node_id,),
    ).fetchone()
    if row is None:
        return None
    device = _node(conn, row["dst"])
    if device is None:
        return None
    physical_id = physical_id_for(conn, device["node_id"])
    if physical_id:
        physical = _node(conn, physical_id)
        if physical:
            return {
                "node_id": physical["node_id"],
                "name": physical["name"],
                "ha_device_id": device["node_id"],
                "ha_device_name": device["name"],
            }
    return {"node_id": device["node_id"], "name": device["name"]}


def _group_payload(conn, row, member_ids: list[str]) -> dict:
    members = []
    for device_id in member_ids:
        brief = _brief_node(conn, device_id)
        if brief:
            members.append(brief)
    node = _node(conn, row["physical_id"])
    return {
        "physical_id": row["physical_id"],
        "name": row["name"],
        "name_locked": bool(row["name_locked"]),
        "present": bool(node["present"]) if node else False,
        "members": members,
        "member_count": len(members),
    }


def _device_nodes(conn, *, present_only: bool) -> dict[str, dict]:
    sql = "SELECT * FROM nodes WHERE kind = 'device'"
    if present_only:
        sql += " AND present = 1"
    found = {}
    for row in conn.execute(sql):
        found[row["node_id"]] = _decode(row)
    return found


def _membership(conn) -> dict[str, str]:
    return {
        row["ha_device_id"]: row["physical_id"]
        for row in conn.execute("SELECT ha_device_id, physical_id FROM physical_members")
    }


def _members_by_group(conn) -> dict[str, list[str]]:
    found: dict[str, list[str]] = {}
    for row in conn.execute(
        "SELECT physical_id, ha_device_id FROM physical_members ORDER BY ha_device_id"
    ):
        found.setdefault(row["physical_id"], []).append(row["ha_device_id"])
    return found


def _node(conn, node_id: str) -> dict | None:
    row = conn.execute("SELECT * FROM nodes WHERE node_id = ?", (node_id,)).fetchone()
    return _decode(row) if row else None


def _decode(row) -> dict:
    return {
        "node_id": row["node_id"],
        "kind": row["kind"],
        "name": row["name"] or row["node_id"],
        "domain": row["domain"],
        "platform": row["platform"],
        "state_summary": row["state_summary"],
        "present": bool(row["present"]),
        "attrs": json.loads(row["attrs_json"] or "{}"),
    }


def _brief_node(conn, node_id: str) -> dict | None:
    node = _node(conn, node_id)
    if node is None:
        return {"node_id": node_id, "kind": "device", "name": node_id, "present": False, "state_summary": "missing"}
    return {
        "node_id": node["node_id"],
        "kind": node["kind"],
        "name": present_name(node["kind"], node["name"], node["domain"]),
        "domain": node["domain"],
        "platform": node["platform"],
        "state_summary": node["state_summary"],
        "present": node["present"],
    }


def _default_name(member_nodes: list[dict | None]) -> str:
    names = [item["name"] for item in member_nodes if item and item.get("name")]
    if not names:
        return "Physical device"
    names.sort(key=lambda item: (len(item), item.lower()))
    return names[0]


def _group_attrs(physical_id: str, member_nodes: list[dict]) -> dict:
    macs = []
    serials = []
    manufacturers = []
    models = []
    preferred = preferred_member(member_nodes)
    ordered = []
    if preferred:
        ordered.append(preferred)
    for node in member_nodes:
        if preferred is None or node.get("node_id") != preferred.get("node_id"):
            ordered.append(node)
    for node in ordered:
        attrs = node.get("attrs") or {}
        for mac in attrs.get("macs") or ([] if not attrs.get("mac") else [attrs.get("mac")]):
            if mac and mac not in macs:
                macs.append(mac)
        serial = attrs.get("serial_number")
        if serial and serial not in serials:
            serials.append(serial)
        manufacturer = attrs.get("manufacturer")
        if manufacturer and manufacturer not in manufacturers:
            manufacturers.append(manufacturer)
        model = attrs.get("model")
        if model and model not in models:
            models.append(model)
    preferred_attrs = (preferred or {}).get("attrs") or {}
    return {
        "physical_id": physical_id,
        "member_ids": [node["node_id"] for node in member_nodes],
        "member_count": len(member_nodes),
        "mac": macs[0] if macs else None,
        "macs": macs or None,
        "serial_number": serials[0] if serials else None,
        "manufacturer": preferred_attrs.get("manufacturer") or (manufacturers[0] if manufacturers else None),
        "model": preferred_attrs.get("model") or (models[0] if models else None),
    }


def _require_devices(conn, device_ids: list[str]) -> list[str]:
    found = []
    for raw in device_ids:
        node_id = str(raw or "").strip()
        if not node_id:
            continue
        if not node_id.startswith("device:"):
            node_id = f"device:{node_id}"
        node = _node(conn, node_id)
        if node is None or node["kind"] != "device":
            raise PhysicalError(f"{node_id} is not an HA device")
        if node_id not in found:
            found.append(node_id)
    if not found:
        raise PhysicalError("Choose at least one HA device")
    return found


def _new_physical_id() -> str:
    return "physical:pd_" + uuid.uuid4().hex[:12]


def _suggestion_id(reason: str, identifier: str, device_ids: list[str]) -> str:
    blob = f"{reason}|{identifier}|{'|'.join(device_ids)}"
    return "sug_" + hashlib.sha1(blob.encode()).hexdigest()[:16]


def _merge_groups(conn, source_id: str, target_id: str) -> None:
    conn.execute(
        "UPDATE physical_members SET physical_id = ? WHERE physical_id = ?",
        (target_id, source_id),
    )
    source_manual = _manual(conn, source_id)
    if source_manual:
        target_manual = _manual(conn, target_id) or {field: "" for field in MANUAL_FIELDS}
        merged = {field: target_manual.get(field) or source_manual.get(field) or "" for field in MANUAL_FIELDS}
        notes = []
        for text in (target_manual.get("notes"), source_manual.get("notes")):
            if text and text not in notes:
                notes.append(text)
        merged["notes"] = "\n".join(notes)
        _upsert_manual(conn, target_id, merged)
        conn.execute("DELETE FROM manual_fields WHERE node_id = ?", (source_id,))
    conn.execute("DELETE FROM physical_devices WHERE physical_id = ?", (source_id,))
    conn.execute("DELETE FROM nodes WHERE node_id = ?", (source_id,))


def _dissolve(conn, physical_id: str, remaining: list[str]) -> None:
    physical_manual = _manual(conn, physical_id)
    if remaining and physical_manual:
        leftover = remaining[0]
        if _manual(conn, leftover) is None:
            _upsert_manual(conn, leftover, physical_manual)
    conn.execute("DELETE FROM physical_members WHERE physical_id = ?", (physical_id,))
    conn.execute("DELETE FROM physical_devices WHERE physical_id = ?", (physical_id,))
    conn.execute("DELETE FROM manual_fields WHERE node_id = ?", (physical_id,))
    conn.execute("DELETE FROM nodes WHERE node_id = ?", (physical_id,))
    conn.execute("DELETE FROM edges WHERE src = ? OR dst = ?", (physical_id, physical_id))


def _accept_matching_suggestions(conn, physical_id: str) -> None:
    members = set(members_of(conn, physical_id))
    now = iso()
    for row in conn.execute("SELECT * FROM physical_suggestions WHERE status = 'pending'"):
        device_ids = set(json.loads(row["device_ids_json"] or "[]"))
        if device_ids and device_ids <= members:
            conn.execute(
                "UPDATE physical_suggestions SET status = 'accepted', physical_id = ?, updated_at = ? WHERE suggestion_id = ?",
                (physical_id, now, row["suggestion_id"]),
            )


def _manual(conn, node_id: str) -> dict | None:
    row = conn.execute("SELECT * FROM manual_fields WHERE node_id = ?", (node_id,)).fetchone()
    if row is None:
        return None
    return {field: row[field] or "" for field in MANUAL_FIELDS}


def _upsert_manual(conn, node_id: str, fields: dict) -> None:
    now = iso()
    conn.execute(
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
