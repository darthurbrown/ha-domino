"""Turn a discovery payload into nodes and edges.

The payload is the unwrapped result of the read-only APIs, whether it came
from a live Home Assistant or from the Cedar House fixtures.
"""

from __future__ import annotations

import hashlib
import re
from dataclasses import dataclass, field
from urllib.parse import urlparse

from .display import decode_text, format_integration_name, present_name
from .logic import extract_logic
from .parser import extract_refs, is_entity_id
from .privacy import scrub_stored

HELPER_DOMAINS = frozenset(
    {
        "input_boolean",
        "input_button",
        "input_text",
        "input_number",
        "input_select",
        "input_datetime",
        "counter",
        "timer",
        "schedule",
        "group",
        "utility_meter",
    }
)
HELPER_PLATFORMS = frozenset(
    {
        "template",
        "group",
        "utility_meter",
        "min_max",
        "derivative",
        "threshold",
        "integration",
        "statistics",
        "history_stats",
        "trend",
        "compensation",
        "filter",
        "mold",
        "tod",
        "random",
        "switch_as_x",
    }
)
COARSE_DOMAINS = frozenset({"person", "device_tracker", "zone", "camera"})
_ENTRY_RANK = {
    "setup_error": 6,
    "migration_error": 6,
    "setup_retry": 5,
    "failed_unload": 4,
    "setup_in_progress": 3,
    "not_loaded": 2,
    "loaded": 0,
}
# Slugs of official apps whose integration domain is not in the slug.
_KNOWN_APPS = {
    "core_mosquitto": "mqtt",
    "core_matter_server": "matter",
    "core_zwave_js": "zwave_js",
    "core_deconz": "deconz",
    "core_open_thread_border_router": "otbr",
    "core_silabs_multiprotocol": "otbr",
    "core_whisper": "whisper",
    "core_piper": "piper",
}
_IPV4 = re.compile(r"^(?:\d{1,3}\.){3}\d{1,3}$")


@dataclass
class Node:
    node_id: str
    kind: str
    name: str
    domain: str | None = None
    platform: str | None = None
    state_summary: str | None = None
    attrs: dict = field(default_factory=dict)


@dataclass
class Edge:
    src: str
    dst: str
    rel: str
    where_found: str = ""
    confidence: str = "explicit"
    detail: str = ""


def build_graph(raw: dict) -> tuple[list[Node], list[Edge], list[str]]:
    warnings = [str(item) for item in raw.get("warnings") or []]
    nodes: dict[str, Node] = {}
    edges: dict[tuple, Edge] = {}

    def add_node(node: Node) -> Node:
        node.name = present_name(node.kind, node.name, node.domain or "")
        current = nodes.get(node.node_id)
        if current is None:
            nodes[node.node_id] = node
            return node
        return current

    def add_edge(edge: Edge) -> None:
        if not edge.src or not edge.dst or edge.src == edge.dst:
            return
        key = (edge.src, edge.dst, edge.rel, edge.where_found, edge.confidence, edge.detail)
        edges.setdefault(key, edge)

    states = {item["entity_id"]: item for item in raw.get("states") or [] if item.get("entity_id")}
    service_names = _service_names(raw)
    _build_structure(raw, states, nodes, add_node, add_edge, warnings)
    known_ids = _known_reference_ids(nodes, service_names)
    _build_logic(raw, nodes, add_node, add_edge, warnings, service_names, known_ids)
    _build_dashboards(raw, nodes, add_node, add_edge, warnings, service_names, known_ids)
    _build_apps(raw, nodes, add_node, add_edge)
    _link_group_members(states, nodes, add_node, add_edge)
    return list(nodes.values()), list(edges.values()), warnings


