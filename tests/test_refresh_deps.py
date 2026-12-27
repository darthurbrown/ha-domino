"""Refresh must survive a configured integration whose dependency sorts later."""

from app.graph import build_graph


def _raw():
    return {
        "config_entries": [
            {"entry_id": "ce_bermuda", "domain": "bermuda", "title": "Bermuda", "state": "loaded"},
            {
                "entry_id": "ce_private",
                "domain": "private_ble_device",
                "title": "Private BLE Device",
                "state": "loaded",
            },
        ],
        "manifests": [
            {
                "domain": "bermuda",
                "name": "Bermuda BLE Trilateration",
                "iot_class": "local_polling",
                "dependencies": ["private_ble_device"],
            },
            {
                "domain": "private_ble_device",
                "name": "Private BLE Device",
                "iot_class": "local_polling",
                "dependencies": ["bluetooth"],
            },
        ],
    }


def test_configured_dependency_that_sorts_later_does_not_fail_graph_build():
    nodes, edges, _warnings = build_graph(_raw())
    by_id = {node.node_id: node for node in nodes}
    bermuda = by_id["integration:bermuda"]
    private = by_id["integration:private_ble_device"]
    bluetooth = by_id["integration:bluetooth"]

    assert bermuda.state_summary == "loaded"
    assert private.state_summary == "loaded"
    assert private.name == "Private BLE Device"
    assert private.attrs.get("iot_class") == "local_polling"
    assert private.attrs.get("dependencies") == ["bluetooth"]
    assert bluetooth.state_summary == "dependency"
    assert any(
        edge.src == "integration:bermuda"
        and edge.dst == "integration:private_ble_device"
        and edge.rel == "depends_on"
        for edge in edges
    )
    assert any(
        edge.src == "integration:private_ble_device"
        and edge.dst == "integration:bluetooth"
        and edge.rel == "depends_on"
        for edge in edges
    )
