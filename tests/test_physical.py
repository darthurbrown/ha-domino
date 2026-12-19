"""Physical-device grouping: suggestions, links, rediscovery, impact, inventory."""

from app.db import Database
from app.graph import build_graph
from app.physical import (
    accept_suggestion,
    dismiss_suggestion,
    hardware_keys,
    link_devices,
    list_groups,
    list_suggestions,
    members_of,
    physical_id_for,
    rename_group,
    split_group,
    unlink_device,
)
from fastapi.testclient import TestClient

from app.queries import impact, inventory, node_detail, overview, search
from app.seed import refresh_demo, seed_demo
from app.server import create_app
from fixtures.cedar_house import current_raw


def _db(tmp_path):
    db = Database(tmp_path / "map.db")
    db.migrate()
    seed_demo(db)
    return db


def test_mac_and_serial_keys_are_read_from_stored_registry_fields():
    keys = hardware_keys(
        {
            "macs": ["02:00:00:00:00:10"],
            "serial_number": "DEMO-TV-001",
            "hardware_ids": [{"kind": "zigbee", "value": "02:00:00:00:00:00:00:11"}],
            "identifiers": [["cast", "demo-dev_tv_local"]],
        }
    )
    assert ("mac", "02:00:00:00:00:10") in keys
    assert ("serial", "DEMO-TV-001") in keys
    assert ("zigbee", "02:00:00:00:00:00:00:11") in keys
    assert ("identifier", "cast:demo-dev_tv_local") in keys


def test_cedar_house_suggests_the_ups_pair_and_keeps_the_tv_group(tmp_path):
    db = _db(tmp_path)
    with db._lock:
        suggestions = list_suggestions(db._conn)
        groups = list_groups(db._conn)
        page = overview(db._conn)
    ups = [
        item
        for item in suggestions
        if {device["node_id"] for device in item["devices"] if device}
        >= {"device:dev_ups", "device:dev_ups_snmp"}
    ]
    assert ups
    assert any(item["reason"] == "mac" for item in ups)
    assert len(groups) == 1
    assert groups[0]["name"] == "Living room TV"
    member_ids = {item["node_id"] for item in groups[0]["members"]}
    assert member_ids == {"device:dev_tv_local", "device:dev_tv_homekit"}
    assert page["physical"]["grouped"] == 1
    assert page["physical"]["pending_suggestions"] >= 1
    assert page["physical"]["grouped_hardware"] == 1
    assert page["physical"]["hardware"] == page["physical"]["grouped"] + page["physical"]["ungrouped"]
    assert page["physical"]["services"] >= 1
    assert page["physical"]["hardware"] < page["physical"]["ha_devices"]


def test_manual_link_unlink_rename_and_split(tmp_path):
    db = Database(tmp_path / "map.db")
    db.migrate()
    raw = current_raw()
    nodes, edges, warnings = build_graph(raw)
    db.apply_snapshot(nodes, edges, ha_version="test", duration_ms=0, warnings=warnings, record_changes=False)
    with db._lock:
        group = link_devices(
            db._conn,
            ["device:dev_hue_kitchen", "device:dev_hue_living"],
            name="Downstairs bulbs",
        )
        db._conn.commit()
        physical_id = group["physical_id"]
        assert physical_id_for(db._conn, "device:dev_hue_kitchen") == physical_id
        renamed = rename_group(db._conn, physical_id, "Hall bulbs")
        db._conn.commit()
        assert renamed["name"] == "Hall bulbs"
        leftover = unlink_device(db._conn, physical_id, "device:dev_hue_living")
        db._conn.commit()
    assert leftover is None
    with db._lock:
        assert physical_id_for(db._conn, "device:dev_hue_kitchen") is None
        group = link_devices(
            db._conn,
            ["device:dev_tv_local", "device:dev_tv_homekit"],
            name="Living room TV",
        )
        db._conn.commit()
        split_group(db._conn, group["physical_id"])
        db._conn.commit()
        assert list_groups(db._conn) == []
        assert members_of(db._conn, group["physical_id"]) == []
        revived = [
            item
            for item in list_suggestions(db._conn)
            if {device["node_id"] for device in item["devices"] if device}
            >= {"device:dev_tv_local", "device:dev_tv_homekit"}
        ]
        assert revived


