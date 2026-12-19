"""Questions over the map: search, impact, and what an automation involves.

Impact walks "who depends on this?" for every use and display link. Navigation
between pages is not part of that walk. Device hubs are expanded first, so a
bridge takes its child devices with it.
"""

from __future__ import annotations

import json
import re
import sqlite3
from collections import defaultdict, deque
from datetime import date

from .display import (
    decode_text,
    format_integration_list,
    format_integration_name,
    format_state_value,
    is_disabled_record,
    is_routine_sensor_tick,
    is_self_identical_rename,
    is_service_device,
    manufacturer_model,
    preferred_member,
    present_name,
)
from .loops import detect_loops, loops_for
from .physical import (
    PHYSICAL_KIND,
    group_detail,
    inventory_target,
    list_groups,
    list_suggestions,
    members_of,
    overview_counts,
    parent_device,
    physical_id_for,
)
from .privacy import mask_text, warranty_state
from .rels import CONFIDENCE_LABELS, FORWARD_USE, IMPACT_FORWARD, STRUCTURAL, inbound_label, rel_label

_CONFIDENCE_RANK = {"explicit": 3, "template": 2, "dynamic": 1, "": 0}
DEFAULT_EXPECTED_OFFLINE_LABELS = ["occasional"]
_LABEL_ID = re.compile(r"^[a-z0-9][a-z0-9_-]{0,79}$")
# Pages that only navigate toward an affected page. Farther hops stay out.
_NAV_LINK_HOPS = 5
_KIND_ORDER = [
    "automation",
    "script",
    "scene",
    "helper",
    "dashboard",
    "view",
    "entity",
    "device",
    "physical_device",
    "integration",
    "config_entry",
    "app",
    "area",
    "floor",
    "person",
    "zone",
    "event",
    "blueprint",
    "label",
    "dynamic",
]


def overview(conn: sqlite3.Connection) -> dict:
    counts: dict[str, int] = {}
    for row in conn.execute(
        "SELECT kind, COUNT(*) AS n FROM nodes WHERE present = 1 AND kind NOT IN ('dynamic', 'physical_device') GROUP BY kind"
    ):
        counts[row["kind"]] = row["n"]
    physical = overview_counts(conn)
    attention_entries = []
    ignored_entries = []
    for row in conn.execute(
        """
        SELECT * FROM nodes
        WHERE present = 1 AND kind = 'config_entry'
        ORDER BY name
        """
    ):
        node = _full(row)
        if _ignored_discovery(node):
            ignored_entries.append(_brief(node))
            continue
        if (node["state_summary"] or "") in {"loaded", ""}:
            continue
        attention_entries.append(_brief(node))
    classified = _classify_offline(conn)
    unavailable = [
        _with_context(conn, item["node"])
        for item in classified["problems"]
        if item["finding"] == "Unavailable"
    ][:12]
    missing = [
        _brief(row)
        for row in conn.execute(
            """
            SELECT * FROM nodes
            WHERE present = 1 AND state_summary = 'missing'
            ORDER BY kind, name
            LIMIT 12
            """
        )
    ]
    snapshot = conn.execute("SELECT * FROM snapshots ORDER BY id DESC LIMIT 1").fetchone()
    change_counts = {"added": 0, "removed": 0, "updated": 0, "unavailable": 0, "edge_added": 0, "edge_removed": 0}
    if snapshot is not None:
        for row in conn.execute(
            "SELECT change_type, COUNT(*) AS n FROM changes WHERE snapshot_id = ? GROUP BY change_type",
            (snapshot["id"],),
        ):
            change_counts[row["change_type"]] = row["n"]
    warranties = {"soon": [], "expired": []}
    today = date.today().isoformat()
    for row in conn.execute(
        """
        SELECT n.*, m.warranty_end, m.store
        FROM manual_fields m
        JOIN nodes n ON n.node_id = m.node_id
        WHERE m.warranty_end != ''
          AND n.kind IN ('device', 'physical_device')
          AND NOT (
            n.kind = 'device' AND n.node_id IN (SELECT ha_device_id FROM physical_members)
          )
        ORDER BY m.warranty_end
        """
    ):
        state = warranty_state(row["warranty_end"])
        if state in warranties:
            item = _brief(row)
            item["warranty_end"] = row["warranty_end"]
            item["warranty_state"] = state
            warranties[state].append(item)
    unused = _unused(conn)
    warnings = json.loads(snapshot["warnings_json"]) if snapshot else []
    loop_report = loops(conn)
    return {
        "counts": counts,
        "physical": physical,
        "attention": attention_entries,
        "ignored": ignored_entries,
        "unavailable": unavailable,
        "expected_offline_count": len(classified["expected_offline"]),
        "missing": missing,
        "changes": change_counts,
        "warranties": warranties,
        "unused": unused,
        "warnings": warnings,
        "snapshot": _snapshot_brief(snapshot),
        "today": today,
        "loops": loop_report["counts"],
    }


def search(
    conn: sqlite3.Connection,
    *,
    q: str = "",
    kind: str = "",
    area: str = "",
    domain: str = "",
    integration: str = "",
    include_missing: bool = False,
    include_disabled: bool = False,
    privacy: bool = False,
    limit: int = 200,
) -> dict:
    nodes, by_src, by_dst = _index(conn)
    needle = q.strip().lower()
    area_ids = _area_closure(nodes, by_src, by_dst, area) if area else None
    integration_ids = _integration_closure(nodes, by_src, by_dst, integration) if integration else None
    ranked: list[tuple[int, str, dict]] = []
    for node in nodes.values():
        if node["kind"] == "dynamic":
            continue
        if not include_missing and not node["present"]:
            continue
        if not include_disabled and _node_disabled(conn, node):
            continue
        if kind and node["kind"] != kind:
            continue
        if domain and node["domain"] != domain and node["platform"] != domain:
            continue
        if area_ids is not None and node["node_id"] not in area_ids:
            continue
        if integration_ids is not None and node["node_id"] not in integration_ids:
            continue
        labels = _attached_labels(node, _device_of(node, nodes, by_src), nodes)
        parent = _parent_for_search(conn, node, nodes, by_src)
        physical = _physical_brief(conn, node)
        if needle:
            member_names = " ".join(
                item.get("name") or "" for item in (physical or {}).get("members") or []
            )
            own = " ".join(
                [
                    node["name"] or "",
                    node["node_id"],
                    node["domain"] or "",
                    node["platform"] or "",
                    str(node["attrs"].get("manufacturer") or ""),
                    str(node["attrs"].get("model") or ""),
                    " ".join(item["name"] for item in labels),
                    " ".join(item["id"] for item in labels),
                    ""
                    if privacy
                    else " ".join(
                        str(node["attrs"].get(key) or "")
                        for key in ("serial_number", "ip_address", "mac")
                    ),
                ]
            ).lower()
            related = " ".join(
                [
                    parent["name"] if parent else "",
                    (physical or {}).get("name") or "",
                    member_names,
                ]
            ).lower()
            hay = f"{own} {related}"
            if needle not in hay:
                continue
            if (node["name"] or "").lower().startswith(needle):
                rank = 0
            elif needle in own:
                rank = 1
            else:
                rank = 2
        else:
            rank = 1
        ranked.append((rank, (node["name"] or "").lower(), node, labels, parent, physical))
    ranked.sort(key=lambda item: (item[0], item[1]))
    results = []
    for _rank, _name, node, labels, parent, physical in ranked[:limit]:
        brief = _with_context(conn, _brief(node))
        brief["labels"] = [
            {"node_id": item["node_id"], "name": item["name"], "inherited": item["inherited"]}
            for item in labels
        ]
        if parent:
            brief["device_name"] = parent.get("ha_device_name") or parent["name"]
            brief["device_id"] = parent.get("ha_device_id") or parent["node_id"]
        if physical:
            brief["physical"] = {"node_id": physical["physical_id"], "name": physical["name"]}
        attrs = node.get("attrs") or {}
        brief["manufacturer"] = attrs.get("manufacturer") or ""
        brief["model"] = attrs.get("model") or ""
        brief["manufacturer_model"] = manufacturer_model(brief["manufacturer"], brief["model"])
        brief["area"] = _area_name_from_attrs(conn, attrs)
        brief["disabled"] = _node_disabled(conn, node)
        brief["domain_label"] = format_integration_name(node.get("domain") or "", node.get("domain") or "")
        if node["kind"] in {"device", PHYSICAL_KIND}:
            brief["integration"] = _device_integration_names(conn, node["node_id"] if node["kind"] == "device" else "")
            if node["kind"] == PHYSICAL_KIND:
                names = []
                for member_id in members_of(conn, node["node_id"]):
                    for name in _device_integration_names(conn, member_id).split(", "):
                        if name and name not in names:
                            names.append(name)
                brief["integration"] = ", ".join(names)
        results.append(brief)
    return {"results": results, "total": len(ranked)}


