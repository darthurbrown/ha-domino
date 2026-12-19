"""Circular-trigger detection: polarity, guards, scripts, events, and dedup."""

from app.db import Database
from app.graph import build_graph
from app.logic import extract_logic, write_can_satisfy
from app.loops import detect_loops
from app.queries import loop_detail, loops
from app.seed import seed_demo
from fixtures.cedar_house import current_raw


def _entity(entity_id, name, platform="test"):
    return {
        "entity_id": entity_id,
        "platform": platform,
        "name": name,
        "original_name": name,
        "labels": [],
    }


def _state(entity_id, value, **attributes):
    return {"entity_id": entity_id, "state": value, "attributes": attributes}


def _raw(*, automations=(), scripts=(), scenes=(), extra_entities=(), extra_states=()):
    entities = list(extra_entities)
    states = list(extra_states)
    automation_index = []
    script_index = []
    scene_index = []
    for entity_id, name, config, state in automations:
        entities.append(_entity(entity_id, name, "automation"))
        states.append(_state(entity_id, state, friendly_name=name, id=config.get("id") or entity_id))
        automation_index.append({"entity_id": entity_id, "config_id": config.get("id") or entity_id, "config": config})
    for entity_id, name, config in scripts:
        entities.append(_entity(entity_id, name, "script"))
        states.append(_state(entity_id, "off", friendly_name=name))
        script_index.append({"entity_id": entity_id, "config_id": entity_id.split(".", 1)[1], "config": config})
    for entity_id, name, config in scenes:
        entities.append(_entity(entity_id, name, "scene"))
        states.append(_state(entity_id, "unknown", friendly_name=name))
        scene_index.append({"entity_id": entity_id, "config_id": config.get("id") or entity_id, "config": config})
    return {
        "entities": entities,
        "states": states,
        "automation_index": automation_index,
        "script_index": script_index,
        "scene_index": scene_index,
    }


def _detect(raw):
    nodes, edges, _warnings = build_graph(raw)
    by_id = {node.node_id: {
        "node_id": node.node_id,
        "kind": node.kind,
        "name": node.name,
        "domain": node.domain,
        "platform": node.platform,
        "state_summary": node.state_summary,
        "present": True,
        "attrs": node.attrs,
    } for node in nodes}
    by_src = {}
    by_dst = {}
    for edge in edges:
        item = {
            "src": edge.src,
            "dst": edge.dst,
            "rel": edge.rel,
            "where_found": edge.where_found,
            "confidence": edge.confidence,
            "detail": edge.detail,
        }
        by_src.setdefault(edge.src, []).append(item)
        by_dst.setdefault(edge.dst, []).append(item)
    return detect_loops(by_id, by_src, by_dst)


def _summaries(report):
    return [item["summary"] for item in report["loops"]]


def _actor_sets(report):
    return [{actor["node_id"] for actor in item["actors"]} for item in report["loops"]]


def test_direct_two_automation_loop():
    raw = _raw(
        extra_entities=[
            _entity("input_boolean.alpha", "Alpha", "input_boolean"),
            _entity("input_boolean.beta", "Beta", "input_boolean"),
        ],
        extra_states=[_state("input_boolean.alpha", "off"), _state("input_boolean.beta", "off")],
        automations=[
            (
                "automation.alpha_to_beta",
                "Alpha to beta",
                {
                    "alias": "Alpha to beta",
                    "mode": "parallel",
                    "triggers": [{"trigger": "state", "entity_id": "input_boolean.alpha", "to": "on"}],
                    "actions": [{"action": "input_boolean.turn_on", "target": {"entity_id": "input_boolean.beta"}}],
                },
                "on",
            ),
            (
                "automation.beta_to_alpha",
                "Beta to alpha",
                {
                    "alias": "Beta to alpha",
                    "mode": "parallel",
                    "triggers": [{"trigger": "state", "entity_id": "input_boolean.beta", "to": "on"}],
                    "actions": [{"action": "input_boolean.turn_on", "target": {"entity_id": "input_boolean.alpha"}}],
                },
                "on",
            ),
        ],
    )
    report = _detect(raw)
    assert report["counts"]["total"] == 1
    actors = _actor_sets(report)[0]
    assert actors == {"entity:automation.alpha_to_beta", "entity:automation.beta_to_alpha"}
    chain_names = [step["to"]["name"] for step in report["loops"][0]["chain"]]
    assert "Beta" in chain_names
    assert "Alpha" in chain_names
    assert report["loops"][0]["severity"] == "high"


