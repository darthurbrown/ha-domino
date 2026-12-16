"""The only Home Assistant and Supervisor calls this app is allowed to make.

Home Assistant's app proxy runs as an administrator. The allow-list is what
keeps a bug from calling a service, saving a dashboard, or restarting anything.
Adding a command here is a deliberate decision: it has to be read-only.
"""

from __future__ import annotations

WS_ALLOW = frozenset(
    {
        "config/device_registry/list",
        "config/entity_registry/list",
        "config/area_registry/list",
        "config/floor_registry/list",
        "config/label_registry/list",
        "config_entries/get",
        "manifest/list",
        "get_states",
        "get_services",
        "lovelace/dashboards/list",
        "lovelace/config",
        "blueprint/list",
        "input_boolean/list",
        "input_button/list",
        "input_text/list",
        "input_number/list",
        "input_select/list",
        "input_datetime/list",
        "counter/list",
        "timer/list",
        "schedule/list",
    }
)

# Exact REST paths on the Core proxy. Prefixes are listed separately so a
# write path such as /api/config/automation/config/x/delete cannot slip through
# a loose "/api/config" prefix.
REST_EXACT = frozenset({"/api/config"})
REST_PREFIXES = (
    "/api/config/automation/config/",
    "/api/config/script/config/",
    "/api/config/scene/config/",
)

# GET /addons is the installed-app list. No other Supervisor path is allowed,
# including this app's own /addons/self/restart.
SUPERVISOR_EXACT = frozenset({"/addons"})


class ReadOnlyError(RuntimeError):
    """Raised when code tries to send something outside the allow-list."""


def check_ws(command: str) -> None:
    if command not in WS_ALLOW:
        raise ReadOnlyError(f"WebSocket command is not allow-listed: {command}")


def check_rest(path: str) -> None:
    if "?" in path or "#" in path or ".." in path:
        raise ReadOnlyError(f"REST path is not allow-listed: {path}")
    if path in REST_EXACT:
        return
    for prefix in REST_PREFIXES:
        rest = path[len(prefix) :] if path.startswith(prefix) else ""
        if rest and "/" not in rest:
            return
    raise ReadOnlyError(f"REST path is not allow-listed: {path}")


def check_supervisor(path: str) -> None:
    if path not in SUPERVISOR_EXACT:
        raise ReadOnlyError(f"Supervisor path is not allow-listed: {path}")
