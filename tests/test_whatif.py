"""What-if simulation over Cedar House: add, swap, upgrade, and replacement steps."""

from fastapi.testclient import TestClient

from app.physical import physical_id_for
from app.server import create_app
from app.whatif import simulate, spec_from_mapping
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
