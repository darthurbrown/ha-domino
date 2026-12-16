"""Find references in automations, scripts, scenes, helpers and dashboards.

Templates are scanned as text. They are never rendered, so a template cannot
read a secret or change Home Assistant while it is being parsed.
"""

from __future__ import annotations

import re
from dataclasses import dataclass

_ENTITY = re.compile(r"^[a-z_][a-z0-9_]*\.[a-z0-9_]+$")
_SLUG = re.compile(r"^[A-Za-z0-9_-]{1,128}$")
_EVENT = re.compile(r"^[A-Za-z_][A-Za-z0-9_]{0,80}$")
_FUNC = re.compile(
    r"\b(states|is_state|is_state_attr|state_attr|has_value|expand|"
    r"device_id|device_entities|device_attr)\s*\(",
    re.IGNORECASE,
)
_DOT = re.compile(r"\bstates\.([a-z_][a-z0-9_]*)\.([a-z0-9_]+)\b", re.IGNORECASE)
_QUOTED = re.compile(r"""(['"])(.*?)\1""", re.DOTALL)
_MD_LINK = re.compile(r"\[[^\]]*\]\(([^)\s]+)\)")
# The entity id runs to the next character that cannot be part of one, so
# tts.google is not taken out of tts.google_translate_en_com.
_MEDIA_TTS = re.compile(
    r"media-source://tts/([a-z_][a-z0-9_]*\.[a-z0-9_]+)(?![a-z0-9_])",
    re.IGNORECASE,
)
_ID_FRAGMENT = re.compile(r"[a-z_][a-z0-9_]*\.[a-z0-9_]*\Z", re.IGNORECASE)
# button-card (and similar) JavaScript templates. The entity id is quoted.
_JS_BLOCK = re.compile(r"\[\[\[(.*?)\]\]\]", re.DOTALL)

_SKIP_SCRIPT_OBJECTS = frozenset({"turn_on", "turn_off", "toggle", "reload"})
_ENTITY_KEYS = frozenset({"entity_id", "entity", "camera_image", "state_image"})
_SKIP_PLAIN = frozenset(
    {
        "alias",
        "description",
        "id",
        "icon",
        "friendly_name",
        "example",
        "mode",
        "title",
        "path",
        "type",
        "platform",
        "trigger",
        "condition",
        "to",
        "from",
        "state",
        "attribute",
        "below",
        "above",
        "for",
        "domain",
        "url",
        "image",
        "name",
        "max",
        "max_exceeded",
        "brightness",
        "brightness_pct",
        "temperature",
        "color_temp",
        "transition",
        "minutes",
        "seconds",
        "hours",
        "unit_of_measurement",
        "device_class",
    }
)
_SKIP_WALK = frozenset({"fields", "alias", "description", "id", "icon", "mode", "max", "max_exceeded"})
_ENTITY_LIST_KEYS = frozenset({"entities", "badges", "entity_id", "group_members"})
_WHERE_BY_KEY = {
    "triggers": "trigger",
    "trigger": "trigger",
    "conditions": "condition",
    "condition": "condition",
    "while": "condition",
    "until": "condition",
    "if": "condition",
    "wait_for_trigger": "trigger",
    "actions": "action",
    "sequence": "action",
    "default": "action",
    "then": "action",
    "else": "action",
    "repeat": "action",
    "cards": "card",
    "card": "card",
    "sections": "card",
    "elements": "card",
    "badges": "card",
    "header": "card",
    # A conditional row or chip still shows its entity. The condition is separate.
    "row": "card",
    "chip": "card",
    "chips": "card",
    "visibility": "condition",
    "tap_action": "tap_action",
    "hold_action": "hold_action",
    "double_tap_action": "double_tap_action",
}
# Dashboard action kinds. The service name lives in perform_action or service, not here.
_ACTION_TYPES = frozenset(
    {
        "perform-action",
        "call-service",
        "navigate",
        "url",
        "more-info",
        "toggle",
        "none",
        "assist",
        "fire-dom-event",
    }
)
_SERVICE_KEYS = frozenset({"action", "service", "service_template", "perform_action"})
_FIRST_ARG_FUNCS = frozenset(
    {"states", "is_state", "is_state_attr", "state_attr", "has_value", "device_id", "device_attr"}
)


