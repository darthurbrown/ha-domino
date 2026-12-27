"""Web UI and JSON API, served through Home Assistant ingress."""

from __future__ import annotations

import asyncio
import json
import logging
import re
from contextlib import asynccontextmanager
from datetime import date, datetime, timedelta
from html import escape
from pathlib import Path

from fastapi import FastAPI, Request
from fastapi.responses import HTMLResponse, JSONResponse, PlainTextResponse, Response
from fastapi.staticfiles import StaticFiles

from . import __version__
from .db import Database
from .graph import ha_path
from .inventory import InventoryError, clean_manual, export_csv, import_csv
from .physical import (
    PhysicalError,
    accept_suggestion,
    dismiss_suggestion,
    inventory_target,
    link_devices,
    list_groups,
    list_suggestions,
    overview_counts,
    rename_group,
    split_group,
    unlink_device,
)
from .print_html import footer_css, render_missing, render_report
from .privacy import mask_text, mask_value
from .queries import (
    changes,
    dismiss_inventory,
    expected_offline_label_ids,
    filters,
    findings,
    impact,
    inventory,
    involved,
    list_linkable_devices,
    loop_detail,
    loops,
    node_detail,
    overview,
    parse_expected_offline_labels,
    resolve_node_id,
    search,
)
from .reports import impact_report, inventory_report, loop_report, loops_report, whatif_report
from .whatif import (
    WhatIfError,
    list_suggested_replacements,
    list_whatif_hardware,
    simulate,
    spec_from_mapping,
)

log = logging.getLogger("domino")

WEB_DIR = Path(__file__).resolve().parent.parent / "web"
SUPERVISOR_IP = "172.30.32.2"
_PREFIX = re.compile(r"/[A-Za-z0-9_./-]*")
_TIME = re.compile(r"^([01]\d|2[0-3]):[0-5]\d$")
_CADENCE = frozenset({"daily", "weekly", "monthly", "manual"})
_WEEKDAYS = frozenset({"0", "1", "2", "3", "4", "5", "6"})
_MONTHDAYS = {str(day) for day in range(1, 29)}
_RETENTION = frozenset({"30", "90", "365", "0"})

_refresh_lock = asyncio.Lock()


