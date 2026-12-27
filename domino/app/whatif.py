"""What-if simulation: add, swap, or upgrade a device without changing Home Assistant.

The walk reuses the stored graph and the existing impact blast radius. Nothing
here writes nodes, edges, snapshots, or Home Assistant configuration.
Physical-device grouping is applied when the subject is hardware, so a swap
or upgrade covers every HA record for that piece of equipment.
"""

from __future__ import annotations

import json
import re
import sqlite3
from collections import defaultdict

from .display import (
    decode_text,
    format_integration_list,
    is_disabled_record,
    is_service_device,
    manufacturer_model,
    preferred_member,
    present_name,
)
from .physical import (
    PHYSICAL_KIND,
    group_detail,
    hardware_keys,
    members_of,
    normalize_mac,
    parent_device,
    physical_id_for,
)
from .queries import impact
from .rels import CONFIDENCE_LABELS, rel_label

ACTIONS = frozenset({"add", "swap", "upgrade"})
_ENTITY_KINDS = frozenset({"entity", "helper", "automation", "script", "scene"})
_HARDWARE_KINDS = frozenset({"device", PHYSICAL_KIND})
_SUBJECT_KINDS = _HARDWARE_KINDS | _ENTITY_KINDS
_REMAP_KINDS = (
    "automation",
    "script",
    "scene",
    "helper",
    "dashboard",
    "view",
    "entity",
    "device",
    "physical_device",
)
_SLUG = re.compile(r"[^a-z0-9]+")
_TRUE = frozenset({"1", "true", "yes", "on"})
_IDENTITY_REASONS = frozenset({"mac", "serial", "zigbee", "bluetooth"})
_HEX = re.compile(r"[^0-9A-F]")
_SUGGESTION_NOTE = "Same type · No references found"
_CONTROL_RANK = {
    "climate": 10,
    "cover": 11,
    "lock": 12,
    "vacuum": 13,
    "media_player": 14,
    "fan": 15,
    "humidifier": 16,
    "water_heater": 17,
    "valve": 18,
    "lawn_mower": 19,
    "siren": 20,
    "light": 30,
    "switch": 40,
    "remote": 50,
    "button": 51,
    "binary_sensor": 60,
    "sensor": 70,
    "device_tracker": 80,
    "camera": 81,
    "weather": 82,
}
_CONFIG_SWITCH_RE = re.compile(
    r"(?:^|[^a-z0-9])(?:leds?|auto[\s_-]*update|auto[\s_-]*off)(?:$|[^a-z0-9])",
    re.IGNORECASE,
)


class WhatIfError(ValueError):
    pass


def parse_flag(value, default: bool = False) -> bool:
    if value is None or value == "":
        return default
    if isinstance(value, bool):
        return value
    return str(value).strip().lower() in _TRUE


def parse_entity_map(raw) -> dict[str, str]:
    """Accept a dict or a comma-separated old=new list."""
    found: dict[str, str] = {}
    if raw is None or raw == "":
        return found
    if isinstance(raw, dict):
        items = raw.items()
    elif isinstance(raw, str):
        items = []
        for part in raw.split(","):
            if not part.strip():
                continue
            if "=" not in part:
                raise WhatIfError("Entity maps use old=new pairs")
            old, new = part.split("=", 1)
            items.append((old, new))
    else:
        raise WhatIfError("entity_map must be an object or old=new pairs")
    for old, new in items:
        source = _normalize_entity_id(old)
        target = _normalize_entity_id(new) if str(new or "").strip() else ""
        if source:
            found[source] = target
    return found


def parse_entity_list(raw) -> list[str]:
    if raw is None or raw == "":
        return []
    if isinstance(raw, str):
        parts = [item.strip() for item in re.split(r"[\s,]+", raw) if item.strip()]
    elif isinstance(raw, list):
        parts = [str(item).strip() for item in raw if str(item).strip()]
    else:
        raise WhatIfError("entities must be a list or a comma-separated string")
    found = []
    for item in parts:
        entity_id = _normalize_entity_id(item)
        if entity_id and entity_id not in found:
            found.append(entity_id)
    return found


def spec_from_mapping(data: dict | None) -> dict:
    payload = data or {}
    action = str(payload.get("action") or "").strip().lower()
    if action not in ACTIONS:
        raise WhatIfError("Action must be add, swap, or upgrade")
    keep_default = action == "upgrade"
    return {
        "action": action,
        "source": str(payload.get("source") or payload.get("id") or "").strip(),
        "target": str(payload.get("target") or "").strip(),
        "area": str(payload.get("area") or "").strip(),
        "name": str(payload.get("name") or "").strip(),
        "entities": parse_entity_list(payload.get("entities")),
        "entity_map": parse_entity_map(payload.get("entity_map") or payload.get("map")),
        "keep_ids": parse_flag(payload.get("keep_ids"), default=keep_default),
        "steps": parse_flag(payload.get("steps"), default=False),
    }


def list_whatif_hardware(conn: sqlite3.Connection, *, q: str = "", clusters: dict[str, list[str]] | None = None) -> dict:
    """Hardware the swap and upgrade pickers can choose.

    Grouped HA records are omitted. The physical device is listed once, and a
    search still matches a member name, integration, or area so the same
    hardware is not offered twice. Records that share a MAC, serial, or other
    hardware identity are listed once even before they are grouped. Child
    channels and via-device records of the same hardware fold into the parent.
    Disabled records are left out of the list, but a disabled part name still
    finds the parent hardware. Same names stay separate when they are
    different hardware.
    """
    needle = (q or "").strip().lower()
    clusters = clusters if clusters is not None else _same_hardware_clusters(conn)
    grouped = {
        row["ha_device_id"]
        for row in conn.execute("SELECT ha_device_id FROM physical_members")
    }
    found: list[dict] = []
    listed: set[str] = set()
    for node in conn.execute(
        "SELECT * FROM nodes WHERE kind = ? AND present = 1 ORDER BY name COLLATE NOCASE",
        (PHYSICAL_KIND,),
    ):
        member_ids = _cluster_members_for_physical(conn, node["node_id"], clusters)
        if _members_disabled(conn, member_ids):
            continue
        item = _hardware_choice(conn, node, member_ids=member_ids)
        listed.add(node["node_id"])
        if needle and needle not in item["search"]:
            continue
        found.append(item)
    for node in conn.execute(
        "SELECT * FROM nodes WHERE kind = 'device' AND present = 1 ORDER BY name COLLATE NOCASE"
    ):
        device_id = node["node_id"]
        if device_id in grouped or device_id in listed:
            continue
        if _part_parent_id(conn, device_id):
            continue
        canonical_id = _canonical_hardware_id(conn, device_id, clusters)
        if canonical_id != device_id or canonical_id in listed:
            continue
        member_ids = clusters.get(device_id) or [device_id]
        if any(physical_id_for(conn, member_id) for member_id in member_ids):
            continue
        if _members_disabled(conn, member_ids):
            continue
        canonical = conn.execute("SELECT * FROM nodes WHERE node_id = ?", (canonical_id,)).fetchone()
        if canonical is None:
            continue
        item = _hardware_choice(conn, canonical, member_ids=member_ids)
        if item.get("service"):
            continue
        listed.add(canonical_id)
        if needle and needle not in item["search"]:
            continue
        found.append(item)
    found.sort(key=lambda item: ((item.get("name") or "").lower(), item["node_id"]))
    for item in found:
        item.pop("search", None)
        item.pop("service", None)
    return {"devices": found, "total": len(found)}