@dataclass(frozen=True)
class Ref:
    dst_kind: str
    dst: str
    rel: str
    where_found: str
    confidence: str
    detail: str = ""


def is_entity_id(value: str) -> bool:
    return bool(_ENTITY.match(value.strip().lower()))


def extract_refs(config: object, *, root_where: str = "action", known_ids: set[str] | None = None) -> list[Ref]:
    """Walk a config object and return deduplicated references.

    ``known_ids`` is the set of entity ids and service names that exist.
    A quoted string is stored only when it is one of those, or when it is
    the argument of a state check or an entity field.
    """
    found: list[Ref] = []
    seen: set[tuple] = set()
    if known_ids is not None:
        known_ids = {item.strip().lower() for item in known_ids if isinstance(item, str) and item.strip()}

    def add(ref: Ref) -> None:
        key = (ref.dst_kind, ref.dst, ref.rel, ref.where_found, ref.confidence, ref.detail)
        if key in seen:
            return
        seen.add(key)
        found.append(ref)

    if config is not None:
        _walk(config, root_where, None, add, known_ids)
    return found


def _walk(
    node: object,
    where: str,
    parent_key: str | None,
    add,
    known_ids: set[str] | None,
    *,
    in_style: bool = False,
) -> None:
    if isinstance(node, dict):
        # `- condition: state` inside actions or sequence is a check.
        # The entity_id sits next to `condition`, so the whole step changes context.
        if _is_condition_step(node):
            where = "condition"
        for key, value in node.items():
            if not isinstance(key, str) or key in _SKIP_WALK:
                continue
            if key == "use_blueprint" and isinstance(value, dict):
                _blueprint(value, where, add, known_ids)
                continue
            if key == "visibility":
                # A visibility tree is a condition, including on a section,
                # badge or view. Walk it on its own so nested and/or/not
                # cannot be filed as something the card shows.
                _visibility_refs(value, add, known_ids)
                continue
            child_where = _child_where(key, where)
            if key == "entities" and isinstance(value, dict):
                _entity_dict(value, child_where, add, known_ids)
                continue
            if key in _ENTITY_LIST_KEYS and isinstance(value, list):
                field = "entity_id" if key in {"entities", "group_members"} else key
                for item in value:
                    if isinstance(item, str):
                        _interpret(field, item, child_where, add, known_ids)
                    else:
                        _walk(item, child_where, key, add, known_ids, in_style=in_style)
                continue
            # card_mod styles are walked. A style string with no template is CSS
            # (`ha-card ~ .button`, `height: 28px`) and is not a reference.
            style_value = in_style or key == "style"
            if isinstance(value, str):
                if style_value and not _has_template(value):
                    continue
                _interpret(key, value, child_where, add, known_ids)
            else:
                _walk(value, child_where, key, add, known_ids, in_style=style_value)
        return
    if isinstance(node, list):
        for item in node:
            if isinstance(item, str):
                if in_style and not _has_template(item):
                    continue
                _interpret(parent_key or "", item, where, add, known_ids)
            else:
                _walk(item, where, parent_key, add, known_ids, in_style=in_style)


def _child_where(key: str, current: str) -> str:
    # Inside a tap action, the key "action" is the service name, not a new block.
    if key == "action" and current in {"tap_action", "hold_action", "double_tap_action"}:
        return current
    return _WHERE_BY_KEY.get(key, current)


def _is_condition_step(node: dict) -> bool:
    value = node.get("condition")
    return isinstance(value, str) and bool(value.strip())


def _has_template(text: str) -> bool:
    return "{{" in text or "{%" in text


def _blueprint(value: dict, where: str, add, known_ids: set[str] | None) -> None:
    path = value.get("path")
    if isinstance(path, str) and path.strip():
        add(Ref("blueprint", path.strip(), "based_on", where, "explicit", path.strip()))
    inputs = value.get("input")
    if inputs is not None:
        _walk(inputs, where, "input", add, known_ids)