def test_accept_and_dismiss_suggestions(tmp_path):
    db = Database(tmp_path / "map.db")
    db.migrate()
    raw = current_raw()
    nodes, edges, warnings = build_graph(raw)
    db.apply_snapshot(nodes, edges, ha_version="test", duration_ms=0, warnings=warnings, record_changes=False)
    with db._lock:
        suggestions = list_suggestions(db._conn)
        ups = next(
            item
            for item in suggestions
            if {device["node_id"] for device in item["devices"] if device}
            >= {"device:dev_ups", "device:dev_ups_snmp"}
            and item["reason"] == "mac"
        )
        tv = next(
            item
            for item in suggestions
            if {device["node_id"] for device in item["devices"] if device}
            >= {"device:dev_tv_local", "device:dev_tv_homekit"}
            and item["reason"] == "mac"
        )
        dismiss_suggestion(db._conn, tv["suggestion_id"])
        accepted = accept_suggestion(db._conn, ups["suggestion_id"], name="PowerKeep UPS")
        db._conn.commit()
        pending = list_suggestions(db._conn)
        groups = list_groups(db._conn)
    assert accepted["name"] == "PowerKeep UPS"
    assert all(item["suggestion_id"] != tv["suggestion_id"] for item in pending)
    assert any(group["name"] == "PowerKeep UPS" for group in groups)


def test_grouping_survives_rediscovery_and_keeps_purchase_notes(tmp_path):
    db = _db(tmp_path)
    with db._lock:
        physical_id = physical_id_for(db._conn, "device:dev_tv_local")
        before = db.manual_for(physical_id)
    assert before is not None
    assert before["store"] == "Example Parts Co"
    refresh_demo(db)
    with db._lock:
        assert physical_id_for(db._conn, "device:dev_tv_local") == physical_id
        assert physical_id_for(db._conn, "device:dev_tv_homekit") == physical_id
        after = db.manual_for(physical_id)
        detail = node_detail(db._conn, physical_id)
    assert after["notes"] == before["notes"]
    assert detail["manual"]["store"] == "Example Parts Co"
    assert {item["node_id"] for item in detail["physical"]["members"]} == {
        "device:dev_tv_local",
        "device:dev_tv_homekit",
    }

    raw = current_raw()
    raw["devices"] = [device for device in raw["devices"] if device["id"] != "dev_tv_homekit"]
    raw["entities"] = [entity for entity in raw["entities"] if entity.get("device_id") != "dev_tv_homekit"]
    nodes, edges, warnings = build_graph(raw)
    db.apply_snapshot(nodes, edges, ha_version="test", duration_ms=0, warnings=warnings, record_changes=True)
    with db._lock:
        assert physical_id_for(db._conn, "device:dev_tv_local") == physical_id
        gone = node_detail(db._conn, "device:dev_tv_homekit")
        kept = db.manual_for(physical_id)
    assert gone["node"]["present"] is False
    assert kept["order_number"] == "EP-5700"

    raw = current_raw()
    extra = dict(next(device for device in raw["devices"] if device["id"] == "dev_tv_local"))
    extra["id"] = "dev_tv_matter"
    extra["name"] = "Living room TV Matter"
    extra["config_entries"] = ["ce_matter"]
    extra["identifiers"] = [["matter", "demo-dev_tv_matter"]]
    raw["devices"].append(extra)
    nodes, edges, warnings = build_graph(raw)
    db.apply_snapshot(nodes, edges, ha_version="test", duration_ms=0, warnings=warnings, record_changes=True)
    with db._lock:
        suggestions = list_suggestions(db._conn)
        still = physical_id_for(db._conn, "device:dev_tv_local")
    assert still == physical_id
    added = [
        item
        for item in suggestions
        if any(device and device["node_id"] == "device:dev_tv_matter" for device in item["devices"])
    ]
    assert added
    assert added[0]["physical_id"] == physical_id