def list_suggested_replacements(conn: sqlite3.Connection, source_id: str) -> dict | None:
    """Hardware that can stand in for the current device on swap or upgrade.

    A suggestion is the same type as the current hardware, has no references
    in Domino's impact data, and is already on the picker list. The current
    hardware itself is left out. This stays a read of the stored map.
    """
    source_id = (source_id or "").strip()
    if not source_id:
        raise WhatIfError("Choose the current hardware")
    clusters = _same_hardware_clusters(conn)
    source = _load_subject(conn, source_id, clusters=clusters)
    if source is None:
        return None
    source_type = _main_control_type(conn, source, clusters=clusters)
    found: list[dict] = []
    if source_type:
        for item in list_whatif_hardware(conn, clusters=clusters)["devices"]:
            if item["node_id"] == source["node_id"]:
                continue
            candidate = _load_subject(conn, item["node_id"], clusters=clusters)
            if candidate is None or candidate["node_id"] == source["node_id"]:
                continue
            if _main_control_type(conn, candidate, clusters=clusters) != source_type:
                continue
            if _has_impact_references(conn, candidate, clusters=clusters):
                continue
            found.append(item)
    return {
        "source": {
            "node_id": source["node_id"],
            "kind": source["kind"],
            "name": source["name"],
        },
        "main_type": source_type,
        "note": _SUGGESTION_NOTE,
        "devices": found,
        "total": len(found),
        "read_only": True,
    }


def simulate(conn: sqlite3.Connection, spec: dict) -> dict | None:
    """Run a read-only what-if. Returns None when a named source or target is missing."""
    action = spec["action"]
    if action == "add":
        return _simulate_add(conn, spec)
    return _simulate_replace(conn, spec)


def _simulate_replace(conn: sqlite3.Connection, spec: dict) -> dict | None:
    action = spec["action"]
    source_id = spec["source"]
    if not source_id:
        raise WhatIfError("Choose the device or entity to swap or upgrade")
    source = _load_subject(conn, source_id)
    if source is None:
        return None
    target = None
    if spec["target"]:
        target = _load_subject(conn, spec["target"], lift_hardware=True)
        if target is None:
            return None
        if target["node_id"] == source["node_id"]:
            raise WhatIfError("The replacement must be a different device or entity")
    source_entities = _entities_for_subject(conn, source)
    target_entities = _entities_for_subject(conn, target) if target else []
    hypothetical = [_hypothetical_entity(entity_id) for entity_id in spec["entities"]]
    if hypothetical and not target_entities:
        target_entities = hypothetical
    mapping = _build_mapping(
        source_entities,
        target_entities,
        overrides=spec["entity_map"],
        keep_ids=spec["keep_ids"] and action == "upgrade",
    )
    blast = _combined_impact(conn, source)
    remap = _remap_rows(conn, source_entities, mapping, keep_ids=spec["keep_ids"] and action == "upgrade")
    groups = _group_remap(remap)
    needs = [row for row in remap if row["needs_remap"]]
    survives = [row for row in remap if not row["needs_remap"]]
    summary = _replace_summary(action, source, target, mapping, needs, survives, spec["keep_ids"])
    payload = {
        "action": action,
        "simulation": True,
        "read_only": True,
        "summary": summary,
        "source": source,
        "target": target,
        "requested": source.get("requested") or source,
        "physical": source.get("physical"),
        "keep_ids": bool(spec["keep_ids"] and action == "upgrade"),
        "entities": {
            "source": source_entities,
            "target": target_entities,
            "mapping": mapping,
        },
        "affected": {
            "lost": (blast or {}).get("lost") or [],
            "direct": (blast or {}).get("direct") or [],
            "chain": (blast or {}).get("chain") or [],
            "links": (blast or {}).get("links") or [],
            "summary": (blast or {}).get("summary") or "",
        },
        "remap": remap,
        "remap_groups": groups,
        "needs_remap": needs,
        "survives": survives,
        "include": [],
        "notes": [
            "This is a simulation. Domino does not change Home Assistant.",
            "What breaks still shows the blast radius if the current device goes away.",
        ],
        "steps": None,
    }
    if spec["steps"]:
        payload["steps"] = _replacement_steps(payload)
    return payload


def _simulate_add(conn: sqlite3.Connection, spec: dict) -> dict | None:
    similar = None
    if spec["source"]:
        similar = _load_subject(conn, spec["source"])
        if similar is None:
            return None
    area = _load_area(conn, spec["area"]) if spec["area"] else None
    if spec["area"] and area is None:
        return None
    if area is None and similar is not None:
        area = _area_of(conn, similar)
    name = spec["name"] or (f"New {similar['name']}" if similar else "")
    if not name and not spec["entities"] and similar is None:
        raise WhatIfError("Name the new device, copy a similar one, or list its entities")
    if not name:
        name = "New device"
    new_entities = [_hypothetical_entity(entity_id) for entity_id in spec["entities"]]
    if not new_entities and similar is not None:
        new_entities = _copied_entities(conn, similar, name)
    include = _include_candidates(conn, new_entities, area, similar)
    remap = []
    for item in include:
        remap.append(
            {
                "node": item["node"],
                "rel": item.get("rel") or "",
                "rel_label": item.get("rel_label") or "Would need the new entity",
                "confidence": item.get("confidence") or "explicit",
                "confidence_label": item.get("confidence_label") or "Explicit",
                "where_found": item.get("where_found") or "",
                "detail": item.get("detail") or "",
                "old_entity": item.get("similar_entity"),
                "new_entity": item.get("new_entity"),
                "needs_remap": True,
                "reason": "Nothing points at the new entity yet. Add it here if this item should use the new device.",
            }
        )
    summary = _add_summary(name, area, new_entities, include)
    payload = {
        "action": "add",
        "simulation": True,
        "read_only": True,
        "summary": summary,
        "source": similar,
        "target": {
            "node_id": "",
            "kind": "device",
            "name": name,
            "domain": "",
            "platform": "",
            "state_summary": "",
            "present": False,
            "hypothetical": True,
        },
        "requested": similar,
        "physical": (similar or {}).get("physical"),
        "area": area,
        "keep_ids": False,
        "entities": {
            "source": _entities_for_subject(conn, similar) if similar else [],
            "target": new_entities,
            "mapping": [
                {
                    "from": None,
                    "to": entity,
                    "status": "new",
                    "reason": "This entity is not on the map yet.",
                }
                for entity in new_entities
            ],
        },
        "affected": {"lost": [], "direct": [], "chain": [], "links": [], "summary": ""},
        "remap": remap,
        "remap_groups": _group_remap(remap),
        "needs_remap": remap,
        "survives": [],
        "include": include,
        "notes": [
            "This is a simulation. Domino does not change Home Assistant.",
            "Adding a device does not rewrite automations. Existing items keep using the entities they already name.",
        ],
        "steps": None,
    }
    if spec["steps"]:
        payload["steps"] = _add_steps(payload)
    return payload


def _load_subject(
    conn: sqlite3.Connection,
    node_id: str,
    *,
    lift_hardware: bool = True,
    clusters: dict[str, list[str]] | None = None,
) -> dict | None:
    node = _node(conn, node_id)
    if node is None:
        return None
    if node["kind"] not in _SUBJECT_KINDS:
        raise WhatIfError("Choose a device, physical device, or entity")
    requested = _brief(node)
    root = node
    if lift_hardware:
        canonical = _root_hardware_id(conn, node_id, clusters=clusters)
        lifted = _node(conn, canonical) if canonical else None
        if lifted is not None:
            root = lifted
    physical_id = physical_id_for(conn, root["node_id"])
    physical = group_detail(conn, physical_id) if physical_id else None
    if lift_hardware and physical_id and root["kind"] in _HARDWARE_KINDS:
        grouped = _node(conn, physical_id)
        if grouped is not None:
            root = grouped
    brief = _brief(root)
    brief["requested"] = requested
    brief["physical"] = physical
    brief["area"] = _area_of(conn, brief)
    parent = parent_device(conn, root["node_id"] if root["kind"] not in _ENTITY_KINDS else node_id)
    if parent and root["kind"] in _ENTITY_KINDS:
        brief["device_name"] = parent.get("name") or ""
        brief["device_id"] = parent.get("node_id") or ""
    return brief


