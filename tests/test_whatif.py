"""What-if simulation over Cedar House: add, swap, upgrade, and replacement steps."""

from fastapi.testclient import TestClient

from app.db import Database
from app.graph import build_graph
from app.physical import physical_id_for
from app.server import create_app
from app.whatif import list_whatif_hardware, simulate, spec_from_mapping
from fixtures.cedar_house import current_raw


def _app(demo_db):
    async def refresher():
        return current_raw()

    return create_app(db=demo_db, dev=True, refresher=refresher, enable_scheduler=False)


def _ids(rows):
    found = set()
    for row in rows or []:
        node = row.get("node") if isinstance(row, dict) and "node" in row else row
        if isinstance(node, dict) and node.get("node_id"):
            found.add(node["node_id"])
        elif isinstance(row, dict) and row.get("node_id"):
            found.add(row["node_id"])
    return found


def _remap_names(rows):
    return {((row.get("node") or {}).get("node_id"), (row.get("old_entity") or {}).get("node_id")) for row in rows or []}


def test_swap_kitchen_light_lists_remap_targets(demo_db):
    with demo_db._lock:
        result = simulate(
            demo_db._conn,
            spec_from_mapping(
                {
                    "action": "swap",
                    "source": "device:dev_hue_kitchen",
                    "target": "device:dev_hue_living",
                    "steps": True,
                }
            ),
        )
    assert result["read_only"] is True
    assert result["source"]["node_id"] == "device:dev_hue_kitchen"
    mapping = {(item["from"]["node_id"], (item.get("to") or {}).get("node_id")) for item in result["entities"]["mapping"] if item.get("from")}
    assert ("entity:light.kitchen_main", "entity:light.living_room") in mapping
    remap_nodes = {row["node"]["node_id"] for row in result["needs_remap"]}
    assert "entity:script.evening_lights" in remap_nodes
    assert "entity:scene.movie_time" in remap_nodes or "entity:scene.night" in remap_nodes
    assert any(node_id.startswith("view:") for node_id in remap_nodes)
    assert result["affected"]["direct"]
    assert result["steps"]
    titles = " ".join(step["title"] for step in result["steps"])
    assert "Remap everything that still points at the old entities" in titles
    step_text = " ".join(
        item.get("name") or ""
        for step in result["steps"]
        for item in step.get("items") or []
    )
    assert "Evening lights" in step_text or "evening_lights" in step_text.lower() or any(
        "evening" in (item.get("name") or "").lower()
        for step in result["steps"]
        for item in step.get("items") or []
    )


def test_upgrade_keeps_ids_and_marks_surviving_references(demo_db):
    with demo_db._lock:
        result = simulate(
            demo_db._conn,
            spec_from_mapping({"action": "upgrade", "source": "device:dev_motion_hall", "steps": True}),
        )
    assert result["keep_ids"] is True
    assert all(item["status"] == "keep" for item in result["entities"]["mapping"] if item.get("from"))
    assert result["needs_remap"] == []
    survive_nodes = {row["node"]["node_id"] for row in result["survives"]}
    assert "entity:automation.evening_hall_lights" in survive_nodes
    assert "entity:automation.pantry_motion_light" in survive_nodes
    assert any(node_id.startswith("view:") for node_id in survive_nodes)
    assert any("Keep the old entity ids" in step["title"] for step in result["steps"])


def test_upgrade_onto_another_motion_sensor_maps_by_device_class(demo_db):
    with demo_db._lock:
        result = simulate(
            demo_db._conn,
            spec_from_mapping(
                {
                    "action": "upgrade",
                    "source": "device:dev_motion_hall",
                    "target": "device:dev_motion_bed",
                    "keep_ids": False,
                }
            ),
        )
    mapping = {
        item["from"]["node_id"]: (item.get("to") or {}).get("node_id")
        for item in result["entities"]["mapping"]
        if item.get("from")
    }
    assert mapping["entity:binary_sensor.hall_motion"] == "entity:binary_sensor.bedroom_motion"
    assert mapping["entity:sensor.hall_motion_battery"] == "entity:sensor.bedroom_motion_battery"
    remap_nodes = {row["node"]["node_id"] for row in result["needs_remap"]}
    assert "entity:automation.evening_hall_lights" in remap_nodes
    hall = next(row for row in result["needs_remap"] if row["old_entity"]["node_id"] == "entity:binary_sensor.hall_motion")
    assert hall["new_entity"]["node_id"] == "entity:binary_sensor.bedroom_motion"
    assert hall["needs_remap"] is True


