"""Load the fictional Cedar House into a database, as two refreshes.

The first snapshot is a baseline. The second is "now", so the changes page
has something to show without a live Home Assistant.
"""

from __future__ import annotations

from datetime import timedelta

from .db import Database, utcnow
from .graph import build_graph


def seed_demo(db: Database) -> None:
    from fixtures.cedar_house import current_raw, inventory_rows, previous_raw

    current = current_raw()
    _apply(db, previous_raw(current), record_changes=False, taken_at=utcnow() - timedelta(days=1))
    _apply(db, current, record_changes=True, taken_at=utcnow())
    for row in inventory_rows():
        node_id = row["node_id"]
        fields = {key: value for key, value in row.items() if key != "node_id"}
        db.upsert_manual(node_id, fields)
    from .physical import link_devices

    with db._lock:
        link_devices(
            db._conn,
            ["device:dev_tv_local", "device:dev_tv_homekit"],
            name="Living room TV",
        )
        db._conn.commit()


def refresh_demo(db: Database) -> dict:
    """Re-read the current fixture. Manual fields are left alone."""
    from fixtures.cedar_house import current_raw

    return _apply(db, current_raw(), record_changes=db.snapshot_count() > 0, taken_at=utcnow())


def _apply(db: Database, raw: dict, **kwargs) -> dict:
    nodes, edges, warnings = build_graph(raw)
    return db.apply_snapshot(
        nodes,
        edges,
        ha_version=raw.get("ha_version"),
        ha_time_zone=raw.get("ha_time_zone"),
        duration_ms=0,
        warnings=warnings,
        **kwargs,
    )
