"""Compact trigger, action and guard facts for loop detection.

Templates are scanned as text. They are never rendered. The facts stored
here are enough to tell a turn_off action from a ``to: on`` trigger, and
to show mode, conditions and delays next to a cycle. Full configs are not
kept.
"""

from __future__ import annotations

from .parser import is_entity_id

_TRIGGER_KEYS = ("triggers", "trigger")
_ACTION_KEYS = ("actions", "action", "sequence")
_CONDITION_KEYS = ("conditions", "condition")
_TIME_KINDS = frozenset(
    {
        "time",
        "time_pattern",
        "sun",
        "calendar",
        "homeassistant",
        "mqtt",
        "webhook",
        "conversation",
        "geo_location",
        "zone",
        "tag",
        "persistent_notification",
    }
)
_ON_SERVICES = frozenset(
    {
        "turn_on",
        "enable",
        "open_cover",
        "open",
        "unlock",
        "press",
    }
)
_OFF_SERVICES = frozenset(
    {
        "turn_off",
        "disable",
        "close_cover",
        "close",
        "lock",
    }
)
_TOGGLE_SERVICES = frozenset({"toggle"})
_SET_SERVICES = frozenset(
    {
        "set_value",
        "select_option",
        "select_first",
        "select_last",
        "select_next",
        "select_previous",
        "set_temperature",
        "set_humidity",
        "set_percentage",
        "set_cover_position",
        "increment",
        "decrement",
        "reset",
    }
)
_CALL_AUTOMATION = frozenset({"trigger", "turn_on"})
_SKIP_SCRIPT = frozenset({"turn_on", "turn_off", "toggle", "reload"})


def extract_logic(config: object, *, kind: str) -> dict:
    """Return the loop-detection profile for an automation, script or scene."""
    if not isinstance(config, dict):
        return _empty(kind)
    if kind == "scene":
        return {
            "kind": "scene",
            "mode": "",
            "max": None,
            "triggers": [],
            "writes": _scene_writes(config),
            "calls": [],
            "fires": [],
            "conditions": False,
            "condition_entities": [],
            "delay": False,
            "wait": False,
            "trigger_for": False,
        }
    triggers = _triggers(config) if kind == "automation" else []
    writes: list[dict] = []
    calls: list[str] = []
    fires: list[str] = []
    flags = {"delay": False, "wait": False, "conditions": False, "condition_entities": []}
    if kind == "automation":
        flags["conditions"] = _has_conditions(config.get("conditions") or config.get("condition"))
        flags["condition_entities"] = _condition_entities(config.get("conditions") or config.get("condition"))
        _walk_actions(config.get("actions") or config.get("action") or config.get("sequence"), writes, calls, fires, flags)
    else:
        _walk_actions(config.get("sequence") or config.get("actions") or config.get("action"), writes, calls, fires, flags)
    mode = config.get("mode")
    return {
        "kind": kind,
        "mode": str(mode).strip().lower() if isinstance(mode, str) and mode.strip() else ("single" if kind == "automation" else "single"),
        "max": config.get("max") if isinstance(config.get("max"), int) else None,
        "triggers": triggers,
        "writes": _dedupe_writes(writes),
        "calls": _unique(calls),
        "fires": _unique(fires),
        "conditions": bool(flags["conditions"]),
        "condition_entities": _unique(flags["condition_entities"]),
        "delay": bool(flags["delay"]),
        "wait": bool(flags["wait"]),
        "trigger_for": any(item.get("for") for item in triggers),
    }


def write_can_satisfy(write: dict, trigger: dict) -> bool:
    """True when this write could fire this trigger.

    A ``turn_off`` does not satisfy ``to: on``. A toggle or an unknown
    service might. A time trigger is never satisfied by a write.
    """
    kind = trigger.get("kind") or ""
    if kind in _TIME_KINDS or kind == "event":
        return False
    entity_id = (write.get("entity_id") or "").lower()
    watched = {item.lower() for item in trigger.get("entity_ids") or [] if isinstance(item, str)}
    if not entity_id or entity_id not in watched:
        return False
    if kind in {"template", "numeric_state", "device", "state"} or not kind:
        if kind != "state" and kind:
            return True
        return _state_trigger_matches(write, trigger)
    return True


