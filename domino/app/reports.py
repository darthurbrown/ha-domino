"""Point-in-time print reports for impact, automations, and loops.

The JSON is the same payload the printable HTML pages render. Parent device
names sit beside generic entity names so a paper copy stays unambiguous.
"""

from __future__ import annotations

import json
import sqlite3
from datetime import datetime, timezone

from .db import iso, utcnow
from .physical import PHYSICAL_KIND, group_detail, inventory_target, parent_device, physical_id_for
from .privacy import warranty_state
from .queries import impact, involved, loop_detail, loops, node_detail

KIND_LABEL = {
    "device": "Device",
    "physical_device": "Physical device",
    "entity": "Entity",
    "automation": "Automation",
    "script": "Script",
    "scene": "Scene",
    "helper": "Helper",
    "area": "Area",
    "floor": "Floor",
    "label": "Label",
    "integration": "Integration",
    "config_entry": "Config entry",
    "dashboard": "Dashboard",
    "view": "Dashboard view",
    "app": "App",
    "blueprint": "Blueprint",
    "person": "Person",
    "zone": "Zone",
    "event": "Event",
    "dynamic": "Dynamic",
}

GROUP_LABEL = {
    "triggers": "Triggers",
    "conditions": "Conditions",
    "actions": "Actions",
    "templates": "Read inside templates",
    "scripts": "Scripts called",
    "scenes": "Scenes",
    "events": "Events",
    "dynamic": "Dynamic references, not guessed",
    "helpers": "Helpers",
    "devices": "Devices",
    "integrations": "Integrations",
    "areas": "Areas",
    "apps": "Apps",
    "dashboards": "Dashboards",
    "blueprints": "Blueprints",
}

GROUP_ORDER = [
    "triggers",
    "conditions",
    "actions",
    "templates",
    "scripts",
    "scenes",
    "events",
    "helpers",
    "devices",
    "integrations",
    "areas",
    "dashboards",
    "apps",
    "blueprints",
    "dynamic",
]

_LOGIC_KINDS = frozenset({"automation", "script", "scene"})
_CHECKLIST = "☐"


def impact_report(conn: sqlite3.Connection, node_id: str, *, generated_at: str | None = None) -> dict | None:
    payload = impact(conn, node_id)
    if payload is None:
        return None
    root = payload["root"]
    requested = payload.get("requested") or root
    physical = _physical_header(conn, requested.get("node_id") or root["node_id"], root)
    target = _target_block(conn, requested if requested.get("node_id") != root.get("node_id") else root)
    if physical and target.get("node_id") == physical.get("node_id"):
        target = None
    subject = _subject_block(conn, root)
    sections = [
        _section("Goes offline with it", [_lost_row(conn, node) for node in payload.get("lost") or []]),
        _section("Affected directly", [_impact_item(conn, row) for row in payload.get("direct") or []]),
        _section("Further along the chain", [_impact_item(conn, row) for row in payload.get("chain") or []]),
    ]
    if payload.get("links"):
        sections.append(
            _section(
                "Links to affected pages",
                [_link_row(conn, row) for row in payload["links"]],
                note="These pages reach an affected page by navigation. They do not use this item, so they are not part of what breaks.",
            )
        )
    related = _related_loops(conn, _impact_ids(payload))
    if related:
        sections.append(_section("Related circular trigger loops", related))
    stamp = _stamp(conn, generated_at)
    title = "What breaks if this goes away"
    heading_name = (physical or target or root).get("name") or root["name"]
    return {
        "kind": "impact",
        "title": title,
        "heading": f"{title}: {heading_name}",
        "summary": payload.get("summary") or "",
        "generated_at": stamp["generated_at"],
        "snapshot_at": stamp["snapshot_at"],
        "ha_version": stamp["ha_version"],
        "physical": physical,
        "target": target or _target_block(conn, root),
        "purchase": (physical or {}).get("purchase") or _purchase(conn, root["node_id"]),
        "subject": subject,
        "sections": sections,
        "back_hash": f"#/impact/{root['node_id']}",
        "checkbox": _CHECKLIST,
    }