def _build_structure(raw, states, nodes, add_node, add_edge, warnings) -> None:
    for floor in raw.get("floors") or []:
        floor_id = floor.get("floor_id")
        if not floor_id:
            continue
        add_node(
            Node(
                node_id=f"floor:{floor_id}",
                kind="floor",
                name=floor.get("name") or floor_id,
                attrs=scrub_stored(
                    {
                        "floor_id": floor_id,
                        "level": floor.get("level"),
                        "icon": floor.get("icon"),
                    }
                ),
            )
        )
    for area in raw.get("areas") or []:
        area_id = area.get("area_id")
        if not area_id:
            continue
        add_node(
            Node(
                node_id=f"area:{area_id}",
                kind="area",
                name=area.get("name") or area_id,
                attrs=scrub_stored({"area_id": area_id, "icon": area.get("icon"), "floor_id": area.get("floor_id")}),
            )
        )
        if area.get("floor_id") and f"floor:{area['floor_id']}" in nodes:
            add_edge(Edge(f"area:{area_id}", f"floor:{area['floor_id']}", "on_floor", "registry", "explicit"))
    for label in raw.get("labels") or []:
        label_id = label.get("label_id")
        if not label_id:
            continue
        add_node(
            Node(
                node_id=f"label:{label_id}",
                kind="label",
                name=label.get("name") or label_id,
                attrs=scrub_stored(
                    {"label_id": label_id, "color": label.get("color"), "icon": label.get("icon")}
                ),
            )
        )

    manifests = {item.get("domain"): item for item in raw.get("manifests") or [] if item.get("domain")}
    entries = [item for item in raw.get("config_entries") or [] if item.get("entry_id")]
    by_domain: dict[str, list[dict]] = {}
    for entry in entries:
        by_domain.setdefault(entry.get("domain") or "", []).append(entry)
        entry_node = f"config_entry:{entry['entry_id']}"
        domain = entry.get("domain") or ""
        add_node(
            Node(
                node_id=entry_node,
                kind="config_entry",
                name=entry.get("title") or domain or entry["entry_id"],
                domain=domain,
                state_summary=entry.get("state") or "unknown",
                attrs=scrub_stored(
                    {
                        "entry_id": entry["entry_id"],
                        "source": entry.get("source"),
                        "disabled_by": entry.get("disabled_by"),
                        "reason": _short(entry.get("reason")),
                    }
                ),
            )
        )
    configured = {domain for domain in by_domain if domain}
    for domain in sorted(configured):
        manifest = manifests.get(domain) or {}
        worst = _worst_state(by_domain[domain])
        add_node(
            Node(
                node_id=f"integration:{domain}",
                kind="integration",
                name=format_integration_name(manifest.get("name") or domain, domain),
                domain=domain,
                state_summary=worst,
                attrs=scrub_stored(
                    {
                        "iot_class": manifest.get("iot_class"),
                        "dependencies": list(manifest.get("dependencies") or []),
                    }
                ),
            )
        )
        for entry in by_domain[domain]:
            add_edge(
                Edge(
                    f"config_entry:{entry['entry_id']}",
                    f"integration:{domain}",
                    "provided_by",
                    "registry",
                    "explicit",
                )
            )
        for dep in manifest.get("dependencies") or []:
            if not isinstance(dep, str) or not dep:
                continue
            dep_manifest = manifests.get(dep) or {}
            dep_node = f"integration:{dep}"
            # A configured dependency that sorts later has not been added yet.
            # Do not insert a placeholder: add_node keeps the first node, and a
            # placeholder would drop that integration's manifest details.
            if not (dep in configured and dep_node not in nodes):
                add_node(
                    Node(
                        node_id=dep_node,
                        kind="integration",
                        name=format_integration_name(dep_manifest.get("name") or dep, dep),
                        domain=dep,
                        state_summary="dependency" if dep not in configured else nodes[dep_node].state_summary,
                    )
                )
            add_edge(Edge(f"integration:{domain}", f"integration:{dep}", "depends_on", "registry", "explicit"))

    # depends_on is structural for "this integration needs that one", but it is
    # also a use: if the dependency fails, the dependent integration fails.
    # It is recorded above and treated as a forward use by the query layer.

    for device in raw.get("devices") or []:
        device_id = device.get("id")
        if not device_id:
            continue
        attrs = _device_attrs(device)
        disabled = device.get("disabled_by")
        add_node(
            Node(
                node_id=f"device:{device_id}",
                kind="device",
                name=_device_name(device),
                state_summary="disabled" if disabled else "available",
                attrs=attrs,
            )
        )
        if device.get("area_id") and f"area:{device['area_id']}" in nodes:
            add_edge(Edge(f"device:{device_id}", f"area:{device['area_id']}", "in_area", "registry", "explicit"))
        for entry_id in device.get("config_entries") or []:
            if f"config_entry:{entry_id}" in nodes:
                add_edge(
                    Edge(f"device:{device_id}", f"config_entry:{entry_id}", "provided_by", "registry", "explicit")
                )
        via = device.get("via_device_id")
        if via:
            add_edge(Edge(f"device:{device_id}", f"device:{via}", "via_device", "registry", "explicit"))
        parent = device.get("parent_device_id")
        if parent:
            add_edge(Edge(f"device:{device_id}", f"device:{parent}", "child_of", "registry", "explicit"))
        for label_id in device.get("labels") or []:
            if f"label:{label_id}" in nodes:
                add_edge(Edge(f"device:{device_id}", f"label:{label_id}", "has_label", "registry", "explicit"))

    seen_entities: set[str] = set()
    template_platforms = 0
    registry_ids = set()
    for entity in raw.get("entities") or []:
        entity_id = entity.get("entity_id")
        if not entity_id:
            continue
        registry_ids.add(entity_id)
        _add_entity_node(entity, states.get(entity_id), add_node, add_edge, nodes)
        seen_entities.add(entity_id)
        if entity.get("platform") == "template":
            template_platforms += 1
    for entity_id, state in states.items():
        if entity_id in seen_entities:
            continue
        synthetic = {
            "entity_id": entity_id,
            "platform": (state.get("attributes") or {}).get("platform"),
            "name": (state.get("attributes") or {}).get("friendly_name"),
        }
        _add_entity_node(synthetic, state, add_node, add_edge, nodes)
    if template_platforms:
        warnings.append(
            "Template helpers and YAML template sensors do not expose their template "
            "text through the API, so links inside those templates are missing. "
            "Templates inside automations, scripts, scenes and dashboards are read."
        )