def _state_trigger_matches(write: dict, trigger: dict) -> bool:
    produced = _produced_states(write)
    to_state = _norm_state(trigger.get("to"))
    from_state = _norm_state(trigger.get("from"))
    if produced is None:
        return True
    if to_state and from_state:
        return to_state in produced and from_state != to_state
    if to_state:
        return to_state in produced
    if from_state:
        return any(state != from_state for state in produced)
    return True


def _produced_states(write: dict) -> set[str] | None:
    polarity = write.get("polarity") or "unknown"
    if polarity == "on":
        return {"on"}
    if polarity == "off":
        return {"off"}
    if polarity == "toggle":
        return {"on", "off"}
    if polarity == "set":
        state = _norm_state(write.get("state"))
        return {state} if state else None
    return None


def _empty(kind: str) -> dict:
    return {
        "kind": kind,
        "mode": "single" if kind in {"automation", "script"} else "",
        "max": None,
        "triggers": [],
        "writes": [],
        "calls": [],
        "fires": [],
        "conditions": False,
        "condition_entities": [],
        "delay": False,
        "wait": False,
        "trigger_for": False,
    }


def _triggers(config: dict) -> list[dict]:
    raw = None
    for key in _TRIGGER_KEYS:
        if key in config:
            raw = config.get(key)
            break
    items = raw if isinstance(raw, list) else [raw] if isinstance(raw, dict) else []
    found = []
    for item in items:
        parsed = _parse_trigger(item)
        if parsed:
            found.append(parsed)
    return found


def _parse_trigger(item: object) -> dict | None:
    if not isinstance(item, dict):
        return None
    kind = item.get("trigger") or item.get("platform") or ""
    kind = str(kind).strip().lower() if kind else ""
    entity_ids = _entity_ids(item.get("entity_id"))
    if not entity_ids:
        entity_ids = _entity_ids(item.get("entity"))
    event_type = item.get("event_type") or item.get("event")
    event_type = str(event_type).strip() if isinstance(event_type, str) else ""
    if not kind:
        if event_type:
            kind = "event"
        elif entity_ids and ("to" in item or "from" in item):
            kind = "state"
        elif item.get("value_template") or item.get("template"):
            kind = "template"
        elif item.get("at"):
            kind = "time"
    trigger = {
        "kind": kind or "other",
        "entity_ids": entity_ids,
        "event_type": event_type,
        "to": _plain(item.get("to")),
        "from": _plain(item.get("from")),
        "for": bool(item.get("for")),
    }
    if kind == "template":
        text = item.get("value_template") or item.get("template") or ""
        if isinstance(text, str):
            trigger["entity_ids"] = _unique(entity_ids + _quoted_entities(text))
    if kind == "numeric_state":
        trigger["entity_ids"] = entity_ids
    if kind == "device" and item.get("entity_id"):
        trigger["entity_ids"] = entity_ids
    return trigger


