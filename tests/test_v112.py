"""Domino 1.1.2 polish: tables, inventory, search, print, and display text.

Fixtures are the fictional Cedar House. Names such as Living Room, Smart Plug,
HASS Bridge, and Retired plug are synthetic.
"""

from app.db import Database
from app.display import (
    area_heading,
    decode_text,
    format_integration_name,
    format_state_value,
    is_homekit_bridge,
    is_service_device,
)
from app.graph import build_graph
from app.queries import dismiss_inventory, inventory, overview, search
from app.reports import inventory_report
from app.seed import seed_demo
from app.server import create_app
from fastapi.testclient import TestClient
from fixtures.cedar_house import current_raw


def _app(demo_db):
    async def refresher():
        return current_raw()

    return create_app(db=demo_db, dev=True, refresher=refresher, enable_scheduler=False)


def test_html_entities_and_integration_slugs_are_cleaned():
    assert decode_text("Lamp &quot;Hall&quot; &amp; porch") == 'Lamp "Hall" & porch'
    assert format_integration_name("smartthings") == "SmartThings"
    assert format_integration_name("smartthings", "smartthings") == "SmartThings"
    assert format_integration_name("Philips Hue", "hue") == "Philips Hue"
    nodes, _edges, _warnings = build_graph(current_raw())
    by_id = {node.node_id: node for node in nodes}
    assert by_id["device:dev_quoted_lamp"].name == 'Lamp "Hall" & porch'
    assert by_id["integration:smartthings"].name == "SmartThings"
    assert by_id["integration:homekit"].name == "HomeKit"


def test_homekit_bridge_is_service_software_not_hardware():
    assert is_homekit_bridge(
        {"identifiers": [["homekit", "demo-hass-bridge"]], "model": "HomeKit Bridge"},
        name="HASS Bridge: Demo",
        integration="HomeKit",
    )
    assert not is_homekit_bridge(
        {"identifiers": [["homekit_controller", "demo-dev_tv_homekit"]]},
        name="Living Room Television",
        integration="HomeKit Controller",
        domain="homekit_controller",
    )
    assert is_service_device(
        {"identifiers": [["homekit", "demo-hass-bridge"]], "manufacturer": "Home Assistant", "model": "HomeKit Bridge"},
        name="HASS Bridge: Demo",
        integration="HomeKit",
    )


def test_iso_timestamp_states_are_formatted():
    formatted = format_state_value("2026-12-18T19:27:25.228194-05:00", tz_name="America/New_York")
    assert formatted == "Dec 18, 7:27 PM"
    assert format_state_value("unavailable") == "unavailable"
    assert area_heading("Kitchen", 1) == "Kitchen · 1 device"
    assert area_heading("Kitchen", 3) == "Kitchen · 3 devices"


def test_search_hides_disabled_and_inventory_classifies_bridge(demo_db):
    with demo_db._lock:
        hidden = search(demo_db._conn, q="retired plug")
        shown = search(demo_db._conn, q="retired plug", include_disabled=True)
        humidity = search(demo_db._conn, q="office humidity")
        rows = inventory(demo_db._conn)
        report = inventory_report(demo_db._conn)
        page = overview(demo_db._conn)
        lamp = search(demo_db._conn, q="lamp")
    assert hidden["results"] == []
    assert any(item["node_id"] == "device:dev_retired_plug" for item in shown["results"])
    assert humidity["results"] == []
    by_id = {row["node_id"]: row for row in rows}
    assert by_id["device:dev_hass_bridge"]["service"] is True
    assert by_id["device:dev_retired_plug"]["disabled"] is True
    assert by_id["device:dev_quoted_lamp"]["name"] == 'Lamp "Hall" & porch'
    service_ids = {item["node_id"] for item in report["services"]}
    assert "device:dev_hass_bridge" in service_ids
    standalone_ids = {item["node_id"] for area in report["areas"] for item in area["standalone"]}
    assert "device:dev_hass_bridge" not in standalone_ids
    assert "device:dev_retired_plug" not in standalone_ids
    kitchen = next(item for item in lamp["results"] if item["node_id"] == "device:dev_quoted_lamp")
    assert kitchen["integration"] == "Shelly"
    stamp = next((item for item in page["unused"]["hints"] if item["node_id"] == "entity:input_datetime.last_seen_stamp"), None)
    if stamp:
        assert stamp["display_state"] == "Dec 18, 7:27 PM"
        assert "T19:27" not in stamp["display_state"]


def test_retired_inventory_records_can_be_dismissed(tmp_path):
    db = Database(tmp_path / "map.db")
    db.migrate()
    raw = current_raw()
    seed_demo(db)
    gone = [device for device in raw["devices"] if device["id"] != "dev_smart_plug"]
    raw["devices"] = gone
    nodes, edges, warnings = build_graph(raw)
    db.apply_snapshot(nodes, edges, ha_version="test", duration_ms=0, warnings=warnings, record_changes=True)
    with db._lock:
        before = inventory(db._conn)
        stale = [row for row in before if not row["present"]]
        assert any(row["node_id"] == "device:dev_smart_plug" for row in stale)
        dismiss_inventory(db._conn, ["device:dev_smart_plug"])
        db._conn.commit()
        after = inventory(db._conn)
    assert all(row["node_id"] != "device:dev_smart_plug" for row in after)
    db.close()


def test_print_inventory_headings_and_page_css(demo_db):
    client = TestClient(_app(demo_db))
    html = client.get("/print/inventory").text
    assert "Living room · " in html
    assert " device" in html
    assert "Not in the latest refresh · " in html or "Services and software · " in html
    assert "Garage · Standalone HA devices" not in html
    assert "HASS Bridge: Demo" in html
    assert "Retired plug" not in html
    css = client.get("/static/print.css").text
    assert "break-after: avoid" in css
    assert "page-break-after: avoid" in css
    assert "thead { display: table-header-group; }" in css
    app_css = client.get("/static/app.css").text
    assert "flex-wrap: nowrap" in app_css
    js = client.get("/static/app.js").text
    assert "Include disabled devices" in js
    assert "Group by Area" in js
    assert "Clear retired records" in js
    assert "Devices seen in earlier snapshots that are no longer in Home Assistant" in js
    search = client.get("/api/search", params={"q": "retired plug"})
    assert search.status_code == 200
    assert search.json()["results"] == []
    shown = client.get("/api/search", params={"q": "retired plug", "include_disabled": True})
    assert any(item["node_id"] == "device:dev_retired_plug" for item in shown.json()["results"])
