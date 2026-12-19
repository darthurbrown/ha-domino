"""Run Domino.

Inside the Home Assistant app, on the Supervisor network:

    python -m app

Against any Home Assistant Core, from another machine. The long-lived token
is read from the environment and is not stored:

    HA_URL=http://homeassistant.local:8123 HA_TOKEN=... python -m app

One refresh, with a counts-only summary on stdout:

    HA_URL=http://homeassistant.local:8123 HA_TOKEN=... python -m app refresh

Dev mode, on the fictional Cedar House, with no Home Assistant:

    python -m app --dev --reset
"""

from __future__ import annotations

import argparse
import asyncio
import json
import logging
import os
import re
import sys
import traceback
from pathlib import Path

import uvicorn

from .client import HaError
from .db import Database
from .logging_redact import install as install_redact
from .server import create_app

PACKAGE_ROOT = Path(__file__).resolve().parent.parent
_TIME = re.compile(r"^([01]\d|2[0-3]):[0-5]\d$")
log = logging.getLogger("domino")


def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(prog="domino")
    parser.add_argument(
        "command",
        nargs="?",
        choices=("serve", "refresh"),
        default="serve",
        help="serve the UI, or refresh once and print counts",
    )
    parser.add_argument("--dev", action="store_true", help="Serve the fictional Cedar House, with no Home Assistant")
    parser.add_argument("--reset", action="store_true", help="Delete the local database before starting")
    parser.add_argument("--host", default=None)
    parser.add_argument("--port", type=int, default=8099)
    parser.add_argument("--db", default=None)
    args = parser.parse_args(argv)

    install_redact()
    logging.basicConfig(level=logging.INFO, format="%(asctime)s %(levelname)s %(name)s %(message)s")
    mode = _mode(args)
    db_path = _db_path(args, mode)
    host = _host(args, mode)

    if args.reset and mode != "ingress" and db_path.exists():
        db_path.unlink()
        for suffix in ("-wal", "-shm"):
            extra = Path(str(db_path) + suffix)
            if extra.exists():
                extra.unlink()

    db = Database(db_path)
    db.migrate()
    _seed_options(db)

    if args.command == "refresh":
        if mode == "dev":
            log.error("refresh reads a Home Assistant; leave out --dev")
            return 1
        try:
            text = asyncio.run(_refresh_once(db))
        except HaError as exc:
            log.error("%s", exc)
            return 1
        except Exception as exc:
            _log_failure(exc)
            return 1
        sys.stdout.write(text)
        return 0

    if mode == "dev":
        from .seed import seed_demo

        if db.snapshot_count() == 0:
            seed_demo(db)

        async def refresher():
            from fixtures.cedar_house import current_raw

            return current_raw()
    else:
        from .client import open_client
        from .discover import discover_all

        async def refresher():
            async with open_client() as client:
                return await discover_all(client)

    app = create_app(
        db=db,
        dev=mode == "dev",
        refresher=refresher,
        enable_scheduler=mode != "dev",
        mode=mode,
    )
    if mode == "dev":
        log.info("dev mode: Cedar House is on http://%s:%s/", host, args.port)
    elif mode == "standalone":
        log.info("standalone mode: http://%s:%s/", host, args.port)
    else:
        log.info("ingress mode: listening on %s:%s", host, args.port)
    uvicorn.run(app, host=host, port=args.port, log_level="info", access_log=False)
    return 0


async def _refresh_once(db: Database) -> str:
    from .client import open_client
    from .discover import discover_all
    from .graph import build_graph
    from .summary import format_summary

    async with open_client() as client:
        raw = await discover_all(client)
    nodes, edges, warnings = build_graph(raw)
    db.apply_snapshot(
        nodes,
        edges,
        ha_version=raw.get("ha_version"),
        ha_time_zone=raw.get("ha_time_zone"),
        duration_ms=0,
        warnings=warnings,
        record_changes=db.snapshot_count() > 0,
    )
    return format_summary(
        nodes,
        edges,
        ha_version=str(raw.get("ha_version") or ""),
        warnings=warnings,
    )


def _log_failure(exc: BaseException) -> None:
    """Type and message at error, traceback at debug. Tokens are redacted first."""
    from .logging_redact import REDACT

    log.error("%s", REDACT.apply(f"{type(exc).__name__}: {exc}"))
    detail = "".join(traceback.format_exception(type(exc), exc, exc.__traceback__))
    log.debug("%s", REDACT.apply(detail))


def _mode(args) -> str:
    if args.dev or os.environ.get("HSM_DEV") == "1":
        return "dev"
    if os.environ.get("HA_URL") or os.environ.get("HA_TOKEN"):
        return "standalone"
    return "ingress"


def _db_path(args, mode: str) -> Path:
    # The filename stays system-map.db so a database copied from the 0.1.0
    # app (slug ha_system_map, installed as local_ha_system_map) opens here.
    # A slug change does not move Supervisor's /data mount. See the README.
    if args.db:
        return Path(args.db)
    if mode == "ingress":
        return Path("/data/system-map.db")
    if mode == "dev":
        return PACKAGE_ROOT / "data" / "system-map.db"
    return Path.cwd() / "data" / "system-map.db"


def _host(args, mode: str) -> str:
    if args.host:
        return args.host
    if mode == "ingress":
        return "0.0.0.0"
    return "127.0.0.1"


def _seed_options(db: Database) -> None:
    """Copy the app's configuration page into settings the first time we run."""
    options: dict = {}
    path = Path(os.environ.get("HSM_OPTIONS", "/data/options.json"))
    if path.is_file():
        try:
            options = json.loads(path.read_text(encoding="utf-8"))
        except json.JSONDecodeError:
            log.warning("options.json could not be read")
    if db.get_setting("refresh_time") is None:
        refresh = str(options.get("refresh_time") or "03:00")
        db.set_setting("refresh_time", refresh if _TIME.match(refresh) else "03:00")
    if db.get_setting("privacy_mode") is None:
        db.set_setting("privacy_mode", "1" if options.get("privacy_mode") else "0")
    if db.get_setting("refresh_cadence") is None:
        db.set_setting("refresh_cadence", "daily")
    if db.get_setting("refresh_weekday") is None:
        db.set_setting("refresh_weekday", "0")
    if db.get_setting("refresh_monthday") is None:
        db.set_setting("refresh_monthday", "1")
    if db.get_setting("snapshot_retention_days") is None:
        db.set_setting("snapshot_retention_days", "90")
    if db.get_setting("expected_offline_labels") is None:
        from .queries import parse_expected_offline_labels

        raw = options.get("expected_offline_labels", ["occasional"])
        try:
            labels = parse_expected_offline_labels(raw)
        except ValueError:
            labels = ["occasional"]
        db.set_setting("expected_offline_labels", json.dumps(labels))


if __name__ == "__main__":
    sys.exit(main())