def _entities_for_subject(
    conn: sqlite3.Connection,
    subject: dict | None,
    clusters: dict[str, list[str]] | None = None,
) -> list[dict]:
    if not subject:
        return []
    if subject.get("hypothetical"):
        return []
    kind = subject["kind"]
    node_id = subject["node_id"]
    if kind in _ENTITY_KINDS:
        node = _node(conn, node_id)
        return [_entity_brief(conn, node)] if node else []
    device_ids: list[str] = []
    mapping = clusters if clusters is not None else _same_hardware_clusters(conn)
    if kind == PHYSICAL_KIND:
        device_ids = _cluster_members_for_physical(conn, node_id, mapping)
    elif kind == "device":
        physical_id = physical_id_for(conn, node_id)
        if physical_id:
            device_ids = _cluster_members_for_physical(conn, physical_id, mapping)
        else:
            device_ids = _cluster_members(conn, node_id, mapping)
    found = []
    seen = set()
    hardware_ids = []
    for device_id in device_ids:
        hardware_ids.append(device_id)
        hardware_ids.extend(_part_ids(conn, device_id))
    for device_id in hardware_ids:
        for row in conn.execute(
            "SELECT src FROM edges WHERE dst = ? AND rel = 'belongs_to_device' ORDER BY src",
            (device_id,),
        ):
            entity = _node(conn, row["src"])
            if entity is None or entity["node_id"] in seen:
                continue
            seen.add(entity["node_id"])
            found.append(_entity_brief(conn, entity))
    found.sort(key=lambda item: ((item.get("domain") or ""), (item.get("name") or "").lower()))
    return found


def _build_mapping(
    source_entities: list[dict],
    target_entities: list[dict],
    *,
    overrides: dict[str, str],
    keep_ids: bool,
) -> list[dict]:
    target_by_id = {item["node_id"]: item for item in target_entities}
    unused = {item["node_id"] for item in target_entities}
    mapping = []
    claimed_sources = set()

    def take(source: dict, target: dict | None, status: str, reason: str) -> None:
        claimed_sources.add(source["node_id"])
        if target is not None:
            unused.discard(target["node_id"])
        mapping.append({"from": source, "to": target, "status": status, "reason": reason})

    for source in source_entities:
        override = overrides.get(source["node_id"]) or overrides.get(_bare_entity(source["node_id"]))
        if override:
            target = target_by_id.get(override) or _hypothetical_entity(override)
            take(source, target, "mapped", "Mapped by hand.")
    if keep_ids:
        for source in source_entities:
            if source["node_id"] in claimed_sources:
                continue
            target = target_by_id.get(source["node_id"])
            if target is not None:
                take(source, target, "keep", "The replacement already has this entity id.")
            elif not target_entities:
                take(
                    source,
                    source,
                    "keep",
                    "Upgrade keeps this entity id unless Home Assistant assigns a new one.",
                )
    for source in source_entities:
        if source["node_id"] in claimed_sources:
            continue
        match = _best_target(source, [target_by_id[item] for item in unused if item in target_by_id])
        if match is not None:
            take(source, match, "mapped", _map_reason(source, match))
    for source in source_entities:
        if source["node_id"] in claimed_sources:
            continue
        take(source, None, "unmapped", "No matching entity on the replacement. Remap or retire references to this id.")
    for target_id in sorted(unused):
        target = target_by_id[target_id]
        mapping.append(
            {
                "from": None,
                "to": target,
                "status": "new",
                "reason": "The replacement has this entity, and nothing on the old device maps to it.",
            }
        )
    mapping.sort(key=_mapping_sort)
    return mapping


def _best_target(source: dict, candidates: list[dict]) -> dict | None:
    if not candidates:
        return None
    source_key = _match_key(source)
    exact = [item for item in candidates if _match_key(item) == source_key and source_key[1]]
    if len(exact) == 1:
        return exact[0]
    domain_only = [item for item in candidates if item.get("domain") == source.get("domain")]
    if len(domain_only) == 1:
        return domain_only[0]
    same_object = [
        item
        for item in candidates
        if _object_id(item["node_id"]) == _object_id(source["node_id"])
    ]
    if len(same_object) == 1:
        return same_object[0]
    return None


def _map_reason(source: dict, target: dict) -> str:
    if _match_key(source) == _match_key(target) and _match_key(source)[1]:
        return "Same domain and device class."
    if source.get("domain") == target.get("domain"):
        return "Same domain, and it is the only remaining match."
    return "Closest remaining entity on the replacement."


def _remap_rows(
    conn: sqlite3.Connection,
    source_entities: list[dict],
    mapping: list[dict],
    *,
    keep_ids: bool,
) -> list[dict]:
    mapped = {}
    for item in mapping:
        source = item.get("from")
        if source:
            mapped[source["node_id"]] = item
    rows = []
    seen = set()
    for entity in source_entities:
        plan = mapped.get(entity["node_id"]) or {}
        target = plan.get("to")
        status = plan.get("status") or "unmapped"
        same_id = bool(target and target.get("node_id") == entity["node_id"])
        survives = keep_ids and (status == "keep" or same_id)
        for dep in _dependers(conn, entity["node_id"]):
            key = (dep["node"]["node_id"], entity["node_id"], dep["rel"])
            if key in seen:
                continue
            seen.add(key)
            needs = not survives
            if survives:
                reason = "This reference can stay if the entity id is kept."
            elif target:
                reason = f"Change {_bare_entity(entity['node_id'])} to {_bare_entity(target['node_id'])}."
            else:
                reason = f"{_bare_entity(entity['node_id'])} has no replacement entity. Update or remove this reference."
            rows.append(
                {
                    "node": dep["node"],
                    "rel": dep["rel"],
                    "rel_label": dep["rel_label"],
                    "confidence": dep["confidence"],
                    "confidence_label": dep["confidence_label"],
                    "where_found": dep["where_found"],
                    "detail": dep["detail"],
                    "old_entity": entity,
                    "new_entity": target,
                    "needs_remap": needs,
                    "reason": reason,
                }
            )
    rows.sort(
        key=lambda item: (
            0 if item["needs_remap"] else 1,
            _kind_rank(item["node"]["kind"]),
            (item["node"]["name"] or "").lower(),
            (item["old_entity"] or {}).get("name") or "",
        )
    )
    return rows


def _dependers(conn: sqlite3.Connection, entity_id: str) -> list[dict]:
    found = []
    for row in conn.execute(
        """
        SELECT depender, rel, confidence, where_found, detail
        FROM depends
        WHERE dependency = ? AND rel != 'navigates_to'
        """,
        (entity_id,),
    ):
        node = _node(conn, row["depender"])
        if node is None or node["kind"] == "dynamic":
            continue
        confidence = row["confidence"] or "explicit"
        brief = _brief(node)
        parent = parent_device(conn, node["node_id"])
        if parent and brief["kind"] in _ENTITY_KINDS:
            brief["device_name"] = parent.get("name") or ""
            brief["device_id"] = parent.get("node_id") or ""
        found.append(
            {
                "node": brief,
                "rel": row["rel"],
                "rel_label": rel_label(row["rel"]),
                "confidence": confidence,
                "confidence_label": CONFIDENCE_LABELS.get(confidence, confidence),
                "where_found": row["where_found"] or "",
                "detail": row["detail"] or "",
            }
        )
    return found


def _include_candidates(
    conn: sqlite3.Connection,
    new_entities: list[dict],
    area: dict | None,
    similar: dict | None,
) -> list[dict]:
    similar_entities = _entities_for_subject(conn, similar) if similar else []
    if not similar_entities and area is not None:
        similar_entities = _entities_in_area(conn, area["node_id"], {item.get("domain") for item in new_entities})
    if not similar_entities:
        domains = {item.get("domain") for item in new_entities if item.get("domain")}
        similar_entities = _entities_with_domains(conn, domains)
    new_by_domain: dict[str, list[dict]] = defaultdict(list)
    for entity in new_entities:
        new_by_domain[entity.get("domain") or ""].append(entity)
    found = []
    seen = set()
    for entity in similar_entities:
        replacement = (new_by_domain.get(entity.get("domain") or "") or [None])[0]
        for dep in _dependers(conn, entity["node_id"]):
            key = (dep["node"]["node_id"], entity["node_id"])
            if key in seen:
                continue
            seen.add(key)
            item = dict(dep)
            item["similar_entity"] = entity
            item["new_entity"] = replacement
            item["detail"] = item.get("detail") or f"Uses {_bare_entity(entity['node_id'])}"
            found.append(item)
    found.sort(key=lambda item: (_kind_rank(item["node"]["kind"]), (item["node"]["name"] or "").lower()))
    return found