def test_combined_blast_radius_covers_every_grouped_ha_record(tmp_path):
    db = _db(tmp_path)
    with db._lock:
        physical_id = physical_id_for(db._conn, "device:dev_tv_local")
        combined = impact(db._conn, physical_id)
        from_member = impact(db._conn, "device:dev_tv_homekit")
        local_only_entities = {
            "entity:media_player.living_room_tv",
            "entity:sensor.living_room_tv_battery",
            "entity:media_player.living_room_television",
            "entity:remote.living_room_tv",
        }
    lost = {node["node_id"] for node in combined["lost"]}
    assert combined["root"]["kind"] == "physical_device"
    assert combined["root"]["name"] == "Living room TV"
    assert combined["physical"]["physical_id"] == physical_id
    assert "device:dev_tv_local" in lost
    assert "device:dev_tv_homekit" in lost
    assert local_only_entities <= lost
    member_lost = {node["node_id"] for node in from_member["lost"]}
    assert from_member["root"]["node_id"] == physical_id
    assert local_only_entities <= member_lost
    battery = next(node for node in combined["lost"] if node["node_id"] == "entity:sensor.living_room_tv_battery")
    assert battery["name"] == "Battery"
    assert battery["device_name"] == "Living room TV"


def test_purchase_records_consolidate_onto_the_physical_device(tmp_path):
    db = Database(tmp_path / "map.db")
    db.migrate()
    raw = current_raw()
    nodes, edges, warnings = build_graph(raw)
    db.apply_snapshot(nodes, edges, ha_version="test", duration_ms=0, warnings=warnings, record_changes=False)
    db.upsert_manual(
        "device:dev_ups",
        {
            "purchase_date": "2024-01-02",
            "store": "PowerKeep Store",
            "order_number": "PK-9",
            "price": "189.00",
            "warranty_end": "2026-01-02",
            "notes": "NUT record",
        },
    )
    db.upsert_manual(
        "device:dev_ups_snmp",
        {
            "purchase_date": "",
            "store": "",
            "order_number": "",
            "price": "",
            "warranty_end": "",
            "notes": "SNMP record",
        },
    )
    with db._lock:
        group = link_devices(db._conn, ["device:dev_ups", "device:dev_ups_snmp"], name="PowerKeep UPS")
        db._conn.commit()
        physical_id = group["physical_id"]
        manual = db.manual_for(physical_id)
        rows = inventory(db._conn)
        detail = node_detail(db._conn, "device:dev_ups_snmp")
    assert manual["store"] == "PowerKeep Store"
    assert manual["order_number"] == "PK-9"
    assert "NUT record" in manual["notes"]
    assert "SNMP record" in manual["notes"]
    names = {row["name"] for row in rows}
    assert "PowerKeep UPS" in names
    assert "PowerKeep UPS SNMP" not in names
    assert detail["manual"]["store"] == "PowerKeep Store"
    physical_rows = [row for row in rows if row["node_id"] == physical_id]
    assert physical_rows and physical_rows[0]["warranty_end"] == "2026-01-02"


def test_search_finds_physical_devices_and_member_records(tmp_path):
    db = _db(tmp_path)
    with db._lock:
        found = search(db._conn, q="living room tv")
        kinds = search(db._conn, kind="physical_device")
        battery = search(db._conn, q="battery")
    names = {item["name"] for item in found["results"]}
    assert "Living room TV" in names
    assert any(item["kind"] == "physical_device" for item in kinds["results"])
    parents = {item.get("device_name") for item in battery["results"] if item["name"] == "Battery"}
    assert "Hall motion" in parents or "SunForge inverter" in parents or "Living room TV" in parents


def test_physical_api_link_and_combined_impact(tmp_path):
    db = _db(tmp_path)

    async def refresher():
        return current_raw()

    client = TestClient(create_app(db=db, dev=True, refresher=refresher, enable_scheduler=False))
    listed = client.get("/api/physical").json()
    assert listed["counts"]["grouped"] == 1
    assert listed["suggestions"]
    physical_id = listed["groups"][0]["physical_id"]
    impact_page = client.get("/api/impact", params={"id": "device:dev_tv_local"}).json()
    assert impact_page["root"]["node_id"] == physical_id
    assert impact_page["physical"]["name"] == "Living room TV"
    saved = client.put(
        "/api/inventory",
        json={"node_id": "device:dev_tv_homekit", "notes": "Updated on the HomeKit record"},
    )
    assert saved.status_code == 200
    detail = client.get("/api/node", params={"id": physical_id}).json()
    assert "Updated on the HomeKit record" in (detail["manual"]["notes"] or "")
    renamed = client.post("/api/physical/rename", json={"physical_id": physical_id, "name": "Lounge TV"})
    assert renamed.status_code == 200
    assert renamed.json()["name"] == "Lounge TV"
