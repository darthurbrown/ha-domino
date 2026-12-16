import ast
from pathlib import Path

import pytest

from app.allowlist import ReadOnlyError, check_rest, check_supervisor, check_ws
from app.client import HaClient, HaError, _core_suffix

ROOT = Path(__file__).resolve().parents[1]
APP = ROOT / "domino" / "app"


def test_allow_list_rejects_writes():
    for command in (
        "call_service",
        "lovelace/config/save",
        "config/entity_registry/update",
        "config/entity_registry/remove",
        "config/device_registry/update",
        "config/device_registry/remove",
        "automation/config/update",
    ):
        with pytest.raises(ReadOnlyError):
            check_ws(command)
    check_ws("config/device_registry/list")
    check_ws("config/label_registry/list")
    check_ws("lovelace/config")
    check_ws("get_services")
    with pytest.raises(ReadOnlyError):
        check_rest("/api/services/light/turn_on")
    with pytest.raises(ReadOnlyError):
        check_rest("/api/config/automation/config/abc/extra")
    check_rest("/api/config")
    check_rest("/api/config/automation/config/auto_evening")
    check_rest("/api/config/script/config/announce")
    check_rest("/api/config/scene/config/scene_night")
    with pytest.raises(ReadOnlyError):
        check_supervisor("/addons/core_mosquitto/restart")
    with pytest.raises(ReadOnlyError):
        check_supervisor("/core/restart")
    check_supervisor("/addons")


def test_core_path_maps_onto_the_supervisor_proxy():
    assert _core_suffix("/api/config/automation/config/auto_evening") == "/config/automation/config/auto_evening"


def test_client_and_discover_source_has_no_writes():
    forbidden = ("call_service", ".post(", "method=\"POST\"", "method=\"PUT\"", "method=\"DELETE\"")
    for name in ("client.py", "discover.py", "graph.py", "parser.py"):
        text = (APP / name).read_text(encoding="utf-8")
        for snippet in forbidden:
            assert snippet not in text, name
        ast.parse(text)


def test_missing_token_is_refused(monkeypatch):
    monkeypatch.delenv("SUPERVISOR_TOKEN", raising=False)
    with pytest.raises(HaError):
        HaClient.from_env()
