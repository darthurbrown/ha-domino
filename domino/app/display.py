"""Display helpers shared by inventory, reports, and the web API.

Manufacturer and model are joined without repeating a brand that is already
the start of the model. Service and software records stay distinct from
physical hardware so warranty lists stay about things on the wall.
Names are decoded and lowercase integration slugs are given a readable title.
"""

from __future__ import annotations

import html
import re
from datetime import datetime, timezone
from zoneinfo import ZoneInfo, ZoneInfoNotFoundError

SERVICE_MODELS = frozenset(
    {
        "home assistant core",
        "home assistant supervisor",
        "home assistant host",
        "home assistant operating system",
        "home assistant os",
        "homekit bridge",
        "hass bridge",
    }
)
SERVICE_MANUFACTURERS = frozenset({"home assistant"})
SERVICE_DOMAINS = frozenset(
    {
        "hassio",
        "homeassistant",
        "backup",
        "hardware",
        "analytics",
        "sun",
        "met",
        "shopping_list",
        "radio_browser",
        "google_translate",
        "homekit",
    }
)

_SLUG = re.compile(r"^[a-z0-9]+(?:_[a-z0-9]+)*$")
_ISO_TIMESTAMP = re.compile(
    r"^\d{4}-\d{2}-\d{2}[T ]\d{2}:\d{2}(?::\d{2}(?:\.\d+)?)?(?:Z|[+-]\d{2}:?\d{2})?$"
)
_INTEGRATION_TITLES = {
    "smartthings": "SmartThings",
    "mqtt": "MQTT",
    "esphome": "ESPHome",
    "zwave_js": "Z-Wave JS",
    "zha": "ZHA",
    "homekit": "HomeKit",
    "homekit_controller": "HomeKit Controller",
    "hassio": "Home Assistant Supervisor",
    "homeassistant": "Home Assistant",
    "mobile_app": "Mobile App",
    "utility_meter": "Utility Meter",
    "google_translate": "Google Translate",
    "radio_browser": "Radio Browser",
    "shopping_list": "Shopping List",
    "ibeacon": "iBeacon",
    "upnp": "UPnP",
    "dlna_dmr": "DLNA DMR",
    "dlna_dms": "DLNA DMS",
    "ipp": "IPP",
    "usb": "USB",
    "nmap_tracker": "Nmap Tracker",
    "local_ip": "Local IP",
    "dhcp": "DHCP",
    "ssdp": "SSDP",
    "zeroconf": "Zero-configuration networking",
    "cast": "Google Cast",
    "hue": "Philips Hue",
    "nest": "Nest",
    "tuya": "Tuya",
    "zwave": "Z-Wave",
    "mcp": "MCP",
    "tts": "TTS",
    "stt": "STT",
}
_ACRONYMS = frozenset(
    {
        "mqtt",
        "usb",
        "ip",
        "hdmi",
        "zwave",
        "zha",
        "os",
        "api",
        "http",
        "https",
        "dns",
        "dhcp",
        "ssdp",
        "upnp",
        "dlna",
        "ipp",
        "led",
        "tv",
        "ups",
        "nfc",
        "ble",
        "gps",
        "cpu",
        "ram",
        "ssd",
        "hdd",
        "vpn",
        "lan",
        "wan",
        "poe",
        "rgb",
        "ir",
        "rf",
        "mcp",
        "tts",
        "stt",
        "url",
        "json",
        "yaml",
        "csv",
        "uuid",
        "rest",
        "ui",
        "id",
    }
)

_STATE_TICK = re.compile(r"state changed from (.+) to (.+)$")
_NUMERIC_STATE = re.compile(r"^[+-]?(?:\d+(?:\.\d*)?|\.\d+)(?:[eE][+-]?\d+)?%?$")
_TICK_KINDS = frozenset({"entity", "helper", ""})
_TICK_DOMAINS = frozenset({"sensor", "number", "input_number", "counter"})
_RENAME_MARK = " is now called "


def decode_text(value: object) -> str:
    """Turn HTML entities in stored names back into the characters they stand for."""
    text = "" if value is None else str(value)
    if not text or "&" not in text:
        return text
    decoded = html.unescape(text)
    if "&" in decoded and decoded != text:
        decoded = html.unescape(decoded)
    return decoded


def names_equivalent(left: object, right: object) -> bool:
    """True when two stored names are the same after HTML-entity decoding."""
    return decode_text(left or "").strip() == decode_text(right or "").strip()


