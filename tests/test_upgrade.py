"""A database written by local_ha_system_map 0.1.0 opens under Domino 1.0.0."""

import sqlite3

from app.db import DEPENDS_VIEW, SCHEMA, Database


def test_v010_database_file_opens_unchanged(tmp_path):
    path = tmp_path / "system-map.db"
    connection = sqlite3.connect(path)
    connection.executescript(SCHEMA)
    connection.executescript(DEPENDS_VIEW)
    connection.execute(
        "INSERT INTO nodes (node_id, kind, name, first_seen, last_seen) VALUES (?, ?, ?, ?, ?)",
        (
            "device:dev_hue_bridge",
            "device",
            "Hue Bridge",
            "2026-01-01T00:00:00+00:00",
            "2026-01-01T00:00:00+00:00",
        ),
    )
    connection.execute(
        "INSERT INTO manual_fields (node_id, store, notes, updated_at) VALUES (?, ?, ?, ?)",
        (
            "device:dev_hue_bridge",
            "Cedar Electric",
            "warranty card in the drawer",
            "2026-01-01T00:00:00+00:00",
        ),
    )
    connection.execute("INSERT INTO settings (key, value) VALUES (?, ?)", ("privacy_mode", "0"))
    connection.commit()
    connection.close()

    database = Database(path)
    database.migrate()
    assert database.get_setting("privacy_mode") == "0"
    note = database.manual_for("device:dev_hue_bridge")
    assert note is not None
    assert note["store"] == "Cedar Electric"
    assert note["notes"] == "warranty card in the drawer"
    database.close()

    check = sqlite3.connect(path)
    check.row_factory = sqlite3.Row
    row = check.execute(
        "SELECT name FROM nodes WHERE node_id = ?",
        ("device:dev_hue_bridge",),
    ).fetchone()
    assert row["name"] == "Hue Bridge"
    tables = {
        item["name"]
        for item in check.execute("SELECT name FROM sqlite_master WHERE type = 'table'")
    }
    assert {"physical_devices", "physical_members", "physical_suggestions"} <= tables
    check.close()