def resolve_node_id(conn: sqlite3.Connection, node_id: str) -> str:
    """Map a share-mode id back to the stored id. A real id is unchanged."""
    if not node_id:
        return node_id
    found = conn.execute("SELECT node_id FROM nodes WHERE node_id = ?", (node_id,)).fetchone()
    if found is not None:
        return found["node_id"]
    grouped = conn.execute(
        "SELECT physical_id FROM physical_devices WHERE physical_id = ?",
        (node_id,),
    ).fetchone()
    if grouped is not None:
        return grouped["physical_id"]
    for row in conn.execute("SELECT node_id FROM nodes"):
        if mask_text(row["node_id"]) == node_id:
            return row["node_id"]
    return node_id


def node_detail(conn: sqlite3.Connection, node_id: str) -> dict | None:
    nodes, by_src, by_dst = _index(conn)
    node = nodes.get(node_id)
    if node is None:
        return None
    uses = []
    used_by = []
    structure = []
    for row in conn.execute("SELECT * FROM depends WHERE depender = ?", (node_id,)):
        other = nodes.get(row["dependency"])
        if other:
            uses.append(_link(other, row))
    for row in conn.execute("SELECT * FROM depends WHERE dependency = ?", (node_id,)):
        other = nodes.get(row["depender"])
        if other:
            used_by.append(_link(other, row))
    for edge in by_src.get(node_id, []):
        if edge["rel"] == "fires_event":
            other = nodes.get(edge["dst"])
            if other:
                uses.append(_link(other, edge))
        elif edge["rel"] in STRUCTURAL:
            other = nodes.get(edge["dst"])
            if other:
                structure.append(_link(other, edge))
    for edge in by_dst.get(node_id, []):
        if edge["rel"] == "fires_event":
            other = nodes.get(edge["src"])
            if other:
                used_by.append(_link(other, edge))
        elif edge["rel"] in STRUCTURAL:
            other = nodes.get(edge["src"])
            if other:
                link = _link(other, edge)
                link["rel_label"] = inbound_label(edge["rel"])
                structure.append(link)
    manual_id = inventory_target(conn, node_id) if node["kind"] in {"device", PHYSICAL_KIND} else node_id
    manual = conn.execute("SELECT * FROM manual_fields WHERE node_id = ?", (manual_id,)).fetchone()
    manual_fields = None
    if manual is not None:
        manual_fields = {key: manual[key] for key in manual.keys() if key != "node_id"}
        manual_fields["warranty_state"] = warranty_state(manual["warranty_end"])
        manual_fields["stored_on"] = manual_id
    labels = _attached_labels(node, _device_of(node, nodes, by_src), nodes)
    physical = None
    physical_id = physical_id_for(conn, node_id)
    if physical_id:
        physical = group_detail(conn, physical_id)
    parent = parent_device(conn, node_id)
    payload = {
        "node": _full(node),
        "labels": [
            {"node_id": item["node_id"], "name": item["name"], "inherited": item["inherited"]}
            for item in labels
        ],
        "uses": _sorted_links(uses),
        "used_by": _sorted_links(used_by),
        "structure": _dedupe_links(_sorted_links(structure)),
        "manual": manual_fields,
        "loops": loops_for(node_id, loops(conn)),
        "physical": physical,
        "parent_device": parent,
        "suggestions": [],
    }
    if node["kind"] in {"device", PHYSICAL_KIND}:
        payload["suggestions"] = [
            item
            for item in list_suggestions(conn)
            if any(device and device.get("node_id") == node_id for device in item["devices"])
            or item.get("physical_id") == node_id
        ]
    if node["kind"] == PHYSICAL_KIND and physical:
        payload["members"] = physical["members"]
        # Combined uses / used-by across the grouped HA device records.
        member_uses, member_used_by, member_structure = _member_links(conn, nodes, by_src, by_dst, physical_id)
        payload["uses"] = _sorted_links(uses + member_uses)
        payload["used_by"] = _sorted_links(used_by + member_used_by)
        payload["structure"] = _dedupe_links(_sorted_links(structure + member_structure))
    return payload


def impact(conn: sqlite3.Connection, node_id: str) -> dict | None:
    nodes, by_src, by_dst = _index(conn)
    requested = nodes.get(node_id)
    if requested is None:
        return None
    physical_id = physical_id_for(conn, node_id)
    physical = group_detail(conn, physical_id) if physical_id else None
    root_id = physical_id if physical_id and requested["kind"] in {"device", PHYSICAL_KIND} else node_id
    root = nodes.get(root_id) or requested
    if physical_id and root["kind"] == PHYSICAL_KIND:
        lost_ids = _lost_ids_for_physical(conn, nodes, by_src, by_dst, physical_id)
    else:
        lost_ids = _lost_ids(conn, nodes, by_src, by_dst, node_id)
    reached = _impact_walk(conn, lost_ids)
    direct = []
    chain = []
    for item in reached.values():
        if item["node_id"] in lost_ids:
            continue
        bucket = direct if item["depth"] == 1 else chain
        bucket.append(item)
    _expand_affected_integrations(conn, nodes, by_src, by_dst, lost_ids, direct, chain)
    _add_event_listeners(nodes, by_src, by_dst, lost_ids, direct, chain)
    direct_full = [_impact_row(nodes, item, conn) for item in direct if item["node_id"] in nodes]
    chain_full = [_impact_row(nodes, item, conn) for item in chain if item["node_id"] in nodes]
    direct_full = [row for row in direct_full if row["node"]["kind"] != "dynamic"]
    chain_full = [row for row in chain_full if row["node"]["kind"] != "dynamic"]
    direct_full.sort(key=_impact_sort)
    chain_full.sort(key=_impact_sort)
    lost_nodes = []
    for item in lost_ids:
        if item not in nodes or item == root_id:
            continue
        lost_nodes.append(_with_parent(conn, _full(nodes[item])))
    lost_nodes.sort(key=lambda item: (_kind_rank(item["kind"]), item["name"].lower()))
    affected = {item["node"]["node_id"] for item in direct_full + chain_full}
    affected |= {item["node_id"] for item in lost_nodes}
    affected.add(root_id)
    link_rows = _navigation_links(nodes, by_dst, affected)
    link_rows.sort(key=lambda row: (row["depth"], row["node"]["name"].lower()))
    payload = {
        "root": _full(root),
        "requested": _brief(requested),
        "summary": _impact_summary(root, lost_nodes, direct_full, chain_full),
        "lost": lost_nodes,
        "direct": direct_full,
        "chain": chain_full,
        "links": link_rows,
        "physical": physical,
    }
    if physical:
        payload["root"]["ha_path"] = None
    return payload