def loop_report(conn: sqlite3.Connection, loop_id: str, *, generated_at: str | None = None) -> dict | None:
    loop = loop_detail(conn, loop_id)
    if loop is None:
        return None
    stamp = _stamp(conn, generated_at)
    actors = [_enrich_node(conn, actor) for actor in loop.get("actors") or []]
    chain = [_chain_step(conn, step) for step in loop.get("chain") or []]
    guards = [_guard_row(conn, guard) for guard in loop.get("guards") or []]
    referenced = _referenced_from_actors(conn, actors)
    downstream = []
    for actor in actors:
        node_id = actor.get("node_id")
        if not node_id:
            continue
        payload = impact(conn, node_id)
        if payload is None:
            continue
        rows = [_impact_item(conn, row) for row in (payload.get("direct") or []) + (payload.get("chain") or [])]
        if rows:
            downstream.append(
                {
                    "heading": f"If {actor.get('name') or node_id} goes away",
                    "items": rows,
                }
            )
    sections = [
        _section("Actors in the cycle", [_plain_row(actor) for actor in actors]),
        _section("Chain", chain, checklist=False),
        _section("Guards", guards),
    ]
    if referenced:
        sections.append(_section("Referenced entities and devices", referenced))
    for block in downstream:
        sections.append(_section(block["heading"], block["items"]))
    physical = None
    for actor in actors:
        physical = _physical_header(conn, actor.get("node_id") or "", actor)
        if physical:
            break
    return {
        "kind": "loop",
        "title": "Circular trigger loop",
        "heading": f"Circular trigger loop: {loop.get('summary') or loop_id}",
        "summary": loop.get("summary") or "",
        "severity": loop.get("severity") or "",
        "severity_label": loop.get("severity_label") or "",
        "length": loop.get("length") or 0,
        "generated_at": stamp["generated_at"],
        "snapshot_at": stamp["snapshot_at"],
        "ha_version": stamp["ha_version"],
        "physical": physical,
        "target": {
            "node_id": loop.get("id"),
            "name": loop.get("summary") or loop_id,
            "kind": "loop",
            "kind_label": "Circular trigger loop",
            "state": loop.get("severity_label") or "",
        },
        "purchase": None,
        "subject": {
            "kind": "loop",
            "severity": loop.get("severity") or "",
            "severity_label": loop.get("severity_label") or "",
            "length": loop.get("length") or 0,
        },
        "sections": sections,
        "back_hash": f"#/loops/{loop.get('id')}",
        "checkbox": _CHECKLIST,
        "loop": {
            "id": loop.get("id"),
            "summary": loop.get("summary"),
            "severity": loop.get("severity"),
            "severity_label": loop.get("severity_label"),
        },
    }


def loops_report(conn: sqlite3.Connection, *, generated_at: str | None = None) -> dict:
    report = loops(conn)
    stamp = _stamp(conn, generated_at)
    items = []
    for loop in report.get("loops") or []:
        items.append(
            {
                "checkbox": True,
                "node_id": loop.get("id"),
                "name": loop.get("summary") or loop.get("id"),
                "display_name": loop.get("summary") or loop.get("id"),
                "kind": "loop",
                "kind_label": "Loop",
                "how": loop.get("severity_label") or loop.get("severity") or "",
                "detail": f"{loop.get('length') or 0} step{'s' if (loop.get('length') or 0) != 1 else ''}",
                "state": loop.get("severity") or "",
            }
        )
    counts = report.get("counts") or {}
    total = counts.get("total") or len(items)
    high = counts.get("high") or 0
    summary = (
        f"{total} circular trigger loop{'s' if total != 1 else ''} in this refresh"
        + (f", {high} likely unguarded." if high else ".")
        if total
        else "No circular trigger loops in this refresh."
    )
    return {
        "kind": "loops",
        "title": "Circular trigger loops",
        "heading": "Circular trigger loops",
        "summary": summary,
        "generated_at": stamp["generated_at"],
        "snapshot_at": stamp["snapshot_at"],
        "ha_version": stamp["ha_version"],
        "physical": None,
        "target": {
            "node_id": "",
            "name": "Detected loops" if total else "No loops",
            "kind": "loops",
            "kind_label": "Loops overview",
            "state": "",
        },
        "purchase": None,
        "subject": {"kind": "loops", "counts": counts},
        "sections": [_section("Detected loops", items)],
        "back_hash": "#/loops",
        "checkbox": _CHECKLIST,
        "counts": counts,
    }


