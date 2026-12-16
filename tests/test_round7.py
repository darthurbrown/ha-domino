"""Share-mode stand-ins for ids and states, and visibility checks."""

import hashlib
import re

from fastapi.testclient import TestClient

from app.db import Database
from app.graph import build_graph
from app.privacy import mask_text, mask_value
from app.seed import seed_demo
from app.server import create_app
from fixtures.cedar_house import current_raw

POWER = "entity:sensor.shellyplug_020000c3da01_power"
IP = "entity:sensor.shellyplug_020000c3da01_ip"
BSSID = "entity:sensor.shelly_c3da01_bssid"
DEVICE = "device:dev_020000c3da01"
MAC = "02:00:00:c3:da:01"
BARE = "020000c3da01"
FRAGMENT = "c3da01"
ADDRESS = "198.51.100.77"
ENERGY = "view:energy-dash/overview"
WALL = "view:wall-home/home"


def _edges(edges, src=None, dst=None, rel=None):
    return [
        edge
        for edge in edges
        if (src is None or edge.src == src) and (dst is None or edge.dst == dst) and (rel is None or edge.rel == rel)
    ]


def test_address_standins_are_stable_and_idempotent():
    full = mask_text(MAC)
    assert full == mask_text(MAC.upper())
    assert full == mask_text("02-00-00-C3-DA-01")
    assert full == mask_text("02.00.00.c3.da.01")
    assert full == mask_text(BARE)
    assert full != mask_text("02:00:00:00:00:01")
    assert re.fullmatch(r"a[0-9a-f]{12}", full)

    fragment = mask_text("_" + FRAGMENT)[1:]
    assert fragment == mask_text("plug-" + FRAGMENT)[len("plug-") :]
    assert re.fullmatch(r"f[0-9a-f]{8}", fragment)
    assert fragment != full
    assert mask_text(FRAGMENT) == FRAGMENT

    ip = mask_text(ADDRESS)
    assert ip == mask_text("198.051.100.077")
    assert re.fullmatch(r"ip[0-9a-f]{8}", ip)
    assert ip != mask_text("192.0.2.10")

    entity_id = "sensor.shellyplug_020000c3da01_power"
    masked_id = mask_text(entity_id)
    assert masked_id == "sensor.shellyplug_" + full + "_power"
    assert mask_text(masked_id) == masked_id
    path = "/history?entity_id=" + entity_id
    assert mask_text(mask_text(path)) == mask_text(path)
    assert BARE not in mask_text(path)
    assert "binary_sensor.shelly_" + fragment == mask_text("binary_sensor.shelly_" + FRAGMENT)
    assert mask_text("id_" + BARE + "extra") == "id_" + BARE + "extra"
    assert mask_text("a" * 32) == "a" * 32
    assert mask_text("DEMO-HUE-001") == "DEMO-HUE-001"


def test_model_codes_and_dynamic_ids_are_not_masked():
    assert mask_text("M2-b7060e") == "M2-b7060e"
    assert mask_text("Hunter ceiling fan M2-b7060e") == "Hunter ceiling fan M2-b7060e"
    assert mask_text("03A52B") == "03A52B"
    assert mask_text("model 03A52B in the den") == "model 03A52B in the den"
    assert mask_text(mask_text("M2-b7060e")) == "M2-b7060e"

    digest = hashlib.sha1(b"{{ states('sensor.hall') }}").hexdigest()[:12]
    dynamic = f"dynamic:{digest}"
    assert mask_text(dynamic) == dynamic
    assert mask_text(f"see {dynamic} next") == f"see {dynamic} next"
    # A bare MAC that merely ends in those letters is still a MAC.
    assert mask_text("mydynamic:" + BARE) == "mydynamic:" + mask_text(BARE)

    mixed = (
        f"{dynamic} at {ADDRESS} mac {MAC} bssid {MAC} "
        f"fan M2-b7060e model 03A52B entity sensor.shelly_{FRAGMENT}_power"
    )
    masked = mask_text(mixed)
    assert dynamic in masked
    assert "M2-b7060e" in masked
    assert "03A52B" in masked
    assert ADDRESS not in masked
    assert MAC not in masked
    assert BARE not in masked
    assert FRAGMENT not in masked
    assert mask_text(masked) == masked

    # A hyphen fragment that is not a short product mark is still a MAC tail.
    assert FRAGMENT not in mask_text("plug-" + FRAGMENT)
    assert mask_value("serial_number", "SN-03A52B-9981", privacy=True) == "••••••"
    assert mask_value("serial", MAC, privacy=True) == "••••••"
    assert mask_value("mac", MAC, privacy=True) == mask_text(MAC)
    assert MAC not in mask_value("mac", MAC, privacy=True)