def _entity_dict(value: dict, where: str, add, known_ids: set[str] | None) -> None:
    for key, item in value.items():
        if isinstance(key, str) and is_entity_id(key):
            _add_entity(key, where, add, "explicit")
        _walk(item, where, "entity_state", add, known_ids)


def _interpret(key: str, value: str, where: str, add, known_ids: set[str] | None) -> None:
    text = value.strip()
    if not text:
        return
    if "[[[" in text and "]]]" in text:
        _scan_js_template(text, add)
    templated = _has_template(text)
    if "media-source://tts/" in text.lower():
        _add_media_tts(text, "template" if templated else where, add, "template" if templated else "explicit")
    if templated:
        _scan_template(
            text,
            add,
            as_service=key in _SERVICE_KEYS,
            as_entity=key in _ENTITY_KEYS or key.endswith("_entity") or key.endswith("_entity_id"),
            known_ids=known_ids,
        )
        if key == "navigation_path":
            add(Ref("dynamic", _clip(text), "navigates_to", "template", "dynamic", _clip(text)))
        elif key == "content":
            for link in _MD_LINK.findall(text):
                _add_nav(link, where, add)
        return
    if key == "navigation_path":
        _add_nav(text, where, add)
        return
    if key == "content":
        for link in _MD_LINK.findall(text):
            _add_nav(link, where, add)
        return
    if key == "at":
        for entity_id in _split_entities(text):
            _add_entity(entity_id, where, add, "explicit")
        return
    if key == "group_members":
        for entity_id in _split_entities(text):
            _add_entity(entity_id, where, add, "explicit")
        return
    if key == "action" and text.lower() in _ACTION_TYPES:
        # perform-action names the kind. The service is perform_action or service.
        return
    if key in _SERVICE_KEYS:
        _add_service(text, where, add, "explicit")
        return
    if key in {"event", "event_type"}:
        _add_event(text, where, add)
        return
    if key in _SKIP_PLAIN:
        return
    if key in _ENTITY_KEYS or key.endswith("_entity") or key.endswith("_entity_id"):
        for entity_id in _split_entities(text):
            _add_entity(entity_id, where, add, "explicit")
        return
    if key == "device_id" or key.endswith("_device_id"):
        if _is_device_id(text):
            _add_target("device", text.strip(), where, add, "explicit")
        return
    if key == "area_id":
        if _SLUG.match(text):
            _add_target("area", text.strip(), where, add, "explicit")
        return
    if key == "floor_id":
        if _SLUG.match(text):
            _add_target("floor", text.strip(), where, add, "explicit")
        return
    if key in {"label_id", "labels"} and _SLUG.match(text):
        _add_target("label", text.strip(), where, add, "explicit")


def _visibility_refs(node: object, add, known_ids: set[str] | None) -> None:
    """Every entity a card, section, badge or view visibility condition reads."""
    if isinstance(node, list):
        for item in node:
            _visibility_refs(item, add, known_ids)
        return
    if not isinstance(node, dict):
        return
    nested = node.get("conditions")
    if nested is not None:
        _visibility_refs(nested, add, known_ids)
    target = node.get("target")
    if isinstance(target, (dict, list)):
        _visibility_refs(target, add, known_ids)
    for key in ("entity", "entity_id", "state", "state_not", "above", "below", "zone"):
        _visibility_entities(node.get(key), add)
    locations = node.get("locations")
    if locations is not None:
        _visibility_entities(locations, add)
    for key in ("value_template", "template"):
        text = node.get(key)
        if isinstance(text, str) and text.strip():
            _scan_template(
                text,
                add,
                as_service=False,
                as_entity=True,
                known_ids=known_ids,
                where="condition",
            )
    for key, kind in (
        ("device_id", "device"),
        ("area_id", "area"),
        ("floor_id", "floor"),
        ("label_id", "label"),
    ):
        _visibility_targets(kind, node.get(key), add)


def _visibility_entities(value: object, add) -> None:
    if isinstance(value, str):
        for entity_id in _split_entities(value):
            _add_entity(entity_id, "condition", add, "explicit")
        return
    if isinstance(value, list):
        for item in value:
            _visibility_entities(item, add)


