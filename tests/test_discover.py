import asyncio

from app.client import HaError
from app.discover import discover_all


class FakeSource:
    def __init__(self):
        self.calls = []
        self.ha_version = "2026.12.2"

    async def ws(self, command, **params):
        self.calls.append(("ws", command, params))
        if command == "get_states":
            return [
                {
                    "entity_id": "automation.evening_hall_lights",
                    "state": "on",
                    "attributes": {"id": "auto_evening"},
                },
                {
                    "entity_id": "script.announce",
                    "state": "off",
                    "attributes": {"id": "announce"},
                },
            ]
        if command == "lovelace/dashboards/list":
            return [{"url_path": "wall-home", "title": "Wall", "mode": "storage"}]
        if command == "lovelace/config":
            return {"views": [{"title": "Home", "path": "home", "cards": []}]}
        if command == "input_boolean/list":
            raise HaError("input_boolean/list failed (unknown_command)")
        if command == "blueprint/list":
            return {}
        return []

    async def rest_get(self, path):
        self.calls.append(("rest", path, {}))
        if path == "/api/config":
            return {
                "time_zone": "America/New_York",
                "latitude": 12.34,
                "longitude": 56.78,
                "location_name": "Hidden",
            }
        if path.endswith("/auto_evening"):
            raise HaError("GET /api/config/automation/config/auto_evening failed (404)")
        if path.endswith("/evening_hall_lights"):
            return {"id": "auto_evening", "alias": "Evening hall lights", "actions": []}
        if path.endswith("/announce"):
            return {"alias": "Announce", "sequence": []}
        raise HaError(f"GET {path} failed (404)")

    async def supervisor_get(self, path):
        self.calls.append(("supervisor", path, {}))
        raise HaError("GET /addons failed (403)")


def test_discovery_reads_configs_and_keeps_only_the_timezone():
    source = FakeSource()
    raw = asyncio.run(discover_all(source))
    rest = [call[1] for call in source.calls if call[0] == "rest"]
    assert rest[0] == "/api/config"
    assert rest[1].endswith("/auto_evening")
    assert rest[2].endswith("/evening_hall_lights")
    assert rest == [
        "/api/config",
        "/api/config/automation/config/auto_evening",
        "/api/config/automation/config/evening_hall_lights",
        "/api/config/script/config/announce",
    ]
    assert raw["ha_time_zone"] == "America/New_York"
    assert "latitude" not in raw
    assert "longitude" not in raw
    assert "location_name" not in raw
    automation = raw["automation_index"][0]
    assert automation["entity_id"] == "automation.evening_hall_lights"
    assert automation["config"]["alias"] == "Evening hall lights"
    assert raw["script_index"][0]["config"]["alias"] == "Announce"
    dashboard_call = next(call for call in source.calls if call[1] == "lovelace/config")
    assert dashboard_call[2] == {"force": False, "url_path": "wall-home"}
    assert raw["dashboard_configs"]["wall-home"]["views"][0]["path"] == "home"
    assert raw["apps"] == []
    assert any("manager role" in warning for warning in raw["warnings"])
    assert "input_boolean" not in raw["helpers"]
    assert raw["helpers"]["counter"] == []
    assert raw["ha_version"] == "2026.12.2"
    commands = [call[1] for call in source.calls if call[0] == "ws"]
    for required in (
        "config/device_registry/list",
        "config/entity_registry/list",
        "config/label_registry/list",
        "config_entries/get",
        "get_states",
        "get_services",
    ):
        assert required in commands
    assert "call_service" not in commands
    assert raw["services"] == {}