def involved(conn: sqlite3.Connection, node_id: str) -> dict | None:
    nodes, by_src, by_dst = _index(conn)
    root = nodes.get(node_id)
    if root is None:
        return None
    groups: dict[str, list[dict]] = defaultdict(list)
    seen: dict[tuple[str, str], dict] = {}
    visited: set[str] = set()

    def add(group: str, node: dict, *, rel: str, confidence: str, where: str, detail: str, via: str | None):
        if node["node_id"] == node_id and group not in {"dashboards"}:
            return
        key = (group, node["node_id"])
        current = seen.get(key)
        rank = _CONFIDENCE_RANK.get(confidence, 0)
        if current and _CONFIDENCE_RANK.get(current["confidence"], 0) >= rank:
            return
        item = {
            "node": _brief(node),
            "rel": rel,
            "rel_label": rel_label(rel),
            "confidence": confidence,
            "confidence_label": CONFIDENCE_LABELS.get(confidence, confidence),
            "where_found": where,
            "detail": detail,
            "via": via,
        }
        if current:
            groups[group].remove(current)
        seen[key] = item
        groups[group].append(item)

    def enrich(node: dict, via: str | None) -> None:
        if node["kind"] not in {"entity", "helper", "automation", "script", "scene", "person", "zone"}:
            return
        for edge in by_src.get(node["node_id"], []):
            if edge["rel"] == "belongs_to_device":
                device = nodes.get(edge["dst"])
                if device:
                    add("devices", device, rel="belongs_to_device", confidence="explicit", where="registry", detail="", via=via)
                    _enrich_device(device, via)
            elif edge["rel"] == "in_area":
                area = nodes.get(edge["dst"])
                if area:
                    add("areas", area, rel="in_area", confidence="explicit", where="registry", detail="", via=via)
            elif edge["rel"] == "provided_by":
                _enrich_entry(edge["dst"], via)

    def _enrich_device(device: dict, via: str | None) -> None:
        for edge in by_src.get(device["node_id"], []):
            other = nodes.get(edge["dst"])
            if other is None:
                continue
            if edge["rel"] == "via_device":
                add("devices", other, rel="via_device", confidence="explicit", where="registry", detail="hub", via=via)
                _enrich_device_context(other, via)
            elif edge["rel"] == "in_area":
                add("areas", other, rel="in_area", confidence="explicit", where="registry", detail="", via=via)
            elif edge["rel"] == "provided_by":
                _enrich_entry(other["node_id"], via)
            elif edge["rel"] == "child_of":
                add("devices", other, rel="child_of", confidence="explicit", where="registry", detail="parent device", via=via)
                _enrich_device_context(other, via)

    def _enrich_device_context(device: dict, via: str | None) -> None:
        for edge in by_src.get(device["node_id"], []):
            other = nodes.get(edge["dst"])
            if other is None:
                continue
            if edge["rel"] == "in_area":
                add("areas", other, rel="in_area", confidence="explicit", where="registry", detail="", via=via)
            elif edge["rel"] == "provided_by":
                _enrich_entry(other["node_id"], via)

    def _enrich_entry(entry_id: str, via: str | None) -> None:
        entry = nodes.get(entry_id)
        if entry is None:
            return
        for edge in by_src.get(entry_id, []):
            if edge["rel"] != "provided_by":
                continue
            integration = nodes.get(edge["dst"])
            if integration is None:
                continue
            add("integrations", integration, rel="provided_by", confidence="explicit", where="registry", detail="", via=via)
            for app_edge in by_src.get(integration["node_id"], []):
                if app_edge["rel"] == "related_app":
                    app = nodes.get(app_edge["dst"])
                    if app:
                        add("apps", app, rel="related_app", confidence="explicit", where="registry", detail="", via=via)
                elif app_edge["rel"] == "depends_on":
                    dep = nodes.get(app_edge["dst"])
                    if dep:
                        add("integrations", dep, rel="depends_on", confidence="explicit", where="registry", detail="required by the integration", via=via)

    def consider(src_id: str, edge, via: str | None, depth: int) -> None:
        rel = edge["rel"]
        if rel not in FORWARD_USE and rel not in {"fires_event"}:
            return
        dst = nodes.get(edge["dst"])
        if dst is None:
            return
        group = _involved_group(rel, dst)
        add(group, dst, rel=rel, confidence=edge["confidence"], where=edge["where_found"], detail=edge["detail"], via=via)
        if dst["kind"] == "helper" or (dst["domain"] == "group"):
            add("helpers", dst, rel=rel, confidence=edge["confidence"], where=edge["where_found"], detail=edge["detail"], via=via)
        if dst["kind"] in {"entity", "helper", "person", "zone", "automation", "script", "scene"}:
            enrich(dst, via)
        if dst["domain"] == "group" or dst["kind"] == "helper" and dst["domain"] == "group":
            for member_edge in by_dst.get(dst["node_id"], []):
                if member_edge["rel"] != "member_of":
                    continue
                member = nodes.get(member_edge["src"])
                if member:
                    add("actions", member, rel="member_of", confidence="explicit", where="registry", detail="group member", via=dst["name"])
                    enrich(member, dst["name"])
        if rel in {"fires_event", "listens_event"}:
            for other_edge in by_dst.get(dst["node_id"], []):
                if other_edge["rel"] not in {"fires_event", "listens_event"} or other_edge["src"] == src_id:
                    continue
                other = nodes.get(other_edge["src"])
                if other:
                    add("events", other, rel=other_edge["rel"], confidence=other_edge["confidence"], where=other_edge["where_found"], detail=dst["name"], via=dst["name"])
        if dst["kind"] in {"script", "automation", "scene"} and depth < 5:
            walk(dst["node_id"], dst["name"], depth + 1)

    def walk(src_id: str, via: str | None, depth: int) -> None:
        if src_id in visited or depth > 5:
            return
        visited.add(src_id)
        for edge in by_src.get(src_id, []):
            consider(src_id, edge, via, depth)

    walk(node_id, None, 0)
    collected = {node_id}
    for items in groups.values():
        for item in items:
            collected.add(item["node"]["node_id"])
    for edge in conn.execute("SELECT * FROM edges WHERE rel = 'shown_on'"):
        if edge["src"] not in collected:
            continue
        view = nodes.get(edge["dst"])
        if view is None:
            continue
        add("dashboards", view, rel="shown_on", confidence=edge["confidence"], where=edge["where_found"], detail=edge["detail"], via=None)
        for part in by_src.get(view["node_id"], []):
            if part["rel"] == "part_of":
                dashboard = nodes.get(part["dst"])
                if dashboard:
                    add("dashboards", dashboard, rel="part_of", confidence="explicit", where="registry", detail="", via=view["name"])
    summary = _involved_summary(root, groups)
    return {"root": _full(root), "summary": summary, "groups": {key: value for key, value in groups.items() if value}}


def parse_expected_offline_labels(value) -> list[str]:
    """Normalise the expected_offline_labels setting. Empty is allowed."""
    if isinstance(value, str):
        parts = [part for part in re.split(r"[\s,]+", value.strip()) if part]
    elif isinstance(value, list):
        parts = value
    else:
        raise ValueError("expected_offline_labels must be a list of label ids")
    found: list[str] = []
    for item in parts:
        if not isinstance(item, str):
            raise ValueError("expected_offline_labels must be a list of label ids")
        label_id = item.strip().lower()
        if not label_id:
            continue
        if not _LABEL_ID.match(label_id):
            raise ValueError("Label ids use letters, numbers, _ and -")
        if label_id not in found:
            found.append(label_id)
    if len(found) > 40:
        raise ValueError("At most 40 expected-offline labels")
    return found


def expected_offline_label_ids(conn: sqlite3.Connection) -> list[str]:
    row = conn.execute(
        "SELECT value FROM settings WHERE key = ?",
        ("expected_offline_labels",),
    ).fetchone()
    if row is None or row["value"] is None or row["value"] == "":
        return list(DEFAULT_EXPECTED_OFFLINE_LABELS)
    try:
        parsed = json.loads(row["value"])
    except (json.JSONDecodeError, TypeError):
        return list(DEFAULT_EXPECTED_OFFLINE_LABELS)
    try:
        return parse_expected_offline_labels(parsed)
    except ValueError:
        return list(DEFAULT_EXPECTED_OFFLINE_LABELS)


def findings(conn: sqlite3.Connection) -> dict:
    """Problems, expected offline, and ignored discoveries."""
    report = _classify_offline(conn)
    report["loops"] = loops(conn)
    return report


def loops(conn: sqlite3.Connection) -> dict:
    """Circular trigger chains among automations and scripts."""
    nodes, by_src, by_dst = _index(conn)
    return detect_loops(nodes, by_src, by_dst)


def loop_detail(conn: sqlite3.Connection, loop_id: str) -> dict | None:
    report = loops(conn)
    for item in report["loops"]:
        if item["id"] == loop_id:
            return item
    return None


def _classify_offline(conn: sqlite3.Connection) -> dict:
    nodes, by_src, by_dst = _index(conn)
    wanted = {item.lower() for item in expected_offline_label_ids(conn)}
    problems = []
    expected = []
    seen = set()
    for node in nodes.values():
        if not node["present"] or node["state_summary"] != "unavailable":
            continue
        hit = _expected_labels(node, nodes, by_src, wanted)
        item = _finding(node, "Expected offline" if hit else "Unavailable", hit, conn)
        if hit:
            expected.append(item)
            seen.add(node["node_id"])
        else:
            problems.append(item)
    for node in nodes.values():
        if node["kind"] != "device" or node["node_id"] in seen or not node["present"]:
            continue
        if not _device_is_down(node, nodes, by_dst):
            continue
        hit = _expected_labels(node, nodes, by_src, wanted)
        if not hit:
            continue
        expected.append(_finding(node, "Expected offline", hit, conn))
    integrations = []
    ignored = []
    for node in nodes.values():
        if node["kind"] != "config_entry" or not node["present"]:
            continue
        if _ignored_discovery(node):
            ignored.append(_finding(node, "Ignored", [], conn))
            continue
        if (node["state_summary"] or "") in {"loaded", ""}:
            continue
        integrations.append(_finding(node, "Not loaded", [], conn))
    problems.sort(key=_finding_sort)
    expected.sort(key=_finding_sort)
    integrations.sort(key=_finding_sort)
    ignored.sort(key=_finding_sort)
    return {
        "problems": problems,
        "expected_offline": expected,
        "integrations": integrations,
        "ignored": ignored,
    }


def _ignored_discovery(node: dict) -> bool:
    return node.get("kind") == "config_entry" and (node.get("attrs") or {}).get("source") == "ignore"


def _finding(node: dict, finding: str, labels: list[dict], conn: sqlite3.Connection | None = None) -> dict:
    brief = _brief(node)
    if conn is not None:
        brief = _with_context(conn, brief)
    return {
        "node": brief,
        "finding": finding,
        "detail": ", ".join(item["name"] for item in labels),
    }


def _finding_sort(item: dict):
    return (item["node"]["kind"], item["node"]["name"].lower())


