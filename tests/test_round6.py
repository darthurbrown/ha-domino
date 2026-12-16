"""Ignored discoveries, and addresses hidden inside names while sharing."""

from fastapi.testclient import TestClient

from app.db import Database
from app.graph import build_graph
from app.privacy import mask_text
from app.queries import findings, overview
from app.server import create_app
from fixtures.cedar_house import current_raw

DEVICE_NAME = "Office lamp tasmota_198.51.100.20"
ENTRY_TITLE = "Shelly plug_aa:bb:cc:dd:ee:10"
FRIENDLY_NAME = "Office lamp 203.0.113.10:6053"
REGISTRY_NAME = "Power AA-BB-CC-DD-EE-11"
ORIGINAL_NAME = "orig_esp32_aabbccddeeff"


def test_ignored_discoveries_are_not_failures(demo_db):
    nodes, _edges, _warnings = build_graph(current_raw())
    by_id = {node.node_id: node for node in nodes}
    assert by_id["config_entry:ce_ignore_plug"].attrs["source"] == "ignore"
    assert by_id["config_entry:ce_ignore_plug"].state_summary == "not_loaded"
    assert by_id["integration:shelly"].state_summary == "loaded"
    assert by_id["integration:nut"].state_summary == "setup_retry"

    only, _edges, _warnings = build_graph(
        {
            "config_entries": [
                {
                    "entry_id": "ce_only",
                    "domain": "esphome",
                    "title": "Kitchen esp32_aabbccddeeff",
                    "state": "not_loaded",
                    "source": "ignore",
                }
            ]
        }
    )
    only_by_id = {node.node_id: node for node in only}
    assert only_by_id["integration:esphome"].state_summary == "ignored"

    with demo_db._lock:
        page = overview(demo_db._conn)
        report = findings(demo_db._conn)
    attention = {item["node_id"] for item in page["attention"]}
    assert "config_entry:ce_nut" in attention
    assert "config_entry:ce_ignore_plug" not in attention
    assert [item["node_id"] for item in page["ignored"]] == ["config_entry:ce_ignore_plug"]

    integrations = {item["node"]["node_id"] for item in report["integrations"]}
    problems = {item["node"]["node_id"] for item in report["problems"]}
    assert "config_entry:ce_nut" in integrations
    assert "config_entry:ce_ignore_plug" not in integrations
    assert "config_entry:ce_ignore_plug" not in problems
    assert [item["node"]["node_id"] for item in report["ignored"]] == ["config_entry:ce_ignore_plug"]
    assert "entity:sensor.ups_status" in problems
    assert any(item["node"]["node_id"] == "device:dev_shelf_charger" for item in report["expected_offline"])