def test_physical_tv_swap_covers_every_grouped_ha_record(demo_db):
    with demo_db._lock:
        physical_id = physical_id_for(demo_db._conn, "device:dev_tv_local")
        from_member = simulate(
            demo_db._conn,
            spec_from_mapping(
                {
                    "action": "swap",
                    "source": "device:dev_tv_homekit",
                    "target": "device:dev_media_player",
                    "steps": True,
                }
            ),
        )
        from_physical = simulate(
            demo_db._conn,
            spec_from_mapping({"action": "swap", "source": physical_id, "steps": True}),
        )
    source_entities = {item["node_id"] for item in from_member["entities"]["source"]}
    assert from_member["source"]["kind"] == "physical_device"
    assert from_member["source"]["name"] == "Living room TV"
    assert {
        "entity:media_player.living_room_tv",
        "entity:sensor.living_room_tv_battery",
        "entity:media_player.living_room_television",
        "entity:remote.living_room_tv",
    } <= source_entities
    physical_entities = {item["node_id"] for item in from_physical["entities"]["source"]}
    assert source_entities == physical_entities
    member_names = " ".join(
        item.get("name") or ""
        for step in from_member["steps"]
        for item in step.get("items") or []
    )
    assert "Living room TV" in member_names or "Living Room Television" in member_names
    assert from_member["steps"][0]["detail"].count("HA device") or "2 HA device records" in from_member["steps"][0]["detail"]


def test_add_similar_kitchen_light_lists_places_to_include_it(demo_db):
    with demo_db._lock:
        result = simulate(
            demo_db._conn,
            spec_from_mapping(
                {
                    "action": "add",
                    "source": "device:dev_hue_kitchen",
                    "name": "Kitchen lamp",
                    "area": "area:kitchen",
                    "steps": True,
                }
            ),
        )
    assert result["action"] == "add"
    assert result["target"]["name"] == "Kitchen lamp"
    assert result["entities"]["target"]
    include_nodes = {row["node"]["node_id"] for row in result["include"]}
    assert "entity:script.evening_lights" in include_nodes
    assert any(node_id.startswith("view:") for node_id in include_nodes)
    assert result["steps"]
    assert "Refresh Domino" in result["steps"][-1]["title"]


def test_simulation_does_not_change_the_stored_map(demo_db):
    with demo_db._lock:
        before_nodes = demo_db._conn.execute("SELECT COUNT(*) AS n FROM nodes").fetchone()["n"]
        before_edges = demo_db._conn.execute("SELECT COUNT(*) AS n FROM edges").fetchone()["n"]
        before_snaps = demo_db._conn.execute("SELECT COUNT(*) AS n FROM snapshots").fetchone()["n"]
        simulate(
            demo_db._conn,
            spec_from_mapping(
                {
                    "action": "swap",
                    "source": "device:dev_hue_kitchen",
                    "target": "device:dev_hue_living",
                    "steps": True,
                }
            ),
        )
        after_nodes = demo_db._conn.execute("SELECT COUNT(*) AS n FROM nodes").fetchone()["n"]
        after_edges = demo_db._conn.execute("SELECT COUNT(*) AS n FROM edges").fetchone()["n"]
        after_snaps = demo_db._conn.execute("SELECT COUNT(*) AS n FROM snapshots").fetchone()["n"]
    assert (before_nodes, before_edges, before_snaps) == (after_nodes, after_edges, after_snaps)


def test_whatif_api_and_print_page(demo_db):
    client = TestClient(_app(demo_db))
    page = client.get("/")
    assert 'href="#/whatif"' in page.text
    missing = client.get("/api/whatif", params={"action": "swap"})
    assert missing.status_code == 400
    unknown = client.get("/api/whatif", params={"action": "swap", "source": "device:missing"})
    assert unknown.status_code == 404
    swap = client.get(
        "/api/whatif",
        params={
            "action": "swap",
            "source": "device:dev_hue_kitchen",
            "target": "device:dev_hue_living",
            "steps": "1",
        },
    )
    assert swap.status_code == 200
    body = swap.json()
    assert body["action"] == "swap"
    assert body["steps"]
    printed = client.get(
        "/print/whatif",
        params={
            "action": "upgrade",
            "source": "device:dev_motion_hall",
            "steps": "1",
        },
    )
    assert printed.status_code == 200
    assert "What if this device is upgraded" in printed.text
    assert "does not change Home Assistant" in printed.text
    posted = client.post(
        "/api/whatif",
        json={"action": "add", "name": "Hall lamp", "entities": ["light.hall_lamp"], "area": "area:hall"},
    )
    assert posted.status_code == 200
    assert posted.json()["entities"]["target"][0]["entity_id"] == "light.hall_lamp"


def _hardware_names(payload):
    return {item["name"] for item in payload["devices"]}


def _hardware_ids(payload):
    return {item["node_id"] for item in payload["devices"]}


def test_hardware_picker_lists_parent_hardware_not_parts(demo_db):
    with demo_db._lock:
        empty = list_whatif_hardware(demo_db._conn)
        pv = list_whatif_hardware(demo_db._conn, q="PV channel")
        temperature = list_whatif_hardware(demo_db._conn, q="Office temperature")
        television = list_whatif_hardware(demo_db._conn, q="Television")
        kitchen = list_whatif_hardware(demo_db._conn, q="Kitchen main light")
        ups = list_whatif_hardware(demo_db._conn, q="PowerKeep UPS")
        physical_id = physical_id_for(demo_db._conn, "device:dev_tv_local")
    names = _hardware_names(empty)
    ids = _hardware_ids(empty)
    assert empty["total"] == len(empty["devices"])
    assert empty["total"] >= 20
    assert "Kitchen main light" in names
    assert "Hall motion" in names
    assert "Office climate" in names
    assert "SunForge inverter" in names
    assert "Hue Bridge" in names
    assert "Living room TV" in names
    assert physical_id in ids
    assert "PV channel 1" not in names
    assert "Office temperature" not in names
    assert "Battery" not in names
    assert "Living Room Television" not in names
    assert "device:dev_tv_local" not in ids
    assert "device:dev_tv_homekit" not in ids
    assert "device:dev_sunforge_pv" not in ids
    assert "HASS Bridge: Demo" not in names
    assert "Home Assistant Core" not in names
    assert "Retired plug" not in names
    assert all(item["kind"] in {"device", "physical_device"} for item in empty["devices"])
    assert _hardware_names(pv) == {"SunForge inverter"}
    assert _hardware_names(temperature) == {"Office climate"}
    assert _hardware_names(television) == {"Living room TV"}
    assert "Kitchen main light" in _hardware_names(kitchen)
    assert len(ups["devices"]) == 1
    assert ups["devices"][0]["name"] == "PowerKeep UPS"