def test_share_mode_masks_identifiers_everywhere_and_keeps_stored_ids(tmp_path):
    db = Database(tmp_path / "map.db")
    db.migrate()
    seed_demo(db)

    async def refresher():
        return current_raw()

    client = TestClient(create_app(db=db, dev=True, refresher=refresher, enable_scheduler=False))
    plain = client.get("/api/node", params={"id": POWER}).json()["node"]
    assert plain["node_id"] == POWER
    assert plain["state_summary"] == "4"
    assert BARE in plain["attrs"]["entity_id"]
    assert BARE in plain["ha_path"]
    ip_plain = client.get("/api/node", params={"id": IP}).json()["node"]
    assert ip_plain["state_summary"] == ADDRESS
    bssid_plain = client.get("/api/node", params={"id": BSSID}).json()["node"]
    assert bssid_plain["state_summary"] == MAC
    assert client.get("/api/inventory.csv").text.find(BARE) != -1

    client.put("/api/settings", json={"privacy_mode": True})
    hidden = client.get("/api/node", params={"id": POWER})
    body = hidden.json()
    token = mask_text(BARE)
    assert hidden.status_code == 200
    assert BARE not in hidden.text
    assert MAC not in hidden.text.lower()
    assert body["node"]["node_id"] == mask_text(POWER)
    assert token in body["node"]["node_id"]
    assert token in body["node"]["attrs"]["entity_id"]
    assert token in body["node"]["attrs"]["device_id"]
    assert token in body["node"]["ha_path"]
    assert body["node"]["ha_path"].startswith("/history?entity_id=")

    device_link = next(item["node"]["node_id"] for item in body["structure"] if item["node"]["kind"] == "device")
    assert token in device_link
    opened = client.get("/api/node", params={"id": device_link})
    assert opened.status_code == 200
    assert opened.json()["node"]["name"] == "Hall plug"
    assert BARE not in opened.text
    assert MAC not in opened.text.lower()
    assert ADDRESS not in opened.text
    assert opened.json()["node"]["attrs"]["mac"] == token
    assert opened.json()["node"]["attrs"]["ip_address"] == mask_text(ADDRESS)
    assert opened.json()["node"]["attrs"]["serial_number"] == "••••••"
    assert "020000c3da01" not in (opened.json()["node"]["ha_path"] or "")

    ip_hidden = client.get("/api/node", params={"id": IP})
    assert ADDRESS not in ip_hidden.text
    assert ip_hidden.json()["node"]["state_summary"] == mask_text(ADDRESS)
    assert token in ip_hidden.json()["node"]["ha_path"]

    bssid_hidden = client.get("/api/node", params={"id": BSSID})
    assert MAC not in bssid_hidden.text.lower()
    assert "_c3da01" not in bssid_hidden.text
    assert bssid_hidden.json()["node"]["state_summary"] == token
    assert mask_text("_" + FRAGMENT)[1:] in bssid_hidden.json()["node"]["node_id"]

    again = client.get("/api/node", params={"id": body["node"]["node_id"]})
    assert again.status_code == 200
    assert again.json()["node"]["name"] == "Hall plug power"
    assert client.get("/api/impact", params={"id": body["node"]["node_id"]}).status_code == 200
    assert client.get("/api/involved", params={"id": device_link}).status_code == 200

    found = client.get("/api/search", params={"q": BARE})
    assert found.json()["results"]
    assert BARE not in found.text
    assert all(token in item["node_id"] for item in found.json()["results"])
    by_name = client.get("/api/search", params={"q": "Hall plug IP"})
    assert ADDRESS not in by_name.text
    assert mask_text(ADDRESS) in by_name.text

    exported = client.get("/api/inventory.csv").text
    assert BARE not in exported
    assert ADDRESS not in exported
    assert MAC not in exported.lower()
    assert token in exported
    assert "DEMO-SH-088" not in exported

    saved = client.put("/api/inventory", json={"node_id": device_link, "notes": "Checked from share mode"})
    assert saved.status_code == 200
    assert BARE not in saved.text
    assert db.manual_for(DEVICE)["notes"] == "Checked from share mode"

    with db._lock:
        row = db._conn.execute(
            "SELECT node_id, state_summary FROM nodes WHERE node_id = ?",
            (IP,),
        ).fetchone()
    assert row["node_id"] == IP
    assert row["state_summary"] == ADDRESS

    client.put("/api/settings", json={"privacy_mode": False})
    restored = client.get("/api/node", params={"id": POWER}).json()["node"]
    assert restored["node_id"] == POWER
    assert BARE in restored["attrs"]["entity_id"]
    assert BARE in restored["ha_path"]
    assert client.get("/api/node", params={"id": IP}).json()["node"]["state_summary"] == ADDRESS
    assert client.get("/api/node", params={"id": BSSID}).json()["node"]["state_summary"] == MAC
    assert client.get("/api/node", params={"id": body["node"]["node_id"]}).status_code == 404
    assert BARE in client.get("/api/inventory.csv").text


def test_visibility_conditions_are_checks_from_the_view():
    nodes, edges, _warnings = build_graph(current_raw())
    ids = {node.node_id for node in nodes}
    assert "entity:on" not in ids
    assert "entity:off" not in ids
    assert "entity:home" not in ids

    def has(src, dst, rel):
        return bool(_edges(edges, src=src, dst=dst, rel=rel))

    for entity in (
        "entity:input_boolean.guest_mode",
        "entity:sensor.battery_soc",
        "entity:binary_sensor.garage_door",
        "entity:sensor.grid_power",
        "entity:sensor.solar_status",
        "entity:binary_sensor.hall_motion",
        "entity:sensor.ups_status",
        "entity:zone.home",
        "entity:binary_sensor.bedroom_motion",
        "entity:device_tracker.jordan_phone",
        "entity:person.jordan_hale",
    ):
        assert has(ENERGY, entity, "checks"), entity

    assert has("entity:sensor.solar_power", ENERGY, "shown_on")
    assert has("entity:sensor.grid_power", ENERGY, "shown_on")
    assert has("entity:person.jordan_hale", ENERGY, "shown_on")
    for entity in (
        "entity:input_boolean.guest_mode",
        "entity:binary_sensor.garage_door",
        "entity:binary_sensor.hall_motion",
        "entity:sensor.ups_status",
        "entity:zone.home",
        "entity:binary_sensor.bedroom_motion",
        "entity:device_tracker.jordan_phone",
    ):
        assert not has(entity, ENERGY, "shown_on"), entity

    assert has(WALL, "entity:sensor.office_temperature", "checks")
    assert has(WALL, "entity:sensor.hall_illuminance", "checks")
    assert has("entity:light.kitchen_main", WALL, "shown_on")
    assert not has("entity:sensor.office_temperature", WALL, "shown_on")
