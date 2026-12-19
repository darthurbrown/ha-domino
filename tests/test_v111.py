"""Domino 1.1.1 polish: print, inventory, findings, changes, settings.

Fixtures are the fictional Cedar House. Names such as Living Room, Smart Plug,
and Media Player are synthetic.
"""

from datetime import timedelta

from fastapi.testclient import TestClient

from app.db import Database, utcnow
from app.display import is_service_device, manufacturer_model
from app.graph import Node, build_graph
from app.physical import link_devices, overview_counts
from app.print_html import render_report
from app.queries import changes, findings, inventory, node_detail, overview, search
from app.reports import inventory_report
from app.server import _seconds_until, create_app
from fixtures.cedar_house import current_raw


def _app(demo_db):
    async def refresher():
        return current_raw()

    return create_app(db=demo_db, dev=True, refresher=refresher, enable_scheduler=False)


def test_manufacturer_model_does_not_repeat_the_brand():
    assert manufacturer_model("Acme", "Acme Plug 1") == "Acme Plug 1"
    assert manufacturer_model("Acme", "Plug 1") == "Acme Plug 1"
    assert manufacturer_model("", "Plug 1") == "Plug 1"


def test_service_records_are_detected_from_entry_type_and_core_names():
    assert is_service_device({"entry_type": "service"}, name="Backup")
    assert is_service_device(
        {"manufacturer": "Home Assistant", "model": "Home Assistant Core"},
        name="Home Assistant Core",
    )
    assert not is_service_device({"manufacturer": "Acme", "model": "Plug 1"}, name="Smart Plug")


def test_inventory_nests_children_and_separates_services(demo_db):
    with demo_db._lock:
        rows = inventory(demo_db._conn)
        report = inventory_report(demo_db._conn)
        counts = overview_counts(demo_db._conn)
        page = overview(demo_db._conn)
    by_id = {row["node_id"]: row for row in rows}
    kitchen = by_id["device:dev_hue_kitchen"]
    assert kitchen["parent_id"] == "device:dev_hue_bridge"
    assert kitchen["depth"] == 1
    plug = by_id["device:dev_smart_plug"]
    assert plug["manufacturer_model"] == "Acme Plug 1"
    core = by_id["device:dev_ha_core"]
    assert core["service"] is True
    ids = [row["node_id"] for row in rows]
    assert ids.index("device:dev_hue_kitchen") > ids.index("device:dev_hue_bridge")
    hall = next(area for area in report["areas"] if area["name"] == "Hall")
    names = [item["node_id"] for item in hall["standalone"]]
    assert "device:dev_hue_bridge" in names
    assert "device:dev_hue_kitchen" in names
    assert names.index("device:dev_hue_kitchen") == names.index("device:dev_hue_bridge") + 1
    kitchen_areas = [area for area in report["areas"] if area["name"] == "Kitchen"]
    kitchen_ids = {item["node_id"] for area in kitchen_areas for item in area["standalone"]}
    assert "device:dev_hue_kitchen" not in kitchen_ids
    service_ids = {item["node_id"] for item in report["services"]}
    assert "device:dev_ha_core" in service_ids
    assert "device:dev_addon_mqtt" in service_ids
    standalone_ids = {item["node_id"] for area in report["areas"] for item in area["standalone"]}
    assert "device:dev_ha_core" not in standalone_ids
    assert report["counts"]["physical_devices"] == counts["physical_devices"]
    assert report["counts"]["grouped_hardware"] == 1
    assert page["physical"]["physical_devices"] == counts["hardware"]
    assert page["counts"]["device"] >= counts["ha_devices"]


def test_print_inventory_indents_children_and_keeps_quotes(demo_db):
    client = TestClient(_app(demo_db))
    html = client.get("/print/inventory").text
    assert "Kitchen main light" in html
    assert "↳" in html
    assert "Acme Plug 1" in html
    assert "Acme Acme Plug 1" not in html
    assert "Media Player" in html
    assert "&amp;quot;" not in html
    css = client.get("/static/print.css").text
    assert "grid-template-columns: 1.2rem minmax(0, 1fr)" in css
    assert "size: landscape" in css
    footer = client.get("/print/footer.css", params={"generated": "19 Dec 2026, 11:58 EST"})
    assert "size: landscape" in footer.text