def display_name(node: dict | None) -> str:
    if not node:
        return ""
    name = node.get("name") or node.get("node_id") or ""
    parent = _parent_label(node)
    if parent and parent != name:
        return f"{name} · {parent}"
    return name


def _parent_label(node: dict) -> str:
    physical = node.get("physical_name") or ""
    device = node.get("device_name") or ""
    name = node.get("name") or ""
    if physical and physical != name:
        return physical
    if device and device != name:
        return device
    return ""


def _stamp(conn: sqlite3.Connection, generated_at: str | None) -> dict:
    snapshot = conn.execute("SELECT * FROM snapshots ORDER BY id DESC LIMIT 1").fetchone()
    generated = generated_at or iso(utcnow())
    return {
        "generated_at": generated,
        "snapshot_at": snapshot["taken_at"] if snapshot else "",
        "ha_version": snapshot["ha_version"] if snapshot else "",
    }


def _physical_header(conn: sqlite3.Connection, node_id: str, root: dict | None = None) -> dict | None:
    physical_id = _ultimate_physical_id(conn, node_id)
    if not physical_id and root:
        physical_id = _ultimate_physical_id(conn, root.get("node_id") or "")
    if not physical_id:
        return None
    group = group_detail(conn, physical_id)
    node = conn.execute("SELECT * FROM nodes WHERE node_id = ?", (physical_id,)).fetchone()
    if group is None or node is None:
        return None
    attrs = json.loads(node["attrs_json"] or "{}")
    members = []
    areas = []
    manufacturers = []
    models = []
    for member in group.get("members") or []:
        member_id = member.get("node_id")
        row = conn.execute("SELECT * FROM nodes WHERE node_id = ?", (member_id,)).fetchone() if member_id else None
        member_attrs = json.loads(row["attrs_json"] or "{}") if row else {}
        area = _area_name(conn, member_attrs.get("area_id"))
        if area and area not in areas:
            areas.append(area)
        manufacturer = member_attrs.get("manufacturer") or ""
        model = member_attrs.get("model") or ""
        if manufacturer and manufacturer not in manufacturers:
            manufacturers.append(manufacturer)
        if model and model not in models:
            models.append(model)
        members.append(
            {
                "checkbox": True,
                "node_id": member.get("node_id"),
                "name": member.get("name") or member.get("node_id"),
                "display_name": member.get("name") or member.get("node_id"),
                "kind": "device",
                "kind_label": "HA device",
                "how": "Grouped HA device record",
                "detail": " · ".join(bit for bit in (manufacturer, model, area) if bit),
                "state": member.get("state_summary") or "",
                "present": member.get("present", True),
            }
        )
    purchase = _purchase(conn, physical_id)
    return {
        "node_id": physical_id,
        "name": group.get("name") or node["name"],
        "kind": PHYSICAL_KIND,
        "kind_label": "Physical device",
        "area": "; ".join(areas),
        "manufacturer": attrs.get("manufacturer") or (manufacturers[0] if manufacturers else ""),
        "model": attrs.get("model") or (models[0] if models else ""),
        "members": members,
        "member_count": group.get("member_count") or len(members),
        "purchase": purchase,
        "present": bool(node["present"]),
    }


def _ultimate_physical_id(conn: sqlite3.Connection, node_id: str) -> str | None:
    if not node_id:
        return None
    direct = physical_id_for(conn, node_id)
    if direct:
        return direct
    parent = parent_device(conn, node_id)
    if parent and str(parent.get("node_id") or "").startswith("physical:"):
        return parent["node_id"]
    if parent:
        return physical_id_for(conn, parent["node_id"])
    return None