def is_self_identical_rename(summary: object) -> bool:
    """True for rename summaries whose two names match after decoding."""
    text = decode_text(summary).strip()
    if _RENAME_MARK not in text:
        return False
    before, after = text.split(_RENAME_MARK, 1)
    return names_equivalent(before, after)


def format_integration_name(name: object, domain: object = "") -> str:
    """Show a readable integration title when Home Assistant only stored a slug."""
    raw = decode_text(name).strip()
    slug = decode_text(domain).strip()
    candidate = raw or slug
    if not candidate:
        return ""
    key = candidate.casefold()
    titled = _INTEGRATION_TITLES.get(key)
    if titled and (
        _looks_like_slug(candidate)
        or candidate.casefold() == slug.casefold()
        or not raw
        or candidate.casefold() == titled.casefold()
    ):
        return titled
    if slug:
        slug_key = slug.casefold()
        slug_title = _INTEGRATION_TITLES.get(slug_key)
        if slug_title and candidate.casefold() in {slug_key, slug_title.casefold()}:
            return slug_title
    if _looks_like_slug(candidate):
        return _title_slug(candidate)
    if key in _ACRONYMS and candidate.isalpha():
        return candidate.upper()
    return candidate


def present_name(kind: object, name: object, domain: object = "") -> str:
    """Decode a stored name and format integration slugs."""
    text = decode_text(name)
    if str(kind or "") in {"integration", "config_entry"}:
        return format_integration_name(text, domain)
    return text


def format_integration_list(value: object) -> str:
    """Format each comma-separated integration name in a joined list."""
    text = decode_text(value).strip()
    if not text:
        return ""
    parts = [format_integration_name(part.strip()) for part in text.split(",")]
    return ", ".join(part for part in parts if part)


def looks_like_iso_timestamp(value: object) -> bool:
    text = str(value or "").strip()
    return bool(text and _ISO_TIMESTAMP.match(text))


def format_state_value(value: object, *, tz_name: str = "") -> str:
    """Format an ISO-8601 state so unused-item rows stay compact."""
    text = str(value or "").strip()
    if not looks_like_iso_timestamp(text):
        return text
    parsed = _parse_iso(text)
    if parsed is None:
        return text
    zone = _zone(tz_name)
    local = parsed.astimezone(zone) if zone is not None else parsed.astimezone()
    hour = local.strftime("%I").lstrip("0") or "12"
    return f"{local.strftime('%b')} {local.day}, {hour}:{local.strftime('%M')} {local.strftime('%p')}"


def device_count_label(count: object) -> str:
    n = int(count or 0)
    return "1 device" if n == 1 else f"{n} devices"


def area_heading(name: object, count: object) -> str:
    label = decode_text(name).strip() or "Unassigned"
    return f"{label} · {device_count_label(count)}"


def is_disabled_record(node: dict | None) -> bool:
    if not node:
        return False
    attrs = node.get("attrs") or {}
    if attrs.get("disabled_by") or node.get("disabled_by"):
        return True
    if (node.get("state_summary") or node.get("state") or "") == "disabled":
        return True
    return bool(node.get("disabled"))


def manufacturer_model(manufacturer: object, model: object) -> str:
    """Join manufacturer and model, dropping a repeated brand prefix."""
    brand = decode_text(manufacturer).strip()
    product = decode_text(model).strip()
    if brand and product and product.casefold().startswith(brand.casefold()):
        return product
    return " ".join(bit for bit in (brand, product) if bit)


def is_homekit_bridge(
    attrs: dict | None,
    *,
    name: str = "",
    integration: str = "",
    domain: str = "",
) -> bool:
    """True for virtual bridges created by Home Assistant's homekit integration."""
    attrs = attrs or {}
    identifiers = attrs.get("identifiers") or []
    identifier_domains = []
    for pair in identifiers:
        if isinstance(pair, (list, tuple)) and pair:
            identifier_domains.append(str(pair[0]).strip().casefold())
    domain_key = str(domain or attrs.get("domain") or "").strip().casefold()
    integration_key = format_integration_name(integration).casefold() if integration else ""
    if (domain_key == "homekit_controller" or "homekit_controller" in identifier_domains) and (
        domain_key != "homekit" and "homekit" not in identifier_domains
    ):
        return False
    if domain_key == "homekit" or "homekit" in identifier_domains:
        return True
    if integration_key == "homekit":
        return True
    label = decode_text(name).strip().casefold()
    model = str(attrs.get("model") or "").strip().casefold()
    manufacturer = str(attrs.get("manufacturer") or "").strip().casefold()
    if label.startswith("hass bridge") or model in {"homekit bridge", "hass bridge"}:
        return True
    return manufacturer == "home assistant" and "bridge" in model and "homekit" in (integration_key or domain_key or label)