def test_physical_detail_does_not_duplicate_grouped_members(demo_db):
    client = TestClient(_app(demo_db))
    groups = client.get("/api/physical").json()["groups"]
    physical_id = groups[0]["physical_id"]
    detail = client.get("/api/node", params={"id": physical_id}).json()
    includes = [
        item["node"]["node_id"]
        for item in detail["structure"]
        if item["rel"] == "grouped_as" or item["rel_label"] == "Includes HA device"
    ]
    assert includes.count("device:dev_tv_local") == 1
    assert includes.count("device:dev_tv_homekit") == 1
    quoted = client.get("/api/node", params={"id": "device:dev_media_player"}).json()
    assert quoted["node"]["name"] == 'Media Player "Living Room"'
    assert "&quot;" not in quoted["node"]["name"]
    core = client.get("/api/node", params={"id": "config_entry:ce_core"}).json()
    assert '"' in core["node"]["name"]


def test_findings_and_search_include_parent_and_integration(demo_db):
    with demo_db._lock:
        report = findings(demo_db._conn)
        found = search(demo_db._conn, q="kitchen main")
        grouped = search(demo_db._conn, kind="physical_device")
        unavailable = overview(demo_db._conn)["unavailable"]
    problem = next(
        (item for item in report["problems"] if item["node"]["kind"] == "entity"),
        None,
    )
    if problem:
        assert problem["node"].get("device_name") or problem["node"].get("integration")
    kitchen = next(item for item in found["results"] if item["node_id"] == "device:dev_hue_kitchen")
    assert kitchen["integration"]
    assert kitchen["manufacturer_model"]
    assert grouped["results"]
    assert grouped["results"][0]["kind"] == "physical_device"
    if unavailable:
        assert any(item.get("device_name") or item.get("integration") for item in unavailable)


def test_changes_added_rows_carry_integration_and_updates_name_fields(demo_db):
    with demo_db._lock:
        report = changes(demo_db._conn)
    added = next(row for row in report["changes"] if row["node_id"] == "entity:light.bedroom")
    assert added["change_type"] == "added"
    assert added["entity_id"] == "light.bedroom"
    assert added["integration"]
    updated = [row for row in report["changes"] if row["change_type"] == "updated"]
    assert updated
    nut = next(row for row in updated if row["node_id"] == "config_entry:ce_nut")
    assert "state" in nut["summary"] or "setup_retry" in nut["summary"] or "changed" in nut["summary"]


def test_schema_only_attr_additions_are_not_user_updates(tmp_path):
    db = Database(tmp_path / "map.db")
    db.migrate()
    first = Node(
        "device:dev_plug",
        "device",
        "Smart Plug",
        state_summary="available",
        attrs={"manufacturer": "Acme", "model": "Plug 1", "area_id": "living"},
    )
    db.apply_snapshot([first], [], ha_version="test", duration_ms=0, warnings=[], record_changes=False)
    upgraded = Node(
        "device:dev_plug",
        "device",
        "Smart Plug",
        state_summary="available",
        attrs={
            "manufacturer": "Acme",
            "model": "Plug 1",
            "area_id": "living",
            "via_device_id": None,
            "entry_type": None,
            "hardware_ids": [{"kind": "mac", "value": "02:00:00:00:00:99"}],
        },
    )
    result = db.apply_snapshot([upgraded], [], ha_version="test", duration_ms=0, warnings=[], record_changes=True)
    assert result["changes"] == 0
    moved = Node(
        "device:dev_plug",
        "device",
        "Smart Plug",
        state_summary="available",
        attrs={"manufacturer": "Acme", "model": "Plug 1", "area_id": "office", "sw_version": "2.0"},
    )
    result = db.apply_snapshot([moved], [], ha_version="test", duration_ms=0, warnings=[], record_changes=True)
    assert result["changes"] == 1
    with db._lock:
        report = changes(db._conn)
    summary = report["changes"][0]["summary"]
    assert "area" in summary
    assert "firmware" in summary
    db.close()