def _walk_actions(node: object, writes: list, calls: list, fires: list, flags: dict) -> None:
    if isinstance(node, list):
        for item in node:
            _walk_actions(item, writes, calls, fires, flags)
        return
    if not isinstance(node, dict):
        return
    if node.get("delay") is not None:
        flags["delay"] = True
    if node.get("wait_template") is not None or node.get("wait_for_trigger") is not None:
        flags["wait"] = True
    if _is_condition_step(node):
        flags["conditions"] = True
        flags["condition_entities"].extend(_condition_entities(node))
        return
    event_type = node.get("event")
    if isinstance(event_type, str) and event_type.strip() and "trigger" not in node:
        fires.append(event_type.strip())
    service = _service_name(node)
    if service:
        _apply_service(service, node, writes, calls)
    for key in ("sequence", "then", "else", "default", "parallel", "actions"):
        if key in node:
            _walk_actions(node.get(key), writes, calls, fires, flags)
    if "action" in node and not isinstance(node.get("action"), str):
        _walk_actions(node.get("action"), writes, calls, fires, flags)
    if isinstance(node.get("choose"), list):
        for choice in node["choose"]:
            if isinstance(choice, dict):
                if choice.get("conditions") or choice.get("condition"):
                    flags["conditions"] = True
                    flags["condition_entities"].extend(
                        _condition_entities(choice.get("conditions") or choice.get("condition"))
                    )
                _walk_actions(choice.get("sequence"), writes, calls, fires, flags)
    repeat = node.get("repeat")
    if isinstance(repeat, dict):
        _walk_actions(repeat.get("sequence"), writes, calls, fires, flags)
    if isinstance(node.get("if"), list):
        flags["conditions"] = True
        flags["condition_entities"].extend(_condition_entities(node.get("if")))
    if node.get("use_blueprint") and isinstance(node.get("use_blueprint"), dict):
        _blueprint_inputs(node["use_blueprint"].get("input"), writes)


def _apply_service(service: str, node: dict, writes: list, calls: list) -> None:
    service = service.strip().lower()
    if "{{" in service or "{%" in service:
        for entity_id in _quoted_entities(service):
            domain = entity_id.split(".", 1)[0]
            if domain in {"script", "automation"}:
                calls.append(entity_id)
            else:
                writes.append(_write(entity_id, service, "unknown"))
        return
    if not service or "." not in service:
        # Bare script object ids are not services. ``script.foo`` is.
        if is_entity_id(service) and service.startswith("script."):
            calls.append(service)
        return
    domain, name = service.split(".", 1)
    targets = _action_targets(node)
    if domain == "script":
        if name not in _SKIP_SCRIPT:
            calls.append(f"script.{name}")
            return
        for entity_id in targets:
            if entity_id.startswith("script."):
                calls.append(entity_id)
        return
    if domain == "automation" and name in _CALL_AUTOMATION:
        for entity_id in targets:
            if entity_id.startswith("automation."):
                calls.append(entity_id)
        return
    if domain == "scene" and name in {"turn_on", "apply"}:
        for entity_id in targets:
            writes.append(_write(entity_id, service, "scene"))
        return
    polarity, state = _service_polarity(domain, name, node)
    if not targets and domain not in {"notify", "tts", "persistent_notification", "logbook", "system_log"}:
        return
    for entity_id in targets:
        writes.append(_write(entity_id, service, polarity, state))


def _service_polarity(domain: str, name: str, node: dict) -> tuple[str, str | None]:
    if name in _ON_SERVICES:
        return "on", "on"
    if name in _OFF_SERVICES:
        return "off", "off"
    if name in _TOGGLE_SERVICES:
        return "toggle", None
    if name in _SET_SERVICES:
        data = node.get("data") if isinstance(node.get("data"), dict) else {}
        state = _plain(data.get("value") or data.get("option") or node.get("value") or node.get("option"))
        return "set", state
    if domain == "homeassistant" and name in {"turn_on", "turn_off", "toggle"}:
        return {"turn_on": "on", "turn_off": "off", "toggle": "toggle"}[name], None
    return "unknown", None


def _scene_writes(config: dict) -> list[dict]:
    entities = config.get("entities")
    writes = []
    if isinstance(entities, dict):
        for entity_id, spec in entities.items():
            if not isinstance(entity_id, str) or not is_entity_id(entity_id):
                continue
            state = None
            if isinstance(spec, str):
                state = spec
            elif isinstance(spec, dict):
                state = spec.get("state")
            polarity = "unknown"
            norm = _norm_state(state)
            if norm in {"on", "off"}:
                polarity = norm
            elif norm:
                polarity = "set"
            writes.append(_write(entity_id.lower(), "scene.turn_on", polarity, norm))
    return writes