def create_app(
    *,
    db: Database,
    dev: bool,
    refresher,
    enable_scheduler: bool = True,
    mode: str | None = None,
) -> FastAPI:
    if mode is None:
        mode = "dev" if dev else "ingress"
    # Ingress is the only mode that sits behind the Supervisor proxy.
    # Standalone mode is bound to localhost and must accept that connection.
    ingress = mode == "ingress"
    @asynccontextmanager
    async def lifespan(app: FastAPI):
        stop = asyncio.Event()
        task = None
        if enable_scheduler and not dev:
            task = asyncio.create_task(_scheduler(db, refresher, stop))
            if db.snapshot_count() == 0:
                asyncio.create_task(_refresh_background(db, refresher))
        yield
        stop.set()
        if task is not None:
            await task

    app = FastAPI(title="Domino", version=__version__, lifespan=lifespan, docs_url=None, redoc_url=None)
    app.state.db = db
    app.state.dev = dev
    app.state.refresher = refresher

    @app.middleware("http")
    async def guard_and_headers(request: Request, call_next):
        if ingress:
            host = request.client.host if request.client else ""
            if host.startswith("::ffff:"):
                host = host[7:]
            if host != SUPERVISOR_IP:
                return PlainTextResponse("Forbidden\n", status_code=403)
        response = await call_next(request)
        response.headers["Content-Security-Policy"] = (
            "default-src 'self'; style-src 'self'; img-src 'self' data:; "
            "script-src 'self'; base-uri 'self'; form-action 'self'"
        )
        response.headers["Referrer-Policy"] = "no-referrer"
        response.headers["X-Content-Type-Options"] = "nosniff"
        response.headers["Cache-Control"] = "no-store"
        return response

    @app.get("/", response_class=HTMLResponse)
    def index(request: Request):
        base = _base_href(request)
        html = (WEB_DIR / "index.html").read_text(encoding="utf-8")
        html = html.replace("{{BASE}}", escape(base, quote=True))
        return HTMLResponse(html)

    @app.get("/api/health")
    def health():
        return {"ok": True, "version": __version__, "dev": dev, "mode": mode}

    @app.get("/api/status")
    def status():
        return _read(db, lambda conn: _status(db, dev, mode))

    @app.get("/api/overview")
    def overview_route():
        return _present(_read(db, overview), _privacy(db))

    @app.get("/api/findings")
    def findings_route():
        return _present(_read(db, findings), _privacy(db))

    @app.get("/api/loops")
    def loops_route():
        return _present(_read(db, loops), _privacy(db))

    @app.get("/api/loop")
    def loop_route(id: str):
        result = _read(db, lambda conn: loop_detail(conn, id))
        if result is None:
            return JSONResponse({"error": "Not found"}, status_code=404)
        return _present(result, _privacy(db))

    @app.get("/api/filters")
    def filters_route():
        return _present(_read(db, filters), _privacy(db))

    @app.get("/api/search")
    def search_route(
        q: str = "",
        kind: str = "",
        area: str = "",
        domain: str = "",
        integration: str = "",
        include_missing: bool = False,
        include_disabled: bool = False,
    ):
        privacy = _privacy(db)

        def run(conn):
            return search(
                conn,
                q=q,
                kind=kind,
                area=resolve_node_id(conn, area) if privacy else area,
                domain=domain,
                integration=resolve_node_id(conn, integration) if privacy else integration,
                include_missing=include_missing,
                include_disabled=include_disabled,
                privacy=privacy,
            )

        return _present(_read(db, run), privacy)

    @app.get("/api/node")
    def node_route(id: str):
        privacy = _privacy(db)
        result = _read(db, lambda conn: node_detail(conn, resolve_node_id(conn, id) if privacy else id))
        if result is None:
            return JSONResponse({"error": "Not found"}, status_code=404)
        result["node"]["ha_path"] = ha_path(result["node"]["kind"], result["node"]["domain"], result["node"]["attrs"])
        return _present(result, privacy)

    @app.get("/api/impact")
    def impact_route(id: str):
        privacy = _privacy(db)
        result = _read(db, lambda conn: impact(conn, resolve_node_id(conn, id) if privacy else id))
        if result is None:
            return JSONResponse({"error": "Not found"}, status_code=404)
        result["root"]["ha_path"] = ha_path(result["root"]["kind"], result["root"]["domain"], result["root"]["attrs"])
        return _present(result, privacy)

    @app.get("/api/whatif/hardware")
    def whatif_hardware_route(q: str = ""):
        return _present(_read(db, lambda conn: list_whatif_hardware(conn, q=q)), _privacy(db))

    @app.get("/api/whatif/suggestions")
    def whatif_suggestions_route(source: str = ""):
        privacy = _privacy(db)
        try:
            result = _read(
                db,
                lambda conn: list_suggested_replacements(
                    conn, resolve_node_id(conn, source) if privacy and source else source
                ),
            )
        except WhatIfError as exc:
            return JSONResponse({"error": str(exc)}, status_code=400)
        if result is None:
            return JSONResponse({"error": "Not found"}, status_code=404)
        return _present(result, privacy)

    @app.get("/api/whatif")
    def whatif_route(
        action: str = "",
        source: str = "",
        target: str = "",
        area: str = "",
        name: str = "",
        entities: str = "",
        map: str = "",
        keep_ids: str = "",
        steps: str = "",
    ):
        return _whatif_response(
            db,
            {
                "action": action,
                "source": source,
                "target": target,
                "area": area,
                "name": name,
                "entities": entities,
                "map": map,
                "keep_ids": keep_ids,
                "steps": steps,
            },
        )

    @app.post("/api/whatif")
    async def whatif_post(request: Request):
        try:
            body = await request.json()
        except Exception:
            return JSONResponse({"error": "JSON body is required"}, status_code=400)
        if not isinstance(body, dict):
            return JSONResponse({"error": "JSON body is required"}, status_code=400)
        return _whatif_response(db, body)

    @app.get("/api/involved")
    def involved_route(id: str):
        privacy = _privacy(db)
        result = _read(db, lambda conn: involved(conn, resolve_node_id(conn, id) if privacy else id))
        if result is None:
            return JSONResponse({"error": "Not found"}, status_code=404)
        result["root"]["ha_path"] = ha_path(result["root"]["kind"], result["root"]["domain"], result["root"]["attrs"])
        return _present(result, privacy)

    @app.get("/api/report/impact")
    def report_impact_route(id: str):
        privacy = _privacy(db)
        result = _read(db, lambda conn: impact_report(conn, resolve_node_id(conn, id) if privacy else id))
        if result is None:
            return JSONResponse({"error": "Not found"}, status_code=404)
        return _present(result, privacy)

    @app.get("/api/report/loop")
    def report_loop_route(id: str):
        result = _read(db, lambda conn: loop_report(conn, id))
        if result is None:
            return JSONResponse({"error": "Not found"}, status_code=404)
        return _present(result, _privacy(db))

    @app.get("/api/report/loops")
    def report_loops_route():
        return _present(_read(db, loops_report), _privacy(db))

    @app.get("/api/report/inventory")
    def report_inventory_route():
        return _present(_read(db, inventory_report), _privacy(db))

    @app.get("/api/report/whatif")
    def report_whatif_route(
        action: str = "",
        source: str = "",
        target: str = "",
        area: str = "",
        name: str = "",
        entities: str = "",
        map: str = "",
        keep_ids: str = "",
        steps: str = "",
    ):
        privacy = _privacy(db)

        def run(conn):
            spec = _whatif_spec(
                conn,
                {
                    "action": action,
                    "source": source,
                    "target": target,
                    "area": area,
                    "name": name,
                    "entities": entities,
                    "map": map,
                    "keep_ids": keep_ids,
                    "steps": steps,
                },
                privacy,
            )
            return whatif_report(conn, spec)

        try:
            result = _read(db, run)
        except WhatIfError as exc:
            return JSONResponse({"error": str(exc)}, status_code=400)
        if result is None:
            return JSONResponse({"error": "Not found"}, status_code=404)
        return _present(result, privacy)

    @app.get("/print/impact", response_class=HTMLResponse)
    def print_impact_route(request: Request, id: str):
        return _print_page(request, db, dev, mode, lambda conn: impact_report(conn, _resolve_print_id(conn, db, id)))

    @app.get("/print/loop", response_class=HTMLResponse)
    def print_loop_route(request: Request, id: str):
        return _print_page(request, db, dev, mode, lambda conn: loop_report(conn, id))

    @app.get("/print/loops", response_class=HTMLResponse)
    def print_loops_route(request: Request):
        return _print_page(request, db, dev, mode, loops_report)

    @app.get("/print/inventory", response_class=HTMLResponse)
    def print_inventory_route(request: Request):
        return _print_page(request, db, dev, mode, inventory_report)

    @app.get("/print/whatif", response_class=HTMLResponse)
    def print_whatif_route(
        request: Request,
        action: str = "",
        source: str = "",
        target: str = "",
        area: str = "",
        name: str = "",
        entities: str = "",
        map: str = "",
        keep_ids: str = "",
        steps: str = "",
    ):
        privacy = _privacy(db)

        def builder(conn):
            spec = _whatif_spec(
                conn,
                {
                    "action": action,
                    "source": source,
                    "target": target,
                    "area": area,
                    "name": name,
                    "entities": entities,
                    "map": map,
                    "keep_ids": keep_ids,
                    "steps": steps,
                },
                privacy,
            )
            return whatif_report(conn, spec)

        try:
            return _print_page(request, db, dev, mode, builder)
        except WhatIfError:
            return _print_page(request, db, dev, mode, lambda conn: None)

    @app.get("/print/footer.css")
    def print_footer_css_route(generated: str = "", left: str = "", right: str = ""):
        stamp = generated.strip()[:80]
        if stamp and not re.fullmatch(r"[0-9A-Za-z ,:+-]+", stamp):
            stamp = ""
        return Response(
            footer_css(
                stamp,
                __version__,
                continuation_left=_margin_text(left),
                continuation_right=_margin_text(right),
            ),
            media_type="text/css; charset=utf-8",
        )

    @app.get("/api/changes")
    def changes_route(since: str | None = None):
        if since:
            try:
                datetime.fromisoformat(since.replace("Z", "+00:00"))
            except ValueError:
                return JSONResponse({"error": "since must be an ISO date"}, status_code=400)
        return _present(_read(db, lambda conn: changes(conn, since)), _privacy(db))

    @app.get("/api/inventory")
    def inventory_route():
        return _present({"devices": _read(db, inventory)}, _privacy(db))

    @app.put("/api/inventory")
    async def inventory_save(request: Request):
        body = await request.json()
        node_id = str(body.get("node_id") or "")
        privacy = _privacy(db)

        def lookup(conn):
            resolved = resolve_node_id(conn, node_id) if privacy else node_id
            row = conn.execute("SELECT kind FROM nodes WHERE node_id = ?", (resolved,)).fetchone()
            return resolved, row

        resolved, node = _read(db, lookup)
        if node is None or node["kind"] not in {"device", "physical_device"}:
            return JSONResponse({"error": "Purchase details can be stored on a device"}, status_code=404)
        try:
            fields = clean_manual(body)
        except (InventoryError, ValueError) as exc:
            return JSONResponse({"error": str(exc)}, status_code=400)
        target = _read(db, lambda conn: inventory_target(conn, resolved))
        db.upsert_manual(target, fields)
        return {"ok": True, "node_id": mask_text(target) if privacy else target}

    @app.get("/api/inventory.csv")
    def inventory_export():
        privacy = _privacy(db)
        text = export_csv(_read(db, inventory), privacy=privacy)
        return Response(
            content=text,
            media_type="text/csv; charset=utf-8",
            headers={"Content-Disposition": "attachment; filename=domino-inventory.csv"},
        )

    @app.post("/api/inventory/import")
    async def inventory_import(request: Request):
        body = await request.json()
        text = body.get("csv")
        if not isinstance(text, str) or not text.strip():
            return JSONResponse({"error": "csv is required"}, status_code=400)
        devices = _read(db, inventory)
        aliases = _read(db, _inventory_aliases)
        try:
            result = import_csv(text, devices, aliases=aliases)
        except InventoryError as exc:
            return JSONResponse({"error": str(exc)}, status_code=400)
        for item in result["updated"]:
            target = _read(db, lambda conn, node_id=item["node_id"]: inventory_target(conn, node_id))
            existing = db.manual_for(target) or {field: "" for field in (
                "purchase_date", "store", "order_number", "price", "warranty_end", "notes"
            )}
            merged = {field: existing.get(field, "") for field in (
                "purchase_date", "store", "order_number", "price", "warranty_end", "notes"
            )}
            merged.update(item["fields"])
            db.upsert_manual(target, clean_manual(merged))
        return {
            "updated": len(result["updated"]),
            "unmatched": result["unmatched"],
            "errors": result["errors"],
        }

    @app.post("/api/inventory/dismiss")
    async def inventory_dismiss(request: Request):
        body = await request.json()
        privacy = _privacy(db)
        node_id = str(body.get("node_id") or "")
        all_stale = bool(body.get("all"))

        def run(conn):
            ids = []
            if node_id:
                ids.append(resolve_node_id(conn, node_id) if privacy else node_id)
            result = dismiss_inventory(conn, ids, all_stale=all_stale)
            conn.commit()
            return result

        if not all_stale and not node_id:
            return JSONResponse({"error": "node_id or all is required"}, status_code=400)
        return _present(_write(db, run), privacy)

    @app.get("/api/devices")
    def devices_route(q: str = "", exclude: str = ""):
        privacy = _privacy(db)
        skip = [item for item in exclude.split(",") if item.strip()]

        def run(conn):
            resolved = [
                resolve_node_id(conn, item.strip()) if privacy else item.strip() for item in skip
            ]
            return {"devices": list_linkable_devices(conn, q=q, exclude=resolved)}

        return _present(_read(db, run), privacy)

    @app.get("/api/physical")
    def physical_route():
        privacy = _privacy(db)

        def run(conn):
            return {
                "groups": list_groups(conn),
                "suggestions": list_suggestions(conn),
                "counts": overview_counts(conn),
            }

        return _present(_read(db, run), privacy)

    @app.post("/api/physical/link")
    async def physical_link(request: Request):
        body = await request.json()
        privacy = _privacy(db)
        device_ids = body.get("device_ids") or []
        if not isinstance(device_ids, list):
            return JSONResponse({"error": "device_ids must be a list"}, status_code=400)
        name = body.get("name")
        physical_id = str(body.get("physical_id") or "") or None

        def run(conn):
            resolved = [
                resolve_node_id(conn, str(item)) if privacy else str(item) for item in device_ids
            ]
            target = resolve_node_id(conn, physical_id) if privacy and physical_id else physical_id
            detail = link_devices(conn, resolved, name=name, physical_id=target)
            conn.commit()
            return detail

        try:
            return _present(_write(db, run), privacy)
        except PhysicalError as exc:
            return JSONResponse({"error": str(exc)}, status_code=400)

    @app.post("/api/physical/unlink")
    async def physical_unlink(request: Request):
        body = await request.json()
        privacy = _privacy(db)
        physical_id = str(body.get("physical_id") or "")
        device_id = str(body.get("device_id") or "")

        def run(conn):
            group_id = resolve_node_id(conn, physical_id) if privacy else physical_id
            if device_id:
                member = resolve_node_id(conn, device_id) if privacy else device_id
                detail = unlink_device(conn, group_id, member)
            else:
                split_group(conn, group_id)
                detail = None
            conn.commit()
            return {"ok": True, "group": detail}

        try:
            return _present(_write(db, run), privacy)
        except PhysicalError as exc:
            return JSONResponse({"error": str(exc)}, status_code=400)

    @app.post("/api/physical/rename")
    async def physical_rename(request: Request):
        body = await request.json()
        privacy = _privacy(db)
        physical_id = str(body.get("physical_id") or "")
        name = str(body.get("name") or "")

        def run(conn):
            group_id = resolve_node_id(conn, physical_id) if privacy else physical_id
            detail = rename_group(conn, group_id, name)
            conn.commit()
            return detail

        try:
            return _present(_write(db, run), privacy)
        except PhysicalError as exc:
            return JSONResponse({"error": str(exc)}, status_code=400)

    @app.post("/api/physical/suggestions/accept")
    async def physical_accept(request: Request):
        body = await request.json()
        suggestion_id = str(body.get("suggestion_id") or "")
        name = body.get("name")
        privacy = _privacy(db)

        def run(conn):
            detail = accept_suggestion(conn, suggestion_id, name=name)
            conn.commit()
            return detail

        try:
            return _present(_write(db, run), privacy)
        except PhysicalError as exc:
            return JSONResponse({"error": str(exc)}, status_code=400)

    @app.post("/api/physical/suggestions/dismiss")
    async def physical_dismiss(request: Request):
        body = await request.json()
        suggestion_id = str(body.get("suggestion_id") or "")

        def run(conn):
            dismiss_suggestion(conn, suggestion_id)
            conn.commit()
            return {"ok": True}

        try:
            return _write(db, run)
        except PhysicalError as exc:
            return JSONResponse({"error": str(exc)}, status_code=400)

    @app.get("/api/settings")
    def settings_route():
        return _status(db, dev, mode)

    @app.put("/api/settings")
    async def settings_save(request: Request):
        body = await request.json()
        if "privacy_mode" in body:
            db.set_setting("privacy_mode", "1" if body["privacy_mode"] else "0")
        if "refresh_time" in body:
            value = str(body["refresh_time"]).strip()
            if not _TIME.match(value):
                return JSONResponse({"error": "Refresh time must be HH:MM"}, status_code=400)
            db.set_setting("refresh_time", value)
        if "refresh_cadence" in body:
            value = str(body["refresh_cadence"]).strip().lower()
            if value not in _CADENCE:
                return JSONResponse({"error": "Refresh cadence must be daily, weekly, monthly, or manual"}, status_code=400)
            db.set_setting("refresh_cadence", value)
        if "refresh_weekday" in body:
            value = str(body["refresh_weekday"]).strip()
            if value not in _WEEKDAYS:
                return JSONResponse({"error": "Weekday must be 0 (Monday) through 6 (Sunday)"}, status_code=400)
            db.set_setting("refresh_weekday", value)
        if "refresh_monthday" in body:
            value = str(body["refresh_monthday"]).strip()
            if value not in _MONTHDAYS:
                return JSONResponse({"error": "Day of month must be 1 through 28"}, status_code=400)
            db.set_setting("refresh_monthday", value)
        if "snapshot_retention_days" in body:
            value = str(body["snapshot_retention_days"]).strip()
            if value not in _RETENTION:
                return JSONResponse({"error": "Snapshot retention must be 30, 90, 365, or 0 to keep all"}, status_code=400)
            db.set_setting("snapshot_retention_days", value)
        if "expected_offline_labels" in body:
            try:
                labels = parse_expected_offline_labels(body["expected_offline_labels"])
            except ValueError as exc:
                return JSONResponse({"error": str(exc)}, status_code=400)
            db.set_setting("expected_offline_labels", json.dumps(labels))
        return _status(db, dev, mode)

    @app.post("/api/snapshots/trim")
    def trim_snapshots():
        result = db.prune_snapshots(vacuum=True)
        status = _status(db, dev, mode)
        status["trim"] = result
        return status

    @app.post("/api/refresh")
    async def refresh_route():
        if _refresh_lock.locked():
            return JSONResponse({"error": "A refresh is already running"}, status_code=409)
        try:
            result = await _refresh(db, refresher)
        except Exception as exc:  # noqa: BLE001 - the message is already scrubbed by the client
            log.warning("refresh failed: %s", type(exc).__name__)
            db.set_setting("last_error", "The last refresh could not reach Home Assistant.")
            return JSONResponse({"error": "Refresh failed. The previous map is unchanged."}, status_code=502)
        return result

    app.mount("/static", StaticFiles(directory=WEB_DIR / "static"), name="static")
    return app