def test_multi_hop_loop():
    raw = _raw(
        extra_entities=[
            _entity("input_boolean.one", "One", "input_boolean"),
            _entity("input_boolean.two", "Two", "input_boolean"),
            _entity("input_boolean.three", "Three", "input_boolean"),
        ],
        extra_states=[
            _state("input_boolean.one", "off"),
            _state("input_boolean.two", "off"),
            _state("input_boolean.three", "off"),
        ],
        automations=[
            (
                "automation.hop_one",
                "Hop one",
                {
                    "mode": "restart",
                    "triggers": [{"trigger": "state", "entity_id": "input_boolean.one", "to": "on"}],
                    "actions": [{"action": "input_boolean.turn_on", "target": {"entity_id": "input_boolean.two"}}],
                },
                "on",
            ),
            (
                "automation.hop_two",
                "Hop two",
                {
                    "mode": "restart",
                    "triggers": [{"trigger": "state", "entity_id": "input_boolean.two", "to": "on"}],
                    "actions": [{"action": "input_boolean.turn_on", "target": {"entity_id": "input_boolean.three"}}],
                },
                "on",
            ),
            (
                "automation.hop_three",
                "Hop three",
                {
                    "mode": "restart",
                    "triggers": [{"trigger": "state", "entity_id": "input_boolean.three", "to": "on"}],
                    "actions": [{"action": "input_boolean.turn_on", "target": {"entity_id": "input_boolean.one"}}],
                },
                "on",
            ),
        ],
    )
    report = _detect(raw)
    assert report["counts"]["total"] == 1
    assert _actor_sets(report)[0] == {
        "entity:automation.hop_one",
        "entity:automation.hop_two",
        "entity:automation.hop_three",
    }


def test_self_loop():
    raw = _raw(
        extra_entities=[_entity("light.desk", "Desk")],
        extra_states=[_state("light.desk", "off")],
        automations=[
            (
                "automation.desk_hold",
                "Desk hold",
                {
                    "mode": "parallel",
                    "triggers": [{"trigger": "state", "entity_id": "light.desk", "to": "on"}],
                    "actions": [{"action": "light.turn_on", "target": {"entity_id": "light.desk"}}],
                },
                "on",
            )
        ],
    )
    report = _detect(raw)
    assert report["counts"]["total"] == 1
    assert report["loops"][0]["actors"][0]["node_id"] == "entity:automation.desk_hold"
    assert any(step["to"]["node_id"] == "entity:light.desk" for step in report["loops"][0]["chain"])


def test_script_mediated_and_nested_script_loop():
    raw = _raw(
        extra_entities=[_entity("input_boolean.flag", "Flag", "input_boolean")],
        extra_states=[_state("input_boolean.flag", "off")],
        scripts=[
            (
                "script.inner",
                "Inner",
                {
                    "sequence": [
                        {"action": "input_boolean.turn_on", "target": {"entity_id": "input_boolean.flag"}},
                    ]
                },
            ),
            (
                "script.outer",
                "Outer",
                {"sequence": [{"action": "script.inner"}]},
            ),
        ],
        automations=[
            (
                "automation.flag_watch",
                "Flag watch",
                {
                    "mode": "queued",
                    "triggers": [{"trigger": "state", "entity_id": "input_boolean.flag", "to": "on"}],
                    "actions": [{"action": "script.outer"}],
                },
                "on",
            )
        ],
    )
    report = _detect(raw)
    assert report["counts"]["total"] == 1
    actors = _actor_sets(report)[0]
    assert "entity:automation.flag_watch" in actors
    assert "entity:script.outer" in actors
    assert "entity:script.inner" in actors


def test_custom_event_loop():
    raw = _raw(
        scripts=[
            (
                "script.night",
                "Night",
                {"sequence": [{"event": "house_mode_changed"}]},
            )
        ],
        automations=[
            (
                "automation.night_echo",
                "Night echo",
                {
                    "mode": "restart",
                    "triggers": [{"trigger": "event", "event_type": "house_mode_changed"}],
                    "actions": [{"action": "script.night"}],
                },
                "on",
            )
        ],
    )
    report = _detect(raw)
    assert report["counts"]["total"] == 1
    actors = _actor_sets(report)[0]
    assert actors == {"entity:automation.night_echo", "entity:script.night"}
    assert any(step["to"]["kind"] == "event" for step in report["loops"][0]["chain"])