def _expected_labels(node, nodes, by_src, wanted: set[str]) -> list[dict]:
    device = _device_of(node, nodes, by_src)
    return [item for item in _attached_labels(node, device, nodes) if item["id"].lower() in wanted]


def _attached_labels(node, device, nodes) -> list[dict]:
    own = _stored_label_ids(node)
    extra = []
    if device is not None and device["node_id"] != node["node_id"]:
        extra = _stored_label_ids(device)
    found = []
    seen = set()
    for label_id, inherited in [(item, False) for item in own] + [(item, True) for item in extra]:
        key = label_id.lower()
        if key in seen:
            continue
        seen.add(key)
        label = nodes.get(f"label:{label_id}")
        found.append(
            {
                "id": label_id,
                "node_id": f"label:{label_id}",
                "name": label["name"] if label else label_id,
                "inherited": inherited,
            }
        )
    found.sort(key=lambda item: item["name"].lower())
    return found


def _stored_label_ids(node: dict) -> list[str]:
    raw = (node.get("attrs") or {}).get("labels") or []
    return [item.strip() for item in raw if isinstance(item, str) and item.strip()]


def _device_of(node, nodes, by_src):
    if node["kind"] == "device":
        return node
    if node["kind"] == PHYSICAL_KIND:
        return node
    for edge in by_src.get(node["node_id"], []):
        if edge["rel"] != "belongs_to_device":
            continue
        device = nodes.get(edge["dst"])
        if device is not None:
            return device
    return None


def _physical_brief(conn, node) -> dict | None:
    physical_id = physical_id_for(conn, node["node_id"])
    if not physical_id:
        return None
    return group_detail(conn, physical_id)


def _parent_for_search(conn, node, nodes, by_src) -> dict | None:
    parent = parent_device(conn, node["node_id"])
    if parent:
        return parent
    device = _device_of(node, nodes, by_src)
    if device is None or device["node_id"] == node["node_id"]:
        return None
    return {"node_id": device["node_id"], "name": device["name"]}


def _with_parent(conn, node: dict) -> dict:
    parent = parent_device(conn, node["node_id"])
    if parent:
        node = dict(node)
        # Prefer the physical parent when the HA record is grouped, so a
        # blast-radius list names the piece of hardware rather than one
        # integration's device record.
        node["device_name"] = decode_text(parent["name"])
        node["device_id"] = parent["node_id"]
        if parent["node_id"].startswith("physical:"):
            node["physical_name"] = decode_text(parent["name"])
            node["physical_id"] = parent["node_id"]
    return node


def _change_device_name(conn, node_id: str | None, kind: str | None) -> str:
    if not node_id:
        return ""
    parent = parent_device(conn, node_id)
    if not parent:
        return ""
    if kind in {"entity", "helper", "automation", "script", "scene"}:
        return parent.get("ha_device_name") or parent["name"]
    return ""


def _change_device_id(conn, node_id: str | None, kind: str | None) -> str:
    if not node_id:
        return ""
    parent = parent_device(conn, node_id)
    if not parent:
        return ""
    if kind in {"entity", "helper", "automation", "script", "scene"}:
        return parent.get("ha_device_id") or parent["node_id"]
    return ""


def _member_links(conn, nodes, by_src, by_dst, physical_id: str):
    uses = []
    used_by = []
    structure = []
    seen_uses = set()
    seen_used = set()
    seen_structure = set()
    for device_id in members_of(conn, physical_id):
        device = nodes.get(device_id)
        if device is None:
            continue
        structure.append(
            {
                "node": _brief(device),
                "rel": "grouped_as",
                "rel_label": inbound_label("grouped_as"),
                "where_found": "physical",
                "confidence": "explicit",
                "confidence_label": "Explicit",
                "detail": "",
            }
        )
        for row in conn.execute("SELECT * FROM depends WHERE depender = ?", (device_id,)):
            other = nodes.get(row["dependency"])
            key = (row["dependency"], row["rel"])
            if other and key not in seen_uses:
                seen_uses.add(key)
                uses.append(_link(other, row))
        for row in conn.execute("SELECT * FROM depends WHERE dependency = ?", (device_id,)):
            other = nodes.get(row["depender"])
            key = (row["depender"], row["rel"])
            if other and key not in seen_used:
                seen_used.add(key)
                used_by.append(_link(other, row))
        for edge in by_src.get(device_id, []):
            if edge["rel"] in STRUCTURAL and edge["rel"] != "grouped_as":
                other = nodes.get(edge["dst"])
                key = (edge["dst"], edge["rel"], "out")
                if other and key not in seen_structure:
                    seen_structure.add(key)
                    structure.append(_link(other, edge))
        for edge in by_dst.get(device_id, []):
            if edge["rel"] in STRUCTURAL:
                other = nodes.get(edge["src"])
                key = (edge["src"], edge["rel"], "in")
                if other and key not in seen_structure:
                    seen_structure.add(key)
                    link = _link(other, edge)
                    link["rel_label"] = inbound_label(edge["rel"])
                    structure.append(link)
        for edge in by_dst.get(device_id, []):
            if edge["rel"] != "belongs_to_device":
                continue
            entity_id = edge["src"]
            for row in conn.execute("SELECT * FROM depends WHERE dependency = ?", (entity_id,)):
                other = nodes.get(row["depender"])
                key = (row["depender"], row["rel"])
                if other and key not in seen_used:
                    seen_used.add(key)
                    used_by.append(_link(other, row))
    return uses, used_by, structure


def _device_is_down(device, nodes, by_dst) -> bool:
    """A device is down when every entity on it is unavailable."""
    if device["state_summary"] == "unavailable":
        return True
    entities = []
    for edge in by_dst.get(device["node_id"], []):
        if edge["rel"] != "belongs_to_device":
            continue
        entity = nodes.get(edge["src"])
        if entity is None or not entity["present"] or entity["state_summary"] == "disabled":
            continue
        entities.append(entity)
    return bool(entities) and all(entity["state_summary"] == "unavailable" for entity in entities)


def _inventory_labels(conn: sqlite3.Connection, node_id: str, attrs: dict) -> str:
    names = []
    for edge in conn.execute(
        "SELECT dst FROM edges WHERE src = ? AND rel = 'has_label' ORDER BY dst",
        (node_id,),
    ):
        row = conn.execute("SELECT name FROM nodes WHERE node_id = ?", (edge["dst"],)).fetchone()
        names.append(row["name"] if row and row["name"] else edge["dst"].split(":", 1)[-1])
    if not names:
        names = [item for item in (attrs.get("labels") or []) if isinstance(item, str)]
    return "; ".join(sorted(names, key=str.lower))


def changes(conn: sqlite3.Connection, since: str | None = None) -> dict:
    if since:
        snapshots = conn.execute(
            "SELECT * FROM snapshots WHERE taken_at >= ? ORDER BY id",
            (since,),
        ).fetchall()
    else:
        latest = conn.execute("SELECT * FROM snapshots ORDER BY id DESC LIMIT 1").fetchone()
        snapshots = [latest] if latest else []
    if not snapshots:
        return {"snapshots": [], "changes": []}
    ids = [row["id"] for row in snapshots]
    placeholders = ",".join("?" for _ in ids)
    rows = conn.execute(
        f"""
        SELECT c.*, n.name AS node_name, n.kind AS node_kind, n.present AS node_present
        FROM changes c
        LEFT JOIN nodes n ON n.node_id = c.node_id
        WHERE c.snapshot_id IN ({placeholders})
        ORDER BY c.id
        """,
        ids,
    ).fetchall()
    changes_out = []
    for row in rows:
        node = None
        if row["node_id"]:
            node = conn.execute("SELECT * FROM nodes WHERE node_id = ?", (row["node_id"],)).fetchone()
        attrs = json.loads(node["attrs_json"] or "{}") if node is not None else {}
        kind = row["node_kind"] or (node["kind"] if node is not None else "")
        integration = ""
        model = attrs.get("model") or ""
        entity_id = ""
        if kind == "device" and row["node_id"]:
            integration = _device_integration_names(conn, row["node_id"])
        elif kind in {"entity", "helper", "automation", "script", "scene"} and row["node_id"]:
            parent = parent_device(conn, row["node_id"])
            device_id = (parent or {}).get("ha_device_id") or (parent or {}).get("node_id") or ""
            if device_id and not str(device_id).startswith("physical:"):
                integration = _device_integration_names(conn, device_id)
            entity_id = row["node_id"].split(":", 1)[-1]
        elif kind == PHYSICAL_KIND and row["node_id"]:
            names = []
            for member_id in members_of(conn, row["node_id"]):
                for name in _device_integration_names(conn, member_id).split(", "):
                    if name and name not in names:
                        names.append(name)
            integration = ", ".join(names)
        summary = decode_text(row["summary"])
        if row["change_type"] == "updated" and is_self_identical_rename(summary):
            continue
        domain = ""
        if node is not None:
            domain = node["domain"] or ""
        elif entity_id and "." in entity_id:
            domain = entity_id.split(".", 1)[0]
        changes_out.append(
            {
                "snapshot_id": row["snapshot_id"],
                "change_type": row["change_type"],
                "object_type": row["object_type"],
                "node_id": row["node_id"],
                "node_name": present_name(row["node_kind"], row["node_name"] or row["node_id"] or ""),
                "node_kind": row["node_kind"],
                "summary": summary,
                "device_name": decode_text(_change_device_name(conn, row["node_id"], row["node_kind"])),
                "device_id": _change_device_id(conn, row["node_id"], row["node_kind"]),
                "integration": format_integration_list(integration),
                "entity_id": entity_id,
                "model": model,
                "manufacturer_model": manufacturer_model(attrs.get("manufacturer"), model),
                "routine_tick": is_routine_sensor_tick(
                    change_type=row["change_type"],
                    summary=summary,
                    node_kind=kind,
                    node_id=row["node_id"] or "",
                    domain=domain,
                ),
            }
        )
    return {
        "snapshots": [_snapshot_brief(row) for row in snapshots],
        "changes": changes_out,
    }