def _replacement_steps(payload: dict) -> list[dict]:
    source = payload["source"]
    physical = payload.get("physical")
    hardware = (physical or {}).get("name") or source["name"]
    members = (physical or {}).get("members") or []
    entities = payload["entities"]["source"]
    needs = payload["needs_remap"]
    survives = payload["survives"]
    action = payload["action"]
    verb = "upgrade" if action == "upgrade" else "replace"
    steps = [
        {
            "n": 1,
            "title": f"Record the current entity ids on {hardware}",
            "detail": (
                "Write these ids down before Home Assistant changes them. "
                + (
                    f"This physical device has {len(members)} HA device records."
                    if members
                    else "This is one HA device record."
                )
            ),
            "items": [_step_entity(entity) for entity in entities],
        },
        {
            "n": 2,
            "title": f"Add the new hardware in Home Assistant, then {verb} {hardware}",
            "detail": "Leave the old device in place until the new entities exist, unless you plan to reuse the old entity ids.",
            "items": [_step_member(member) for member in members] or [_step_node(source)],
        },
    ]
    if payload.get("keep_ids"):
        steps.append(
            {
                "n": 3,
                "title": "Keep the old entity ids if automations should stay unchanged",
                "detail": (
                    "Remove or disable the old device first so the ids are free, then rename each new entity "
                    "to the id it replaces. Skip this when the new hardware should keep its own ids."
                ),
                "items": [
                    {
                        "name": _bare_entity((item.get("from") or {}).get("node_id") or ""),
                        "detail": (item.get("to") or {}).get("name") or "Keep this id",
                    }
                    for item in payload["entities"]["mapping"]
                    if item.get("from")
                ],
            }
        )
        next_n = 4
    else:
        next_n = 3
    steps.append(
        {
            "n": next_n,
            "title": "Remap everything that still points at the old entities",
            "detail": (
                "These automations, scripts, scenes, dashboards and other references still name the old ids."
                if needs
                else "Nothing recorded currently points at the old entities."
            ),
            "items": [_step_remap(row) for row in needs],
        }
    )
    if survives:
        steps.append(
            {
                "n": next_n + 1,
                "title": "References that survive if the entity ids stay the same",
                "detail": "Check these after the rename. They do not need an edit when the old ids are kept.",
                "items": [_step_remap(row) for row in survives],
            }
        )
        next_n += 1
    steps.append(
        {
            "n": next_n + 1,
            "title": f"Remove the old {hardware} from Home Assistant",
            "detail": "Delete each old HA device record for this hardware after the remaps are done.",
            "items": [_step_member(member) for member in members] or [_step_node(source)],
        }
    )
    steps.append(
        {
            "n": next_n + 2,
            "title": "Refresh Domino and confirm nothing still points at a missing entity",
            "detail": "The map is a snapshot. Refresh after the Home Assistant edits, then open What breaks on the new device.",
            "items": [],
        }
    )
    return steps


def _add_steps(payload: dict) -> list[dict]:
    name = (payload.get("target") or {}).get("name") or "the new device"
    area = payload.get("area")
    include = payload.get("include") or []
    entities = payload["entities"]["target"]
    steps = [
        {
            "n": 1,
            "title": f"Add {name} in Home Assistant",
            "detail": (
                f"Put it in {area['name']}."
                if area
                else "Assign an area after the device appears so dashboards and automations can find it."
            ),
            "items": [],
        },
        {
            "n": 2,
            "title": "Note the entity ids Home Assistant assigns",
            "detail": "The ids below are the ones this simulation used. Rename them in Home Assistant if you need different ids.",
            "items": [_step_entity(entity) for entity in entities],
        },
        {
            "n": 3,
            "title": "Add the new entities wherever the similar device is already used",
            "detail": (
                "These items currently use a similar entity. They will not pick up the new device on their own."
                if include
                else "Nothing recorded uses a similar entity yet."
            ),
            "items": [_step_remap(row) for row in payload.get("remap") or []],
        },
        {
            "n": 4,
            "title": "Refresh Domino",
            "detail": "After the device is in Home Assistant, refresh the map and open the new device.",
            "items": [],
        },
    ]
    return steps


def _replace_summary(action, source, target, mapping, needs, survives, keep_ids) -> str:
    verb = "Upgrading" if action == "upgrade" else "Swapping"
    subject = source["name"]
    dest = f" to {target['name']}" if target else ""
    current = sum(1 for item in mapping if item.get("from"))
    mapped = sum(1 for item in mapping if item.get("from") and item.get("to") and item["status"] != "new")
    unmapped = sum(1 for item in mapping if item.get("from") and not item.get("to"))
    sentences = []
    if mapped:
        sentences.append(
            f"{verb} {subject}{dest} would touch {mapped} mapped entit{'y' if mapped == 1 else 'ies'}."
        )
    else:
        sentences.append(
            f"{verb} {subject}{dest} would replace {current} current entit{'y' if current == 1 else 'ies'}."
        )
    if unmapped:
        sentences.append(f"{unmapped} old entit{'y has' if unmapped == 1 else 'ies have'} no match.")
    if needs:
        sentences.append(f"{len(needs)} reference{'s' if len(needs) != 1 else ''} still need remapping.")
    elif keep_ids and action == "upgrade":
        sentences.append("Recorded references can stay if the entity ids are kept.")
    else:
        sentences.append("Nothing recorded currently points at the old entities.")
    if survives and not (keep_ids and action == "upgrade" and not needs):
        sentences.append(
            f"{len(survives)} reference{'s' if len(survives) != 1 else ''} survive if the ids stay."
        )
    return " ".join(sentences)


def _add_summary(name, area, entities, include) -> str:
    where = f" in {area['name']}" if area else ""
    entity_bit = f"{len(entities)} entit{'y' if len(entities) == 1 else 'ies'}" if entities else "no entities yet"
    if include:
        return (
            f"Adding {name}{where} would introduce {entity_bit}. "
            f"{len(include)} existing reference{'s' if len(include) != 1 else ''} use a similar entity and would need the new ids if they should include it."
        )
    return f"Adding {name}{where} would introduce {entity_bit}. Nothing recorded currently uses a similar entity."


def _group_remap(rows: list[dict]) -> dict[str, list[dict]]:
    groups: dict[str, list[dict]] = {kind: [] for kind in _REMAP_KINDS}
    extra: dict[str, list[dict]] = defaultdict(list)
    for row in rows:
        kind = (row.get("node") or {}).get("kind") or "entity"
        if kind in groups:
            groups[kind].append(row)
        else:
            extra[kind].append(row)
    payload = {kind: items for kind, items in groups.items() if items}
    payload.update({kind: items for kind, items in extra.items() if items})
    return payload


def _copied_entities(conn: sqlite3.Connection, similar: dict, name: str) -> list[dict]:
    slug = _slug(name) or "new_device"
    copied = []
    used = set()
    for entity in _entities_for_subject(conn, similar):
        domain = entity.get("domain") or "sensor"
        object_id = _object_id(entity["node_id"])
        suffix = object_id
        if object_id.startswith(slug):
            candidate = object_id
        else:
            candidate = f"{slug}_{object_id}" if object_id else slug
        entity_id = f"entity:{domain}.{candidate}"
        n = 2
        while entity_id in used:
            entity_id = f"entity:{domain}.{candidate}_{n}"
            n += 1
        used.add(entity_id)
        copied.append(
            {
                "node_id": entity_id,
                "kind": entity.get("kind") or "entity",
                "name": entity.get("name") or candidate,
                "domain": domain,
                "platform": "",
                "state_summary": "",
                "present": False,
                "device_class": entity.get("device_class") or "",
                "hypothetical": True,
                "entity_id": f"{domain}.{candidate}",
            }
        )
    return copied


def _hypothetical_entity(entity_id: str) -> dict:
    node_id = _normalize_entity_id(entity_id)
    bare = _bare_entity(node_id)
    domain = bare.split(".", 1)[0] if "." in bare else ""
    return {
        "node_id": node_id,
        "kind": "entity",
        "name": bare,
        "domain": domain,
        "platform": "",
        "state_summary": "",
        "present": False,
        "device_class": "",
        "hypothetical": True,
        "entity_id": bare,
    }