def _whatif_spec(conn, payload: dict, privacy: bool) -> dict:
    spec = spec_from_mapping(payload)
    if privacy:
        if spec["source"]:
            spec["source"] = resolve_node_id(conn, spec["source"])
        if spec["target"]:
            spec["target"] = resolve_node_id(conn, spec["target"])
        if spec["area"]:
            spec["area"] = resolve_node_id(conn, spec["area"])
    return spec


def _whatif_response(db: Database, payload: dict):
    privacy = _privacy(db)

    def run(conn):
        spec = _whatif_spec(conn, payload, privacy)
        return simulate(conn, spec)

    try:
        result = _read(db, run)
    except WhatIfError as exc:
        return JSONResponse({"error": str(exc)}, status_code=400)
    if result is None:
        return JSONResponse({"error": "Not found"}, status_code=404)
    return _present(result, privacy)


def _read(db: Database, fn):
    with db._lock:
        return fn(db._conn)


def _write(db: Database, fn):
    with db._lock:
        return fn(db._conn)


def _inventory_aliases(conn) -> dict[str, str]:
    aliases = {}
    for row in conn.execute("SELECT ha_device_id, physical_id FROM physical_members"):
        aliases[row["ha_device_id"]] = row["physical_id"]
        aliases[row["ha_device_id"].removeprefix("device:")] = row["physical_id"]
    return aliases