def inventory(conn: sqlite3.Connection, today: date | None = None, *, include_dismissed: bool = False) -> list[dict]:
    current = today or date.today()
    rows = []
    dismissed = _dismissed_ids(conn) if not include_dismissed else set()
    grouped = {
        row["ha_device_id"]
        for row in conn.execute("SELECT ha_device_id FROM physical_members")
    }
    for node in conn.execute(
        "SELECT * FROM nodes WHERE kind = 'physical_device' ORDER BY present DESC, name COLLATE NOCASE"
    ):
        if not node["present"] and node["node_id"] in dismissed:
            continue
        rows.append(_inventory_row(conn, node, current, grouped=True))
    for node in conn.execute(
        "SELECT * FROM nodes WHERE kind = 'device' ORDER BY present DESC, name COLLATE NOCASE"
    ):
        if node["node_id"] in grouped:
            continue
        if not node["present"] and node["node_id"] in dismissed:
            continue
        rows.append(_inventory_row(conn, node, current, grouped=False))
    return nest_inventory(rows)


def _inventory_row(conn, node, today, *, grouped: bool) -> dict:
    manual = conn.execute("SELECT * FROM manual_fields WHERE node_id = ?", (node["node_id"],)).fetchone()
    attrs = json.loads(node["attrs_json"] or "{}")
    area_name = ""
    labels = ""
    manufacturer = attrs.get("manufacturer") or ""
    model = attrs.get("model") or ""
    ip_address = attrs.get("ip_address") or ""
    mac = attrs.get("mac") or ""
    serial = attrs.get("serial_number") or ""
    if grouped:
        member_ids = members_of(conn, node["node_id"])
        areas = []
        label_bits = []
        manufacturers = []
        models = []
        ips = []
        macs = []
        serials = []
        member_nodes = []
        for member_id in member_ids:
            member = conn.execute("SELECT * FROM nodes WHERE node_id = ?", (member_id,)).fetchone()
            if member is None:
                continue
            member_attrs = json.loads(member["attrs_json"] or "{}")
            member_nodes.append(
                {
                    "node_id": member_id,
                    "present": bool(member["present"]),
                    "state_summary": member["state_summary"],
                    "attrs": member_attrs,
                }
            )
            area_id = member_attrs.get("area_id")
            if area_id:
                area = conn.execute("SELECT name FROM nodes WHERE node_id = ?", (f"area:{area_id}",)).fetchone()
                decoded_area = decode_text(area["name"]) if area else ""
                if decoded_area and decoded_area not in areas:
                    areas.append(decoded_area)
            label_text = _inventory_labels(conn, member_id, member_attrs)
            if label_text:
                label_bits.append(label_text)
            if member_attrs.get("manufacturer"):
                manufacturers.append(member_attrs["manufacturer"])
            if member_attrs.get("model"):
                models.append(member_attrs["model"])
            if member_attrs.get("ip_address"):
                ips.append(member_attrs["ip_address"])
            if member_attrs.get("mac"):
                macs.append(member_attrs["mac"])
            if member_attrs.get("serial_number"):
                serials.append(member_attrs["serial_number"])
        area_name = "; ".join(areas)
        labels = "; ".join(dict.fromkeys(label_bits))
        preferred = preferred_member(member_nodes)
        preferred_attrs = (preferred or {}).get("attrs") or {}
        manufacturer = preferred_attrs.get("manufacturer") or (manufacturers[0] if manufacturers else manufacturer)
        model = preferred_attrs.get("model") or (models[0] if models else model)
        ip_address = ips[0] if ips else ""
        mac = macs[0] if macs else mac
        serial = serials[0] if serials else serial
    else:
        area_id = attrs.get("area_id")
        if area_id:
            area = conn.execute("SELECT name FROM nodes WHERE node_id = ?", (f"area:{area_id}",)).fetchone()
            area_name = decode_text(area["name"]) if area else ""
        labels = _inventory_labels(conn, node["node_id"], attrs)
    via_id = attrs.get("via_device_id") or ""
    parent_id = attrs.get("parent_device_id") or ""
    integration = ""
    if grouped:
        names = []
        for member_id in members_of(conn, node["node_id"]):
            for name in _device_integration_names(conn, member_id).split(", "):
                if name and name not in names:
                    names.append(name)
        integration = ", ".join(names)
    else:
        integration = _device_integration_names(conn, node["node_id"])
    disabled = _inventory_disabled(conn, node, grouped=grouped)
    service = False if grouped else is_service_device(
        attrs,
        name=present_name(node["kind"], node["name"] or ""),
        integration=integration,
    )
    record = {
        "node_id": node["node_id"],
        "name": present_name(node["kind"], node["name"] or node["node_id"]),
        "present": bool(node["present"]),
        "disabled": disabled,
        "kind": node["kind"],
        "manufacturer": manufacturer,
        "model": model,
        "manufacturer_model": manufacturer_model(manufacturer, model),
        "area": area_name or "",
        "labels": labels,
        "ip_address": ip_address,
        "mac": mac,
        "serial_number": serial,
        "purchase_date": "",
        "store": "",
        "order_number": "",
        "price": "",
        "warranty_end": "",
        "notes": "",
        "warranty_state": "",
        "member_count": attrs.get("member_count") or (1 if not grouped else 0),
        "member_ids": members_of(conn, node["node_id"]) if grouped else [],
        "integration": integration,
        "via_device_id": f"device:{via_id}" if via_id and not str(via_id).startswith("device:") else (via_id or ""),
        "parent_device_id": f"device:{parent_id}" if parent_id and not str(parent_id).startswith("device:") else (parent_id or ""),
        "entry_type": attrs.get("entry_type") or "",
        "service": service,
        "depth": 0,
        "parent_id": "",
        "sw_version": attrs.get("sw_version") or "",
    }
    if manual is not None:
        for key in ("purchase_date", "store", "order_number", "price", "warranty_end", "notes"):
            record[key] = manual[key] or ""
        record["warranty_state"] = warranty_state(manual["warranty_end"], today)
    return record


def filters(conn: sqlite3.Connection) -> dict:
    kinds = [row["kind"] for row in conn.execute("SELECT DISTINCT kind FROM nodes WHERE present = 1 ORDER BY kind")]
    if PHYSICAL_KIND not in kinds:
        kinds.append(PHYSICAL_KIND)
        kinds.sort()
    areas = [
        {"node_id": row["node_id"],                 "name": decode_text(row["name"])}
        for row in conn.execute("SELECT node_id, name FROM nodes WHERE kind = 'area' AND present = 1 ORDER BY name")
    ]
    domains = [
        row["domain"]
        for row in conn.execute(
            "SELECT DISTINCT domain FROM nodes WHERE domain IS NOT NULL AND domain != '' AND present = 1 ORDER BY domain"
        )
    ]
    integrations = [
        {"node_id": row["node_id"], "name": format_integration_name(row["name"], row["domain"]), "domain": row["domain"]}
        for row in conn.execute(
            "SELECT node_id, name, domain FROM nodes WHERE kind = 'integration' AND present = 1 ORDER BY name"
        )
    ]
    return {"kinds": kinds, "areas": areas, "domains": domains, "integrations": integrations}


def _lost_ids_for_physical(conn, nodes, by_src, by_dst, physical_id: str) -> set[str]:
    extra = {physical_id}
    device_starts = set(members_of(conn, physical_id))
    extra |= device_starts
    if device_starts:
        closure = _device_closure(conn, device_starts)
        extra |= closure
        for device_id in closure:
            extra |= _edge_srcs(by_dst, device_id, "belongs_to_device")
    return {item for item in extra if item in nodes}