def _build_logic(raw, nodes, add_node, add_edge, warnings, service_names: set[str], known_ids: set[str]) -> None:
    for collection, root_where in (
        ("automation_index", "action"),
        ("script_index", "action"),
        ("scene_index", "action"),
    ):
        for item in raw.get(collection) or []:
            entity_id = item.get("entity_id")
            config = item.get("config")
            if not entity_id:
                continue
            node_id = f"entity:{entity_id}"
            node = nodes.get(node_id)
            if node is None:
                domain = entity_id.split(".", 1)[0]
                node = add_node(
                    Node(
                        node_id=node_id,
                        kind=_kind_for(domain, None),
                        name=entity_id,
                        domain=domain,
                        state_summary="missing",
                        attrs={"entity_id": entity_id, "missing": True},
                    )
                )
            if item.get("config_id"):
                node.attrs["config_id"] = str(item["config_id"])
            node.attrs["object_id"] = entity_id.split(".", 1)[1]
            if not isinstance(config, dict):
                warnings.append(f"No configuration was returned for {entity_id}.")
                continue
            node.attrs["logic"] = extract_logic(config, kind=node.kind)
            for ref in extract_refs(config, root_where=root_where, known_ids=known_ids):
                _edge_from_ref(node_id, ref, None, nodes, add_node, add_edge, service_names)

    for domain, listing in (raw.get("blueprints") or {}).items():
        if not isinstance(listing, dict):
            continue
        for path, meta in listing.items():
            name = _blueprint_name(meta, path)
            add_node(
                Node(
                    node_id=f"blueprint:{path}",
                    kind="blueprint",
                    name=name,
                    domain=str(domain),
                    attrs={"path": path, "blueprint_domain": domain},
                )
            )