def _visibility_targets(kind: str, value: object, add) -> None:
    if isinstance(value, list):
        for item in value:
            _visibility_targets(kind, item, add)
        return
    if not isinstance(value, str):
        return
    text = value.strip()
    if not text:
        return
    if kind == "device":
        if _is_device_id(text):
            _add_target("device", text, "condition", add, "explicit")
        return
    if _SLUG.match(text):
        _add_target(kind, text, "condition", add, "explicit")


def _scan_template(
    text: str,
    add,
    *,
    as_service: bool,
    as_entity: bool,
    known_ids: set[str] | None,
    where: str = "template",
) -> None:
    spans: list[tuple[int, int]] = []
    saw_dynamic = False
    read_rel = "checks" if where == "condition" else "reads_in_template"
    for match in _FUNC.finditer(text):
        open_at = match.end() - 1
        close_at = _matching_paren(text, open_at)
        if close_at is None:
            continue
        spans.append((match.start(), close_at + 1))
        name = match.group(1).lower()
        args = text[open_at + 1 : close_at]
        call = _clip(text[match.start() : close_at + 1])
        if _arg_builds_id(args, first_only=name != "expand"):
            saw_dynamic = True
            rel = "calls" if as_service and "script" in args else read_rel
            add(Ref("dynamic", call, rel, "template", "dynamic", call))
            continue
        quoted = [body.strip() for _, body in _QUOTED.findall(args)]
        if name in _FIRST_ARG_FUNCS:
            if quoted and is_entity_id(quoted[0]):
                _add_entity(quoted[0], where, add, "template")
        elif name == "expand":
            for item in quoted:
                if is_entity_id(item):
                    _add_entity(item, where, add, "template")
        elif name == "device_entities":
            if quoted and is_entity_id(quoted[0]):
                _add_entity(quoted[0], where, add, "template")
            elif quoted and _is_device_id(quoted[0]):
                _add_target("device", quoted[0].strip(), where, add, "template")
        if not quoted and args.strip() and not _is_literal(args):
            add(Ref("dynamic", call, read_rel, "template", "dynamic", call))

    for match in _DOT.finditer(text):
        entity_id = f"{match.group(1)}.{match.group(2)}".lower()
        _add_entity(entity_id, where, add, "template")

    for quote_match in _QUOTED.finditer(text):
        start = quote_match.start()
        if any(a <= start < b for a, b in spans):
            continue
        body = quote_match.group(2).strip()
        if not is_entity_id(body):
            continue
        domain = body.split(".", 1)[0].lower()
        if as_service and domain in {"script", "automation"}:
            _add_service(body, "template", add, "template")
            continue
        if as_service and domain == "scene":
            _add_entity(body, "action", add, "template")
            continue
        # states('x'), entity_id: "{{ 'x' }}", and an action template are arguments.
        # Anywhere else, 'tts.google' in cid_l is a substring test, not an entity,
        # unless that exact id is a real entity or service.
        if as_service or as_entity or (known_ids is not None and body.strip().lower() in known_ids):
            _add_entity(body, where, add, "template")
    # {{ 'script.' ~ name }} has no function call. The ~ builds the id itself.
    # Arithmetic, a unit stuck on a state, and a strftime pattern do not.
    if _value_builds_id(text) and not saw_dynamic:
        rel = "calls" if as_service else read_rel
        add(Ref("dynamic", _clip(text), rel, "template", "dynamic", _clip(text)))


def _scan_js_template(text: str, add) -> None:
    """Entity ids inside a button-card ``[[[ ... ]]]`` script.

    ``states['sensor.x']`` and a quoted id in the same block are references.
    ``'tts.google' in cid`` is a substring test, and a Jinja message is not read here.
    """
    for block in _JS_BLOCK.finditer(text):
        script = block.group(1)
        for match in _QUOTED.finditer(script):
            if not is_entity_id(match.group(2)):
                continue
            if _followed_by_keyword(script, match.end(), "in"):
                continue
            _add_entity(match.group(2), "template", add, "template")


def _followed_by_keyword(text: str, index: int, keyword: str) -> bool:
    rest = text[index:].lstrip()
    if not rest.startswith(keyword):
        return False
    after = rest[len(keyword) : len(keyword) + 1]
    return not after or not (after.isalnum() or after == "_")