def _privacy(db: Database) -> bool:
    return db.get_setting("privacy_mode", "0") == "1"


def _expected_offline_labels(db: Database) -> list[str]:
    return _read(db, expected_offline_label_ids)


def _status(db: Database, dev: bool, mode: str) -> dict:
    snapshot = _read(db, lambda conn: conn.execute("SELECT * FROM snapshots ORDER BY id DESC LIMIT 1").fetchone())
    return {
        "version": __version__,
        "dev": dev,
        "mode": mode,
        "privacy_mode": _privacy(db),
        "refresh_time": db.get_setting("refresh_time", "03:00"),
        "refresh_cadence": db.get_setting("refresh_cadence", "daily") or "daily",
        "refresh_weekday": db.get_setting("refresh_weekday", "0") or "0",
        "refresh_monthday": db.get_setting("refresh_monthday", "1") or "1",
        "snapshot_retention_days": str(db.retention_days()),
        "database_bytes": db.database_size(),
        "snapshot_count": db.snapshot_count(),
        "expected_offline_labels": _expected_offline_labels(db),
        "last_error": db.get_setting("last_error", ""),
        "ha_version": snapshot["ha_version"] if snapshot else "",
        "last_refresh": snapshot["taken_at"] if snapshot else "",
        "demo_name": "Cedar House" if mode == "dev" else "",
    }