def _target_block(conn: sqlite3.Connection, node: dict) -> dict:
    full = node
    node_id = node.get("node_id")
    if node_id:
        row = conn.execute("SELECT * FROM nodes WHERE node_id = ?", (node_id,)).fetchone()
        if row is not None:
            full = {
                "node_id": row["node_id"],
                "kind": row["kind"],
                "name": row["name"] or row["node_id"],
                "domain": row["domain"],
                "platform": row["platform"],
                "state_summary": row["state_summary"],
                "present": bool(row["present"]),
                "attrs": json.loads(row["attrs_json"] or "{}"),
            }
    enriched = _enrich_node(conn, full)
    attrs = full.get("attrs") or {}
    area = _area_name(conn, attrs.get("area_id"))
    if not area and full.get("kind") in {"device", PHYSICAL_KIND}:
        parent = _physical_header(conn, full["node_id"])
        area = (parent or {}).get("area") or area
    if not area:
        area_row = conn.execute(
            "SELECT dst FROM edges WHERE src = ? AND rel = 'in_area' LIMIT 1",
            (full.get("node_id"),),
        ).fetchone()
        if area_row:
            named = conn.execute("SELECT name FROM nodes WHERE node_id = ?", (area_row["dst"],)).fetchone()
            area = named["name"] if named else ""
    return {
        "node_id": enriched.get("node_id"),
        "name": enriched.get("name"),
        "display_name": display_name(enriched),
        "kind": enriched.get("kind"),
        "kind_label": KIND_LABEL.get(enriched.get("kind"), enriched.get("kind") or ""),
        "state": enriched.get("state_summary") or "",
        "domain": enriched.get("domain") or "",
        "platform": enriched.get("platform") or "",
        "area": area or "",
        "manufacturer": attrs.get("manufacturer") or "",
        "model": attrs.get("model") or "",
        "device_name": enriched.get("device_name") or "",
        "physical_name": enriched.get("physical_name") or "",
        "present": enriched.get("present", True),
    }


def _subject_block(conn: sqlite3.Connection, root: dict) -> dict | None:
    kind = root.get("kind")
    if kind not in _LOGIC_KINDS:
        return None
    detail = node_detail(conn, root["node_id"])
    involved_payload = involved(conn, root["node_id"])
    groups = []
    if involved_payload:
        raw_groups = involved_payload.get("groups") or {}
        for key in GROUP_ORDER:
            items = raw_groups.get(key) or []
            if not items:
                continue
            groups.append(
                {
                    "key": key,
                    "heading": GROUP_LABEL.get(key, key),
                    "items": [_involved_row(conn, item) for item in items],
                }
            )
    attrs = (detail or {}).get("node", {}).get("attrs") or root.get("attrs") or {}
    logic = attrs.get("logic") if isinstance(attrs.get("logic"), dict) else {}
    return {
        "kind": kind,
        "kind_label": KIND_LABEL.get(kind, kind),
        "name": root.get("name"),
        "state": root.get("state_summary") or "",
        "mode": logic.get("mode") or "",
        "summary": (involved_payload or {}).get("summary") or "",
        "groups": groups,
    }


def _purchase(conn: sqlite3.Connection, node_id: str) -> dict | None:
    row = conn.execute("SELECT kind FROM nodes WHERE node_id = ?", (node_id,)).fetchone()
    if row is None or row["kind"] not in {"device", PHYSICAL_KIND}:
        parent = parent_device(conn, node_id)
        if not parent:
            return None
        node_id = parent["node_id"]
        row = conn.execute("SELECT kind FROM nodes WHERE node_id = ?", (node_id,)).fetchone()
        if row is None or row["kind"] not in {"device", PHYSICAL_KIND}:
            return None
    target = inventory_target(conn, node_id)
    manual = conn.execute("SELECT * FROM manual_fields WHERE node_id = ?", (target,)).fetchone()
    if manual is None:
        return None
    fields = {key: manual[key] for key in ("purchase_date", "store", "order_number", "price", "warranty_end", "notes")}
    if not any(fields.values()):
        return None
    fields["warranty_state"] = warranty_state(manual["warranty_end"])
    fields["stored_on"] = target
    return fields