def test_selecting_a_child_or_sensor_simulates_the_parent_hardware(demo_db):
    with demo_db._lock:
        from_child = simulate(
            demo_db._conn,
            spec_from_mapping({"action": "upgrade", "source": "device:dev_sunforge_pv"}),
        )
        from_sensor = simulate(
            demo_db._conn,
            spec_from_mapping({"action": "swap", "source": "entity:sensor.office_temperature"}),
        )
    assert from_child["source"]["node_id"] == "device:dev_sunforge"
    assert from_child["requested"]["node_id"] == "device:dev_sunforge_pv"
    child_entities = {item["node_id"] for item in from_child["entities"]["source"]}
    assert "entity:sensor.pv_channel_1_power" in child_entities
    assert "entity:sensor.solar_power" in child_entities
    assert from_sensor["source"]["node_id"] == "device:dev_climate_office"


def _split_hardware_db(tmp_path):
    raw = {
        "areas": [
            {"area_id": "garage", "name": "Garage"},
            {"area_id": "family_room", "name": "Family Room"},
            {"area_id": "master_bedroom", "name": "Master Bedroom"},
        ],
        "config_entries": [
            {"entry_id": "ce_shelly", "domain": "shelly", "title": "Shelly", "state": "loaded"},
            {"entry_id": "ce_victron", "domain": "victron_gx", "title": "Victron GX", "state": "loaded"},
            {"entry_id": "ce_zha", "domain": "zha", "title": "ZHA", "state": "loaded"},
            {"entry_id": "ce_esphome", "domain": "esphome", "title": "ESPHome", "state": "loaded"},
            {"entry_id": "ce_smartthings", "domain": "smartthings", "title": "SmartThings", "state": "loaded"},
            {"entry_id": "ce_cast", "domain": "cast", "title": "Cast", "state": "loaded"},
            {"entry_id": "ce_samsung", "domain": "samsungtv", "title": "Samsung TV", "state": "loaded"},
            {"entry_id": "ce_sonos", "domain": "sonos", "title": "Sonos", "state": "loaded"},
            {"entry_id": "ce_mass", "domain": "music_assistant", "title": "Music Assistant", "state": "loaded"},
            {"entry_id": "ce_ble", "domain": "private_ble_device", "title": "Private BLE Device", "state": "loaded"},
            {"entry_id": "ce_android", "domain": "androidtv", "title": "Android TV", "state": "loaded"},
            {"entry_id": "ce_mobile", "domain": "mobile_app", "title": "Mobile App", "state": "loaded"},
            {"entry_id": "ce_apple", "domain": "apple_tv", "title": "Apple TV", "state": "loaded"},
            {"entry_id": "ce_netatmo", "domain": "netatmo", "title": "Netatmo", "state": "loaded"},
        ],
        "manifests": [
            {"domain": "shelly", "name": "Shelly", "dependencies": []},
            {"domain": "victron_gx", "name": "Victron GX", "dependencies": []},
            {"domain": "zha", "name": "ZHA", "dependencies": []},
            {"domain": "esphome", "name": "ESPHome", "dependencies": []},
            {"domain": "smartthings", "name": "SmartThings", "dependencies": []},
            {"domain": "cast", "name": "Cast", "dependencies": []},
            {"domain": "samsungtv", "name": "Samsung TV", "dependencies": []},
            {"domain": "sonos", "name": "Sonos", "dependencies": []},
            {"domain": "music_assistant", "name": "Music Assistant", "dependencies": ["sonos"]},
            {"domain": "private_ble_device", "name": "Private BLE Device", "dependencies": []},
            {"domain": "androidtv", "name": "Android TV", "dependencies": []},
            {"domain": "mobile_app", "name": "Mobile App", "dependencies": []},
            {"domain": "apple_tv", "name": "Apple TV", "dependencies": []},
            {"domain": "netatmo", "name": "Netatmo", "dependencies": []},
        ],
        "devices": [
            {
                "id": "dev_3em",
                "name": "Grid Meter",
                "manufacturer": "Shelly",
                "model": "Pro 3EM",
                "area_id": "garage",
                "config_entries": ["ce_shelly"],
                "connections": [["mac", "8C:4F:00:8F:A5:54"]],
                "identifiers": [["shelly", "3em"]],
                "labels": [],
            },
            {
                "id": "dev_3em_esphome",
                "name": "shellypro3em-8c4f008fa554",
                "manufacturer": "Shelly",
                "model": "Pro 3EM",
                "area_id": "garage",
                "via_device_id": "dev_3em",
                "config_entries": ["ce_esphome"],
                "connections": [["mac", "8C:4F:00:8F:A5:56"]],
                "identifiers": [["esphome", "shellypro3em-8c4f008fa554"]],
                "labels": [],
            },
            {
                "id": "dev_grid_l1",
                "name": "Grid L1",
                "manufacturer": "Shelly",
                "model": "Pro 3EM",
                "area_id": "garage",
                "parent_device_id": "dev_3em",
                "config_entries": ["ce_shelly"],
                "connections": [],
                "identifiers": [["shelly", "3em-l1"]],
                "labels": [],
            },
            {
                "id": "dev_cerbo",
                "name": "Cerbo-S GX",
                "manufacturer": "Victron",
                "model": "Cerbo GX",
                "serial_number": "c0619ab2b1b3",
                "area_id": "garage",
                "config_entries": ["ce_victron"],
                "connections": [],
                "identifiers": [["victron_gx", "c0619ab2b1b3"]],
                "labels": [],
            },
            {
                "id": "dev_gx_relay_1",
                "name": "GX internal relay 1",
                "manufacturer": "Victron",
                "model": "Cerbo GX",
                "area_id": "garage",
                "via_device_id": "dev_cerbo",
                "config_entries": ["ce_victron"],
                "connections": [],
                "identifiers": [["victron_gx", "switch_0"]],
                "labels": [],
            },
            {
                "id": "dev_gx_relay_2",
                "name": "GX internal relay 2",
                "manufacturer": "Victron",
                "model": "Cerbo GX",
                "area_id": "garage",
                "via_device_id": "dev_cerbo",
                "config_entries": ["ce_victron"],
                "connections": [],
                "identifiers": [["victron_gx", "switch_1"]],
                "labels": [],
            },
            {
                "id": "dev_tv",
                "name": '65" QLED',
                "manufacturer": "Samsung",
                "model": "QLED",
                "area_id": "garage",
                "disabled_by": "user",
                "config_entries": ["ce_smartthings"],
                "connections": [],
                "identifiers": [["smartthings", "tv-disabled"]],
                "labels": [],
            },
            {
                "id": "dev_tv_smart",
                "name": "65 QLED Smart",
                "manufacturer": "Samsung Electronics",
                "model": "QN65Q70CAFXZA",
                "area_id": "garage",
                "config_entries": ["ce_smartthings"],
                "connections": [["mac", "E0:03:6B:2F:00:02"]],
                "identifiers": [["smartthings", "44788301-de45-4e3d-a0e8-d64da3def471"]],
                "labels": [],
            },
            {
                "id": "dev_tv_hub",
                "name": 'Hub - 65" QLED',
                "manufacturer": "Samsung Electronics",
                "model": "QN65Q70CAFXZA",
                "area_id": "garage",
                "config_entries": ["ce_smartthings"],
                "connections": [["mac", "E0:03:6B:2F:00:02"]],
                "identifiers": [["smartthings", "tv-hub"]],
                "labels": [],
            },
            {
                "id": "dev_tv_cast",
                "name": '65" QLED',
                "manufacturer": "Samsung Electronics",
                "model": "QN65Q70CAFXZA",
                "area_id": "garage",
                "config_entries": ["ce_cast"],
                "connections": [["mac", "E0:03:6B:2F:00:02"]],
                "identifiers": [["cast", "tv"]],
                "labels": [],
            },
            {
                "id": "dev_tv_local",
                "name": '65" QLED (Local)',
                "manufacturer": "Samsung Electronics",
                "model": "QN65Q70CAFXZA",
                "area_id": "garage",
                "config_entries": ["ce_samsung"],
                "connections": [["mac", "E0:03:6B:2F:00:02"]],
                "identifiers": [["samsungtv", "44788301-de45-4e3d-a0e8-d64da3def471"]],
                "labels": [],
            },
            {
                "id": "dev_tv_mass",
                "name": '65" QLED',
                "manufacturer": "Samsung",
                "model": "QCQ70",
                "config_entries": ["ce_mass"],
                "connections": [],
                "identifiers": [["music_assistant", "up136f5b22"]],
                "labels": [],
            },
            {
                "id": "dev_tv_sound",
                "name": 'Sound Sensor - 65" QLED',
                "manufacturer": "Samsung",
                "model": "QLED",
                "area_id": "garage",
                "disabled_by": "user",
                "via_device_id": "dev_tv",
                "config_entries": ["ce_smartthings"],
                "connections": [],
                "identifiers": [["smartthings", "tv-sound"]],
                "labels": [],
            },
            {
                "id": "dev_tv_light",
                "name": 'Light Sensor - 65" QLED',
                "manufacturer": "Samsung",
                "model": "QLED",
                "area_id": "garage",
                "disabled_by": "user",
                "via_device_id": "dev_tv",
                "config_entries": ["ce_smartthings"],
                "connections": [],
                "identifiers": [["smartthings", "tv-light"]],
                "labels": [],
            },
            {
                "id": "dev_coffee",
                "name": "Coffee Light",
                "manufacturer": "Example",
                "model": "Bulb",
                "area_id": "garage",
                "config_entries": ["ce_zha"],
                "connections": [],
                "identifiers": [["zha", "coffee"]],
                "labels": [],
            },
            {
                "id": "dev_coffee_st",
                "name": "Coffee Light",
                "manufacturer": "Example",
                "model": "Bulb",
                "area_id": "garage",
                "disabled_by": "user",
                "config_entries": ["ce_smartthings"],
                "connections": [],
                "identifiers": [["smartthings", "coffee"]],
                "labels": [],
            },
            {
                "id": "dev_family_light",
                "name": "Family Room",
                "manufacturer": "Example",
                "model": "Light",
                "area_id": "garage",
                "config_entries": ["ce_zha"],
                "connections": [],
                "identifiers": [["zha", "family-light"]],
                "labels": [],
            },
            {
                "id": "dev_family_fan",
                "name": "Family Room",
                "manufacturer": "Example",
                "model": "Fan",
                "area_id": "garage",
                "config_entries": ["ce_zha"],
                "connections": [],
                "identifiers": [["zha", "family-fan"]],
                "labels": [],
            },
            {
                "id": "dev_multiplus",
                "name": "Multiplus-II",
                "manufacturer": "Victron",
                "model": "MultiPlus-II 48/5000",
                "serial_number": "HQ2216KVAV3",
                "area_id": "garage",
                "via_device_id": "dev_cerbo",
                "config_entries": ["ce_victron"],
                "connections": [],
                "identifiers": [["victron_gx", "c0619ab2b1b3_vebus_276"]],
                "labels": [],
            },
            {
                "id": "dev_shunt",
                "name": "SmartShunt",
                "manufacturer": "Victron",
                "model": "SmartShunt 500A",
                "serial_number": "HQ2301C2HTE",
                "area_id": "garage",
                "via_device_id": "dev_cerbo",
                "config_entries": ["ce_victron"],
                "connections": [],
                "identifiers": [["victron_gx", "c0619ab2b1b3_battery_279"]],
                "labels": [],
            },
            {
                "id": "dev_mppt",
                "name": "SmartSolar 250/100",
                "manufacturer": "Victron",
                "model": "SmartSolar MPPT 250/100",
                "serial_number": "HQ252499FNT",
                "area_id": "garage",
                "via_device_id": "dev_cerbo",
                "config_entries": ["ce_victron"],
                "connections": [],
                "identifiers": [["victron_gx", "c0619ab2b1b3_solarcharger_280"]],
                "labels": [],
            },
            {
                "id": "dev_mppt_out",
                "name": "Load output 1",
                "manufacturer": "Victron",
                "model": "SmartSolar MPPT 150/35",
                "area_id": "garage",
                "parent_device_id": "dev_mppt",
                "config_entries": ["ce_victron"],
                "connections": [],
                "identifiers": [["victron_gx", "solarcharger_0-out"]],
                "labels": [],
            },
            {
                "id": "dev_sonos_bed",
                "name": "Sonos Era 100 SL",
                "manufacturer": "Sonos",
                "model": "Era 100 SL",
                "area_id": "garage",
                "config_entries": ["ce_sonos"],
                "connections": [["mac", "F8:5C:24:40:4F:26"]],
                "identifiers": [["sonos", "RINCON_F85C24404F2601400"]],
                "labels": [],
            },
            {
                "id": "dev_sonos_bed_mass",
                "name": "SONOS Era 100 SL",
                "manufacturer": "Sonos",
                "model": "Era 100 SL",
                "area_id": "garage",
                "config_entries": ["ce_mass"],
                "connections": [],
                "identifiers": [["music_assistant", "RINCON_F85C24404F2601400"]],
                "labels": [],
            },
            {
                "id": "dev_sonos_kitchen",
                "name": "Kitchen",
                "manufacturer": "Sonos",
                "model": "Era 100 SL",
                "area_id": "garage",
                "config_entries": ["ce_sonos"],
                "connections": [["mac", "F8:5C:24:40:33:3C"]],
                "identifiers": [["sonos", "RINCON_F85C2440333C01400"]],
                "labels": [],
            },
            {
                "id": "dev_sonos_kitchen_mass",
                "name": "Kitchen",
                "manufacturer": "Sonos",
                "model": "Era 100 SL",
                "area_id": "garage",
                "config_entries": ["ce_mass"],
                "connections": [],
                "identifiers": [["music_assistant", "RINCON_F85C2440333C01400"]],
                "labels": [],
            },
            {
                "id": "dev_voice",
                "name": "esp32-s3-devkitc-1",
                "manufacturer": "Espressif",
                "model": "esp32-s3-devkitc-1",
                "area_id": "garage",
                "config_entries": ["ce_esphome"],
                "connections": [["mac", "20:F8:3B:0B:07:13"]],
                "identifiers": [["esphome", "voice-hw"]],
                "labels": [],
            },
            {
                "id": "dev_voice_mass",
                "name": "home-assistant-voice-0b0713",
                "manufacturer": "ESPHome",
                "model": "Home Assistant Voice",
                "area_id": "garage",
                "config_entries": ["ce_mass"],
                "connections": [],
                "identifiers": [["music_assistant", "upcdebe18c"]],
                "labels": [],
            },
            {
                "id": "dev_ble",
                "name": "Private BLE Device cc56f3",
                "manufacturer": "Example",
                "model": "BLE",
                "area_id": "garage",
                "config_entries": ["ce_ble"],
                "connections": [],
                "identifiers": [["private_ble_device", "cc56f36666168e5e8f2bfeca48cd17a6"]],
                "labels": [],
            },
            {
                "id": "dev_ble_dup",
                "name": "Private BLE Device cc56f3",
                "manufacturer": "Example",
                "model": "BLE",
                "area_id": "garage",
                "config_entries": ["ce_ble"],
                "connections": [],
                "identifiers": [["private_ble_device", "cc56f36666168e5e8f2bfeca48cd17a6"]],
                "labels": [],
            },
            {
                "id": "dev_onn",
                "name": "Android TV",
                "manufacturer": "onn",
                "model": "onn 4K Streaming Device",
                "area_id": "family_room",
                "config_entries": ["ce_android"],
                "connections": [["mac", "B0:2E:BA:9D:66:3F"]],
                "identifiers": [["androidtv", "onn"]],
                "labels": [],
            },
            {
                "id": "dev_onn_mass",
                "name": "Family Room",
                "manufacturer": "onn",
                "model": "onn 4K Streaming Device",
                "config_entries": ["ce_mass"],
                "connections": [],
                "identifiers": [["music_assistant", "upbdc9c1b7"]],
                "labels": [],
            },
            {
                "id": "dev_onn_mobile",
                "name": "Family Room",
                "manufacturer": "onn",
                "model": "onn 4K Streaming Device",
                "config_entries": ["ce_mobile"],
                "connections": [],
                "identifiers": [["mobile_app", "a78b4e7b-d0ac-40aa-b9f5-1ffc94a4c198"]],
                "labels": [],
            },
            {
                "id": "dev_beam",
                "name": "Family Room",
                "manufacturer": "Sonos",
                "model": "Beam",
                "area_id": "family_room",
                "config_entries": ["ce_sonos"],
                "connections": [["mac", "F8:5C:24:40:11:11"]],
                "identifiers": [["sonos", "RINCON_F85C2440111101400"]],
                "labels": [],
            },
            {
                "id": "dev_apple_family",
                "name": "Family Room",
                "manufacturer": "Apple",
                "model": "Apple TV 4K (gen 3)",
                "area_id": "family_room",
                "config_entries": ["ce_apple"],
                "connections": [["mac", "F0:18:98:00:00:01"]],
                "identifiers": [["apple_tv", "family"]],
                "labels": [],
            },
            {
                "id": "dev_apple_master",
                "name": "Master Bedroom",
                "manufacturer": "Apple",
                "model": "Apple TV 4K",
                "area_id": "master_bedroom",
                "config_entries": ["ce_apple"],
                "connections": [["mac", "F0:18:98:00:00:02"]],
                "identifiers": [["apple_tv", "master"]],
                "labels": [],
            },
            {
                "id": "dev_apple_mobile",
                "name": "Apple TV",
                "manufacturer": "Apple",
                "model": "Apple TV",
                "config_entries": ["ce_mobile"],
                "connections": [],
                "identifiers": [["mobile_app", "apple-tv-mobile"]],
                "labels": [],
            },
            {
                "id": "dev_netatmo",
                "name": "Family Room",
                "manufacturer": "Netatmo",
                "model": "Smart Indoor Camera",
                "area_id": "family_room",
                "config_entries": ["ce_netatmo"],
                "connections": [],
                "identifiers": [["netatmo", "family-camera"]],
                "labels": [],
            },
            {
                "id": "dev_mass_dashboard",
                "name": "Family Room",
                "manufacturer": "Music Assistant",
                "model": "Dashboard",
                "config_entries": ["ce_mass"],
                "connections": [],
                "identifiers": [["music_assistant", "dashboard-family"]],
                "labels": [],
            },
            {
                "id": "dev_hall_motion",
                "name": "Hall motion",
                "manufacturer": "Third Reality",
                "model": "3RMS16BZ",
                "area_id": "garage",
                "config_entries": ["ce_zha"],
                "connections": [],
                "identifiers": [["zha", "motion"]],
                "labels": [],
            },
        ],
        "entities": [
            {
                "entity_id": "sensor.grid_l1_power",
                "name": "Grid L1 power",
                "platform": "shelly",
                "device_id": "dev_grid_l1",
                "config_entry_id": "ce_shelly",
                "device_class": "power",
            },
            {
                "entity_id": "sensor.mppt_yield_today",
                "name": "Yield today",
                "platform": "victron_gx",
                "device_id": "dev_mppt",
                "config_entry_id": "ce_victron",
            },
            {
                "entity_id": "media_player.65_qled",
                "name": '65" QLED',
                "platform": "music_assistant",
                "device_id": "dev_tv_mass",
                "config_entry_id": "ce_mass",
            },
            {
                "entity_id": "media_player.googletv6863",
                "name": "Family Room",
                "platform": "music_assistant",
                "device_id": "dev_onn_mass",
                "config_entry_id": "ce_mass",
            },
            {
                "entity_id": "sensor.hall_illuminance",
                "name": "Hall illuminance",
                "platform": "zha",
                "device_id": "dev_hall_motion",
                "config_entry_id": "ce_zha",
                "device_class": "illuminance",
            },
        ],
        "states": [
            {"entity_id": "sensor.grid_l1_power", "state": "120", "attributes": {"friendly_name": "Grid L1 power"}},
            {"entity_id": "sensor.mppt_yield_today", "state": "4.2", "attributes": {"friendly_name": "Yield today"}},
            {"entity_id": "sensor.hall_illuminance", "state": "12", "attributes": {"friendly_name": "Hall illuminance"}},
        ],
    }
    db = Database(tmp_path / "split.db")
    db.migrate()
    nodes, edges, warnings = build_graph(raw)
    db.apply_snapshot(nodes, edges, ha_version="test", duration_ms=0, warnings=warnings, record_changes=False)
    return db