def _lost_ids(conn, nodes, by_src, by_dst, root_id: str) -> set[str]:
    root = nodes[root_id]
    kind = root["kind"]
    device_starts: set[str] = set()
    extra = {root_id}
    integrations: list[str] = []
    if kind == "integration":
        integrations = [root_id]
    elif kind == "config_entry":
        device_starts |= _edge_srcs(by_dst, root_id, "provided_by")
    elif kind == "device":
        device_starts.add(root_id)
    elif kind == PHYSICAL_KIND:
        device_starts |= set(members_of(conn, root_id))
    elif kind == "area":
        device_starts |= {item for item in _edge_srcs(by_dst, root_id, "in_area") if nodes.get(item, {}).get("kind") == "device"}
        extra |= {item for item in _edge_srcs(by_dst, root_id, "in_area") if nodes.get(item, {}).get("kind") != "device"}
    elif kind == "floor":
        for area_id in _edge_srcs(by_dst, root_id, "on_floor"):
            device_starts |= {item for item in _edge_srcs(by_dst, area_id, "in_area") if nodes.get(item, {}).get("kind") == "device"}
            extra |= {item for item in _edge_srcs(by_dst, area_id, "in_area") if nodes.get(item, {}).get("kind") != "device"}
    elif kind == "app":
        integrations = list(_edge_srcs(by_dst, root_id, "related_app"))
        extra |= set(integrations)
    if integrations:
        for integration_id in integrations:
            for entry_id in _edge_srcs(by_dst, integration_id, "provided_by"):
                extra.add(entry_id)
                device_starts |= {
                    item for item in _edge_srcs(by_dst, entry_id, "provided_by") if nodes.get(item, {}).get("kind") == "device"
                }
    if device_starts:
        closure = _device_closure(conn, device_starts)
        extra |= closure
        for device_id in closure:
            extra |= _edge_srcs(by_dst, device_id, "belongs_to_device")
    return {item for item in extra if item in nodes}


def _device_closure(conn: sqlite3.Connection, starts: set[str]) -> set[str]:
    _reseed(conn, starts)
    rows = conn.execute(
        """
        WITH RECURSIVE down(node_id, path) AS (
            SELECT node_id, char(31) || node_id || char(31) FROM seed_nodes
            UNION ALL
            SELECT e.src, down.path || e.src || char(31)
            FROM down
            JOIN edges e ON e.dst = down.node_id
            WHERE e.rel IN ('via_device', 'child_of')
              AND instr(down.path, char(31) || e.src || char(31)) = 0
        )
        SELECT DISTINCT node_id FROM down
        """
    ).fetchall()
    return {row["node_id"] for row in rows}


def _impact_walk(conn: sqlite3.Connection, seeds: set[str]) -> dict[str, dict]:
    """Who depends on the seeds, following every link except navigation.

    The walk is the whole chain. A page that shows a sensor several steps
    away stays in the result. A page that only navigates to another page does
    not, even when that hop would have been a shorter path.
    """
    if not seeds:
        return {}
    dependers: dict[str, list] = defaultdict(list)
    for row in conn.execute(
        """
        SELECT depender, dependency, rel, confidence, where_found, detail
        FROM depends
        WHERE rel != 'navigates_to'
        """
    ):
        dependers[row["dependency"]].append(row)

    depth_of = {seed: 0 for seed in seeds}
    chosen: dict[str, sqlite3.Row] = {}
    queue: deque[str] = deque(seeds)
    while queue:
        current = queue.popleft()
        nxt_depth = depth_of[current] + 1
        for row in dependers.get(current, ()):
            nxt = row["depender"]
            if not nxt or nxt in seeds:
                continue
            have = depth_of.get(nxt)
            if have is None:
                depth_of[nxt] = nxt_depth
                chosen[nxt] = row
                queue.append(nxt)
                continue
            if have == nxt_depth and _CONFIDENCE_RANK.get(row["confidence"], 0) > _CONFIDENCE_RANK.get(
                chosen[nxt]["confidence"], 0
            ):
                chosen[nxt] = row
    return {
        node_id: {
            "node_id": node_id,
            "depth": depth_of[node_id],
            "rel": row["rel"],
            "confidence": row["confidence"],
            "where_found": row["where_found"],
            "detail": row["detail"],
        }
        for node_id, row in chosen.items()
    }


def _navigation_links(nodes: dict, by_dst: dict, affected: set[str]) -> list[dict]:
    """Pages that reach an affected page by navigation, including through other links.

    This stays out of what breaks. Hop count is the depth, and the path is the
    pages from here to the affected one. Cycles stop, and the walk ends at
    ``_NAV_LINK_HOPS``.
    """
    found: list[dict] = []
    seen = set(affected)
    queue: deque[tuple[str, int, list[str]]] = deque()
    for node_id in affected:
        node = nodes.get(node_id)
        if node is None:
            continue
        queue.append((node_id, 0, [node["name"] or node_id]))
    while queue:
        current, depth, path = queue.popleft()
        if depth >= _NAV_LINK_HOPS:
            continue
        for edge in by_dst.get(current, []):
            if edge["rel"] != "navigates_to":
                continue
            src = edge["src"]
            if src in seen or src not in nodes:
                continue
            seen.add(src)
            hops = depth + 1
            found.append(
                {
                    "node_id": src,
                    "depth": hops,
                    "rel": "navigates_to",
                    "confidence": edge["confidence"],
                    "where_found": edge["where_found"],
                    "detail": " → ".join(path),
                }
            )
            src_name = nodes[src]["name"] or src
            queue.append((src, hops, [src_name, *path]))
    return [_impact_row(nodes, item) for item in found]


def _expand_affected_integrations(conn, nodes, by_src, by_dst, lost_ids, direct, chain) -> None:
    seen = {item["node_id"] for item in direct + chain} | lost_ids
    integrations = [
        item["node_id"]
        for item in direct + chain
        if nodes.get(item["node_id"], {}).get("kind") == "integration"
    ]
    for integration_id in integrations:
        hardware = _lost_ids(conn, nodes, by_src, by_dst, integration_id) - {integration_id}
        for node_id in hardware:
            if node_id in seen or nodes.get(node_id, {}).get("kind") in {"integration", "config_entry"}:
                continue
            seen.add(node_id)
            chain.append(
                {
                    "node_id": node_id,
                    "depth": 2,
                    "rel": "provided_by",
                    "confidence": "explicit",
                    "where_found": "registry",
                    "detail": nodes[integration_id]["name"],
                }
            )


def _add_event_listeners(nodes, by_src, by_dst, lost_ids, direct, chain) -> None:
    affected = {item["node_id"] for item in direct + chain}
    firers = lost_ids | affected
    seen = set(firers)
    for node_id in list(firers):
        for edge in by_src.get(node_id, []):
            if edge["rel"] != "fires_event":
                continue
            for listen in by_dst.get(edge["dst"], []):
                if listen["rel"] != "listens_event" or listen["src"] in seen:
                    continue
                seen.add(listen["src"])
                chain.append(
                    {
                        "node_id": listen["src"],
                        "depth": 2,
                        "rel": "listens_event",
                        "confidence": listen["confidence"],
                        "where_found": listen["where_found"],
                        "detail": nodes.get(edge["dst"], {}).get("name") or "",
                    }
                )


def _unused(conn: sqlite3.Connection) -> dict:
    depended: set[str] = set()
    for row in conn.execute(
        """
        SELECT src, dst, rel FROM edges
        WHERE rel IN (
            'triggers', 'checks', 'controls', 'calls', 'reads_in_template',
            'listens_event', 'navigates_to', 'based_on', 'shown_on', 'member_of'
        )
        """
    ):
        if row["rel"] in {"shown_on", "member_of"}:
            depended.add(row["src"])
        else:
            depended.add(row["dst"])
    hints = []
    entity_count = 0
    for row in conn.execute(
        """
        SELECT * FROM nodes
        WHERE present = 1
          AND COALESCE(state_summary, '') != 'disabled'
          AND COALESCE(json_extract(attrs_json, '$.entity_category'), '') NOT IN ('diagnostic', 'config')
        """
    ):
        if row["node_id"] in depended:
            continue
        if row["kind"] in {"helper", "script", "scene"}:
            brief = _brief(row)
            brief["display_state"] = format_state_value(
                brief.get("state_summary") or "",
                tz_name=_ha_time_zone(conn),
            )
            hints.append(brief)
        elif row["kind"] == "entity":
            entity_count += 1
    hints.sort(key=lambda item: (item["kind"], item["name"].lower()))
    return {"hints": hints[:8], "hint_count": len(hints), "entities": entity_count}


def _area_closure(nodes, by_src, by_dst, area_id: str) -> set[str]:
    found = {area_id}
    devices = set()
    for edge in by_dst.get(area_id, []):
        if edge["rel"] == "in_area":
            found.add(edge["src"])
            if nodes.get(edge["src"], {}).get("kind") == "device":
                devices.add(edge["src"])
    for device_id in devices:
        for edge in by_dst.get(device_id, []):
            if edge["rel"] == "belongs_to_device":
                found.add(edge["src"])
    return found