def _section(heading: str, items: list[dict], *, note: str = "", checklist: bool = True) -> dict:
    return {"heading": heading, "note": note, "checklist": checklist, "items": items}


def _lost_row(conn: sqlite3.Connection, node: dict) -> dict:
    enriched = _enrich_node(conn, node)
    return _plain_row(enriched, how="Goes offline with it")


def _impact_item(conn: sqlite3.Connection, row: dict) -> dict:
    node = _enrich_node(conn, row.get("node") or {})
    item = _plain_row(node, how=row.get("rel_label") or row.get("rel") or "")
    item["detail"] = row.get("detail") or ""
    item["confidence"] = row.get("confidence") or ""
    item["confidence_label"] = row.get("confidence_label") or ""
    item["where_found"] = row.get("where_found") or ""
    return item


def _link_row(conn: sqlite3.Connection, row: dict) -> dict:
    node = _enrich_node(conn, row.get("node") or {})
    item = _plain_row(node, how=f"{row.get('depth') or ''} hop{'s' if row.get('depth') != 1 else ''}".strip())
    item["detail"] = row.get("detail") or ""
    return item


def _involved_row(conn: sqlite3.Connection, item: dict) -> dict:
    node = _enrich_node(conn, item.get("node") or {})
    row = _plain_row(node, how=item.get("rel_label") or item.get("rel") or "")
    bits = [item.get("where_found") or "", item.get("detail") or ""]
    confidence = item.get("confidence") or ""
    if confidence and confidence != "explicit":
        bits.append(item.get("confidence_label") or confidence)
    row["detail"] = " · ".join(bit for bit in bits if bit)
    row["confidence"] = item.get("confidence") or ""
    return row


def _plain_row(node: dict, *, how: str = "") -> dict:
    return {
        "checkbox": True,
        "node_id": node.get("node_id"),
        "name": node.get("name") or node.get("node_id") or "",
        "display_name": display_name(node),
        "parent_name": _parent_label(node),
        "kind": node.get("kind") or "",
        "kind_label": KIND_LABEL.get(node.get("kind"), node.get("kind") or ""),
        "how": how,
        "detail": "",
        "state": node.get("state_summary") or "",
        "present": node.get("present", True),
        "device_name": node.get("device_name") or "",
        "physical_name": node.get("physical_name") or "",
    }


def _chain_step(conn: sqlite3.Connection, step: dict) -> dict:
    src = _enrich_node(conn, step.get("from") or {})
    dst = _enrich_node(conn, step.get("to") or {})
    verb = step.get("verb_label") or step.get("verb") or ""
    label = f"{display_name(src)} {verb} {display_name(dst)}".strip()
    return {
        "checkbox": True,
        "node_id": dst.get("node_id") or src.get("node_id"),
        "name": label,
        "display_name": label,
        "kind": "step",
        "kind_label": "Chain step",
        "how": verb,
        "detail": "",
        "from": src,
        "to": dst,
        "from_name": display_name(src),
        "to_name": display_name(dst),
        "verb_label": verb,
    }


def _guard_row(conn: sqlite3.Connection, guard: dict) -> dict:
    node = _enrich_node(conn, guard.get("node") or {})
    notes = guard.get("notes") or []
    row = _plain_row(node, how=", ".join(notes) if notes else "No extra guards recorded")
    row["detail"] = ""
    return row