def _blueprint_inputs(inputs: object, writes: list) -> None:
    if isinstance(inputs, dict):
        for value in inputs.values():
            _blueprint_inputs(value, writes)
        return
    if isinstance(inputs, list):
        for item in inputs:
            _blueprint_inputs(item, writes)
        return
    if isinstance(inputs, str):
        for entity_id in _split_ids(inputs):
            writes.append(_write(entity_id, "blueprint", "unknown"))


def _action_targets(node: dict) -> list[str]:
    found: list[str] = []
    target = node.get("target")
    if isinstance(target, dict):
        found.extend(_entity_ids(target.get("entity_id")))
    found.extend(_entity_ids(node.get("entity_id")))
    data = node.get("data")
    if isinstance(data, dict):
        found.extend(_entity_ids(data.get("entity_id")))
    return _unique(found)


def _service_name(node: dict) -> str:
    for key in ("action", "service", "perform_action", "service_template"):
        value = node.get(key)
        if isinstance(value, str) and value.strip():
            return value.strip()
    return ""


def _has_conditions(value: object) -> bool:
    if isinstance(value, list):
        return any(_has_conditions(item) or isinstance(item, dict) for item in value)
    if isinstance(value, dict):
        return True
    if isinstance(value, str):
        return bool(value.strip())
    return False


def _condition_entities(value: object) -> list[str]:
    found: list[str] = []
    if isinstance(value, list):
        for item in value:
            found.extend(_condition_entities(item))
        return _unique(found)
    if not isinstance(value, dict):
        return found
    found.extend(_entity_ids(value.get("entity_id")))
    found.extend(_entity_ids(value.get("entity")))
    for key in ("conditions", "condition"):
        if key in value and not isinstance(value.get(key), str):
            found.extend(_condition_entities(value.get(key)))
    text = value.get("value_template") or value.get("template")
    if isinstance(text, str):
        found.extend(_quoted_entities(text))
    return _unique(found)


def _is_condition_step(node: dict) -> bool:
    value = node.get("condition")
    return isinstance(value, str) and bool(value.strip())


def _write(entity_id: str, service: str, polarity: str, state: str | None = None) -> dict:
    return {
        "entity_id": entity_id.strip().lower(),
        "service": service,
        "polarity": polarity,
        "state": state,
    }


def _dedupe_writes(writes: list[dict]) -> list[dict]:
    seen = set()
    found = []
    for item in writes:
        key = (item.get("entity_id"), item.get("service"), item.get("polarity"), item.get("state"))
        if key in seen or not item.get("entity_id"):
            continue
        seen.add(key)
        found.append(item)
    return found


def _entity_ids(value: object) -> list[str]:
    if isinstance(value, str):
        return _split_ids(value)
    if isinstance(value, list):
        found = []
        for item in value:
            found.extend(_entity_ids(item))
        return _unique(found)
    return []


def _split_ids(value: str) -> list[str]:
    parts = [part.strip().lower() for part in value.split(",")]
    return [part for part in parts if is_entity_id(part)]


def _quoted_entities(text: str) -> list[str]:
    found = []
    for quote in ("'", '"'):
        start = 0
        while True:
            left = text.find(quote, start)
            if left < 0:
                break
            right = text.find(quote, left + 1)
            if right < 0:
                break
            body = text[left + 1 : right].strip().lower()
            if is_entity_id(body):
                found.append(body)
            start = right + 1
    return _unique(found)


def _plain(value: object) -> str | None:
    if value is None or isinstance(value, (dict, list)):
        return None
    text = str(value).strip()
    if not text or "{{" in text or "{%" in text:
        return None
    return text


def _norm_state(value: object) -> str | None:
    text = _plain(value)
    return text.lower() if text else None


def _unique(items: list[str]) -> list[str]:
    found = []
    seen = set()
    for item in items:
        if not item or item in seen:
            continue
        seen.add(item)
        found.append(item)
    return found
