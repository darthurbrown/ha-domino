"""Pull a read-only snapshot from Home Assistant.

The returned dict has the same shape as the Cedar House fixtures, so the
graph builder does not care which one it was given.
"""

from __future__ import annotations

import logging
from typing import Any, Protocol
from urllib.parse import quote

from .client import HaError

log = logging.getLogger("domino.discover")

HELPER_DOMAINS = (
    "input_boolean",
    "input_button",
    "input_text",
    "input_number",
    "input_select",
    "input_datetime",
    "counter",
    "timer",
    "schedule",
)


class Source(Protocol):
    ha_version: str

    async def ws(self, command: str, **params: Any) -> Any: ...

    async def rest_get(self, path: str) -> Any: ...

    async def supervisor_get(self, path: str) -> Any: ...


async def discover_all(source: Source) -> dict:
    warnings: list[str] = []
    raw: dict[str, Any] = {
        "ha_version": source.ha_version,
        "ha_time_zone": await _ha_time_zone(source, warnings),
        "warnings": warnings,
        "devices": await _list(source, "config/device_registry/list"),
        "entities": await _list(source, "config/entity_registry/list"),
        "areas": await _list(source, "config/area_registry/list"),
        "floors": await _list(source, "config/floor_registry/list"),
        "labels": await _list(source, "config/label_registry/list"),
        "config_entries": await _list(source, "config_entries/get"),
        "manifests": await _list(source, "manifest/list"),
        "states": await _list(source, "get_states"),
    }
    dashboards = await _list(source, "lovelace/dashboards/list")
    raw["dashboards"] = dashboards
    configs: dict[str, Any] = {}
    for dashboard in dashboards:
        url_path = dashboard.get("url_path") or "lovelace"
        params: dict[str, Any] = {"force": False}
        if dashboard.get("url_path"):
            params["url_path"] = dashboard["url_path"]
        try:
            configs[url_path] = await source.ws("lovelace/config", **params)
        except HaError as exc:
            title = dashboard.get("title") or url_path
            warnings.append(f"Dashboard {title} could not be read ({exc}).")
            configs[url_path] = None
    raw["dashboard_configs"] = configs

    states = raw["states"]
    raw["automation_index"] = await _configs(source, "automation", states, warnings)
    raw["script_index"] = await _configs(source, "script", states, warnings)
    raw["scene_index"] = await _configs(source, "scene", states, warnings)

    helpers: dict[str, Any] = {}
    for domain in HELPER_DOMAINS:
        try:
            helpers[domain] = await source.ws(f"{domain}/list")
        except HaError as exc:
            text = str(exc)
            if "unknown_command" in text or "not_found" in text:
                continue
            warnings.append(f"{domain} helpers were skipped ({exc}).")
    raw["helpers"] = helpers

    blueprints: dict[str, Any] = {}
    for domain in ("automation", "script"):
        try:
            result = await source.ws("blueprint/list", domain=domain)
            blueprints[domain] = result if isinstance(result, dict) else {}
        except HaError as exc:
            warnings.append(f"Blueprint list for {domain} was skipped ({exc}).")
            blueprints[domain] = {}
    raw["blueprints"] = blueprints

    try:
        services = await source.ws("get_services")
    except HaError as exc:
        warnings.append(f"The service list was skipped ({exc}).")
        services = {}
    raw["services"] = services if isinstance(services, dict) else {}

    try:
        data = await source.supervisor_get("/addons")
        apps = data.get("addons") if isinstance(data, dict) else None
        raw["apps"] = apps if isinstance(apps, list) else []
    except HaError as exc:
        if "without the Supervisor" in str(exc):
            warnings.append(
                "Installed apps were not listed. This refresh is not running under the Supervisor."
            )
        else:
            warnings.append(
                "Installed apps were not listed. Listing them needs the Supervisor "
                f"manager role, and the request was refused ({exc})."
            )
        raw["apps"] = []

    log.info(
        "discovery finished: %s devices, %s entities, %s warnings",
        len(raw["devices"]),
        len(raw["entities"]),
        len(warnings),
    )
    return raw


async def _ha_time_zone(source: Source, warnings: list[str]) -> str:
    """Read only the install timezone from /api/config. Location fields stay unread."""
    try:
        config = await source.rest_get("/api/config")
    except HaError as exc:
        warnings.append(f"Home Assistant timezone was skipped ({exc}).")
        return ""
    if not isinstance(config, dict):
        return ""
    zone = config.get("time_zone")
    return str(zone).strip() if zone else ""


async def _list(source: Source, command: str) -> list:
    result = await source.ws(command)
    return result if isinstance(result, list) else []


async def _configs(source: Source, kind: str, states: list, warnings: list[str]) -> list[dict]:
    found = []
    prefix = f"{kind}."
    for state in states:
        entity_id = state.get("entity_id") or ""
        if not entity_id.startswith(prefix):
            continue
        config_id, config = await _read_config(source, kind, entity_id, state, warnings)
        found.append({"entity_id": entity_id, "config_id": config_id, "config": config})
    return found


async def _read_config(source: Source, kind: str, entity_id: str, state: dict, warnings: list[str]):
    slug = entity_id.split(".", 1)[1]
    attr_id = (state.get("attributes") or {}).get("id")
    if kind == "automation":
        order = [str(attr_id)] if attr_id else []
        if slug not in order:
            order.append(slug)
    else:
        order = [slug]
        if attr_id and str(attr_id) not in order:
            order.append(str(attr_id))
    last: HaError | None = None
    for config_id in order:
        path = f"/api/config/{kind}/config/{quote(str(config_id), safe='')}"
        try:
            return config_id, await source.rest_get(path)
        except HaError as exc:
            last = exc
            if "(404)" not in str(exc):
                break
    warnings.append(f"{kind.capitalize()} {entity_id} configuration was not readable ({last}).")
    return (order[0] if order else slug), None