def _entities_in_area(conn, area_id: str, domains: set[str | None]) -> list[dict]:
    wanted = {item for item in domains if item}
    found = []
    for row in conn.execute("SELECT src FROM edges WHERE dst = ? AND rel = 'in_area'", (area_id,)):
        node = _node(conn, row["src"])
        if node is None:
            continue
        if node["kind"] in _ENTITY_KINDS and (not wanted or node["domain"] in wanted):
            found.append(_entity_brief(conn, node))
        elif node["kind"] == "device":
            for entity in _entities_for_subject(conn, _brief(node)):
                if not wanted or entity.get("domain") in wanted:
                    found.append(entity)
    return found


def _entities_with_domains(conn, domains: set[str]) -> list[dict]:
    if not domains:
        return []
    found = []
    placeholders = ",".join("?" for _ in domains)
    for row in conn.execute(
        f"SELECT * FROM nodes WHERE present = 1 AND kind IN ('entity', 'helper') AND domain IN ({placeholders})",
        tuple(domains),
    ):
        found.append(_entity_brief(conn, _decode(row)))
    return found


def _load_area(conn, area_id: str) -> dict | None:
    if not area_id:
        return None
    node_id = area_id if area_id.startswith("area:") else f"area:{area_id}"
    node = _node(conn, node_id)
    if node is None or node["kind"] != "area":
        return None
    return _brief(node)


def _area_of(conn, subject: dict | None) -> dict | None:
    if not subject:
        return None
    node_id = subject["node_id"]
    row = conn.execute(
        "SELECT dst FROM edges WHERE src = ? AND rel = 'in_area' LIMIT 1",
        (node_id,),
    ).fetchone()
    if row:
        return _load_area(conn, row["dst"])
    if subject["kind"] in _ENTITY_KINDS:
        parent = parent_device(conn, node_id)
        if parent:
            return _area_of(conn, {"node_id": parent.get("ha_device_id") or parent["node_id"], "kind": "device"})
    if subject["kind"] == PHYSICAL_KIND:
        for member_id in members_of(conn, node_id):
            area = _area_of(conn, {"node_id": member_id, "kind": "device"})
            if area:
                return area
    return None


def _entity_brief(conn, node: dict) -> dict:
    brief = _brief(node)
    attrs = node.get("attrs") or {}
    brief["device_class"] = attrs.get("device_class") or ""
    brief["entity_id"] = attrs.get("entity_id") or _bare_entity(node["node_id"])
    parent = parent_device(conn, node["node_id"])
    if parent:
        brief["device_name"] = parent.get("name") or ""
        brief["device_id"] = parent.get("node_id") or ""
        if parent.get("ha_device_name"):
            brief["ha_device_name"] = parent["ha_device_name"]
    return brief


def _node(conn, node_id: str) -> dict | None:
    row = conn.execute("SELECT * FROM nodes WHERE node_id = ?", (node_id,)).fetchone()
    return _decode(row) if row else None


def _decode(row) -> dict:
    return {
        "node_id": row["node_id"],
        "kind": row["kind"],
        "name": present_name(row["kind"], row["name"] or row["node_id"], row["domain"]),
        "domain": row["domain"],
        "platform": row["platform"],
        "state_summary": row["state_summary"],
        "present": bool(row["present"]),
        "attrs": json.loads(row["attrs_json"] or "{}"),
    }


def _brief(node: dict) -> dict:
    return {
        "node_id": node["node_id"],
        "kind": node["kind"],
        "name": node["name"],
        "domain": node.get("domain"),
        "platform": node.get("platform"),
        "state_summary": node.get("state_summary"),
        "present": node.get("present", True),
    }


def _normalize_entity_id(value) -> str:
    text = str(value or "").strip()
    if not text:
        return ""
    if text.startswith("entity:"):
        return text
    if "." in text and not text.startswith("device:") and not text.startswith("physical:"):
        return f"entity:{text}"
    return text


def _bare_entity(node_id: str) -> str:
    text = str(node_id or "")
    return text.split(":", 1)[-1] if text else ""


def _object_id(node_id: str) -> str:
    bare = _bare_entity(node_id)
    return bare.split(".", 1)[-1] if "." in bare else bare


def _match_key(entity: dict) -> tuple[str, str]:
    return (entity.get("domain") or "", entity.get("device_class") or "")


def _slug(name: str) -> str:
    return _SLUG.sub("_", (name or "").strip().lower()).strip("_")


def _kind_rank(kind: str) -> int:
    try:
        return _REMAP_KINDS.index(kind)
    except ValueError:
        return len(_REMAP_KINDS)


def _mapping_sort(item: dict):
    source = item.get("from") or {}
    target = item.get("to") or {}
    return (
        0 if item.get("from") else 1,
        source.get("domain") or target.get("domain") or "",
        (source.get("name") or target.get("name") or "").lower(),
    )


def _step_entity(entity: dict) -> dict:
    return {
        "name": entity.get("entity_id") or _bare_entity(entity.get("node_id") or ""),
        "detail": entity.get("name") or "",
        "node_id": entity.get("node_id") or "",
    }


def _step_member(member: dict) -> dict:
    return {"name": member.get("name") or member.get("node_id"), "detail": "HA device record", "node_id": member.get("node_id")}


def _step_node(node: dict) -> dict:
    return {"name": node.get("name") or node.get("node_id"), "detail": node.get("kind") or "", "node_id": node.get("node_id")}


def _hardware_choice(conn: sqlite3.Connection, node, *, member_ids: list[str] | None = None) -> dict:
    attrs = json.loads(node["attrs_json"] or "{}")
    name = present_name(node["kind"], node["name"] or node["node_id"], node["domain"])
    grouped = node["kind"] == PHYSICAL_KIND or (member_ids is not None and len(member_ids) > 1)
    if member_ids is None:
        member_ids = members_of(conn, node["node_id"]) if node["kind"] == PHYSICAL_KIND else [node["node_id"]]
    integrations = []
    areas = []
    manufacturers = []
    models = []
    child_names = []
    entity_names = []
    member_names = []
    identifier_values = []
    for device_id in member_ids:
        member = _node(conn, device_id)
        if member is None:
            continue
        member_names.append(member["name"])
        member_attrs = member.get("attrs") or {}
        identifier_values.extend(_identifier_values(member_attrs))
        area = _area_name(conn, member_attrs)
        if area and area not in areas:
            areas.append(area)
        if member_attrs.get("manufacturer"):
            manufacturers.append(str(member_attrs["manufacturer"]))
        if member_attrs.get("model"):
            models.append(str(member_attrs["model"]))
        for integration in _integration_names(conn, device_id):
            if integration not in integrations:
                integrations.append(integration)
        for child_id in _part_ids(conn, device_id):
            child = _node(conn, child_id)
            if child:
                child_names.append(child["name"])
            entity_names.extend(_entity_names(conn, child_id))
        for child_id in _disabled_part_ids(conn, device_id):
            child = _node(conn, child_id)
            if child and child["name"] not in child_names:
                child_names.append(child["name"])
        entity_names.extend(_entity_names(conn, device_id))
    if not grouped:
        area = _area_name(conn, attrs)
        if area and area not in areas:
            areas.append(area)
        if attrs.get("manufacturer"):
            manufacturers.append(str(attrs["manufacturer"]))
        if attrs.get("model"):
            models.append(str(attrs["model"]))
        for integration in _integration_names(conn, node["node_id"]):
            if integration not in integrations:
                integrations.append(integration)
    integration = format_integration_list(", ".join(integrations))
    service = False if grouped else is_service_device(
        attrs,
        name=name,
        integration=integration,
    )
    search = " ".join(
        [
            name,
            node["node_id"],
            " ".join(member_names),
            " ".join(child_names),
            " ".join(entity_names),
            " ".join(integrations),
            " ".join(areas),
            " ".join(manufacturers),
            " ".join(models),
            " ".join(identifier_values),
        ]
    ).lower()
    return {
        "node_id": node["node_id"],
        "kind": node["kind"],
        "name": name,
        "integration": integration,
        "area": "; ".join(areas),
        "manufacturer": manufacturers[0] if manufacturers else "",
        "model": models[0] if models else "",
        "manufacturer_model": manufacturer_model(
            manufacturers[0] if manufacturers else "",
            models[0] if models else "",
        ),
        "member_count": len(member_ids) if grouped else 1,
        "member_names": member_names if grouped else [],
        "search": search,
        "service": service,
    }


