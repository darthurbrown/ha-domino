"""Domino 1.1.3 polish: shrink-to-fit tables, Changes filter, MCP, rename diffs.

Fixtures are the fictional Cedar House. Names such as Lamp "Hall" & porch,
Solar power, and MCP are synthetic.
"""

from fastapi.testclient import TestClient

from app.db import Database
from app.display import (
    format_integration_name,
    is_routine_sensor_tick,
    is_self_identical_rename,
    names_equivalent,
)
from app.graph import Node, build_graph
from app.queries import changes
from app.seed import seed_demo
from app.server import create_app
from fixtures.cedar_house import current_raw


def _app(demo_db):
    async def refresher():
        return current_raw()

    return create_app(db=demo_db, dev=True, refresher=refresher, enable_scheduler=False)


def test_mcp_and_other_acronyms_are_capitalized():
    assert format_integration_name("mcp") == "MCP"
    assert format_integration_name("Mcp", "mcp") == "MCP"
    assert format_integration_name("mcp", "mcp") == "MCP"
    assert format_integration_name("tts") == "TTS"
    assert format_integration_name("smartthings") == "SmartThings"
    assert format_integration_name("Philips Hue", "hue") == "Philips Hue"
    nodes, _edges, _warnings = build_graph(current_raw())
    by_id = {node.node_id: node for node in nodes}
    assert by_id["integration:mcp"].name == "MCP"
    assert by_id["config_entry:ce_mcp"].name == "MCP"
    assert by_id["integration:smartthings"].name == "SmartThings"
    assert by_id["integration:mqtt"].name == "MQTT"


def test_self_identical_rename_after_entity_decoding_is_skipped(tmp_path):
    assert names_equivalent('Lamp &quot;Hall&quot; &amp; porch', 'Lamp "Hall" & porch')
    assert is_self_identical_rename('Lamp &quot;Hall&quot; is now called Lamp "Hall"')
    assert not is_self_identical_rename("Porch light is now called Front porch")

    db = Database(tmp_path / "map.db")
    db.migrate()
    encoded = Node(
        "device:dev_quoted_lamp",
        "device",
        "Lamp &quot;Hall&quot; &amp; porch",
        state_summary="available",
        attrs={"manufacturer": "Shelly", "model": "Plus 1"},
    )
    db.apply_snapshot([encoded], [], ha_version="test", duration_ms=0, warnings=[], record_changes=False)
    decoded = Node(
        "device:dev_quoted_lamp",
        "device",
        'Lamp "Hall" & porch',
        state_summary="available",
        attrs={"manufacturer": "Shelly", "model": "Plus 1"},
    )
    result = db.apply_snapshot([decoded], [], ha_version="test", duration_ms=0, warnings=[], record_changes=True)
    assert result["changes"] == 0
    with db._lock:
        report = changes(db._conn)
    assert report["changes"] == []

    renamed = Node(
        "device:dev_quoted_lamp",
        "device",
        "Hall lamp",
        state_summary="available",
        attrs={"manufacturer": "Shelly", "model": "Plus 1"},
    )
    result = db.apply_snapshot([renamed], [], ha_version="test", duration_ms=0, warnings=[], record_changes=True)
    assert result["changes"] == 1
    with db._lock:
        report = changes(db._conn)
    assert report["changes"][0]["summary"] == 'Lamp "Hall" & porch is now called Hall lamp'
    db.close()


def test_already_stored_self_identical_rename_is_hidden(tmp_path):
    db = Database(tmp_path / "map.db")
    db.migrate()
    node = Node("device:dev_lamp", "device", 'Lamp "Hall"', state_summary="available", attrs={})
    db.apply_snapshot([node], [], ha_version="test", duration_ms=0, warnings=[], record_changes=False)
    db.apply_snapshot([node], [], ha_version="test", duration_ms=0, warnings=[], record_changes=True)
    with db._lock:
        snapshot_id = db._conn.execute("SELECT id FROM snapshots ORDER BY id DESC LIMIT 1").fetchone()["id"]
        db._conn.execute(
            """
            INSERT INTO changes (snapshot_id, change_type, object_type, node_id, summary)
            VALUES (?, 'updated', 'node', 'device:dev_lamp', ?)
            """,
            (snapshot_id, 'Lamp &quot;Hall&quot; is now called Lamp "Hall"'),
        )
        db._conn.commit()
        report = changes(db._conn)
    assert all("is now called" not in (row["summary"] or "") for row in report["changes"])
    db.close()


def test_routine_sensor_ticks_are_classified_and_listed(demo_db):
    assert is_routine_sensor_tick(
        change_type="updated",
        summary="Solar power: state changed from 612 to 640",
        node_kind="entity",
        node_id="entity:sensor.solar_power",
        domain="sensor",
    )
    assert not is_routine_sensor_tick(
        change_type="unavailable",
        summary="Bedroom motion is unavailable",
        node_kind="entity",
        node_id="entity:binary_sensor.bedroom_motion",
        domain="binary_sensor",
    )
    assert not is_routine_sensor_tick(
        change_type="updated",
        summary="PowerKeep UPS: state changed from loaded to setup_retry",
        node_kind="config_entry",
        node_id="config_entry:ce_nut",
        domain="nut",
    )
    with demo_db._lock:
        report = changes(demo_db._conn)
    ticks = [row for row in report["changes"] if row.get("routine_tick")]
    structural = [row for row in report["changes"] if not row.get("routine_tick")]
    tick_ids = {row["node_id"] for row in ticks}
    assert "entity:sensor.solar_power" in tick_ids
    assert "entity:sensor.battery_soc" in tick_ids
    assert "entity:sensor.office_temperature" in tick_ids
    assert all(row["change_type"] == "updated" for row in ticks)
    assert any(row["node_id"] == "entity:light.bedroom" and row["change_type"] == "added" for row in structural)
    assert any(row["node_id"] == "config_entry:ce_nut" for row in structural)
    assert any(row["node_id"] == "entity:binary_sensor.bedroom_motion" for row in structural)


def test_aligned_tables_and_changes_filter_markup(demo_db):
    client = TestClient(_app(demo_db))
    css = client.get("/static/app.css").text
    js = client.get("/static/app.js").text
    assert "width: 1%" in css
    assert "white-space: nowrap" in css
    assert "col-fit" in css
    assert "table-layout: auto" in css
    assert 'label: "Kind"' in js
    assert 'label: "Item"' in js
    assert 'label: "Change"' in js
    assert "Show live sensor value changes" in js
    assert "routine_tick" in js
    assert "changeTable" in js
    assert "changes-table" in js
    assert "Appeared" in js
    assert "searchTable" in js
    assert 'label: "Context"' in js
    assert 'label: "Status"' in js
    payload = client.get("/api/changes").json()
    assert any(row.get("routine_tick") for row in payload["changes"])
    mcp = client.get("/api/search", params={"q": "mcp"}).json()
    names = {item["name"] for item in mcp["results"]}
    assert "MCP" in names
    assert "mcp" not in names
    assert "Mcp" not in names
    labels = {item.get("domain_label") for item in mcp["results"]}
    assert "MCP" in labels