def test_settings_cadence_retention_and_device_picker(demo_db):
    client = TestClient(_app(demo_db))
    status = client.get("/api/status").json()
    assert status["refresh_cadence"] == "daily"
    css = client.get("/static/app.css").text
    assert ".field.hidden" in css
    assert status["snapshot_retention_days"] == "90"
    assert status["database_bytes"] > 0
    saved = client.put(
        "/api/settings",
        json={
            "refresh_cadence": "weekly",
            "refresh_weekday": "2",
            "refresh_time": "04:15",
            "snapshot_retention_days": "30",
        },
    )
    assert saved.status_code == 200
    body = saved.json()
    assert body["refresh_cadence"] == "weekly"
    assert body["refresh_weekday"] == "2"
    assert body["snapshot_retention_days"] == "30"
    rejected = client.put("/api/settings", json={"refresh_cadence": "hourly"})
    assert rejected.status_code == 400
    devices = client.get("/api/devices", params={"q": "smart plug"}).json()["devices"]
    assert any(item["name"] == "Smart Plug" for item in devices)
    assert any("Shelly" in (item.get("integration") or "") for item in devices)
    js = client.get("/static/app.js").text
    assert "Search by name, integration, or area" in js
    assert "Grouped hardware" in js
    assert "Trim now" in js
    assert "Manual only" in js
    assert "24-hour" not in js
    css = client.get("/static/app.css").text
    assert "align-items: flex-end" in css
    trimmed = client.post("/api/snapshots/trim")
    assert trimmed.status_code == 200
    assert trimmed.json()["trim"]["kept"] >= 1


def test_snapshot_retention_keeps_the_latest(tmp_path):
    db = Database(tmp_path / "map.db")
    db.migrate()
    db.set_setting("snapshot_retention_days", "30")
    node = Node("device:dev_plug", "device", "Smart Plug", state_summary="available", attrs={})
    old = utcnow() - timedelta(days=40)
    db.apply_snapshot([node], [], ha_version="test", duration_ms=0, warnings=[], record_changes=False, taken_at=old)
    db.apply_snapshot([node], [], ha_version="test", duration_ms=0, warnings=[], record_changes=True)
    assert db.snapshot_count() == 1
    db.close()


def test_weekly_and_monthly_delays_are_positive():
    assert _seconds_until("03:00", cadence="daily") > 0
    assert _seconds_until("03:00", cadence="weekly", weekday="0") > 0
    assert _seconds_until("03:00", cadence="monthly", monthday="1") > 0


def test_enabled_member_metadata_wins_on_a_group(tmp_path):
    db = Database(tmp_path / "map.db")
    db.migrate()
    raw = current_raw()
    for device in raw["devices"]:
        if device["id"] == "dev_tv_homekit":
            device["disabled_by"] = "user"
            device["manufacturer"] = "DisabledBrand"
            device["model"] = "Old model"
        if device["id"] == "dev_tv_local":
            device["manufacturer"] = "ExampleCast"
            device["model"] = "EC-55"
    nodes, edges, warnings = build_graph(raw)
    db.apply_snapshot(nodes, edges, ha_version="test", duration_ms=0, warnings=warnings, record_changes=False)
    with db._lock:
        group = link_devices(db._conn, ["device:dev_tv_local", "device:dev_tv_homekit"], name="Living room TV")
        db._conn.commit()
        rows = inventory(db._conn)
    physical = next(row for row in rows if row["node_id"] == group["physical_id"])
    assert physical["manufacturer"] == "ExampleCast"
    assert physical["model"] == "EC-55"
    db.close()


def test_print_report_renderer_keeps_checkbox_markup():
    html = render_report(
        {
            "kind": "loops",
            "title": "Circular trigger loops",
            "heading": "Circular trigger loops",
            "generated_at": "2026-12-19T12:00:00+00:00",
            "sections": [
                {
                    "heading": "Detected loops",
                    "items": [
                        {
                            "checkbox": True,
                            "display_name": "Hall motion turns on the hall light, which trips the motion sensor again",
                            "kind": "loop",
                            "kind_label": "Loop",
                        }
                    ],
                }
            ],
        },
        base="/",
        version="1.1.2",
    )
    assert 'class="box"' in html
    assert "Companion App" in html
    assert "☐" in html