def _root_hardware_id(
    conn: sqlite3.Connection,
    node_id: str,
    clusters: dict[str, list[str]] | None = None,
) -> str:
    node = _node(conn, node_id)
    if node is None:
        return node_id
    current = node_id
    if node["kind"] in _ENTITY_KINDS:
        row = conn.execute(
            "SELECT dst FROM edges WHERE src = ? AND rel = 'belongs_to_device' LIMIT 1",
            (node_id,),
        ).fetchone()
        if row is None:
            return node_id
        current = row["dst"]
    seen = set()
    while current and current not in seen:
        seen.add(current)
        parent = _part_parent_id(conn, current)
        if not parent:
            break
        current = parent
    return _canonical_hardware_id(conn, current, clusters)


def _part_parent_id(conn: sqlite3.Connection, device_id: str) -> str:
    parent = _child_parent_id(conn, device_id)
    if parent:
        return parent
    via = _via_parent_id(conn, device_id)
    if via and _is_via_part(conn, device_id, via):
        return via
    return ""


def _via_parent_id(conn: sqlite3.Connection, device_id: str) -> str:
    row = conn.execute(
        "SELECT dst FROM edges WHERE src = ? AND rel = 'via_device' LIMIT 1",
        (device_id,),
    ).fetchone()
    if row is None:
        return ""
    parent = _node(conn, row["dst"])
    return row["dst"] if parent is not None else ""


def _is_via_part(conn: sqlite3.Connection, child_id: str, parent_id: str) -> bool:
    """True when a via_device record is a part of the parent, not separate hardware."""
    child = _node(conn, child_id)
    parent = _node(conn, parent_id)
    if child is None or parent is None:
        return False
    child_hw = _hardware_identity(child.get("attrs") or {})
    parent_hw = _hardware_identity(parent.get("attrs") or {})
    if child_hw and parent_hw and child_hw & parent_hw:
        return True
    child_serial = str((child.get("attrs") or {}).get("serial_number") or "").strip().upper()
    parent_serial = str((parent.get("attrs") or {}).get("serial_number") or "").strip().upper()
    if child_serial and parent_serial and child_serial != parent_serial:
        return False
    if child_serial and parent_serial and child_serial == parent_serial:
        return True
    if _nearby_hardware_mac(child, parent) or _child_mentions_parent_hardware(child, parent):
        return True
    if _same_product(child, parent):
        return True
    child_name = (child.get("name") or "").casefold()
    parent_name = (parent.get("name") or "").casefold()
    if parent_name and parent_name in child_name and child_name != parent_name:
        if not child_hw or child_hw <= parent_hw:
            return True
    if child_hw:
        return False
    child_model = str((child.get("attrs") or {}).get("model") or "").strip().casefold()
    parent_model = str((parent.get("attrs") or {}).get("model") or "").strip().casefold()
    if not child_model or (parent_model and child_model == parent_model):
        return True
    return any(
        token in child_name
        for token in ("internal relay", "sound sensor", "light sensor")
    )


def _hardware_identity(attrs: dict) -> set[tuple[str, str]]:
    return {key for key in hardware_keys(attrs) if key[0] != "identifier"}


def _members_disabled(conn: sqlite3.Connection, member_ids: list[str]) -> bool:
    members = []
    for member_id in member_ids:
        member = _node(conn, member_id)
        if member is not None:
            members.append(member)
    return bool(members) and all(is_disabled_record(member) for member in members)


def _same_product(child: dict, parent: dict) -> bool:
    child_attrs = child.get("attrs") or {}
    parent_attrs = parent.get("attrs") or {}
    child_model = str(child_attrs.get("model") or "").strip().casefold()
    parent_model = str(parent_attrs.get("model") or "").strip().casefold()
    child_make = str(child_attrs.get("manufacturer") or "").strip().casefold()
    parent_make = str(parent_attrs.get("manufacturer") or "").strip().casefold()
    return bool(child_model and parent_model and child_model == parent_model and child_make and parent_make and child_make == parent_make)


def _node_macs(node: dict) -> list[str]:
    attrs = node.get("attrs") or {}
    found = []
    for mac in attrs.get("macs") or ([] if not attrs.get("mac") else [attrs.get("mac")]):
        normalized = normalize_mac(str(mac))
        if normalized and normalized not in found:
            found.append(normalized)
    return found


def _nearby_hardware_mac(child: dict, parent: dict) -> bool:
    for left in _node_macs(child):
        for right in _node_macs(parent):
            if left == right:
                return True
            if len(left) == 17 and len(right) == 17 and left[:14] == right[:14]:
                try:
                    delta = abs(int(left[15:], 16) - int(right[15:], 16))
                except ValueError:
                    continue
                if 1 <= delta <= 3:
                    return True
    return False


def _child_mentions_parent_hardware(child: dict, parent: dict) -> bool:
    attrs = child.get("attrs") or {}
    bits = [child.get("name") or "", str(attrs.get("serial_number") or "")]
    bits.extend(_node_macs(child))
    for pair in attrs.get("identifiers") or []:
        if isinstance(pair, (list, tuple)):
            bits.extend(str(item) for item in pair)
        else:
            bits.append(str(pair))
    blob = _HEX.sub("", " ".join(bits).upper())
    for mac in _node_macs(parent):
        hexes = mac.replace(":", "")
        if hexes and hexes in blob:
            return True
    return False


def _identifier_values(attrs: dict) -> list[str]:
    found = []
    for pair in attrs.get("identifiers") or []:
        if not isinstance(pair, (list, tuple)) or len(pair) != 2:
            continue
        value = str(pair[1]).strip()
        if _specific_identifier(value):
            found.append(value.casefold())
    return found


def _specific_identifier(value: str) -> bool:
    text = (value or "").strip()
    return len(text) >= 8 and any(char.isdigit() for char in text)


def _serials_conflict(conn: sqlite3.Connection, device_ids: list[str]) -> bool:
    serials = set()
    for device_id in device_ids:
        node = _node(conn, device_id)
        serial = str(((node or {}).get("attrs") or {}).get("serial_number") or "").strip().upper()
        if serial:
            serials.add(serial)
    return len(serials) > 1


def _record_text(node: dict) -> str:
    attrs = node.get("attrs") or {}
    bits = [node.get("name") or "", str(attrs.get("serial_number") or "")]
    for pair in attrs.get("identifiers") or []:
        if isinstance(pair, (list, tuple)):
            bits.extend(str(item) for item in pair)
        else:
            bits.append(str(pair))
    return " ".join(bits).upper()


def _text_mentions_mac(text: str, node: dict, *, allow_suffix: bool) -> bool:
    blob = text.upper()
    compact = _HEX.sub("", blob)
    for mac in _node_macs(node):
        hexes = mac.replace(":", "")
        if hexes and hexes in compact:
            return True
        if allow_suffix and len(hexes) >= 6:
            suffix = hexes[-6:]
            if re.search(rf"(?<![0-9A-F]){suffix}(?![0-9A-F])", blob):
                return True
    return False


def _normalized_name(value: str) -> str:
    text = (value or "").casefold().replace('"', " ").replace("'", " ")
    text = re.sub(r"[^a-z0-9]+", " ", text)
    return " ".join(text.split())


def _names_compatible(left: str, right: str) -> bool:
    first = _normalized_name(left)
    second = _normalized_name(right)
    if not first or not second:
        return False
    if first == second:
        return True
    shorter, longer = (first, second) if len(first) <= len(second) else (second, first)
    return len(shorter) >= 6 and shorter in longer