def _integration_closure(nodes, by_src, by_dst, integration_id: str) -> set[str]:
    found = {integration_id}
    if not integration_id.startswith("integration:"):
        for node in nodes.values():
            if node["kind"] == "integration" and node["domain"] == integration_id:
                integration_id = node["node_id"]
                found.add(integration_id)
                break
    entries = []
    for edge in by_dst.get(integration_id, []):
        if edge["rel"] == "provided_by":
            found.add(edge["src"])
            entries.append(edge["src"])
    devices = []
    for entry_id in entries:
        for edge in by_dst.get(entry_id, []):
            if edge["rel"] == "provided_by":
                found.add(edge["src"])
                if nodes.get(edge["src"], {}).get("kind") == "device":
                    devices.append(edge["src"])
    for device_id in devices:
        for edge in by_dst.get(device_id, []):
            if edge["rel"] == "belongs_to_device":
                found.add(edge["src"])
        for edge in by_dst.get(device_id, []):
            if edge["rel"] in {"via_device", "child_of"}:
                found.add(edge["src"])
    domain = nodes.get(integration_id, {}).get("domain")
    if domain:
        for node in nodes.values():
            if node["platform"] == domain or node["domain"] == domain and node["kind"] == "integration":
                found.add(node["node_id"])
    return found


def _index(conn: sqlite3.Connection):
    nodes = {}
    for row in conn.execute("SELECT * FROM nodes"):
        nodes[row["node_id"]] = _full(row)
    by_src: dict[str, list] = defaultdict(list)
    by_dst: dict[str, list] = defaultdict(list)
    for row in conn.execute("SELECT * FROM edges"):
        edge = dict(row)
        by_src[edge["src"]].append(edge)
        by_dst[edge["dst"]].append(edge)
    return nodes, by_src, by_dst


def _reseed(conn: sqlite3.Connection, ids: set[str]) -> None:
    conn.execute("DROP TABLE IF EXISTS seed_nodes")
    conn.execute("CREATE TEMP TABLE seed_nodes (node_id TEXT PRIMARY KEY)")
    conn.executemany("INSERT INTO seed_nodes(node_id) VALUES (?)", [(item,) for item in ids])


def _edge_srcs(by_dst, dst: str, rel: str) -> set[str]:
    return {edge["src"] for edge in by_dst.get(dst, []) if edge["rel"] == rel}


def _full(row) -> dict:
    if isinstance(row, sqlite3.Row):
        attrs = json.loads(row["attrs_json"] or "{}")
        return {
            "node_id": row["node_id"],
            "kind": row["kind"],
            "name": present_name(row["kind"], row["name"] or row["node_id"], row["domain"]),
            "domain": row["domain"],
            "platform": row["platform"],
            "state_summary": row["state_summary"],
            "present": bool(row["present"]),
            "first_seen": row["first_seen"],
            "last_seen": row["last_seen"],
            "attrs": attrs,
        }
    return {
        "node_id": row["node_id"],
        "kind": row["kind"],
        "name": present_name(row["kind"], row["name"], row.get("domain")),
        "domain": row["domain"],
        "platform": row["platform"],
        "state_summary": row["state_summary"],
        "present": row["present"],
        "first_seen": row.get("first_seen"),
        "last_seen": row.get("last_seen"),
        "attrs": row.get("attrs") or {},
    }


def _brief(row) -> dict:
    full = _full(row) if not isinstance(row, dict) or "attrs" not in row else row
    return {
        "node_id": full["node_id"],
        "kind": full["kind"],
        "name": full["name"],
        "domain": full["domain"],
        "platform": full["platform"],
        "state_summary": full["state_summary"],
        "present": full["present"],
    }


def _link(other: dict, edge) -> dict:
    rel = edge["rel"]
    confidence = edge["confidence"] or "explicit"
    return {
        "node": _brief(other),
        "rel": rel,
        "rel_label": rel_label(rel),
        "where_found": edge["where_found"],
        "confidence": confidence,
        "confidence_label": CONFIDENCE_LABELS.get(confidence, confidence),
        "detail": edge["detail"] or "",
    }


def _sorted_links(links: list[dict]) -> list[dict]:
    return sorted(links, key=lambda item: (item["rel"], item["node"]["kind"], item["node"]["name"].lower()))


def _impact_row(nodes: dict, item: dict, conn: sqlite3.Connection | None = None) -> dict:
    confidence = item.get("confidence") or "explicit"
    node = _brief(nodes[item["node_id"]])
    if conn is not None:
        node = _with_parent(conn, node)
    return {
        "node": node,
        "depth": item["depth"],
        "rel": item["rel"],
        "rel_label": rel_label(item["rel"]),
        "confidence": confidence,
        "confidence_label": CONFIDENCE_LABELS.get(confidence, confidence),
        "where_found": item.get("where_found") or "",
        "detail": item.get("detail") or "",
    }


def _impact_sort(row: dict):
    return (_kind_rank(row["node"]["kind"]), row["node"]["name"].lower())


def _kind_rank(kind: str) -> int:
    try:
        return _KIND_ORDER.index(kind)
    except ValueError:
        return len(_KIND_ORDER)


def _impact_summary(root: dict, lost: list[dict], direct: list[dict], chain: list[dict]) -> str:
    subject = root["name"]
    parts = []
    if lost:
        parts.append(f"{_count_phrase(lost)} {'goes' if len(lost) == 1 else 'go'} offline with it")
    if direct:
        parts.append(
            f"{_count_phrase(direct)} {'is' if len(direct) == 1 else 'are'} affected directly"
        )
    else:
        parts.append("nothing recorded is affected directly")
    if chain:
        parts.append(
            f"{_count_phrase(chain)} {'is' if len(chain) == 1 else 'are'} affected further along the chain"
        )
    if len(parts) == 1:
        body = parts[0]
    else:
        body = ", ".join(parts[:-1]) + ", and " + parts[-1]
    return f"If {subject} goes away, {body}."


def _count_phrase(nodes: list[dict]) -> str:
    counts: dict[str, int] = defaultdict(int)
    for node in nodes:
        kind = node["kind"] if "kind" in node else node["node"]["kind"]
        counts[kind] += 1
    labels = {
        "automation": "automation",
        "script": "script",
        "scene": "scene",
        "helper": "helper",
        "dashboard": "dashboard",
        "view": "dashboard view",
        "entity": "entity",
        "device": "device",
        "physical_device": "physical device",
        "integration": "integration",
        "config_entry": "config entry",
        "app": "app",
        "area": "area",
        "event": "event",
    }
    bits = []
    for kind, count in sorted(counts.items(), key=lambda item: _kind_rank(item[0])):
        label = labels.get(kind, kind)
        if count != 1:
            label = {
                "entity": "entities",
                "dashboard view": "dashboard views",
                "config entry": "config entries",
                "physical device": "physical devices",
            }.get(label, label + "s")
        bits.append(f"{count} {label}")
    return _join(bits)


def _join(bits: list[str]) -> str:
    if not bits:
        return "nothing"
    if len(bits) == 1:
        return bits[0]
    return ", ".join(bits[:-1]) + " and " + bits[-1]


def _involved_group(rel: str, node: dict) -> str:
    if node["kind"] == "dynamic":
        return "dynamic"
    if rel == "triggers":
        return "triggers"
    if rel == "checks":
        return "conditions"
    if rel == "calls":
        return "scripts"
    if rel == "reads_in_template":
        return "templates"
    if rel in {"fires_event", "listens_event"}:
        return "events"
    if rel == "based_on":
        return "blueprints"
    if rel == "controls" and node["kind"] == "scene":
        return "scenes"
    if rel == "navigates_to":
        return "dashboards"
    if rel == "depends_on":
        return "integrations"
    if rel == "related_app":
        return "apps"
    return "actions"


def _involved_summary(root: dict, groups: dict) -> str:
    def count(key: str) -> int:
        return len(groups.get(key) or [])

    bits = []
    if count("scripts"):
        bits.append(f"{count('scripts')} scripts")
    entityish = count("triggers") + count("conditions") + count("actions") + count("templates")
    if entityish:
        bits.append(f"{entityish} entity references")
    if count("devices"):
        bits.append(f"{count('devices')} devices")
    if count("integrations"):
        bits.append(f"{count('integrations')} integrations")
    if count("dashboards"):
        bits.append(f"{count('dashboards')} dashboard items")
    if count("dynamic"):
        bits.append(f"{count('dynamic')} dynamic references that were not guessed")
    if not bits:
        return f"Nothing else is recorded for {root['name']}."
    return f"Everything involved in {root['name']}: " + _join(bits) + "."


