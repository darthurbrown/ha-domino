import argparse
import logging
import re

import pytest
from fastapi.testclient import TestClient

from app.__main__ import _host, _mode, main
from app.client import HaClient, HaError, open_client
from app.discover import discover_all
from app.graph import build_graph
from app.logging_redact import REDACT, install
from app.server import create_app
from app.summary import format_summary
from fixtures.cedar_house import current_raw

_SUMMARY = re.compile(
    r"ha_version: [0-9A-Za-z._-]+\n"
    r"nodes:\n"
    r"(?:  [a-z_]+: \d+\n)+"
    r"template_edges: \d+\n"
    r"dynamic_references: \d+\n"
    r"unresolved_references: \d+\n"
    r"warnings: \d+\n"
)


class _NoSupervisor:
    ha_version = "2026.12.2"

    async def ws(self, command, **params):
        if command == "get_states":
            return []
        if command == "lovelace/dashboards/list":
            return []
        if command == "blueprint/list":
            return {}
        if command.endswith("/list"):
            return []
        return []

    async def rest_get(self, path):
        raise HaError(f"GET {path} failed (404)")

    async def supervisor_get(self, path):
        raise HaError("Installed apps are not available without the Supervisor")


def test_standalone_urls_and_direct_rest():
    client = HaClient.for_home_assistant("https://ha.example/homeassistant/", "direct-token-value")
    assert client.direct is True
    assert client.supervisor_url is None
    assert client.ws_url == "wss://ha.example/homeassistant/api/websocket"
    assert client.rest_target("/api/config/automation/config/auto_evening") == (
        "https://ha.example/homeassistant/api/config/automation/config/auto_evening"
    )
    plain = HaClient.for_home_assistant("http://127.0.0.1:8123", "direct-token-value")
    assert plain.ws_url == "ws://127.0.0.1:8123/api/websocket"
    assert plain.rest_target("/api/config") == "http://127.0.0.1:8123/api/config"


def test_url_cannot_carry_a_secret():
    with pytest.raises(HaError) as caught:
        HaClient.for_home_assistant("http://user:secret-pass@ha.local:8123", "direct-token-value")
    assert "secret-pass" not in str(caught.value)
    with pytest.raises(HaError) as query:
        HaClient.for_home_assistant("http://ha.local:8123/?token=secret-pass", "direct-token-value")
    assert "secret-pass" not in str(query.value)


def test_missing_standalone_settings(monkeypatch):
    monkeypatch.delenv("HA_URL", raising=False)
    monkeypatch.delenv("HA_TOKEN", raising=False)
    with pytest.raises(HaError) as missing_url:
        HaClient.for_home_assistant()
    assert "HA_URL" in str(missing_url.value)
    monkeypatch.setenv("HA_URL", "http://127.0.0.1:8123")
    with pytest.raises(HaError) as missing_token:
        HaClient.for_home_assistant()
    assert str(missing_token.value) == "HA_TOKEN is not set"


def test_ha_url_wins_over_the_supervisor(monkeypatch):
    monkeypatch.setenv("SUPERVISOR_TOKEN", "supervisor-secret-value")
    monkeypatch.setenv("HA_URL", "http://127.0.0.1:8123")
    monkeypatch.setenv("HA_TOKEN", "direct-token-value")
    client = open_client()
    assert client.direct is True
    assert client.supervisor_url is None
    assert client.ws_url == "ws://127.0.0.1:8123/api/websocket"


def test_discovery_skips_apps_without_the_supervisor():
    import asyncio

    raw = asyncio.run(discover_all(_NoSupervisor()))
    assert raw["apps"] == []
    assert any("not running under the Supervisor" in warning for warning in raw["warnings"])
    assert "secret" not in " ".join(raw["warnings"])


def test_summary_is_counts_only():
    nodes, edges, warnings = build_graph(current_raw())
    text = format_summary(nodes, edges, ha_version="2026.12.2", warnings=warnings)
    assert _SUMMARY.fullmatch(text)
    template = int(text.split("template_edges: ")[1].split()[0])
    dynamic = int(text.split("dynamic_references: ")[1].split()[0])
    assert template > 0
    assert dynamic > 0
    for node in nodes:
        if node.name and len(node.name) > 3:
            assert node.name not in text
        for key in ("ip_address", "mac", "serial_number"):
            value = str(node.attrs.get(key) or "")
            if len(value) > 3:
                assert value not in text
    odd = format_summary(nodes, edges, ha_version="Cedar House 2026", warnings=warnings)
    assert odd.startswith("ha_version: unknown\n")


def test_token_is_redacted_from_logs(caplog):
    install()
    secret = "long-lived-token-should-not-appear"
    REDACT.add(secret)
    with caplog.at_level(logging.WARNING):
        logging.getLogger("domino").warning("authorization failed for %s", secret)
    assert secret not in caplog.text
    assert "[redacted]" in caplog.text


