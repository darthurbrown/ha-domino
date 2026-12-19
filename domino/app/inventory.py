"""Purchase and warranty fields. Discovery never calls this module."""

from __future__ import annotations

import csv
import io
import re
from datetime import date

from .privacy import mask_text

FIELDS = ("purchase_date", "store", "order_number", "price", "warranty_end", "notes")
LIMITS = {
    "purchase_date": 10,
    "store": 120,
    "order_number": 80,
    "price": 32,
    "warranty_end": 10,
    "notes": 2000,
}
_ALIASES = {
    "node_id": "node_id",
    "name": "name",
    "purchase_date": "purchase_date",
    "purchased": "purchase_date",
    "date": "purchase_date",
    "store": "store",
    "vendor": "store",
    "shop": "store",
    "order_number": "order_number",
    "order": "order_number",
    "price": "price",
    "cost": "price",
    "warranty_end": "warranty_end",
    "warranty": "warranty_end",
    "warranty_expires": "warranty_end",
    "notes": "notes",
    "note": "notes",
}
_DATE = re.compile(r"^\d{4}-\d{2}-\d{2}$")
EXPORT_COLUMNS = [
    "node_id",
    "name",
    "manufacturer",
    "model",
    "area",
    "labels",
    "ip_address",
    "mac",
    "serial_number",
    "purchase_date",
    "store",
    "order_number",
    "price",
    "warranty_end",
    "notes",
]


class InventoryError(ValueError):
    pass


def clean_manual(payload: dict) -> dict:
    cleaned = {}
    for key in FIELDS:
        value = payload.get(key, "")
        if value is None:
            value = ""
        value = str(value).strip()
        if len(value) > LIMITS[key]:
            raise InventoryError(f"{key} is too long")
        if key in {"purchase_date", "warranty_end"} and value:
            if not _DATE.match(value):
                raise InventoryError(f"{key} must be YYYY-MM-DD")
            date.fromisoformat(value)
        cleaned[key] = value
    return cleaned


def export_csv(records: list[dict], *, privacy: bool) -> str:
    buffer = io.StringIO()
    writer = csv.DictWriter(buffer, fieldnames=EXPORT_COLUMNS, lineterminator="\n")
    writer.writeheader()
    for record in records:
        row = {column: record.get(column, "") or "" for column in EXPORT_COLUMNS}
        if privacy:
            for column in EXPORT_COLUMNS:
                if not row[column]:
                    continue
                if column == "serial_number":
                    row[column] = "••••••"
                else:
                    row[column] = mask_text(str(row[column]))
        writer.writerow({column: _csv_safe(row[column]) for column in EXPORT_COLUMNS})
    return buffer.getvalue()


def import_csv(text: str, devices: list[dict], aliases: dict[str, str] | None = None) -> dict:
    if len(text.encode("utf-8")) > 1_000_000:
        raise InventoryError("CSV is larger than 1 MB")
    reader = csv.DictReader(io.StringIO(text.lstrip("\ufeff")))
    if not reader.fieldnames:
        raise InventoryError("CSV has no header row")
    header = {_normal_header(name): name for name in reader.fieldnames if name}
    by_id = {device["node_id"]: device for device in devices}
    for alias, target in (aliases or {}).items():
        if target in by_id and alias not in by_id:
            by_id[alias] = by_id[target]
    by_name: dict[str, list[dict]] = {}
    for device in devices:
        by_name.setdefault(device["name"].casefold(), []).append(device)
    updated = []
    unmatched = []
    errors = []
    for index, raw in enumerate(reader, start=2):
        mapped = {}
        for key, original in header.items():
            canonical = _ALIASES.get(key)
            if canonical:
                mapped[canonical] = (raw.get(original) or "").strip()
        node_id = _unescape(mapped.get("node_id", ""))
        name = _unescape(mapped.get("name", ""))
        device = by_id.get(node_id) if node_id else None
        if device is None and name:
            matches = by_name.get(name.casefold(), [])
            if len(matches) == 1:
                device = matches[0]
            elif len(matches) > 1:
                errors.append(f"Row {index}: more than one device is named {name}")
                continue
        if device is None:
            unmatched.append(name or node_id or f"row {index}")
            continue
        # Missing columns are left untouched. A blank cell clears that field.
        payload = {field: _unescape(mapped[field]) for field in FIELDS if field in mapped}
        try:
            clean_manual({field: payload.get(field, "") for field in FIELDS})
            updated.append({"node_id": device["node_id"], "fields": payload})
        except InventoryError as exc:
            errors.append(f"Row {index}: {exc}")
    return {"updated": updated, "unmatched": unmatched, "errors": errors}


def _normal_header(name: str) -> str:
    return re.sub(r"[^a-z0-9]+", "_", name.strip().lower()).strip("_")


def _csv_safe(value: object) -> str:
    text = "" if value is None else str(value)
    if text.startswith(("=", "+", "-", "@", "\t", "\r")):
        return "'" + text
    return text


def _unescape(value: str) -> str:
    if value.startswith("'") and len(value) > 1 and value[1] in "=+-@":
        return value[1:]
    return value