def test_shelly_channel_and_victron_parts_resolve_to_parent_hardware(tmp_path):
    db = _split_hardware_db(tmp_path)
    with db._lock:
        empty = list_whatif_hardware(db._conn)
        grid = list_whatif_hardware(db._conn, q="Grid L1")
        relay = list_whatif_hardware(db._conn, q="GX internal relay")
        tv_sensor = list_whatif_hardware(db._conn, q="Sound Sensor")
        esphome = list_whatif_hardware(db._conn, q="shellypro3em")
        coffee = list_whatif_hardware(db._conn, q="Coffee Light")
        family = list_whatif_hardware(db._conn, q="Family Room")
        yield_today = list_whatif_hardware(db._conn, q="Yield today")
        illuminance = list_whatif_hardware(db._conn, q="Hall illuminance")
        output = list_whatif_hardware(db._conn, q="Load output")
        lifted = simulate(
            db._conn,
            spec_from_mapping({"action": "upgrade", "source": "device:dev_grid_l1"}),
        )
        relay_lift = simulate(
            db._conn,
            spec_from_mapping({"action": "upgrade", "source": "device:dev_gx_relay_1"}),
        )
    names = _hardware_names(empty)
    assert "Cerbo-S GX" in names
    assert "Coffee Light" in names
    assert "Family Room" in names
    assert "Grid Meter" in names
    assert "Hall motion" in names
    assert "Kitchen" in names
    assert "Multiplus-II" in names
    assert "Private BLE Device cc56f3" in names
    assert "SmartShunt" in names
    assert "SmartSolar 250/100" in names
    assert sum(1 for item in empty["devices"] if item["node_id"] in {
        "device:dev_tv",
        "device:dev_tv_smart",
        "device:dev_tv_hub",
        "device:dev_tv_cast",
        "device:dev_tv_local",
        "device:dev_tv_mass",
    }) == 1
    assert sum(1 for item in empty["devices"] if item["node_id"] in {
        "device:dev_sonos_bed",
        "device:dev_sonos_bed_mass",
    }) == 1
    assert sum(1 for item in empty["devices"] if item["node_id"] in {
        "device:dev_voice",
        "device:dev_voice_mass",
    }) == 1
    assert "Grid L1" not in names
    assert "GX internal relay 1" not in names
    assert "GX internal relay 2" not in names
    assert 'Sound Sensor - 65" QLED' not in names
    assert 'Light Sensor - 65" QLED' not in names
    assert "shellypro3em-8c4f008fa554" not in names
    assert '65" QLED (Local)' not in names
    assert "Load output 1" not in names
    assert "Grid L1 power" not in names
    assert sum(1 for item in empty["devices"] if item["name"] == "Coffee Light") == 1
    assert sum(1 for item in empty["devices"] if item["name"] == "Kitchen") == 1
    assert {item["node_id"] for item in coffee["devices"]} == {"device:dev_coffee"}
    assert {"device:dev_family_light", "device:dev_family_fan"} <= {item["node_id"] for item in family["devices"]}
    assert _hardware_names(grid) == {"Grid Meter"}
    assert _hardware_names(relay) == {"Cerbo-S GX"}
    assert len(tv_sensor["devices"]) == 1
    assert tv_sensor["devices"][0]["node_id"] in {
        "device:dev_tv",
        "device:dev_tv_smart",
        "device:dev_tv_hub",
        "device:dev_tv_cast",
        "device:dev_tv_local",
        "device:dev_tv_mass",
    }
    assert _hardware_names(esphome) == {"Grid Meter"}
    assert relay_lift["source"]["node_id"] == "device:dev_cerbo"
    assert _hardware_names(yield_today) == {"SmartSolar 250/100"}
    assert _hardware_names(illuminance) == {"Hall motion"}
    assert _hardware_names(output) == {"SmartSolar 250/100"}
    assert lifted["source"]["node_id"] == "device:dev_3em"
    assert lifted["source"]["name"] == "Grid Meter"
    assert "entity:sensor.grid_l1_power" in {item["node_id"] for item in lifted["entities"]["source"]}


