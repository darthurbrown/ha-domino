from datetime import date

from fastapi.testclient import TestClient

from app.db import Database
from app.inventory import export_csv, import_csv
from app.privacy import mask_text, warranty_state
from app.queries import inventory
from app.seed import refresh_demo, seed_demo
from app.server import create_app


def test_warranty_windows():
    today = date(2026, 12, 16)
    assert warranty_state("2026-06-01", today) == "expired"
    assert warranty_state("2027-02-01", today) == "soon"
    assert warranty_state("2027-03-15", today) == "soon"
    assert warranty_state("2027-12-01", today) == "ok"
    assert warranty_state("", today) == ""


def test_manual_fields_survive_refresh_and_csv_round_trip(tmp_path):
    db = Database(tmp_path / "map.db")
    db.migrate()
    seed_demo(db)
    db.upsert_manual(
        "device:dev_hue_bridge",
        {
            "purchase_date": "2024-01-02",
            "store": "Kept Store",
            "order_number": "KEEP-1",
            "price": "10.00",
            "warranty_end": "2027-01-02",
            "notes": "do not wipe",
        },
    )
    refresh_demo(db)
    manual = db.manual_for("device:dev_hue_bridge")
    assert manual["store"] == "Kept Store"
    assert manual["notes"] == "do not wipe"
    with db._lock:
        rows = inventory(db._conn)
    text = export_csv(rows, privacy=False)
    assert "Kept Store" in text
    assert "192.0.2.10" in text
    masked = export_csv(rows, privacy=True)
    assert "192.0.2.10" not in masked
    assert "02:00:00:00:00:01" not in masked
    assert "DEMO-HUE-001" not in masked
    assert mask_text("192.0.2.10") in masked
    assert mask_text("02:00:00:00:00:01") in masked
    formula = export_csv(
        [{**rows[0], "notes": "=cmd()"}],
        privacy=False,
    )
    assert "'=cmd()" in formula

    imported = import_csv(
        "name,store,notes\nOffice lamp plug,Second Store,A note\nMissing device,Nope,x\n",
        rows,
    )
    assert imported["updated"][0]["node_id"] == "device:dev_shelly_office"
    assert imported["updated"][0]["fields"] == {"store": "Second Store", "notes": "A note"}
    assert imported["unmatched"] == ["Missing device"]


def test_privacy_mode_masks_the_api(tmp_path):
    db = Database(tmp_path / "map.db")
    db.migrate()
    seed_demo(db)

    async def refresher():
        from fixtures.cedar_house import current_raw

        return current_raw()

    app = create_app(db=db, dev=True, refresher=refresher, enable_scheduler=False)
    client = TestClient(app)
    open_device = client.get("/api/node", params={"id": "device:dev_hue_bridge"})
    assert open_device.status_code == 200
    assert open_device.json()["node"]["attrs"]["ip_address"] == "192.0.2.10"
    assert open_device.json()["node"]["attrs"]["serial_number"] == "DEMO-HUE-001"

    saved = client.put("/api/settings", json={"privacy_mode": True})
    assert saved.json()["privacy_mode"] is True
    hidden = client.get("/api/node", params={"id": "device:dev_hue_bridge"})
    attrs = hidden.json()["node"]["attrs"]
    assert attrs["ip_address"] == mask_text("192.0.2.10")
    assert attrs["mac"] == mask_text("02:00:00:00:00:01")
    assert attrs["serial_number"] == "••••••"
    body = hidden.text
    assert "192.0.2.10" not in body
    assert "DEMO-HUE-001" not in body
    exported = client.get("/api/inventory.csv")
    assert "192.0.2.10" not in exported.text
    assert "DEMO-HUE-001" not in exported.text

    listed = client.get("/api/inventory")
    bridge = next(row for row in listed.json()["devices"] if row["node_id"] == "device:dev_hue_bridge")
    assert bridge["warranty_state"] == "soon"
    assert any(row["warranty_state"] == "expired" for row in listed.json()["devices"])