def _referenced_from_actors(conn: sqlite3.Connection, actors: list[dict]) -> list[dict]:
    seen = set()
    items = []
    for actor in actors:
        node_id = actor.get("node_id")
        if not node_id:
            continue
        payload = involved(conn, node_id)
        if not payload:
            continue
        for key in ("triggers", "conditions", "actions", "templates", "scripts", "scenes", "events", "devices", "helpers"):
            for item in (payload.get("groups") or {}).get(key) or []:
                row = _involved_row(conn, item)
                marker = row.get("node_id")
                if not marker or marker in seen:
                    continue
                seen.add(marker)
                row["how"] = f"{GROUP_LABEL.get(key, key)} · {actor.get('name') or node_id}"
                items.append(row)
    items.sort(key=lambda item: (item.get("kind") or "", (item.get("display_name") or "").lower()))
    return items


def _related_loops(conn: sqlite3.Connection, node_ids: set[str]) -> list[dict]:
    found = []
    for loop in loops(conn).get("loops") or []:
        actors = {actor.get("node_id") for actor in loop.get("actors") or []}
        chain_ids = set()
        for step in loop.get("chain") or []:
            chain_ids.add((step.get("from") or {}).get("node_id"))
            chain_ids.add((step.get("to") or {}).get("node_id"))
        if node_ids & (actors | chain_ids):
            found.append(
                {
                    "checkbox": True,
                    "node_id": loop.get("id"),
                    "name": loop.get("summary") or loop.get("id"),
                    "display_name": loop.get("summary") or loop.get("id"),
                    "kind": "loop",
                    "kind_label": "Loop",
                    "how": loop.get("severity_label") or "",
                    "detail": f"{loop.get('length') or 0} steps",
                    "state": loop.get("severity") or "",
                }
            )
    return found


def _impact_ids(payload: dict) -> set[str]:
    ids = set()
    root = payload.get("root") or {}
    if root.get("node_id"):
        ids.add(root["node_id"])
    requested = payload.get("requested") or {}
    if requested.get("node_id"):
        ids.add(requested["node_id"])
    for node in payload.get("lost") or []:
        if node.get("node_id"):
            ids.add(node["node_id"])
    for row in (payload.get("direct") or []) + (payload.get("chain") or []):
        node = row.get("node") or {}
        if node.get("node_id"):
            ids.add(node["node_id"])
    physical = payload.get("physical") or {}
    if physical.get("physical_id"):
        ids.add(physical["physical_id"])
    return ids


def _enrich_node(conn: sqlite3.Connection, node: dict) -> dict:
    if not node:
        return {}
    enriched = dict(node)
    node_id = enriched.get("node_id")
    if not node_id:
        return enriched
    if "kind" not in enriched or "name" not in enriched:
        row = conn.execute("SELECT * FROM nodes WHERE node_id = ?", (node_id,)).fetchone()
        if row is not None:
            enriched.setdefault("kind", row["kind"])
            enriched.setdefault("name", row["name"] or row["node_id"])
            enriched.setdefault("domain", row["domain"])
            enriched.setdefault("platform", row["platform"])
            enriched.setdefault("state_summary", row["state_summary"])
            enriched.setdefault("present", bool(row["present"]))
    parent = parent_device(conn, node_id)
    if parent:
        enriched["device_name"] = parent["name"]
        enriched["device_id"] = parent["node_id"]
        if str(parent["node_id"]).startswith("physical:"):
            enriched["physical_name"] = parent["name"]
            enriched["physical_id"] = parent["node_id"]
            if parent.get("ha_device_name"):
                enriched["ha_device_name"] = parent["ha_device_name"]
    return enriched


def _area_name(conn: sqlite3.Connection, area_id: str | None) -> str:
    if not area_id:
        return ""
    row = conn.execute("SELECT name FROM nodes WHERE node_id = ?", (f"area:{area_id}",)).fetchone()
    return row["name"] if row else ""


def format_stamp(iso_value: str) -> str:
    if not iso_value:
        return ""
    try:
        moment = datetime.fromisoformat(iso_value.replace("Z", "+00:00"))
    except ValueError:
        return iso_value
    if moment.tzinfo is None:
        moment = moment.replace(tzinfo=timezone.utc)
    return moment.astimezone(timezone.utc).strftime("%d %b %Y, %H:%M UTC")
