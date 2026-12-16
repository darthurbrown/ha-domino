import json

from fastapi.testclient import TestClient

from app.db import Database
from app.graph import build_graph
from app.inventory import export_csv
from app.queries import findings, inventory, node_detail, overview, search
from app.seed import seed_demo
from app.server import create_app
from fixtures.cedar_house import current_raw


def _ids(items):
    return {item["node"]["node_id"] for item in items}


def test_label_registry_is_stored_and_linked():
    nodes, edges, _warnings = build_graph(current_raw())
    by_id = {node.node_id: node for node in nodes}
    label = by_id["label:occasional"]
    assert label.kind == "label"
    assert label.name == "Occasional"
    charger = by_id["device:dev_shelf_charger"]
    assert charger.attrs["labels"] == ["occasional"]
    assert any(
        edge.src == "device:dev_shelf_charger" and edge.dst == "label:occasional" and edge.rel == "has_label"
        for edge in edges
    )
    switch = by_id["entity:switch.shelf_charger"]
    assert "labels" not in switch.attrs
    assert switch.state_summary == "unavailable"


def test_shelf_charger_is_expected_offline_and_the_ups_is_not(demo_db):
    with demo_db._lock:
        report = findings(demo_db._conn)
        page = overview(demo_db._conn)
        detail = node_detail(demo_db._conn, "entity:switch.shelf_charger")
        found = search(demo_db._conn, q="occasional")
        rows = inventory(demo_db._conn)
    expected = _ids(report["expected_offline"])
    problems = _ids(report["problems"])
    assert "device:dev_shelf_charger" in expected
    assert "entity:switch.shelf_charger" in expected
    assert "entity:switch.shelf_charger" not in problems
    assert "entity:sensor.ups_status" in problems
    assert "device:dev_ups" not in expected
    assert "entity:switch.shelf_charger" not in {item["node_id"] for item in page["unavailable"]}
    assert page["expected_offline_count"] >= 2
    assert detail["labels"][0]["name"] == "Occasional"
    assert detail["labels"][0]["inherited"] is True
    names = {item["name"] for item in found["results"]}
    assert {"Occasional", "Shelf charger"} <= names
    switch = next(item for item in found["results"] if item["node_id"] == "entity:switch.shelf_charger")
    assert switch["labels"][0]["inherited"] is True
    charger = next(row for row in rows if row["node_id"] == "device:dev_shelf_charger")
    assert charger["labels"] == "Occasional"
    text = export_csv(rows, privacy=False)
    assert "labels" in text.splitlines()[0]
    assert "Occasional" in text
    assert "Critical" in text


def test_an_entity_label_and_a_cleared_setting(tmp_path):
    raw = {
        "labels": [
            {"label_id": "occasional", "name": "Occasional"},
            {"label_id": "seasonal", "name": "Seasonal"},
        ],
        "devices": [
            {"id": "dev_charger", "name": "Charger", "labels": ["occasional"]},
            {"id": "dev_lamp", "name": "Lamp", "labels": []},
        ],
        "entities": [
            {"entity_id": "switch.charger", "name": "Charger switch", "device_id": "dev_charger", "labels": []},
            {"entity_id": "light.wreath", "name": "Wreath", "labels": ["seasonal"]},
            {"entity_id": "switch.charger_ready", "name": "Charger ready", "labels": ["occasional"]},
        ],
        "states": [
            {"entity_id": "switch.charger", "state": "unavailable", "attributes": {}},
            {"entity_id": "light.wreath", "state": "unavailable", "attributes": {}},
            {"entity_id": "switch.charger_ready", "state": "on", "attributes": {}},
        ],
    }
    nodes, edges, _warnings = build_graph(raw)
    db = Database(tmp_path / "map.db")
    db.migrate()
    db.apply_snapshot(nodes, edges, ha_version="2026.12.2", duration_ms=1, warnings=[], record_changes=False)
    with db._lock:
        report = findings(db._conn)
    expected = _ids(report["expected_offline"])
    problems = _ids(report["problems"])
    assert "entity:switch.charger" in expected
    assert "device:dev_charger" in expected
    assert "entity:light.wreath" in problems
    assert "entity:switch.charger_ready" not in expected
    assert "entity:switch.charger_ready" not in problems

    db.set_setting("expected_offline_labels", json.dumps(["seasonal"]))
    with db._lock:
        moved = findings(db._conn)
    assert "entity:light.wreath" in _ids(moved["expected_offline"])
    assert "entity:switch.charger" in _ids(moved["problems"])
    assert "device:dev_charger" not in _ids(moved["expected_offline"])

    db.set_setting("expected_offline_labels", json.dumps([]))
    with db._lock:
        cleared = findings(db._conn)
    assert _ids(cleared["expected_offline"]) == set()
    assert "entity:switch.charger" in _ids(cleared["problems"])
    assert "entity:light.wreath" in _ids(cleared["problems"])


def test_settings_save_the_label_list(tmp_path):
    db = Database(tmp_path / "map.db")
    db.migrate()
    seed_demo(db)

    async def refresher():
        return current_raw()

    client = TestClient(create_app(db=db, dev=True, refresher=refresher, enable_scheduler=False))
    assert client.get("/api/status").json()["expected_offline_labels"] == ["occasional"]
    saved = client.put("/api/settings", json={"expected_offline_labels": "occasional, seasonal"})
    assert saved.status_code == 200
    assert saved.json()["expected_offline_labels"] == ["occasional", "seasonal"]
    rejected = client.put("/api/settings", json={"expected_offline_labels": ["not a label"]})
    assert rejected.status_code == 400
    report = client.get("/api/findings").json()
    assert any(item["node"]["node_id"] == "entity:switch.shelf_charger" for item in report["expected_offline"])
    assert all(item["node"]["node_id"] != "entity:switch.shelf_charger" for item in report["problems"])