def _build_dashboards(raw, nodes, add_node, add_edge, warnings, service_names: set[str], known_ids: set[str]) -> None:
    configs = raw.get("dashboard_configs") or {}
    for dashboard in raw.get("dashboards") or []:
        url_path = dashboard.get("url_path") or "lovelace"
        title = dashboard.get("title") or url_path
        config = configs.get(url_path)
        if config is None and url_path in configs:
            config = configs.get(url_path)
        # The default dashboard is also stored under None in some payloads.
        if config is None and dashboard.get("url_path") in (None, "lovelace"):
            config = configs.get("lovelace") or configs.get(None)
        mode = "auto-generated" if isinstance(config, dict) and config.get("strategy") and not config.get("views") else "ready"
        if config is None:
            mode = "unreadable"
            warnings.append(f"Dashboard “{title}” could not be read.")
        elif mode == "auto-generated":
            warnings.append(f"Dashboard “{title}” is auto-generated and has no cards to read.")
        dash_id = f"dashboard:{url_path}"
        add_node(
            Node(
                node_id=dash_id,
                kind="dashboard",
                name=title,
                state_summary=mode,
                attrs={
                    "url_path": url_path,
                    "mode": dashboard.get("mode"),
                    "show_in_sidebar": dashboard.get("show_in_sidebar"),
                },
            )
        )
        views = config.get("views") if isinstance(config, dict) else None
        if not isinstance(views, list):
            continue
        # Create every view before reading cards, so a button on the first
        # view can point at a later view without leaving a placeholder behind.
        prepared: list[tuple[str, dict]] = []
        for index, view in enumerate(views):
            if not isinstance(view, dict):
                continue
            view_path = str(view.get("path") if view.get("path") not in (None, "") else index)
            view_id = f"view:{url_path}/{view_path}"
            view_title = view.get("title") or view_path
            add_node(
                Node(
                    node_id=view_id,
                    kind="view",
                    name=f"{title} / {view_title}",
                    state_summary="ready",
                    attrs={"url_path": url_path, "view_path": view_path, "dashboard": dash_id},
                )
            )
            add_edge(Edge(view_id, dash_id, "part_of", "registry", "explicit"))
            prepared.append((view_id, view))
        for view_id, view in prepared:
            for ref in extract_refs(view, root_where="card", known_ids=known_ids):
                _edge_from_ref(view_id, ref, url_path, nodes, add_node, add_edge, service_names)


def _build_apps(raw, nodes, add_node, add_edge) -> None:
    domains = {node.domain for node in nodes.values() if node.kind == "integration" and node.domain}
    for app in raw.get("apps") or []:
        slug = app.get("slug")
        if not slug:
            continue
        add_node(
            Node(
                node_id=f"app:{slug}",
                kind="app",
                name=app.get("name") or slug,
                state_summary=app.get("state") or "unknown",
                attrs=scrub_stored(
                    {
                        "slug": slug,
                        "version": app.get("version"),
                        "description": _short(app.get("description"), 240),
                        "repository": app.get("repository"),
                    }
                ),
            )
        )
        domain = _app_domain(slug, domains)
        if domain and f"integration:{domain}" in nodes:
            add_edge(
                Edge(
                    f"integration:{domain}",
                    f"app:{slug}",
                    "related_app",
                    "registry",
                    "explicit",
                    "slug matches this integration" if domain in slug else "known app pairing",
                )
            )


def _link_group_members(states, nodes, add_node, add_edge) -> None:
    for entity_id, state in states.items():
        node = nodes.get(f"entity:{entity_id}")
        if node is None or node.domain != "group" and node.platform != "group":
            continue
        members = (state.get("attributes") or {}).get("entity_id")
        if isinstance(members, str):
            members = [members]
        if not isinstance(members, list):
            continue
        for member in members:
            if not isinstance(member, str) or not is_entity_id(member):
                continue
            member_id = f"entity:{member.lower()}"
            _ensure_entity(member.lower(), nodes, add_node)
            add_edge(Edge(member_id, f"entity:{entity_id}", "member_of", "registry", "explicit", "group member"))


def _known_reference_ids(nodes: dict, service_names: set[str]) -> set[str]:
    """Entity ids and services that already exist, before templates invent any."""
    found = set(service_names)
    for node in nodes.values():
        if node.node_id.startswith("entity:") and not node.attrs.get("missing"):
            found.add(node.node_id.split(":", 1)[1])
    return found


def _service_names(raw: dict) -> set[str]:
    """domain.service names from get_services. Descriptions are not stored."""
    found: set[str] = set()
    services = raw.get("services") or {}
    if not isinstance(services, dict):
        return found
    for domain, items in services.items():
        if not isinstance(domain, str) or not isinstance(items, dict):
            continue
        for name in items:
            if isinstance(name, str) and name:
                found.add(f"{domain}.{name}".strip().lower())
    return found