_SENSITIVE_FIELDS = frozenset({"ip_address", "ip", "mac", "macs", "serial_number", "serial"})


def _present(value, privacy: bool):
    if isinstance(value, dict):
        presented = {}
        for key, item in value.items():
            if key == "attrs" and isinstance(item, dict):
                presented[key] = mask_value(key, item, privacy=privacy)
            elif key in _SENSITIVE_FIELDS:
                presented[key] = mask_value(key, item, privacy=privacy)
            elif isinstance(item, str):
                presented[key] = mask_text(item) if privacy else item
            else:
                presented[key] = _present(item, privacy)
        if "kind" in presented and "node_id" in presented and "ha_path" not in presented and "attrs" in presented:
            path = ha_path(presented["kind"], presented.get("domain"), presented["attrs"])
            if privacy and isinstance(path, str):
                path = mask_text(path)
            presented["ha_path"] = path
        return presented
    if isinstance(value, list):
        return [_present(item, privacy) for item in value]
    if isinstance(value, str) and privacy:
        return mask_text(value)
    return value


def _resolve_print_id(conn, db: Database, node_id: str) -> str:
    return resolve_node_id(conn, node_id) if _privacy(db) else node_id


def _print_page(request: Request, db: Database, dev: bool, mode: str, builder) -> HTMLResponse:
    privacy = _privacy(db)
    result = _read(db, builder)
    # Print pages live under /print/..., so a "./" base would resolve assets
    # against /print/ rather than the app root. Ingress still needs its prefix.
    base = _print_base(request)
    if result is None:
        from .db import iso, utcnow

        snapshot = _read(
            db,
            lambda conn: conn.execute("SELECT * FROM snapshots ORDER BY id DESC LIMIT 1").fetchone(),
        )
        tz_name = ""
        if snapshot is not None and "ha_time_zone" in snapshot.keys():
            tz_name = snapshot["ha_time_zone"] or ""
        html = render_missing(
            "That report is not on the map.",
            base=base,
            version=__version__,
            generated_at=iso(utcnow()),
            tz_name=tz_name,
        )
        return HTMLResponse(html, status_code=404)
    presented = _present(result, privacy)
    demo_name = "Cedar House" if mode == "dev" else ""
    html = render_report(presented, base=base, demo_name=demo_name, privacy=privacy, version=__version__)
    return HTMLResponse(html)