def is_service_device(
    attrs: dict | None,
    *,
    name: str = "",
    integration: str = "",
    domain: str = "",
) -> bool:
    """True for HA services, Supervisor add-ons, HomeKit bridges, and other virtual records."""
    attrs = attrs or {}
    if is_homekit_bridge(attrs, name=name, integration=integration, domain=domain):
        return True
    entry_type = str(attrs.get("entry_type") or "").strip().lower()
    if entry_type == "service":
        return True
    manufacturer = str(attrs.get("manufacturer") or "").strip().casefold()
    model = str(attrs.get("model") or "").strip().casefold()
    if model in SERVICE_MODELS:
        return True
    if manufacturer in SERVICE_MANUFACTURERS and (
        model.startswith("home assistant") or "supervisor" in model or model in {"core", "host", "os"}
    ):
        return True
    hay = " ".join(
        [
            name or "",
            integration or "",
            domain or "",
            manufacturer,
            model,
            str(attrs.get("sw_version") or ""),
        ]
    ).casefold()
    if any(token in hay for token in ("supervisor add-on", "hassio", "home assistant supervisor")):
        return True
    identifiers = attrs.get("identifiers") or []
    for pair in identifiers:
        if isinstance(pair, (list, tuple)) and pair:
            if str(pair[0]).strip().casefold() in SERVICE_DOMAINS:
                return True
    config_ids = attrs.get("config_entry_ids") or []
    if any(str(item).startswith("hassio") for item in config_ids):
        return True
    return False


def member_rank(node: dict | None) -> tuple[int, int, int]:
    """Lower is better: present and enabled members win."""
    if not node:
        return (1, 1, 1)
    attrs = node.get("attrs") or {}
    present = 0 if node.get("present", True) else 1
    disabled = 1 if is_disabled_record(node) or attrs.get("disabled_by") else 0
    available = 0 if (node.get("state_summary") or "") in {"", "available", "on", "idle"} else 1
    return (present, disabled, available)


def preferred_member(nodes: list[dict]) -> dict | None:
    ranked = [node for node in nodes if node]
    if not ranked:
        return None
    ranked.sort(key=member_rank)
    return ranked[0]


def _looks_like_slug(value: str) -> bool:
    return bool(value) and _SLUG.match(value) is not None


def _title_slug(value: str) -> str:
    bits = []
    for part in value.split("_"):
        if not part:
            continue
        if part in _ACRONYMS:
            bits.append(part.upper())
        else:
            bits.append(part[:1].upper() + part[1:])
    return " ".join(bits) or value


def _parse_iso(value: str) -> datetime | None:
    text = value.strip()
    if text.endswith("Z"):
        text = text[:-1] + "+00:00"
    if " " in text and "T" not in text:
        text = text.replace(" ", "T", 1)
    try:
        parsed = datetime.fromisoformat(text)
    except ValueError:
        return None
    if parsed.tzinfo is None:
        parsed = parsed.replace(tzinfo=timezone.utc)
    return parsed


def _zone(tz_name: str):
    name = (tz_name or "").strip()
    if not name:
        return None
    try:
        return ZoneInfo(name)
    except (ZoneInfoNotFoundError, ValueError):
        return None


def is_numeric_state_value(value: object) -> bool:
    text = str(value or "").strip()
    return bool(text and _NUMERIC_STATE.match(text))


def is_routine_sensor_tick(
    *,
    change_type: object,
    summary: object,
    node_kind: object = "",
    node_id: object = "",
    domain: object = "",
) -> bool:
    """True for a live numeric sensor (or numeric helper) state tick."""
    if str(change_type or "") != "updated":
        return False
    match = _STATE_TICK.search(str(summary or ""))
    if not match:
        return False
    before, after = match.group(1).strip(), match.group(2).strip()
    if not (is_numeric_state_value(before) and is_numeric_state_value(after)):
        return False
    kind = str(node_kind or "").strip()
    if kind not in _TICK_KINDS:
        return False
    entity_id = str(node_id or "").split(":", 1)[-1]
    entity_domain = str(domain or "").strip() or (entity_id.split(".", 1)[0] if "." in entity_id else "")
    if entity_domain and entity_domain not in _TICK_DOMAINS:
        return kind in {"entity", "helper"}
    return True