def _edge_from_ref(src: str, ref, dashboard: str | None, nodes, add_node, add_edge, service_names: set[str]) -> None:
    if ref.dst_kind == "entity":
        # A quoted service such as input_boolean.turn_on looks like an entity id.
        # Keep it only when that entity actually exists.
        if ref.dst in service_names and f"entity:{ref.dst}" not in nodes:
            return
        dst = f"entity:{ref.dst}"
        _ensure_entity(ref.dst, nodes, add_node)
        if ref.rel == "shows":
            add_edge(Edge(dst, src, "shown_on", ref.where_found, ref.confidence, ref.detail))
        else:
            add_edge(Edge(src, dst, ref.rel, ref.where_found, ref.confidence, ref.detail))
        return
    if ref.dst_kind == "device":
        dst = f"device:{ref.dst}"
        if dst not in nodes:
            add_node(Node(dst, "device", ref.dst, state_summary="missing", attrs={"device_id": ref.dst, "missing": True}))
        if ref.rel == "shows":
            add_edge(Edge(dst, src, "shown_on", ref.where_found, ref.confidence, ref.detail))
        else:
            add_edge(Edge(src, dst, ref.rel, ref.where_found, ref.confidence, ref.detail))
        return
    if ref.dst_kind in {"area", "floor", "label"}:
        dst = f"{ref.dst_kind}:{ref.dst}"
        if dst not in nodes:
            return
        add_edge(Edge(src, dst, ref.rel, ref.where_found, ref.confidence, ref.detail))
        return
    if ref.dst_kind == "event":
        dst = f"event:{ref.dst}"
        add_node(Node(dst, "event", ref.dst, state_summary="available", attrs={"event_type": ref.dst}))
        add_edge(Edge(src, dst, ref.rel, ref.where_found, ref.confidence, ref.detail))
        return
    if ref.dst_kind == "blueprint":
        dst = f"blueprint:{ref.dst}"
        add_node(Node(dst, "blueprint", ref.dst, attrs={"path": ref.dst}))
        add_edge(Edge(src, dst, "based_on", ref.where_found, ref.confidence, ref.detail))
        return
    if ref.dst_kind == "dynamic":
        digest = hashlib.sha1(ref.dst.encode()).hexdigest()[:12]
        dst = f"dynamic:{digest}"
        add_node(Node(dst, "dynamic", ref.dst, state_summary="uncertain", attrs={"expression": ref.dst}))
        add_edge(Edge(src, dst, ref.rel, "template", "dynamic", ref.detail or ref.dst))
        return
    if ref.dst_kind == "navigation":
        parsed = _parse_nav(ref.dst, dashboard or "lovelace")
        if parsed is None:
            return
        url_path, view_path = parsed
        dst = f"view:{url_path}/{view_path}"
        if dst not in nodes:
            add_node(
                Node(
                    dst,
                    "view",
                    f"{url_path} / {view_path}",
                    state_summary="referenced",
                    attrs={"url_path": url_path, "view_path": view_path},
                )
            )
        add_edge(Edge(src, dst, "navigates_to", ref.where_found, ref.confidence, ref.detail))


def _add_entity_node(entity: dict, state: dict | None, add_node, add_edge, nodes) -> None:
    entity_id = entity["entity_id"]
    domain = entity_id.split(".", 1)[0]
    platform = entity.get("platform")
    kind = _kind_for(domain, platform)
    attrs = scrub_stored(
        {
            "entity_id": entity_id,
            "device_id": entity.get("device_id"),
            "area_id": entity.get("area_id"),
            "config_entry_id": entity.get("config_entry_id"),
            "entity_category": entity.get("entity_category"),
            "disabled_by": entity.get("disabled_by"),
            "hidden_by": entity.get("hidden_by"),
            "labels": _label_ids(entity.get("labels")),
            "device_class": entity.get("device_class") or _attr(state, "device_class"),
            "unit": _attr(state, "unit_of_measurement"),
            "original_name": entity.get("original_name"),
            "object_id": entity_id.split(".", 1)[1],
        }
    )
    if domain in {"automation", "script"}:
        last = _attr(state, "last_triggered")
        if isinstance(last, str) and len(last) <= 40:
            attrs["last_triggered"] = last
        config_id = _attr(state, "id")
        if config_id is not None and not isinstance(config_id, (dict, list)):
            attrs["config_id"] = str(config_id)
    trackers = _attr(state, "device_trackers") if domain == "person" else None
    node = Node(
        node_id=f"entity:{entity_id}",
        kind=kind,
        name=_entity_name(entity, state),
        domain=domain,
        platform=platform,
        state_summary=_state_summary(entity, state),
        attrs={k: v for k, v in attrs.items() if v not in (None, "", [])},
    )
    add_node(node)
    device_id = entity.get("device_id")
    if device_id and f"device:{device_id}" in nodes:
        add_edge(Edge(node.node_id, f"device:{device_id}", "belongs_to_device", "registry", "explicit"))
    if entity.get("area_id") and f"area:{entity['area_id']}" in nodes:
        add_edge(Edge(node.node_id, f"area:{entity['area_id']}", "in_area", "registry", "explicit"))
    entry_id = entity.get("config_entry_id")
    if entry_id and f"config_entry:{entry_id}" in nodes:
        add_edge(Edge(node.node_id, f"config_entry:{entry_id}", "provided_by", "registry", "explicit"))
    for label_id in entity.get("labels") or []:
        if f"label:{label_id}" in nodes:
            add_edge(Edge(node.node_id, f"label:{label_id}", "has_label", "registry", "explicit"))
    if isinstance(trackers, list):
        for tracker in trackers:
            if isinstance(tracker, str) and is_entity_id(tracker):
                add_edge(Edge(node.node_id, f"entity:{tracker.lower()}", "tracks", "registry", "explicit"))