def _base_href(request: Request) -> str:
    forwarded = request.headers.get("x-forwarded-prefix")
    ingress = request.headers.get("x-ingress-path")
    raw = forwarded if forwarded else (ingress or "")
    raw = raw.strip()
    if not raw:
        return "./"
    if not _PREFIX.fullmatch(raw):
        return "./"
    return raw.rstrip("/") + "/"


def _print_base(request: Request) -> str:
    base = _base_href(request)
    return "/" if base == "./" else base


def _margin_text(value: str) -> str:
    cleaned = (value or "").replace("\n", " ").replace("\r", " ").strip()
    return cleaned[:120]


async def _refresh(db: Database, refresher) -> dict:
    async with _refresh_lock:
        started = datetime.now()
        raw = await refresher()
        from .graph import build_graph

        nodes, edges, warnings = build_graph(raw)
        elapsed = int((datetime.now() - started).total_seconds() * 1000)
        result = await asyncio.to_thread(
            db.apply_snapshot,
            nodes,
            edges,
            ha_version=raw.get("ha_version"),
            ha_time_zone=raw.get("ha_time_zone"),
            duration_ms=elapsed,
            warnings=warnings,
            record_changes=db.snapshot_count() > 0,
        )
        db.set_setting("last_error", "")
        return result