def _add_entity(entity_id: str, where: str, add, confidence: str) -> None:
    entity_id = entity_id.strip().lower()
    if not is_entity_id(entity_id):
        return
    domain = entity_id.split(".", 1)[0]
    rel = _rel_for_entity(domain, where, confidence)
    where_found = "template" if confidence in {"template", "dynamic"} else where
    add(Ref("entity", entity_id, rel, where_found, confidence, ""))


def _add_service(service: str, where: str, add, confidence: str) -> None:
    service = service.strip().lower()
    if not service.startswith("script."):
        return
    obj = service.split(".", 1)[1]
    if obj in _SKIP_SCRIPT_OBJECTS or not is_entity_id(service):
        return
    where_found = "template" if confidence != "explicit" else where
    add(Ref("entity", service, "calls", where_found, confidence, service))


def _add_event(event_type: str, where: str, add) -> None:
    event_type = event_type.strip()
    if not _EVENT.match(event_type):
        return
    rel = "listens_event" if where == "trigger" else "fires_event"
    add(Ref("event", event_type, rel, where, "explicit", event_type))


def _add_nav(path: str, where: str, add) -> None:
    path = path.strip()
    if not path or path.startswith(("http://", "https://", "mailto:")):
        return
    add(Ref("navigation", path, "navigates_to", where, "explicit", path))


def _add_target(kind: str, value: str, where: str, add, confidence: str) -> None:
    rel = _rel_for_place(where, confidence)
    where_found = "template" if confidence != "explicit" else where
    add(Ref(kind, value, rel, where_found, confidence, ""))


def _rel_for_entity(domain: str, where: str, confidence: str) -> str:
    if where == "card" and confidence == "explicit":
        return "shows"
    if where == "condition":
        return "checks"
    if confidence in {"template", "dynamic"} or where == "template":
        return "reads_in_template"
    if domain in {"script", "automation"} and where in {
        "action",
        "tap_action",
        "hold_action",
        "double_tap_action",
    }:
        return "calls"
    if where == "trigger":
        return "triggers"
    if where == "condition":
        return "checks"
    # A tap action that names a light is an action on that light, not just a display.
    return "controls"


def _rel_for_place(where: str, confidence: str) -> str:
    if where == "condition":
        return "checks"
    if confidence != "explicit" or where == "template":
        return "reads_in_template"
    if where == "trigger":
        return "triggers"
    if where == "condition":
        return "checks"
    if where in {"card", "tap_action", "hold_action", "double_tap_action"}:
        return "shows"
    return "controls"


def _split_entities(value: str) -> list[str]:
    parts = [part.strip().lower() for part in value.split(",")]
    if len(parts) > 1 and all(is_entity_id(part) for part in parts):
        return parts
    lowered = value.strip().lower()
    if is_entity_id(lowered):
        return [lowered]
    return []


def _is_device_id(value: str) -> bool:
    text = value.strip()
    if not text or len(text) > 128 or any(ch.isspace() for ch in text):
        return False
    return not is_entity_id(text)


def _add_media_tts(text: str, where: str, add, confidence: str) -> None:
    for match in _MEDIA_TTS.finditer(text):
        _add_entity(match.group(1), where, add, confidence)


def _arg_builds_id(args: str, *, first_only: bool) -> bool:
    """True when this call's entity-id argument is concatenated, not calculated."""
    chunk = _first_argument(args) if first_only else args
    if _unquoted_has(chunk, "~"):
        return True
    return _plus_joins_quoted(chunk)


def _value_builds_id(text: str) -> bool:
    """True when ~ or + joins a quoted entity-id fragment, such as 'script.'."""
    quote: str | None = None
    index = 0
    while index < len(text):
        char = text[index]
        if quote:
            if char == "\\" and index + 1 < len(text):
                index += 2
                continue
            if char == quote:
                quote = None
            index += 1
            continue
        if char in {"'", '"'}:
            quote = char
        elif char in {"~", "+"} and _adjacent_fragment(text, index):
            return True
        index += 1
    return False