def _manufacturer_key(value: str) -> str:
    text = re.sub(r"[^a-z0-9]+", " ", (value or "").casefold()).strip()
    text = " ".join(text.split())
    for suffix in (" electronics", " inc", " llc", " ltd"):
        if text.endswith(suffix):
            text = text[: -len(suffix)].strip()
    return text


def _manufacturers_compatible(left: str, right: str, *, allow_missing: bool = False) -> bool:
    first = _manufacturer_key(left)
    second = _manufacturer_key(right)
    if not first or not second:
        return allow_missing
    return first == second


def _areas_compatible(left: str, right: str) -> bool:
    if not left or not right:
        return True
    return left == right


def _specific_model(value: str) -> bool:
    text = (value or "").strip()
    return len(text) >= 8 and any(char.isdigit() for char in text)


def _models_allow_name_join(model: str, other_model: str, other: dict) -> bool:
    if not model or not other_model or model.casefold() == other_model.casefold():
        return True
    return bool(_node_macs(other))


def _cluster_has_enabled(nodes: dict, find, root: str) -> bool:
    for node_id, node in nodes.items():
        if node is None or find(node_id) != root:
            continue
        if not is_disabled_record(node):
            return True
    return False


def _union_unidentified_records(conn, nodes: dict, find, union) -> None:
    """Join a record that has no MAC to the one hardware cluster it matches."""
    for node_id, node in nodes.items():
        if node is None or _node_macs(node) or _part_parent_id(conn, node_id):
            continue
        attrs = node.get("attrs") or {}
        manufacturer = str(attrs.get("manufacturer") or "")
        model = str(attrs.get("model") or "").strip()
        area = str(attrs.get("area_id") or "").strip()
        name_candidates = set()
        model_candidates = set()
        for other_id, other in nodes.items():
            if other is None or other_id == node_id or find(other_id) == find(node_id):
                continue
            if _part_parent_id(conn, other_id):
                continue
            other_attrs = other.get("attrs") or {}
            other_manufacturer = str(other_attrs.get("manufacturer") or "")
            other_area = str(other_attrs.get("area_id") or "").strip()
            other_model = str(other_attrs.get("model") or "").strip()
            if not _areas_compatible(area, other_area):
                continue
            if (
                _manufacturers_compatible(manufacturer, other_manufacturer)
                and _names_compatible(node.get("name") or "", other.get("name") or "")
                and _models_allow_name_join(model, other_model, other)
            ):
                name_candidates.add(find(other_id))
            if (
                _specific_model(model)
                and model.casefold() == other_model.casefold()
                and _node_macs(other)
                and _manufacturers_compatible(manufacturer, other_manufacturer, allow_missing=True)
            ):
                model_candidates.add(find(other_id))
        enabled_names = {
            candidate
            for candidate in name_candidates
            if _cluster_has_enabled(nodes, find, candidate)
        }
        if enabled_names:
            name_candidates = enabled_names
        cluster_has_mac = any(
            _node_macs(other)
            for other_id, other in nodes.items()
            if other is not None and find(other_id) == find(node_id)
        )
        if len(name_candidates) == 1:
            union(node_id, next(iter(name_candidates)))
        elif not name_candidates and not cluster_has_mac and len(model_candidates) == 1:
            union(node_id, next(iter(model_candidates)))


def _dismissed_pairs(conn: sqlite3.Connection) -> set[frozenset[str]]:
    pairs: set[frozenset[str]] = set()
    for row in conn.execute("SELECT device_ids_json FROM physical_suggestions WHERE status = 'dismissed'"):
        ids = [item for item in json.loads(row["device_ids_json"] or "[]") if item]
        for index, left in enumerate(ids):
            for right in ids[index + 1 :]:
                pairs.add(frozenset((left, right)))
    return pairs


def _same_hardware_clusters(conn: sqlite3.Connection) -> dict[str, list[str]]:
    devices = [
        row["node_id"]
        for row in conn.execute("SELECT node_id FROM nodes WHERE kind = 'device' AND present = 1")
    ]
    parent = {node_id: node_id for node_id in devices}

    def find(item: str) -> str:
        while parent[item] != item:
            parent[item] = parent[parent[item]]
            item = parent[item]
        return item

    def union(left: str, right: str) -> None:
        if left not in parent or right not in parent:
            return
        root_left, root_right = find(left), find(right)
        if root_left != root_right:
            parent[root_right] = root_left

    grouped: dict[str, list[str]] = defaultdict(list)
    for row in conn.execute("SELECT ha_device_id, physical_id FROM physical_members"):
        if row["ha_device_id"] in parent:
            grouped[row["physical_id"]].append(row["ha_device_id"])
    for members in grouped.values():
        for other in members[1:]:
            union(members[0], other)

    dismissed = _dismissed_pairs(conn)
    buckets: dict[tuple[str, str], list[str]] = defaultdict(list)
    for node_id in devices:
        node = _node(conn, node_id)
        if node is None:
            continue
        attrs = node.get("attrs") or {}
        for reason, identifier in hardware_keys(attrs):
            if reason in _IDENTITY_REASONS:
                buckets[(reason, identifier)].append(node_id)
        ip_address = str(attrs.get("ip_address") or "").strip()
        if ip_address:
            buckets[("ip", ip_address)].append(node_id)
        for value in _identifier_values(attrs):
            buckets[("identifier-value", value)].append(node_id)
    for (reason, _identifier), ids in buckets.items():
        unique = []
        for node_id in sorted(set(ids)):
            if any(frozenset((node_id, kept)) in dismissed for kept in unique):
                continue
            unique.append(node_id)
        if reason == "ip" and _serials_conflict(conn, unique):
            continue
        for other in unique[1:]:
            union(unique[0], other)

    nodes = {node_id: _node(conn, node_id) for node_id in devices}
    for node_id, node in nodes.items():
        if node is None or _node_macs(node):
            continue
        text = _record_text(node)
        for other_id, other in nodes.items():
            if other is None or other_id == node_id or not _node_macs(other):
                continue
            if _text_mentions_mac(text, other, allow_suffix=True):
                union(node_id, other_id)

    _union_unidentified_records(conn, nodes, find, union)

    clusters: dict[str, list[str]] = defaultdict(list)
    for node_id in devices:
        clusters[find(node_id)].append(node_id)
    found: dict[str, list[str]] = {}
    for members in clusters.values():
        ordered = sorted(members)
        for node_id in ordered:
            found[node_id] = ordered
    return found


def _cluster_members(conn: sqlite3.Connection, device_id: str, clusters: dict[str, list[str]] | None = None) -> list[str]:
    mapping = clusters if clusters is not None else _same_hardware_clusters(conn)
    return list(mapping.get(device_id) or [device_id])


def _cluster_members_for_physical(
    conn: sqlite3.Connection,
    physical_id: str,
    clusters: dict[str, list[str]],
) -> list[str]:
    found: list[str] = []
    for member_id in members_of(conn, physical_id):
        for item in _cluster_members(conn, member_id, clusters):
            if item not in found:
                found.append(item)
    return found or members_of(conn, physical_id)


def _canonical_member(conn: sqlite3.Connection, member_ids: list[str]) -> dict | None:
    nodes = []
    for member_id in member_ids:
        node = _node(conn, member_id)
        if node is not None and not _part_parent_id(conn, member_id):
            nodes.append(node)
    if not nodes:
        for member_id in member_ids:
            node = _node(conn, member_id)
            if node is not None:
                nodes.append(node)
    if not nodes:
        return None
    member_set = {node["node_id"] for node in nodes}
    pointed = set()
    for node in nodes:
        via = _via_parent_id(conn, node["node_id"])
        if via in member_set:
            pointed.add(via)
        child_parent = _child_parent_id(conn, node["node_id"])
        if child_parent in member_set:
            pointed.add(child_parent)
    candidates = [node for node in nodes if node["node_id"] in pointed] or nodes
    enabled = [node for node in candidates if not is_disabled_record(node)] or candidates
    return preferred_member(enabled)