def _ensure_entity(entity_id: str, nodes, add_node) -> None:
    node_id = f"entity:{entity_id}"
    if node_id in nodes:
        return
    domain = entity_id.split(".", 1)[0]
    add_node(
        Node(
            node_id=node_id,
            kind=_kind_for(domain, None),
            name=entity_id,
            domain=domain,
            state_summary="missing",
            attrs={"entity_id": entity_id, "missing": True, "object_id": entity_id.split(".", 1)[1]},
        )
    )


def _label_ids(value) -> list[str]:
    found: list[str] = []
    for item in value or []:
        if not isinstance(item, str):
            continue
        text = item.strip()
        if text and text not in found:
            found.append(text)
    return found


def _device_attrs(device: dict) -> dict:
    macs = []
    ips = []
    hardware_ids = []
    for connection in device.get("connections") or []:
        if not isinstance(connection, (list, tuple)) or len(connection) != 2:
            continue
        kind = str(connection[0]).lower()
        value = str(connection[1]).strip()
        if not value:
            continue
        if kind == "mac":
            macs.append(value.upper())
            hardware_ids.append({"kind": "mac", "value": value.upper()})
        elif kind in {"zigbee", "bluetooth"}:
            hardware_ids.append({"kind": kind, "value": value.upper()})
        elif kind in {"ip", "ipv4"} and _IPV4.match(value):
            ips.append(value)
    url = device.get("configuration_url") or ""
    if isinstance(url, str) and url:
        host = urlparse(url).hostname
        if host and _IPV4.match(host):
            ips.append(host)
    attrs = {
        "device_id": device.get("id"),
        "manufacturer": device.get("manufacturer"),
        "model": device.get("model"),
        "sw_version": device.get("sw_version"),
        "hw_version": device.get("hw_version"),
        "serial_number": device.get("serial_number"),
        "mac": macs[0] if macs else None,
        "macs": macs or None,
        "hardware_ids": hardware_ids or None,
        "identifiers": _safe_identifiers(device.get("identifiers")) or None,
        "ip_address": ips[0] if ips else None,
        "area_id": device.get("area_id"),
        "disabled_by": device.get("disabled_by"),
        "via_device_id": device.get("via_device_id"),
        "parent_device_id": device.get("parent_device_id"),
        "entry_type": device.get("entry_type"),
        "config_entry_ids": list(device.get("config_entries") or []),
        "labels": _label_ids(device.get("labels")),
    }
    return scrub_stored({key: value for key, value in attrs.items() if value not in (None, "", [])})


def _safe_identifiers(value) -> list[list[str]]:
    """Keep registry identifier pairs that are safe to store.

    Emails, tokens and other dropped values stay out, matching the rest of
    the stored graph. The pairs are used later to suggest physical-device
    groupings when two HA records share an unambiguous hardware id.
    """
    found: list[list[str]] = []
    for item in value or []:
        if not isinstance(item, (list, tuple)) or len(item) != 2:
            continue
        domain = str(item[0]).strip()
        ident = str(item[1]).strip()
        if not domain or not ident:
            continue
        lowered = ident.lower()
        if "@" in ident or "token=" in lowered or "access_token=" in lowered:
            continue
        pair = [domain, ident]
        if pair not in found:
            found.append(pair)
    return found