async def _refresh_background(db: Database, refresher) -> None:
    """A startup refresh. The error text can carry the Home Assistant address."""
    try:
        await _refresh(db, refresher)
    except Exception:
        log.warning("refresh failed")
        db.set_setting("last_error", "The last refresh could not reach Home Assistant.")


async def _scheduler(db: Database, refresher, stop: asyncio.Event) -> None:
    while not stop.is_set():
        delay = _seconds_until_refresh(db)
        try:
            await asyncio.wait_for(stop.wait(), timeout=max(delay, 1))
            return
        except asyncio.TimeoutError:
            pass
        if (db.get_setting("refresh_cadence", "daily") or "daily") == "manual":
            continue
        try:
            await _refresh(db, refresher)
            log.info("scheduled refresh finished")
        except Exception:
            log.warning("scheduled refresh failed")
            db.set_setting("last_error", "The scheduled refresh could not reach Home Assistant.")


def _seconds_until_refresh(db: Database) -> float:
    cadence = (db.get_setting("refresh_cadence", "daily") or "daily").strip().lower()
    if cadence == "manual":
        return 60.0
    hhmm = db.get_setting("refresh_time", "03:00") or "03:00"
    weekday = db.get_setting("refresh_weekday", "0") or "0"
    monthday = db.get_setting("refresh_monthday", "1") or "1"
    return _seconds_until(hhmm, cadence=cadence, weekday=weekday, monthday=monthday)


def _seconds_until(hhmm: str, *, cadence: str = "daily", weekday: str = "0", monthday: str = "1") -> float:
    if not _TIME.match(hhmm):
        hhmm = "03:00"
    hour, minute = (int(part) for part in hhmm.split(":"))
    now = datetime.now().astimezone()
    target = now.replace(hour=hour, minute=minute, second=0, microsecond=0)
    if cadence == "weekly":
        try:
            wanted = int(weekday)
        except ValueError:
            wanted = 0
        wanted = min(max(wanted, 0), 6)
        days_ahead = (wanted - target.weekday()) % 7
        target = target + timedelta(days=days_ahead)
        if target <= now:
            target += timedelta(days=7)
    elif cadence == "monthly":
        try:
            day = int(monthday)
        except ValueError:
            day = 1
        day = min(max(day, 1), 28)
        target = target.replace(day=day)
        if target <= now:
            month = target.month + 1
            year = target.year + (1 if month == 13 else 0)
            month = 1 if month == 13 else month
            target = target.replace(year=year, month=month, day=day)
    elif target <= now:
        target += timedelta(days=1)
    return (target - now).total_seconds()
