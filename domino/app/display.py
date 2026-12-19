"""Display helpers shared by inventory, reports, and the web API.

Manufacturer and model are joined without repeating a brand that is already
the start of the model. Service and software records stay distinct from
physical hardware so warranty lists stay about things on the wall.
"""

from __future__ import annotations

SERVICE_MODELS = frozenset(
    {
        "home assistant core",
        "home assistant supervisor",
        "home assistant host",
        "home assistant operating system",
        "home assistant os",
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
    }
)


def manufacturer_model(manufacturer: object, model: object) -> str:
    """Join manufacturer and model, dropping a repeated brand prefix."""
    brand = str(manufacturer or "").strip()
    product = str(model or "").strip()
    if brand and product and product.casefold().startswith(brand.casefold()):
        return product
    return " ".join(bit for bit in (brand, product) if bit)


def is_service_device(
    attrs: dict | None,
    *,
    name: str = "",
    integration: str = "",
    domain: str = "",
) -> bool:
    """True for HA services, Supervisor add-ons, and other virtual records."""
    attrs = attrs or {}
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
    disabled = 1 if attrs.get("disabled_by") or node.get("state_summary") == "disabled" else 0
    available = 0 if (node.get("state_summary") or "") in {"", "available", "on", "idle"} else 1
    return (present, disabled, available)


def preferred_member(nodes: list[dict]) -> dict | None:
    ranked = [node for node in nodes if node]
    if not ranked:
        return None
    ranked.sort(key=member_rank)
    return ranked[0]