def test_refresh_command_prints_counts_and_keeps_the_token(monkeypatch, tmp_path, capsys):
    secret = "long-lived-token-should-not-appear"
    monkeypatch.setenv("HA_URL", "http://127.0.0.1:8123")
    monkeypatch.setenv("HA_TOKEN", secret)
    monkeypatch.delenv("SUPERVISOR_TOKEN", raising=False)
    monkeypatch.delenv("HSM_DEV", raising=False)

    class FakeClient:
        direct = True
        supervisor_url = None
        ws_url = "ws://127.0.0.1:8123/api/websocket"

        async def __aenter__(self):
            return self

        async def __aexit__(self, exc_type, exc, tb):
            return None

    monkeypatch.setattr(HaClient, "for_home_assistant", staticmethod(lambda url=None, token=None: FakeClient()))

    async def fake_discover(client):
        assert isinstance(client, FakeClient)
        return current_raw()

    monkeypatch.setattr("app.discover.discover_all", fake_discover)
    db_path = tmp_path / "map.db"
    code = main(["refresh", "--db", str(db_path)])
    captured = capsys.readouterr()
    assert code == 0
    assert _SUMMARY.fullmatch(captured.out)
    assert secret not in captured.out
    assert secret not in captured.err
    import sqlite3

    with sqlite3.connect(db_path) as conn:
        conn.execute("PRAGMA wal_checkpoint(TRUNCATE)")
    blob = db_path.read_bytes()
    for suffix in ("-wal", "-shm"):
        extra = db_path.parent / (db_path.name + suffix)
        if extra.exists():
            blob += extra.read_bytes()
    assert secret.encode() not in blob
    assert b"192.0.2.10" in blob


def test_a_failed_refresh_does_not_print_the_token(monkeypatch, tmp_path, capsys, caplog):
    secret = "long-lived-token-should-not-appear"
    url = "http://127.0.0.1:1"
    monkeypatch.setenv("HA_URL", url)
    monkeypatch.setenv("HA_TOKEN", secret)
    monkeypatch.delenv("SUPERVISOR_TOKEN", raising=False)
    with caplog.at_level(logging.DEBUG):
        code = main(["refresh", "--db", str(tmp_path / "map.db")])
    captured = capsys.readouterr()
    blob = captured.out + captured.err + caplog.text
    assert code == 1
    assert captured.out == ""
    assert secret not in blob
    assert url not in blob


def test_refresh_refuses_dev_mode(monkeypatch, tmp_path, capsys):
    monkeypatch.setenv("HA_URL", "http://127.0.0.1:8123")
    monkeypatch.setenv("HA_TOKEN", "long-lived-token-should-not-appear")
    code = main(["refresh", "--dev", "--db", str(tmp_path / "map.db")])
    captured = capsys.readouterr()
    assert code == 1
    assert captured.out == ""
    assert "long-lived-token-should-not-appear" not in captured.err


def test_overview_includes_the_supervisor_note(tmp_path):
    import asyncio

    from app.db import Database

    raw = asyncio.run(discover_all(_NoSupervisor()))
    nodes, edges, warnings = build_graph(raw)
    db = Database(tmp_path / "map.db")
    db.migrate()
    db.apply_snapshot(
        nodes,
        edges,
        ha_version="2026.12.2",
        duration_ms=1,
        warnings=warnings,
        record_changes=False,
    )

    async def refresher():
        return raw

    app = create_app(db=db, dev=False, refresher=refresher, enable_scheduler=False, mode="standalone")
    body = TestClient(app).get("/api/overview").json()
    assert any("not running under the Supervisor" in item for item in body["warnings"])
    assert "app" not in body["counts"]


def test_a_failed_startup_refresh_stays_quiet(tmp_path, capsys, caplog):
    from app.db import Database

    db = Database(tmp_path / "map.db")
    db.migrate()
    secret = "startup-token-should-not-appear"
    host = "secret-host.example"

    async def refresher():
        raise ConnectionRefusedError(111, f"Connect call failed ('{host}', 8123) {secret}")

    app = create_app(db=db, dev=False, refresher=refresher, enable_scheduler=True, mode="standalone")
    with caplog.at_level(logging.DEBUG):
        with TestClient(app) as client:
            status = client.get("/api/status").json()
    captured = capsys.readouterr()
    blob = captured.out + captured.err + caplog.text
    assert status["last_error"] == "The last refresh could not reach Home Assistant."
    assert secret not in blob
    assert host not in blob


def test_standalone_server_is_not_limited_to_the_supervisor(demo_db):
    async def refresher():
        return current_raw()

    app = create_app(db=demo_db, dev=False, refresher=refresher, enable_scheduler=False, mode="standalone")
    client = TestClient(app)
    health = client.get("/api/health")
    assert health.status_code == 200
    assert health.json()["mode"] == "standalone"
    assert health.json()["dev"] is False
    status = client.get("/api/status")
    assert status.json()["demo_name"] == ""


def test_bind_address_defaults():
    bare = argparse.Namespace(dev=False, host=None)
    assert _host(bare, "standalone") == "127.0.0.1"
    assert _host(bare, "dev") == "127.0.0.1"
    assert _host(bare, "ingress") == "0.0.0.0"
    chosen = argparse.Namespace(host="0.0.0.0")
    assert _host(chosen, "standalone") == "0.0.0.0"


def test_mode_selection(monkeypatch):
    monkeypatch.delenv("HA_URL", raising=False)
    monkeypatch.delenv("HA_TOKEN", raising=False)
    monkeypatch.delenv("HSM_DEV", raising=False)
    assert _mode(argparse.Namespace(dev=False)) == "ingress"
    monkeypatch.setenv("HA_TOKEN", "direct-token-value")
    assert _mode(argparse.Namespace(dev=False)) == "standalone"
    assert _mode(argparse.Namespace(dev=True)) == "dev"