def test_turn_off_does_not_trigger_to_on():
    raw = _raw(
        extra_entities=[
            _entity("input_boolean.guest", "Guest", "input_boolean"),
            _entity("switch.office_lamp", "Office lamp"),
        ],
        extra_states=[_state("input_boolean.guest", "off"), _state("switch.office_lamp", "off")],
        automations=[
            (
                "automation.guest_lamp_off",
                "Guest lamp off",
                {
                    "triggers": [{"trigger": "state", "entity_id": "input_boolean.guest", "to": "on"}],
                    "actions": [{"action": "switch.turn_off", "target": {"entity_id": "switch.office_lamp"}}],
                },
                "on",
            ),
            (
                "automation.lamp_notice",
                "Lamp notice",
                {
                    "triggers": [{"trigger": "state", "entity_id": "switch.office_lamp", "to": "on"}],
                    "actions": [{"action": "input_boolean.turn_on", "target": {"entity_id": "input_boolean.guest"}}],
                },
                "on",
            ),
        ],
    )
    report = _detect(raw)
    assert report["counts"]["total"] == 0


def test_toggle_does_trigger_to_on():
    raw = _raw(
        extra_entities=[_entity("light.desk", "Desk")],
        extra_states=[_state("light.desk", "off")],
        automations=[
            (
                "automation.desk_toggle",
                "Desk toggle",
                {
                    "mode": "parallel",
                    "triggers": [{"trigger": "state", "entity_id": "light.desk", "to": "on"}],
                    "actions": [{"action": "light.toggle", "target": {"entity_id": "light.desk"}}],
                },
                "on",
            )
        ],
    )
    report = _detect(raw)
    assert report["counts"]["total"] == 1


def test_guard_and_mode_classification():
    guarded = _raw(
        extra_entities=[_entity("input_boolean.hold", "Hold", "input_boolean")],
        extra_states=[_state("input_boolean.hold", "off")],
        automations=[
            (
                "automation.hold",
                "Hold",
                {
                    "mode": "single",
                    "triggers": [{"trigger": "state", "entity_id": "input_boolean.hold", "to": "on"}],
                    "conditions": [{"condition": "state", "entity_id": "input_boolean.hold", "state": "on"}],
                    "actions": [
                        {"delay": {"seconds": 2}},
                        {"action": "input_boolean.turn_on", "target": {"entity_id": "input_boolean.hold"}},
                    ],
                },
                "on",
            )
        ],
    )
    report = _detect(guarded)
    assert report["loops"][0]["severity"] == "medium"
    notes = report["loops"][0]["guards"][0]["notes"]
    assert "mode single" in notes
    assert "has conditions" in notes
    assert "has a delay" in notes

    unguarded = _raw(
        extra_entities=[_entity("input_boolean.hold", "Hold", "input_boolean")],
        extra_states=[_state("input_boolean.hold", "off")],
        automations=[
            (
                "automation.hold",
                "Hold",
                {
                    "mode": "restart",
                    "triggers": [{"trigger": "state", "entity_id": "input_boolean.hold"}],
                    "actions": [{"action": "input_boolean.toggle", "target": {"entity_id": "input_boolean.hold"}}],
                },
                "on",
            )
        ],
    )
    hot = _detect(unguarded)
    assert hot["loops"][0]["severity"] == "high"
    assert hot["loops"][0]["guards"][0]["mode"] == "restart"


def test_disabled_automations_are_classified():
    raw = _raw(
        extra_entities=[
            _entity("input_boolean.alpha", "Alpha", "input_boolean"),
            _entity("input_boolean.beta", "Beta", "input_boolean"),
        ],
        extra_states=[_state("input_boolean.alpha", "off"), _state("input_boolean.beta", "off")],
        automations=[
            (
                "automation.alpha_to_beta",
                "Alpha to beta",
                {
                    "mode": "queued",
                    "triggers": [{"trigger": "state", "entity_id": "input_boolean.alpha", "to": "on"}],
                    "actions": [{"action": "input_boolean.turn_on", "target": {"entity_id": "input_boolean.beta"}}],
                },
                "off",
            ),
            (
                "automation.beta_to_alpha",
                "Beta to alpha",
                {
                    "mode": "queued",
                    "triggers": [{"trigger": "state", "entity_id": "input_boolean.beta", "to": "on"}],
                    "actions": [{"action": "input_boolean.turn_on", "target": {"entity_id": "input_boolean.alpha"}}],
                },
                "off",
            ),
        ],
    )
    report = _detect(raw)
    assert report["counts"]["total"] == 1
    assert report["loops"][0]["severity"] == "inactive"
    assert all(guard["disabled"] for guard in report["loops"][0]["guards"])