def test_same_hardware_records_collapse_and_disabled_parts_find_the_parent(tmp_path):
    db = _split_hardware_db(tmp_path)
    with db._lock:
        empty = list_whatif_hardware(db._conn)
        smart = list_whatif_hardware(db._conn, q="65 QLED Smart")
        local = list_whatif_hardware(db._conn, q='65" QLED (Local)')
        qled = list_whatif_hardware(db._conn, q='65" QLED')
        sound = list_whatif_hardware(db._conn, q='Sound Sensor - 65" QLED')
        light = list_whatif_hardware(db._conn, q='Light Sensor - 65" QLED')
        bedroom = list_whatif_hardware(db._conn, q="RINCON_F85C24404F2601400")
        kitchen = list_whatif_hardware(db._conn, q="RINCON_F85C2440333C01400")
        voice = list_whatif_hardware(db._conn, q="0b0713")
        ble = list_whatif_hardware(db._conn, q="cc56f3")
        esphome = list_whatif_hardware(db._conn, q="shellypro3em-8c4f008fa554")
        victron = list_whatif_hardware(db._conn, q="Victron")
        multiplus = list_whatif_hardware(db._conn, q="Multiplus")
        smartsolar = list_whatif_hardware(db._conn, q="SmartSolar")
        shunt = list_whatif_hardware(db._conn, q="SmartShunt")
        onn = list_whatif_hardware(db._conn, q="onn 4K Streaming Device")
        family = list_whatif_hardware(db._conn, q="Family Room")
        apple = list_whatif_hardware(db._conn, q="Apple TV")
        lifted = simulate(
            db._conn,
            spec_from_mapping({"action": "upgrade", "source": "device:dev_tv_local"}),
        )
        sonos = simulate(
            db._conn,
            spec_from_mapping({"action": "upgrade", "source": "device:dev_sonos_bed_mass"}),
        )
    tv_ids = {
        "device:dev_tv",
        "device:dev_tv_smart",
        "device:dev_tv_hub",
        "device:dev_tv_cast",
        "device:dev_tv_local",
        "device:dev_tv_mass",
    }
    listed_tv = [item for item in empty["devices"] if item["node_id"] in tv_ids]
    assert len(listed_tv) == 1
    assert {item["node_id"] for item in smart["devices"]} == {listed_tv[0]["node_id"]}
    assert {item["node_id"] for item in local["devices"]} == {listed_tv[0]["node_id"]}
    assert {item["node_id"] for item in qled["devices"]} == {listed_tv[0]["node_id"]}
    assert {item["node_id"] for item in sound["devices"]} == {listed_tv[0]["node_id"]}
    assert {item["node_id"] for item in light["devices"]} == {listed_tv[0]["node_id"]}
    assert len(bedroom["devices"]) == 1
    assert bedroom["devices"][0]["node_id"] in {"device:dev_sonos_bed", "device:dev_sonos_bed_mass"}
    assert len(kitchen["devices"]) == 1
    assert kitchen["devices"][0]["node_id"] in {"device:dev_sonos_kitchen", "device:dev_sonos_kitchen_mass"}
    assert bedroom["devices"][0]["node_id"] != kitchen["devices"][0]["node_id"]
    assert len(voice["devices"]) == 1
    assert len(ble["devices"]) == 1
    assert _hardware_names(esphome) == {"Grid Meter"}
    assert _hardware_names(victron) == {"Cerbo-S GX", "Multiplus-II", "SmartShunt", "SmartSolar 250/100"}
    assert _hardware_names(multiplus) == {"Multiplus-II"}
    assert _hardware_names(smartsolar) == {"SmartSolar 250/100"}
    assert _hardware_names(shunt) == {"SmartShunt"}
    assert lifted["source"]["node_id"] == listed_tv[0]["node_id"]
    assert sonos["source"]["node_id"] == bedroom["devices"][0]["node_id"]
    assert len(onn["devices"]) == 1
    assert onn["devices"][0]["node_id"] in {"device:dev_onn", "device:dev_onn_mass", "device:dev_onn_mobile"}
    assert onn["devices"][0]["member_count"] == 3
    family_ids = {item["node_id"] for item in family["devices"]}
    assert "device:dev_beam" in family_ids
    assert "device:dev_apple_family" in family_ids
    assert "device:dev_netatmo" in family_ids
    assert "device:dev_mass_dashboard" in family_ids
    assert "device:dev_apple_mobile" in {item["node_id"] for item in apple["devices"]}
    assert len([item for item in apple["devices"] if item["node_id"] == "device:dev_apple_mobile"]) == 1


def test_hardware_picker_api_returns_the_full_hardware_list(demo_db):
    client = TestClient(_app(demo_db))
    empty = client.get("/api/whatif/hardware")
    assert empty.status_code == 200
    body = empty.json()
    assert body["total"] == len(body["devices"])
    names = {item["name"] for item in body["devices"]}
    assert "Kitchen main light" in names
    assert "SunForge inverter" in names
    assert "PV channel 1" not in names
    assert "Battery" not in names
    search = client.get("/api/whatif/hardware", params={"q": "PV channel 1"})
    assert {item["name"] for item in search.json()["devices"]} == {"SunForge inverter"}
