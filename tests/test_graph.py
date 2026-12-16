import json

from app.graph import build_graph
from fixtures.cedar_house import current_raw


def _edges(edges, src=None, dst=None, rel=None):
    return [
        edge
        for edge in edges
        if (src is None or edge.src == src) and (dst is None or edge.dst == dst) and (rel is None or edge.rel == rel)
    ]


def test_registries_parent_device_and_hub():
    nodes, edges, warnings = build_graph(current_raw())
    by_id = {node.node_id: node for node in nodes}
    pv = by_id["device:dev_sunforge_pv"]
    assert pv.kind == "device"
    assert _edges(edges, src="device:dev_sunforge_pv", dst="device:dev_sunforge", rel="child_of")
    assert not any(edge.src == "device:dev_sunforge_pv" and edge.rel == "provided_by" for edge in edges)
    assert _edges(edges, src="device:dev_hue_kitchen", dst="device:dev_hue_bridge", rel="via_device")
    assert _edges(edges, src="entity:light.kitchen_main", dst="device:dev_hue_kitchen", rel="belongs_to_device")
    assert _edges(edges, src="area:kitchen", dst="floor:ground", rel="on_floor")
    assert _edges(edges, src="device:dev_sunforge", dst="label:critical", rel="has_label")
    assert by_id["config_entry:ce_nut"].state_summary == "setup_retry"
    assert by_id["integration:nut"].state_summary == "setup_retry"
    assert _edges(edges, src="integration:sunforge", dst="integration:mqtt", rel="depends_on")
    assert _edges(edges, src="integration:mqtt", dst="app:core_mosquitto", rel="related_app")
    assert _edges(edges, src="integration:nut", dst="app:local_powerkeep_nut", rel="related_app")
    assert "integration:frontend" not in by_id
    assert any("auto-generated" in warning for warning in warnings)
    assert any("template" in warning.lower() for warning in warnings)


def test_sensitive_values_are_not_stored():
    raw = current_raw()
    raw["devices"][0]["configuration_url"] = "http://192.0.2.10/admin?token=camera-token-do-not-store"
    raw["devices"][0]["identifiers"] = [["hue", "person@example.com"]]
    raw["states"] = [
        state
        for state in raw["states"]
        if state["entity_id"] != "camera.garage"
    ]
    raw["entities"].append(
        {
            "entity_id": "camera.garage",
            "platform": "generic",
            "name": "Garage camera",
            "device_id": None,
            "config_entry_id": None,
            "labels": [],
        }
    )
    raw["states"].append(
        {
            "entity_id": "camera.garage",
            "state": "idle",
            "attributes": {
                "friendly_name": "Garage camera",
                "access_token": "camera-token-do-not-store",
                "entity_picture": "/api/camera_proxy/camera.garage?token=camera-token-do-not-store",
            },
        }
    )
    nodes, _edges, _warnings = build_graph(raw)
    blob = json.dumps([{"id": node.node_id, "attrs": node.attrs, "state": node.state_summary} for node in nodes])
    assert "camera-token-do-not-store" not in blob
    assert "configuration_url" not in blob
    assert "person@example.com" not in blob
    assert "latitude" not in blob
    assert "longitude" not in blob
    phone = next(node for node in nodes if node.node_id == "entity:device_tracker.jordan_phone")
    assert phone.state_summary == "available"
    person = next(node for node in nodes if node.node_id == "entity:person.jordan_hale")
    assert person.state_summary == "available"
    bridge = next(node for node in nodes if node.node_id == "device:dev_hue_bridge")
    assert bridge.attrs["ip_address"] == "192.0.2.10"
    assert bridge.attrs["mac"] == "02:00:00:00:00:01"
    assert bridge.attrs["serial_number"] == "DEMO-HUE-001"
    assert "http://" not in json.dumps(bridge.attrs)


def test_morning_brief_template_links_and_group_members():
    nodes, edges, _warnings = build_graph(current_raw())
    by_id = {node.node_id: node for node in nodes}
    morning = "entity:automation.morning_brief"
    template_edges = _edges(edges, src=morning, rel="reads_in_template")
    assert {edge.dst for edge in template_edges} >= {
        "entity:input_boolean.guest_mode",
        "entity:sensor.office_temperature",
        "entity:sensor.solar_power",
        "entity:sensor.battery_soc",
        "entity:sensor.grid_power",
    }
    assert all(edge.confidence == "template" for edge in template_edges)
    assert _edges(edges, src=morning, dst="entity:script.announce", rel="calls")[0].confidence == "template"
    explicit = [
        edge
        for edge in edges
        if edge.src == morning and edge.confidence == "explicit" and edge.dst.startswith("entity:")
    ]
    assert explicit == []
    assert _edges(edges, src="entity:light.kitchen_main", dst="entity:group.downstairs_lights", rel="member_of")
    assert by_id["entity:sensor.solar_status"].kind == "helper"
    assert by_id["entity:sensor.office_humidity"].state_summary == "disabled"
    dynamic = [edge for edge in edges if edge.src == "entity:automation.room_temperature_check" and edge.confidence == "dynamic"]
    assert dynamic
    assert all(not edge.dst.startswith("entity:sensor.") or edge.dst == "entity:sensor.office_temperature" for edge in edges if edge.src == "entity:automation.room_temperature_check")


def test_dashboards_navigation_and_events():
    _nodes, edges, _warnings = build_graph(current_raw())
    assert _edges(edges, src="entity:light.kitchen_main", dst="view:wall-home/home", rel="shown_on")
    assert _edges(edges, src="view:wall-home/home", dst="view:wall-home/garage", rel="navigates_to")
    assert _edges(edges, src="entity:script.ring_doorbell", dst="event:doorbell_pressed", rel="fires_event")
    assert _edges(edges, src="entity:automation.doorbell", dst="event:doorbell_pressed", rel="listens_event")
    assert _edges(
        edges,
        src="entity:automation.pantry_motion_light",
        dst="blueprint:homeassistant/motion_light.yaml",
        rel="based_on",
    )
    assert _edges(edges, src="view:energy-dash/overview", dst="dashboard:energy-dash", rel="part_of")