def _adjacent_fragment(text: str, op_index: int) -> bool:
    for body in (_quoted_left(text, op_index), _quoted_right(text, op_index)):
        if body is not None and _is_id_fragment(body):
            return True
    return False


def _is_id_fragment(body: str) -> bool:
    body = body.strip()
    if not body or any(mark in body for mark in ("://", "/", "?", " ")):
        return False
    return bool(_ID_FRAGMENT.fullmatch(body))


def _plus_joins_quoted(expr: str) -> bool:
    quote: str | None = None
    index = 0
    while index < len(expr):
        char = expr[index]
        if quote:
            if char == "\\" and index + 1 < len(expr):
                index += 2
                continue
            if char == quote:
                quote = None
            index += 1
            continue
        if char in {"'", '"'}:
            quote = char
        elif char == "+" and _touches_quote(expr, index):
            return True
        index += 1
    return False


def _touches_quote(expr: str, op_index: int) -> bool:
    left = op_index - 1
    while left >= 0 and expr[left].isspace():
        left -= 1
    if left >= 0 and expr[left] in {"'", '"'}:
        return True
    right = op_index + 1
    while right < len(expr) and expr[right].isspace():
        right += 1
    return right < len(expr) and expr[right] in {"'", '"'}


def _quoted_left(text: str, op_index: int) -> str | None:
    index = op_index - 1
    while index >= 0 and text[index].isspace():
        index -= 1
    if index < 0 or text[index] not in {"'", '"'}:
        return None
    return _quoted_body_ending_at(text, index)


def _quoted_right(text: str, op_index: int) -> str | None:
    index = op_index + 1
    while index < len(text) and text[index].isspace():
        index += 1
    if index >= len(text) or text[index] not in {"'", '"'}:
        return None
    return _quoted_body_starting_at(text, index)


def _quoted_body_ending_at(text: str, close_index: int) -> str | None:
    quote = text[close_index]
    index = close_index - 1
    while index >= 0:
        if text[index] == quote and (index == 0 or text[index - 1] != "\\"):
            return text[index + 1 : close_index]
        index -= 1
    return None


def _quoted_body_starting_at(text: str, open_index: int) -> str | None:
    quote = text[open_index]
    index = open_index + 1
    while index < len(text):
        if text[index] == "\\" and index + 1 < len(text):
            index += 2
            continue
        if text[index] == quote:
            return text[open_index + 1 : index]
        index += 1
    return None


def _unquoted_has(expr: str, operator: str) -> bool:
    quote: str | None = None
    index = 0
    while index < len(expr):
        char = expr[index]
        if quote:
            if char == "\\" and index + 1 < len(expr):
                index += 2
                continue
            if char == quote:
                quote = None
            index += 1
            continue
        if char in {"'", '"'}:
            quote = char
        elif char == operator:
            return True
        index += 1
    return False


def _first_argument(args: str) -> str:
    depth = 0
    quote: str | None = None
    index = 0
    while index < len(args):
        char = args[index]
        if quote:
            if char == "\\" and index + 1 < len(args):
                index += 2
                continue
            if char == quote:
                quote = None
            index += 1
            continue
        if char in {"'", '"'}:
            quote = char
        elif char == "(":
            depth += 1
        elif char == ")":
            depth = max(0, depth - 1)
        elif char == "," and depth == 0:
            return args[:index]
        index += 1
    return args


def _is_literal(args: str) -> bool:
    return bool(re.fullmatch(r"\s*(['\"]).*?\1\s*", args, re.DOTALL))


def _matching_paren(text: str, open_index: int) -> int | None:
    depth = 0
    index = open_index
    quote: str | None = None
    while index < len(text):
        char = text[index]
        if quote:
            if char == "\\" and index + 1 < len(text):
                index += 2
                continue
            if char == quote:
                quote = None
            index += 1
            continue
        if char in {"'", '"'}:
            quote = char
        elif char == "(":
            depth += 1
        elif char == ")":
            depth -= 1
            if depth == 0:
                return index
        index += 1
    return None


def _clip(text: str, limit: int = 180) -> str:
    compact = " ".join(text.split())
    if len(compact) <= limit:
        return compact
    return compact[: limit - 1] + "…"