def test_cycle_is_reported_once():
    raw = _raw(
        extra_entities=[
            _entity("input_boolean.alpha", "Alpha", "input_boolean"),
            _entity("input_boolean.beta", "Beta", "input_boolean"),
        ],
        extra_states=[_state("input_boolean.alpha", "off"), _state("input_boolean.beta", "off")],
        automations=[
            (
                "automation.alpha_to_beta",
                "Alpha to beta",
                {
                    "mode": "parallel",
                    "triggers": [{"trigger": "state", "entity_id": "input_boolean.alpha", "to": "on"}],
                    "actions": [{"action": "input_boolean.turn_on", "target": {"entity_id": "input_boolean.beta"}}],
                },
                "on",
            ),
            (
                "automation.beta_to_alpha",
                "Beta to alpha",
                {
                    "mode": "parallel",
                    "triggers": [{"trigger": "state", "entity_id": "input_boolean.beta", "to": "on"}],
                    "actions": [{"action": "input_boolean.turn_on", "target": {"entity_id": "input_boolean.alpha"}}],
                },
                "on",
            ),
        ],
    )
    report = _detect(raw)
    assert len(report["loops"]) == 1
    ids = [item["id"] for item in report["loops"]]
    assert len(ids) == len(set(ids))


def test_scene_mediated_loop():
    raw = _raw(
        extra_entities=[_entity("light.desk", "Desk")],
        extra_states=[_state("light.desk", "off")],
        scenes=[
            (
                "scene.desk_on",
                "Desk on",
                {"id": "scene_desk", "name": "Desk on", "entities": {"light.desk": "on"}},
            )
        ],
        automations=[
            (
                "automation.desk_scene",
                "Desk scene",
                {
                    "mode": "parallel",
                    "triggers": [{"trigger": "state", "entity_id": "light.desk", "to": "on"}],
                    "actions": [{"action": "scene.turn_on", "target": {"entity_id": "scene.desk_on"}}],
                },
                "on",
            )
        ],
    )
    report = _detect(raw)
    assert report["counts"]["total"] == 1
    assert any(step["to"]["node_id"] == "entity:light.desk" for step in report["loops"][0]["chain"])


def test_write_polarity_helper():
    off = {"entity_id": "light.desk", "polarity": "off"}
    toggle = {"entity_id": "light.desk", "polarity": "toggle"}
    to_on = {"kind": "state", "entity_ids": ["light.desk"], "to": "on", "from": None}
    to_off = {"kind": "state", "entity_ids": ["light.desk"], "to": "off", "from": None}
    assert write_can_satisfy(off, to_on) is False
    assert write_can_satisfy(off, to_off) is True
    assert write_can_satisfy(toggle, to_on) is True


def test_extract_logic_reads_mode_and_event():
    profile = extract_logic(
        {
            "mode": "queued",
            "triggers": [{"platform": "event", "event_type": "demo_ping"}],
            "conditions": [{"condition": "state", "entity_id": "input_boolean.guest", "state": "off"}],
            "actions": [
                {"delay": "00:00:01"},
                {"event": "demo_pong"},
                {"service": "script.announce"},
            ],
        },
        kind="automation",
    )
    assert profile["mode"] == "queued"
    assert profile["conditions"] is True
    assert profile["delay"] is True
    assert profile["fires"] == ["demo_pong"]
    assert profile["calls"] == ["script.announce"]
    assert profile["triggers"][0]["event_type"] == "demo_ping"


def test_cedar_house_demo_loops_and_api(tmp_path):
    db = Database(tmp_path / "map.db")
    db.migrate()
    seed_demo(db)
    with db._lock:
        report = loops(db._conn)
    summaries = " ".join(_summaries(report)).lower()
    assert report["counts"]["total"] >= 3
    assert "loop source watch" in summaries
    assert "loop relay" in summaries
    assert "night mode echo" in summaries
    assert "loop hold" in summaries
    assert "parked loop" in summaries
    assert "guest office lamp off" not in summaries
    assert "office lamp notice" not in summaries
    inactive = [item for item in report["loops"] if item["severity"] == "inactive"]
    assert inactive
    high = [item for item in report["loops"] if item["severity"] == "high"]
    assert high
    detail = None
    with db._lock:
        detail = loop_detail(db._conn, report["loops"][0]["id"])
    assert detail["chain"]
    # Existing Cedar House automations that are not part of a demo loop stay out.
    cedar = _detect(current_raw())
    names = {actor["name"] for item in cedar["loops"] for actor in item["actors"]}
    assert "Evening hall lights" not in names
    assert "Morning brief" not in names