def _canonical_hardware_id(
    conn: sqlite3.Connection,
    device_id: str,
    clusters: dict[str, list[str]] | None = None,
) -> str:
    physical_id = physical_id_for(conn, device_id)
    if physical_id:
        return physical_id
    members = _cluster_members(conn, device_id, clusters)
    for member_id in members:
        grouped = physical_id_for(conn, member_id)
        if grouped:
            return grouped
    chosen = _canonical_member(conn, members)
    return chosen["node_id"] if chosen else device_id


def _main_control_type(
    conn: sqlite3.Connection,
    subject: dict | None,
    clusters: dict[str, list[str]] | None = None,
) -> str:
    """Domain of the hardware's main control entity.

    Configuration switches such as LED, auto-update, and auto-off are ignored,
    as are diagnostic, config, disabled, and battery entities. A wall switch
    whose main entity is a switch stays a switch even when the hardware is
    named as a light.
    """
    ranked: list[tuple[int, str]] = []
    for entity in _entities_for_subject(conn, subject, clusters):
        node = _node(conn, entity["node_id"])
        if node is None or is_disabled_record(node):
            continue
        if (node.get("state_summary") or "") == "disabled":
            continue
        if _ignored_control_entity(entity, node):
            continue
        domain = entity.get("domain") or ""
        rank = _CONTROL_RANK.get(domain, 100)
        ranked.append((rank, domain))
    if not ranked:
        return ""
    ranked.sort()
    return ranked[0][1]


def _ignored_control_entity(entity: dict, node: dict) -> bool:
    attrs = node.get("attrs") or {}
    category = str(attrs.get("entity_category") or "")
    if category in {"config", "diagnostic"}:
        return True
    if (entity.get("device_class") or attrs.get("device_class") or "") == "battery":
        return True
    domain = entity.get("domain") or node.get("domain") or ""
    if domain != "switch":
        return False
    blob = " ".join(
        [
            entity.get("name") or "",
            node.get("name") or "",
            entity.get("entity_id") or "",
            _object_id(entity.get("node_id") or node.get("node_id") or ""),
        ]
    )
    return bool(_CONFIG_SWITCH_RE.search(blob))


def _has_impact_references(
    conn: sqlite3.Connection,
    subject: dict,
    clusters: dict[str, list[str]] | None = None,
) -> bool:
    blast = _combined_impact(conn, subject, clusters=clusters) or {}
    return bool(blast.get("direct") or blast.get("chain") or blast.get("links"))


def _combined_impact(
    conn: sqlite3.Connection,
    source: dict,
    clusters: dict[str, list[str]] | None = None,
) -> dict | None:
    node_id = source.get("node_id") or ""
    primary = impact(conn, node_id)
    if source.get("kind") != "device":
        return primary
    members = _cluster_members(conn, node_id, clusters)
    if len(members) < 2:
        return primary
    combined = primary
    for member_id in members:
        if member_id == node_id:
            continue
        combined = _merge_impact(combined, impact(conn, member_id))
    return combined


def _merge_impact(primary: dict | None, extra: dict | None) -> dict | None:
    if not primary:
        return extra
    if not extra:
        return primary
    for key in ("lost", "direct", "chain", "links"):
        seen = {_impact_row_id(row) for row in primary.get(key) or []}
        for row in extra.get(key) or []:
            row_id = _impact_row_id(row)
            if row_id and row_id not in seen:
                primary.setdefault(key, []).append(row)
                seen.add(row_id)
    return primary


def _impact_row_id(row: dict) -> str:
    if row.get("node_id"):
        return str(row["node_id"])
    node = row.get("node") or {}
    return str(node.get("node_id") or "")


def _child_parent_id(conn: sqlite3.Connection, device_id: str) -> str:
    row = conn.execute(
        "SELECT dst FROM edges WHERE src = ? AND rel = 'child_of' LIMIT 1",
        (device_id,),
    ).fetchone()
    if row is None:
        return ""
    parent = _node(conn, row["dst"])
    return row["dst"] if parent is not None else ""


def _child_ids(conn: sqlite3.Connection, device_id: str) -> list[str]:
    return _related_ids(conn, device_id, "child_of")


def _disabled_part_ids(conn: sqlite3.Connection, device_id: str) -> list[str]:
    """Disabled via-device parts whose parent is this hardware or a same-named disabled duplicate."""
    parent = _node(conn, device_id)
    if parent is None:
        return []
    found = []
    for row in conn.execute("SELECT node_id FROM nodes WHERE kind = 'device' AND present = 1"):
        child = _node(conn, row["node_id"])
        if child is None or not is_disabled_record(child):
            continue
        via = _via_parent_id(conn, child["node_id"])
        if not via or not _is_via_part(conn, child["node_id"], via):
            continue
        if via == device_id or via in _part_ids(conn, device_id):
            found.append(child["node_id"])
            continue
        via_node = _node(conn, via)
        if via_node is None or not is_disabled_record(via_node):
            continue
        parent_attrs = parent.get("attrs") or {}
        via_attrs = via_node.get("attrs") or {}
        if str(parent_attrs.get("manufacturer") or "").casefold() != str(via_attrs.get("manufacturer") or "").casefold():
            continue
        if _names_compatible(parent.get("name") or "", via_node.get("name") or ""):
            found.append(child["node_id"])
    return found


def _part_ids(conn: sqlite3.Connection, device_id: str) -> list[str]:
    found: list[str] = []
    seen = {device_id}
    queue = [device_id]
    while queue:
        current = queue.pop()
        for child_id in _related_ids(conn, current, "child_of"):
            if child_id in seen:
                continue
            seen.add(child_id)
            found.append(child_id)
            queue.append(child_id)
        for via_id in _related_ids(conn, current, "via_device"):
            if via_id in seen or not _is_via_part(conn, via_id, current):
                continue
            seen.add(via_id)
            found.append(via_id)
            queue.append(via_id)
    return found


def _related_ids(conn: sqlite3.Connection, device_id: str, rel: str) -> list[str]:
    return [
        row["src"]
        for row in conn.execute(
            "SELECT src FROM edges WHERE dst = ? AND rel = ? ORDER BY src",
            (device_id, rel),
        )
    ]


def _entity_names(conn: sqlite3.Connection, device_id: str) -> list[str]:
    names = []
    for row in conn.execute(
        "SELECT src FROM edges WHERE dst = ? AND rel = 'belongs_to_device'",
        (device_id,),
    ):
        entity = _node(conn, row["src"])
        if entity and entity.get("name"):
            names.append(entity["name"])
            names.append(entity["node_id"])
    return names


def _integration_names(conn: sqlite3.Connection, device_id: str) -> list[str]:
    names = []
    for edge in conn.execute(
        "SELECT dst FROM edges WHERE src = ? AND rel = 'provided_by' ORDER BY dst",
        (device_id,),
    ):
        integ = conn.execute(
            "SELECT dst FROM edges WHERE src = ? AND rel = 'provided_by' LIMIT 1",
            (edge["dst"],),
        ).fetchone()
        target = integ["dst"] if integ else edge["dst"]
        row = conn.execute("SELECT name, domain FROM nodes WHERE node_id = ?", (target,)).fetchone()
        name = present_name("integration", (row["name"] if row else target) or target, row["domain"] if row else "")
        if name and name not in names:
            names.append(name)
    return names


def _area_name(conn: sqlite3.Connection, attrs: dict) -> str:
    area_id = (attrs or {}).get("area_id")
    if not area_id:
        return ""
    row = conn.execute("SELECT name FROM nodes WHERE node_id = ?", (f"area:{area_id}",)).fetchone()
    return decode_text(row["name"]) if row else ""


def _step_remap(row: dict) -> dict:
    old = row.get("old_entity") or {}
    new = row.get("new_entity") or {}
    old_id = old.get("entity_id") or _bare_entity(old.get("node_id") or "")
    new_id = new.get("entity_id") or _bare_entity(new.get("node_id") or "")
    change = f"{old_id} → {new_id}" if old_id and new_id else (old_id or new_id)
    return {
        "name": (row.get("node") or {}).get("name") or "",
        "detail": " · ".join(bit for bit in (row.get("rel_label"), change, row.get("reason")) if bit),
        "node_id": (row.get("node") or {}).get("node_id") or "",
        "kind": (row.get("node") or {}).get("kind") or "",
    }
