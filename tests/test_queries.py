from app.queries import changes, impact, involved, node_detail, overview, search


def _ids(rows):
    return {row["node"]["node_id"] for row in rows}


def test_impact_of_hall_motion_includes_template_and_dashboard_users(demo_db):
    with demo_db._lock:
        result = impact(demo_db._conn, "device:dev_motion_hall")
    direct = _ids(result["direct"])
    assert "entity:automation.evening_hall_lights" in direct
    assert "entity:automation.pantry_motion_light" in direct
    assert any(node_id.startswith("view:") for node_id in direct)
    # The announce script does not use the motion sensor, directly or through
    # the evening-lights script (that script turns lights on; it does not read motion).
    assert "entity:script.announce" not in direct
    assert "entity:script.announce" not in _ids(result["chain"])


def test_impact_of_hue_bridge_follows_the_hub_and_the_script_chain(demo_db):
    with demo_db._lock:
        result = impact(demo_db._conn, "device:dev_hue_bridge")
    lost = {node["node_id"] for node in result["lost"]}
    assert "device:dev_hue_kitchen" in lost
    assert "device:dev_hue_living" in lost
    assert "entity:light.kitchen_main" in lost
    direct = _ids(result["direct"])
    chain = _ids(result["chain"])
    assert "entity:script.evening_lights" in direct
    assert "entity:scene.movie_time" in direct
    assert "entity:automation.evening_hall_lights" in chain
    assert "entity:automation.goodnight" in chain
    assert "directly" in result["summary"].lower()
    assert "chain" in result["summary"].lower()


def test_impact_of_doorbell_script_reaches_the_listener(demo_db):
    with demo_db._lock:
        result = impact(demo_db._conn, "entity:script.ring_doorbell")
    assert "entity:automation.doorbell" in _ids(result["chain"])


def test_involved_in_goodnight_and_morning_brief(demo_db):
    with demo_db._lock:
        goodnight = involved(demo_db._conn, "entity:automation.goodnight")
        morning = involved(demo_db._conn, "entity:automation.morning_brief")
    scripts = {item["node"]["node_id"] for item in goodnight["groups"]["scripts"]}
    assert "entity:script.goodnight" in scripts
    assert "entity:script.announce" in scripts
    assert any(item["node"]["node_id"] == "entity:scene.night" for item in goodnight["groups"]["scenes"])
    devices = {item["node"]["node_id"] for item in goodnight["groups"]["devices"]}
    assert "device:dev_hue_kitchen" in devices or "device:dev_hue_bridge" in devices
    assert "integrations" in goodnight["groups"]
    assert any(item["node"]["node_id"] == "event:house_mode_changed" for item in goodnight["groups"]["events"])
    template_ids = {item["node"]["node_id"] for item in morning["groups"]["templates"]}
    assert "entity:sensor.office_temperature" in template_ids
    assert "entity:sensor.grid_power" in template_ids
    assert {item["node"]["node_id"] for item in morning["groups"]["scripts"]} >= {"entity:script.announce"}
    assert all(item["confidence"] == "template" for item in morning["groups"]["templates"])


def test_changes_between_the_two_fixture_refreshes(demo_db):
    with demo_db._lock:
        report = changes(demo_db._conn)
    by_type = {}
    for row in report["changes"]:
        by_type.setdefault(row["change_type"], set()).add(row["node_id"])
    assert "device:dev_matter_bed" in by_type["added"]
    assert "entity:light.bedroom" in by_type["added"]
    assert "entity:automation.solar_export_alert" in by_type["added"]
    assert "device:dev_porch" in by_type["removed"]
    assert "entity:automation.porch_welcome" in by_type["removed"]
    assert "entity:binary_sensor.bedroom_motion" in by_type["unavailable"]
    assert "config_entry:ce_nut" in by_type["updated"]


def test_a_hub_is_described_from_its_own_side(demo_db):
    with demo_db._lock:
        detail = node_detail(demo_db._conn, "device:dev_hue_bridge")
    labels = {(item["rel_label"], item["node"]["node_id"]) for item in detail["structure"]}
    assert ("Hub for", "device:dev_hue_kitchen") in labels
    assert ("Area", "area:hall") in labels


def test_search_and_overview(demo_db):
    with demo_db._lock:
        found = search(demo_db._conn, q="solar")
        sunforge = search(demo_db._conn, q="sunforge")
        area = search(demo_db._conn, area="area:kitchen")
        page = overview(demo_db._conn)
    names = {item["name"] for item in found["results"]}
    assert "Solar power" in names
    assert "Solar export alert" in names
    assert "SunForge inverter" in {item["name"] for item in sunforge["results"]}
    assert any(item["node_id"] == "device:dev_hue_kitchen" for item in area["results"])
    assert page["counts"]["device"] >= 10
    assert page["counts"]["automation"] >= 8
    assert any(item["node_id"] == "config_entry:ce_nut" for item in page["attention"])
    assert page["changes"]["added"] >= 3
    assert page["unused"]["hint_count"] >= 1
    assert page["warranties"]["soon"]
    assert page["warranties"]["expired"]
