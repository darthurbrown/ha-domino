"""Mask IP addresses, MAC addresses and serial numbers for sharing.

The database keeps the real values. Masking happens when a response or an
export is built, and only while privacy / share mode is on.

The same address always becomes the same stand-in, so a masked entity id
still matches the masked end of a graph edge. A stand-in is not itself an
IP or MAC, so masking twice does not change it.
"""

from __future__ import annotations

import hashlib
import re
from datetime import date

# Digit and hex boundaries, not word boundaries: "_" is a word character, and
# device names often look like tasmota_192.0.2.20 or esp32_aabbccddeeff.
_IPV4 = re.compile(r"(?<!\d)(?:\d{1,3}\.){3}\d{1,3}(?!\d)")
_MAC_COLON = re.compile(r"(?<![0-9A-Fa-f])[0-9A-Fa-f]{2}(?::[0-9A-Fa-f]{2}){5}(?![0-9A-Fa-f])")
_MAC_DASH = re.compile(r"(?<![0-9A-Fa-f])[0-9A-Fa-f]{2}(?:-[0-9A-Fa-f]{2}){5}(?![0-9A-Fa-f])")
_MAC_DOT = re.compile(r"(?<![0-9A-Fa-f])[0-9A-Fa-f]{2}(?:\.[0-9A-Fa-f]{2}){5}(?![0-9A-Fa-f])")
_MAC_BARE = re.compile(r"(?<![0-9A-Fa-f])[0-9A-Fa-f]{12}(?![0-9A-Fa-f])")
# Last 6 hex digits of a MAC, as Home Assistant writes them into an entity id
# after an underscore: sensor.shelly_c3da01_power.
_MAC_SUFFIX_UNDERSCORE = re.compile(r"(?<=_)[0-9A-Fa-f]{6}(?![0-9A-Fa-f])")
# The same tail after a hyphen, except a short product mark that contains a
# digit (Hunter M2-b7060e). A model code with no separator (03A52B) is only
# 6 hex digits, so none of these patterns match it.
_MAC_SUFFIX_HYPHEN = re.compile(r"(?<=-)[0-9A-Fa-f]{6}(?![0-9A-Fa-f])")
_DYNAMIC_PREFIX = "dynamic:"

SENSITIVE_KEYS = frozenset(
    {
        "serial_number",
        "serial",
        "mac",
        "macs",
        "ip_address",
        "ip",
    }
)

_DROPPED_KEYS = frozenset(
    {
        "configuration_url",
        "access_token",
        "latitude",
        "longitude",
        "gps_accuracy",
        "entity_picture",
        "token",
        "password",
        "api_key",
        "elevation",
        "location_name",
    }
)


def mask_text(value: str) -> str:
    """Replace IP and MAC patterns with a stable stand-in.

    Colon, dash, dot and bare forms of one MAC share a stand-in. A 6-hex
    fragment after ``_`` has its own stand-in, and so does one after ``-``
    unless it is a product code such as ``M2-b7060e``. A bare 6-hex model
    code such as ``03A52B`` is left as written. Twelve hex digits immediately
    after ``dynamic:`` are a graph id, not a MAC. Full addresses are replaced
    before fragments, so a 12-hex MAC is not split in half.
    """
    if not value:
        return value
    masked = _MAC_COLON.sub(lambda match: _mac_token(match.group(0)), value)
    masked = _MAC_DASH.sub(lambda match: _mac_token(match.group(0)), masked)
    masked = _MAC_DOT.sub(lambda match: _mac_token(match.group(0)), masked)
    masked = _MAC_BARE.sub(_mask_bare, masked)
    masked = _MAC_SUFFIX_UNDERSCORE.sub(lambda match: _suffix_token(match.group(0)), masked)
    masked = _MAC_SUFFIX_HYPHEN.sub(_mask_hyphen_suffix, masked)
    return _IPV4.sub(lambda match: _ip_token(match.group(0)), masked)


def _mask_bare(match: re.Match[str]) -> str:
    start = match.start()
    prefix = _DYNAMIC_PREFIX
    if start >= len(prefix) and match.string[start - len(prefix) : start] == prefix:
        before = start - len(prefix) - 1
        if before < 0 or not match.string[before].isalnum():
            return match.group(0)
    return _mac_token(match.group(0))


def _mask_hyphen_suffix(match: re.Match[str]) -> str:
    hyphen = match.start() - 1
    index = hyphen - 1
    while index >= 0 and match.string[index].isalnum():
        index -= 1
    prefix = match.string[index + 1 : hyphen]
    if 1 <= len(prefix) <= 4 and prefix[0].isalpha() and any(char.isdigit() for char in prefix):
        return match.group(0)
    return _suffix_token(match.group(0))


def _token(kind: str, normalized: str, prefix: str, length: int) -> str:
    digest = hashlib.sha256(f"{kind}:{normalized}".encode()).hexdigest()
    return prefix + digest[:length]


def _mac_token(text: str) -> str:
    hexes = re.sub(r"[^0-9A-Fa-f]", "", text).lower()
    # ``a`` is a hex digit, so the stand-in is 13 hex digits and not a new MAC.
    return _token("mac", hexes, "a", 12)


def _suffix_token(text: str) -> str:
    # ``f`` is a hex digit, so a fragment stand-in is 9 hex digits, not 6.
    return _token("mac6", text.lower(), "f", 8)


def _ip_token(text: str) -> str:
    parts = text.split(".")
    try:
        normalized = ".".join(str(int(part)) for part in parts)
    except ValueError:
        normalized = text
    return _token("ip", normalized, "ip", 8)


def mask_value(key: str, value: object, *, privacy: bool) -> object:
    if isinstance(value, dict):
        return {k: mask_value(str(k), v, privacy=privacy) for k, v in value.items()}
    if isinstance(value, list):
        return [mask_value(key, item, privacy=privacy) for item in value]
    if not privacy:
        return value
    if key in SENSITIVE_KEYS:
        if value in (None, ""):
            return value
        if key in {"serial_number", "serial"}:
            return "••••••"
        if isinstance(value, str):
            return mask_text(value)
        return mask_text(str(value))
    if isinstance(value, str):
        return mask_text(value)
    return value


def scrub_stored(attrs: dict) -> dict:
    """Drop values that should never be written, even with privacy mode off."""
    clean: dict = {}
    for key, value in attrs.items():
        if key.lower() in _DROPPED_KEYS:
            continue
        if isinstance(value, str) and (
            "access_token=" in value or "token=" in value or "@" in value and " " not in value
        ):
            # Notes are not passed through here. This is for registry attributes.
            if key in {"notes"}:
                clean[key] = value
            else:
                continue
        else:
            clean[key] = value
    return clean


def add_months(day: date, months: int) -> date:
    month_index = day.month - 1 + months
    year = day.year + month_index // 12
    month = month_index % 12 + 1
    last = _month_length(year, month)
    return date(year, month, min(day.day, last))


def warranty_state(warranty_end: str | None, today: date | None = None) -> str:
    """Return '', ok, soon (within 6 months), expired, or invalid."""
    if not warranty_end:
        return ""
    try:
        end = date.fromisoformat(warranty_end[:10])
    except ValueError:
        return "invalid"
    current = today or date.today()
    if end < current:
        return "expired"
    if end <= add_months(current, 6):
        return "soon"
    return "ok"


def _month_length(year: int, month: int) -> int:
    if month == 2:
        leap = year % 4 == 0 and (year % 100 != 0 or year % 400 == 0)
        return 29 if leap else 28
    if month in {4, 6, 9, 11}:
        return 30
    return 31