def _device_name(device: dict) -> str:
    if device.get("name_by_user"):
        return decode_text(device["name_by_user"])
    if device.get("name"):
        return decode_text(device["name"])
    bits = [device.get("manufacturer"), device.get("model")]
    text = " ".join(decode_text(bit) for bit in bits if bit)
    return text or str(device.get("id"))


def _entity_name(entity: dict, state: dict | None) -> str:
    if entity.get("name"):
        return decode_text(entity["name"])
    if entity.get("original_name"):
        return decode_text(entity["original_name"])
    friendly = _attr(state, "friendly_name")
    if isinstance(friendly, str) and friendly.strip():
        return decode_text(friendly.strip())
    return entity["entity_id"]


def _state_summary(entity: dict, state: dict | None) -> str:
    if entity.get("disabled_by"):
        return "disabled"
    if not state:
        return "unknown"
    value = state.get("state")
    if value in (None, "", "unavailable", "unknown"):
        return value or "unknown"
    domain = entity["entity_id"].split(".", 1)[0]
    text = str(value)
    if domain in COARSE_DOMAINS or len(text) > 80 or "://" in text or "@" in text:
        return "available"
    return text


def _kind_for(domain: str | None, platform: str | None) -> str:
    if domain == "automation":
        return "automation"
    if domain == "script":
        return "script"
    if domain == "scene":
        return "scene"
    if domain == "person":
        return "person"
    if domain == "zone":
        return "zone"
    if domain in HELPER_DOMAINS or platform in HELPER_PLATFORMS:
        return "helper"
    return "entity"


def _worst_state(entries: list[dict]) -> str:
    # source "ignore" is a discovery the user dismissed, not a failed integration.
    active = [entry for entry in entries if entry.get("source") != "ignore"]
    if not active:
        return "ignored" if entries else "unknown"
    ranked = sorted(active, key=lambda entry: _ENTRY_RANK.get(entry.get("state") or "", 1), reverse=True)
    return (ranked[0].get("state") if ranked else None) or "unknown"


def _attr(state: dict | None, key: str):
    if not state:
        return None
    return (state.get("attributes") or {}).get(key)


def _short(value, limit: int = 180):
    if value is None:
        return None
    text = str(value).strip()
    if not text:
        return None
    return text if len(text) <= limit else text[: limit - 1] + "…"


def _blueprint_name(meta, path: str) -> str:
    if isinstance(meta, dict):
        if meta.get("name"):
            return str(meta["name"])
        nested = meta.get("metadata")
        if isinstance(nested, dict) and nested.get("name"):
            return str(nested["name"])
    return str(path)


def _parse_nav(path: str, current: str) -> tuple[str, str] | None:
    bare = path.split("?", 1)[0].split("#", 1)[0].strip()
    if not bare or bare.startswith(("http://", "https://", "mailto:")):
        return None
    parts = [part for part in bare.split("/") if part]
    if not parts:
        return None
    if len(parts) == 1:
        return current, parts[0]
    return parts[0], parts[1]


def _app_domain(slug: str, domains: set[str]) -> str | None:
    if slug in _KNOWN_APPS:
        return _KNOWN_APPS[slug]
    tokens = set(re.split(r"[_-]", slug))
    for domain in domains:
        if domain in tokens:
            return domain
    return None


def ha_path(kind: str, domain: str | None, attrs: dict) -> str | None:
    """A Home Assistant frontend path for this node, or None."""
    if kind == "device" and attrs.get("device_id"):
        return f"/config/devices/device/{attrs['device_id']}"
    if kind == "automation" and attrs.get("config_id"):
        return f"/config/automation/edit/{attrs['config_id']}"
    if kind == "script" and attrs.get("object_id"):
        return f"/config/script/edit/{attrs['object_id']}"
    if kind == "scene" and attrs.get("config_id"):
        return f"/config/scene/edit/{attrs['config_id']}"
    if kind == "helper":
        return "/config/helpers"
    if kind == "dashboard" and attrs.get("url_path"):
        return f"/{attrs['url_path']}"
    if kind == "view" and attrs.get("url_path") and attrs.get("view_path"):
        return f"/{attrs['url_path']}/{attrs['view_path']}"
    if kind == "area" and attrs.get("area_id"):
        return f"/config/areas/area/{attrs['area_id']}"
    if kind in {"integration", "config_entry"} and domain:
        return f"/config/integrations/integration/{domain}"
    if attrs.get("entity_id"):
        return f"/history?entity_id={attrs['entity_id']}"
    return None