def test_share_mode_masks_addresses_inside_names_and_titles(tmp_path):
    assert mask_text(DEVICE_NAME) == "Office lamp tasmota_" + mask_text("198.51.100.20")
    assert mask_text("aa:bb:cc:dd:ee:10") in mask_text(ENTRY_TITLE)
    assert mask_text("aa:bb:cc:dd:ee:10") == mask_text("AA-BB-CC-DD-EE-10") == mask_text("aabbccddee10")
    assert mask_text(FRIENDLY_NAME) == "Office lamp " + mask_text("203.0.113.10") + ":6053"
    assert mask_text(REGISTRY_NAME) == "Power " + mask_text("aa:bb:cc:dd:ee:11")
    assert mask_text(ORIGINAL_NAME) == "orig_esp32_" + mask_text("aa:bb:cc:dd:ee:ff")
    assert mask_text("sensor aa.bb.cc.dd.ee.ff") == "sensor " + mask_text("aa:bb:cc:dd:ee:ff")
    assert mask_text("aa:bb:cc:dd:ee:10") != mask_text("aa:bb:cc:dd:ee:11")
    assert mask_text(mask_text(DEVICE_NAME)) == mask_text(DEVICE_NAME)
    assert "198.51.100.20" not in mask_text(DEVICE_NAME)
    assert mask_text("device " + "a" * 32) == "device " + "a" * 32
    assert mask_text("DEMO-HUE-001") == "DEMO-HUE-001"

    raw = current_raw()
    device = next(item for item in raw["devices"] if item["id"] == "dev_shelly_office")
    device["name_by_user"] = DEVICE_NAME
    entry = next(item for item in raw["config_entries"] if item["entry_id"] == "ce_shelly")
    entry["title"] = ENTRY_TITLE
    lamp = next(item for item in raw["entities"] if item["entity_id"] == "switch.office_lamp")
    lamp["name"] = ""
    lamp["original_name"] = ""
    power = next(item for item in raw["entities"] if item["entity_id"] == "sensor.office_plug_power")
    power["name"] = REGISTRY_NAME
    power["original_name"] = ORIGINAL_NAME
    for state in raw["states"]:
        if state["entity_id"] == "switch.office_lamp":
            state["attributes"]["friendly_name"] = FRIENDLY_NAME

    db = Database(tmp_path / "map.db")
    db.migrate()
    nodes, edges, warnings = build_graph(raw)
    db.apply_snapshot(nodes, edges, ha_version="test", duration_ms=0, warnings=warnings, record_changes=False)

    async def refresher():
        return raw

    client = TestClient(create_app(db=db, dev=True, refresher=refresher, enable_scheduler=False))
    open_device = client.get("/api/node", params={"id": "device:dev_shelly_office"}).json()["node"]
    open_entry = client.get("/api/node", params={"id": "config_entry:ce_shelly"}).json()["node"]
    open_lamp = client.get("/api/node", params={"id": "entity:switch.office_lamp"}).json()["node"]
    open_power = client.get("/api/node", params={"id": "entity:sensor.office_plug_power"}).json()["node"]
    assert open_device["name"] == DEVICE_NAME
    assert open_device["attrs"]["ip_address"] == "192.0.2.22"
    assert open_entry["name"] == ENTRY_TITLE
    assert open_lamp["name"] == FRIENDLY_NAME
    assert open_power["name"] == REGISTRY_NAME
    assert open_power["attrs"]["original_name"] == ORIGINAL_NAME
    plain_csv = client.get("/api/inventory.csv").text
    assert "198.51.100.20" in plain_csv
    assert "192.0.2.22" in plain_csv
    found = client.get("/api/search", params={"q": "198.51.100.20"}).json()
    assert found["results"][0]["name"] == DEVICE_NAME

    saved = client.put("/api/settings", json={"privacy_mode": False})
    assert saved.json()["privacy_mode"] is False

    client.put("/api/settings", json={"privacy_mode": True})
    hidden_device = client.get("/api/node", params={"id": "device:dev_shelly_office"})
    hidden_entry = client.get("/api/node", params={"id": "config_entry:ce_shelly"})
    hidden_lamp = client.get("/api/node", params={"id": "entity:switch.office_lamp"})
    hidden_power = client.get("/api/node", params={"id": "entity:sensor.office_plug_power"})
    assert hidden_device.json()["node"]["name"] == mask_text(DEVICE_NAME)
    assert hidden_device.json()["node"]["attrs"]["ip_address"] == mask_text("192.0.2.22")
    assert "198.51.100.20" not in hidden_device.text
    assert "192.0.2.22" not in hidden_device.text
    assert hidden_entry.json()["node"]["name"] == mask_text(ENTRY_TITLE)
    assert "aa:bb:cc:dd:ee:10" not in hidden_entry.text.lower()
    assert hidden_lamp.json()["node"]["name"] == mask_text(FRIENDLY_NAME)
    assert "203.0.113.10" not in hidden_lamp.text
    assert hidden_power.json()["node"]["name"] == mask_text(REGISTRY_NAME)
    assert hidden_power.json()["node"]["attrs"]["original_name"] == mask_text(ORIGINAL_NAME)
    assert "aa-bb-cc-dd-ee-11" not in hidden_power.text.lower()
    assert "aabbccddeeff" not in hidden_power.text.lower()
    masked_csv = client.get("/api/inventory.csv").text
    assert "198.51.100.20" not in masked_csv
    assert "192.0.2.22" not in masked_csv
    assert mask_text(DEVICE_NAME) in masked_csv
    masked_search = client.get("/api/search", params={"q": "198.51.100.20"}).json()
    assert masked_search["results"][0]["name"] == mask_text(DEVICE_NAME)
    assert "198.51.100.20" not in masked_search["results"][0]["name"]