def nest_inventory(rows: list[dict]) -> list[dict]:
    """Place child devices directly under the parent they connect through."""
    by_id = {row["node_id"]: row for row in rows}
    ha_to_inventory: dict[str, str] = {}
    for row in rows:
        ha_to_inventory[row["node_id"]] = row["node_id"]
        if row.get("kind") == PHYSICAL_KIND:
            for member_id in row.get("member_ids") or []:
                ha_to_inventory[member_id] = row["node_id"]
    # member_ids may be missing; recover from via/parent pointing at grouped HA ids.
    children: dict[str, list[dict]] = defaultdict(list)
    roots: list[dict] = []
    for row in rows:
        parent_ha = row.get("via_device_id") or row.get("parent_device_id") or ""
        parent_id = ha_to_inventory.get(parent_ha) or parent_ha
        if parent_id and parent_id in by_id and parent_id != row["node_id"]:
            row["parent_id"] = parent_id
            children[parent_id].append(row)
        else:
            row["parent_id"] = ""
            roots.append(row)
    ordered: list[dict] = []

    def walk(row: dict, depth: int) -> None:
        item = dict(row)
        item["depth"] = depth
        ordered.append(item)
        kids = sorted(children.get(row["node_id"], []), key=lambda child: (child["name"] or "").lower())
        for child in kids:
            walk(child, depth + 1)

    roots.sort(key=lambda item: ((not item["present"]), (item["name"] or "").lower()))
    for root in roots:
        walk(root, 0)
    seen = {item["node_id"] for item in ordered}
    for row in rows:
        if row["node_id"] not in seen:
            item = dict(row)
            item["depth"] = 0
            ordered.append(item)
    return ordered


def list_linkable_devices(conn: sqlite3.Connection, *, q: str = "", exclude: list[str] | None = None) -> list[dict]:
    needle = (q or "").strip().lower()
    skip = set(exclude or [])
    found = []
    for node in conn.execute(
        "SELECT * FROM nodes WHERE kind = 'device' AND present = 1 ORDER BY name COLLATE NOCASE"
    ):
        if node["node_id"] in skip:
            continue
        if node["state_summary"] == "disabled":
            continue
        attrs = json.loads(node["attrs_json"] or "{}")
        if attrs.get("disabled_by"):
            continue
        area = _area_name_from_attrs(conn, attrs)
        integration = _device_integration_names(conn, node["node_id"])
        hay = " ".join(
            [
                node["name"] or "",
                node["node_id"],
                integration,
                area,
                str(attrs.get("manufacturer") or ""),
                str(attrs.get("model") or ""),
            ]
        ).lower()
        if needle and needle not in hay:
            continue
        found.append(
            {
                "node_id": node["node_id"],
                "name": present_name("device", node["name"] or node["node_id"]),
                "integration": integration,
                "area": area,
                "manufacturer": attrs.get("manufacturer") or "",
                "model": attrs.get("model") or "",
                "manufacturer_model": manufacturer_model(attrs.get("manufacturer"), attrs.get("model")),
                "physical_id": physical_id_for(conn, node["node_id"]) or "",
            }
        )
    return found


def _with_context(conn: sqlite3.Connection, node: dict) -> dict:
    enriched = _with_parent(conn, dict(node))
    node_id = enriched.get("node_id") or ""
    kind = enriched.get("kind") or ""
    if kind == "device":
        enriched["integration"] = _device_integration_names(conn, node_id)
    elif kind in {"entity", "helper", "automation", "script", "scene"}:
        parent = parent_device(conn, node_id)
        device_id = (parent or {}).get("ha_device_id") or ""
        if not device_id and parent and not str(parent.get("node_id") or "").startswith("physical:"):
            device_id = parent.get("node_id") or ""
        if device_id:
            enriched["integration"] = _device_integration_names(conn, device_id)
        if parent and parent.get("ha_device_name"):
            enriched["ha_device_name"] = parent["ha_device_name"]
    elif kind == "config_entry":
        row = conn.execute(
            "SELECT dst FROM edges WHERE src = ? AND rel = 'provided_by' LIMIT 1",
            (node_id,),
        ).fetchone()
        if row:
            integ = conn.execute("SELECT name, domain FROM nodes WHERE node_id = ?", (row["dst"],)).fetchone()
            if integ:
                enriched["integration"] = format_integration_name(integ["name"] or integ["domain"] or "", integ["domain"])
    if enriched.get("device_name"):
        enriched["device_name"] = decode_text(enriched["device_name"])
    if enriched.get("physical_name"):
        enriched["physical_name"] = decode_text(enriched["physical_name"])
    if enriched.get("integration"):
        enriched["integration"] = format_integration_list(enriched["integration"])
    enriched["disabled"] = is_disabled_record(enriched)
    return enriched


def _device_integration_names(conn: sqlite3.Connection, device_id: str) -> str:
    if not device_id:
        return ""
    names = []
    for edge in conn.execute(
        "SELECT dst FROM edges WHERE src = ? AND rel = 'provided_by' ORDER BY dst",
        (device_id,),
    ):
        entry_id = edge["dst"]
        integ = conn.execute(
            "SELECT dst FROM edges WHERE src = ? AND rel = 'provided_by' LIMIT 1",
            (entry_id,),
        ).fetchone()
        if integ:
            row = conn.execute("SELECT name, domain FROM nodes WHERE node_id = ?", (integ["dst"],)).fetchone()
            name = format_integration_name(
                (row["name"] or row["domain"] or integ["dst"]) if row else integ["dst"],
                row["domain"] if row else "",
            )
        else:
            row = conn.execute("SELECT name, domain FROM nodes WHERE node_id = ?", (entry_id,)).fetchone()
            name = decode_text((row["name"] or row["domain"] or entry_id) if row else entry_id)
        if name and name not in names:
            names.append(name)
    return ", ".join(names)


def _area_name_from_attrs(conn: sqlite3.Connection, attrs: dict) -> str:
    area_id = (attrs or {}).get("area_id")
    if not area_id:
        return ""
    row = conn.execute("SELECT name FROM nodes WHERE node_id = ?", (f"area:{area_id}",)).fetchone()
    return decode_text(row["name"]) if row else ""


def _dedupe_links(links: list[dict]) -> list[dict]:
    seen = set()
    found = []
    for item in links:
        node = item.get("node") or {}
        key = (item.get("rel") or "", node.get("node_id") or "", item.get("rel_label") or "")
        if key in seen:
            continue
        seen.add(key)
        found.append(item)
    return found


def _ha_time_zone(conn: sqlite3.Connection) -> str:
    row = conn.execute("SELECT ha_time_zone FROM snapshots ORDER BY id DESC LIMIT 1").fetchone()
    if row is None:
        return ""
    return row["ha_time_zone"] or ""


def _snapshot_brief(row) -> dict | None:
    if row is None:
        return None
    return {
        "id": row["id"],
        "taken_at": row["taken_at"],
        "ha_version": row["ha_version"],
        "duration_ms": row["duration_ms"],
        "counts": json.loads(row["counts_json"] or "{}"),
        "warnings": json.loads(row["warnings_json"] or "[]"),
    }


def _node_disabled(conn: sqlite3.Connection, node: dict) -> bool:
    if is_disabled_record(node):
        return True
    if node.get("kind") == PHYSICAL_KIND:
        members = []
        for member_id in members_of(conn, node["node_id"]):
            member = conn.execute("SELECT * FROM nodes WHERE node_id = ?", (member_id,)).fetchone()
            if member is None:
                continue
            members.append(_full(member))
        return bool(members) and all(is_disabled_record(item) for item in members)
    return False


def _inventory_disabled(conn: sqlite3.Connection, node, *, grouped: bool) -> bool:
    full = _full(node)
    if grouped:
        return _node_disabled(conn, full)
    return is_disabled_record(full)


def _dismissed_ids(conn: sqlite3.Connection) -> set[str]:
    try:
        rows = conn.execute("SELECT node_id FROM dismissed_inventory")
    except sqlite3.OperationalError:
        return set()
    return {row["node_id"] for row in rows}


def dismiss_inventory(conn: sqlite3.Connection, node_ids: list[str] | None = None, *, all_stale: bool = False) -> dict:
    """Hide retired inventory records that are no longer in Home Assistant."""
    from .db import iso, utcnow

    stamp = iso(utcnow())
    targets: list[str] = []
    if all_stale:
        targets = [
            row["node_id"]
            for row in conn.execute(
                "SELECT node_id FROM nodes WHERE present = 0 AND kind IN ('device', 'physical_device')"
            )
        ]
    else:
        for node_id in node_ids or []:
            row = conn.execute(
                "SELECT node_id, present, kind FROM nodes WHERE node_id = ?",
                (node_id,),
            ).fetchone()
            if row is None or row["present"] or row["kind"] not in {"device", "physical_device"}:
                continue
            targets.append(row["node_id"])
    for node_id in targets:
        conn.execute(
            "INSERT INTO dismissed_inventory(node_id, dismissed_at) VALUES(?, ?) "
            "ON CONFLICT(node_id) DO UPDATE SET dismissed_at = excluded.dismissed_at",
            (node_id, stamp),
        )
    return {"dismissed": len(targets), "node_ids": targets}
