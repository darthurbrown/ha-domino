"""Regressions from a live Home Assistant 2026.12.2 refresh.

The fixtures are fictional. Nothing here is copied from that system.
"""

import asyncio
import json
import logging

from app.__main__ import main
from app.client import HaClient
from app.db import Database
from app.graph import Edge, Node, build_graph
from app.parser import extract_refs
from app.queries import impact


def _dst(refs, kind, dst):
    return [ref for ref in refs if ref.dst_kind == kind and ref.dst == dst]


def test_websocket_message_limit_is_disabled(monkeypatch):
    captured = {}

    class FakeSocket:
        def __init__(self):
            self._reads = 0

        async def recv(self):
            self._reads += 1
            if self._reads == 1:
                return json.dumps({"type": "auth_required", "ha_version": "2026.12.2"})
            return json.dumps({"type": "auth_ok", "ha_version": "2026.12.2"})

        async def send(self, _payload):
            return None

        async def close(self):
            return None

    async def fake_connect(_url, **kwargs):
        captured["kwargs"] = kwargs
        return FakeSocket()

    import websockets

    monkeypatch.setattr(websockets, "connect", fake_connect)
    monkeypatch.delenv("HSM_WS_MAX_SIZE", raising=False)
    client = HaClient.for_home_assistant("http://127.0.0.1:8123", "direct-token-value")
    asyncio.run(client.__aenter__())
    assert captured["kwargs"]["max_size"] is None
    asyncio.run(client.__aexit__(None, None, None))

    monkeypatch.setenv("HSM_WS_MAX_SIZE", "8388608")
    client = HaClient.for_home_assistant("http://127.0.0.1:8123", "direct-token-value")
    asyncio.run(client.__aenter__())
    assert captured["kwargs"]["max_size"] == 8388608
    asyncio.run(client.__aexit__(None, None, None))


def test_refresh_logs_exception_type_and_message_without_the_token(monkeypatch, tmp_path, caplog, capsys):
    secret = "long-lived-token-should-not-appear"
    monkeypatch.setenv("HA_URL", "http://127.0.0.1:8123")
    monkeypatch.setenv("HA_TOKEN", secret)
    monkeypatch.delenv("SUPERVISOR_TOKEN", raising=False)

    async def explode(_db):
        raise RuntimeError(f"message too big {secret}")

    monkeypatch.setattr("app.__main__._refresh_once", explode)
    with caplog.at_level(logging.DEBUG):
        code = main(["refresh", "--db", str(tmp_path / "map.db")])
    captured = capsys.readouterr()
    blob = captured.out + captured.err + caplog.text
    assert code == 1
    assert secret not in blob
    assert "RuntimeError: message too big" in caplog.text
    assert "Traceback (most recent call last)" in caplog.text
    error_lines = [record.getMessage() for record in caplog.records if record.levelno >= logging.ERROR]
    assert any("RuntimeError" in line for line in error_lines)
    assert all("Traceback" not in line for line in error_lines)


def test_time_trigger_at_links_input_datetimes():
    refs = extract_refs(
        {
            "triggers": [
                {"trigger": "time", "at": "input_datetime.morning"},
                {"trigger": "time", "at": ["07:30:00", "input_datetime.evening", "input_datetime.night"]},
            ]
        }
    )
    for entity_id in ("input_datetime.morning", "input_datetime.evening", "input_datetime.night"):
        found = _dst(refs, "entity", entity_id)
        assert found and found[0].rel == "triggers"
    assert all(ref.dst != "07:30:00" for ref in refs)


def test_group_members_are_entity_references():
    refs = extract_refs(
        {
            "actions": [
                {
                    "action": "media_player.join",
                    "target": {"entity_id": "media_player.living_room"},
                    "data": {"group_members": ["media_player.kitchen", "media_player.bedroom"]},
                }
            ]
        }
    )
    assert _dst(refs, "entity", "media_player.living_room")[0].rel == "controls"
    assert _dst(refs, "entity", "media_player.kitchen")[0].rel == "controls"
    assert _dst(refs, "entity", "media_player.bedroom")[0].rel == "controls"


def test_media_source_tts_url_uses_the_whole_entity_id():
    plain = extract_refs(
        {
            "actions": [
                {
                    "action": "media_player.play_media",
                    "data": {
                        "media_content_id": (
                            "media-source://tts/tts.google_translate_en_com?message=Good%20morning"
                        )
                    },
                }
            ]
        }
    )
    assert _dst(plain, "entity", "tts.google_translate_en_com")
    assert _dst(plain, "entity", "tts.google") == []

    templated = extract_refs(
        {
            "actions": [
                {
                    "data": {
                        "media_content_id": (
                            "{{ 'media-source://tts/tts.google_translate_en_com?message=' ~ message }}"
                        )
                    }
                }
            ]
        }
    )
    assert _dst(templated, "entity", "tts.google_translate_en_com")[0].confidence == "template"
    assert _dst(templated, "entity", "tts.google") == []
    assert all(ref.confidence != "dynamic" for ref in templated)


def test_arithmetic_strftime_and_card_mod_are_not_dynamic_ids():
    arithmetic = extract_refs(
        {
            "actions": [
                {
                    "data": {
                        "message": (
                            "{{ states('sensor.office_temperature') | float + 2 }} "
                            "{{ now() + timedelta(minutes=5) }} "
                            "{{ states('sensor.office_temperature') ~ '°' }} "
                            "{{ now().strftime('%-I:%M %p') }}"
                        )
                    }
                }
            ]
        }
    )
    assert _dst(arithmetic, "entity", "sensor.office_temperature")
    assert [ref for ref in arithmetic if ref.confidence == "dynamic"] == []

    built = extract_refs({"actions": [{"data": {"message": "{{ states('sensor.' ~ area ~ '_temperature') }}"}}]})
    assert any(ref.confidence == "dynamic" for ref in built)
    assert _dst(built, "entity", "sensor.office_temperature") == []

    card = extract_refs(
        {
            "cards": [
                {
                    "type": "button",
                    "entity": "media_player.living_room",
                    "card_mod": {
                        "style": {
                            ".": (
                                ":host { height: 28px !important; }\n"
                                "ha-card ~ .button { }\n"
                                "content: 'sensor.should_stay_out';"
                            ),
                            "ha-card$": (
                                "{% if is_state('sun.sun', 'above_horizon') %}\n"
                                "ha-card ~ .button { }\n"
                                "{{ states('sensor.office_temperature') + 2 }}\n"
                                "{{ states('input_text.dashboard_on_shade') }}\n"
                                "{{ states('sensor.plug_power') }}\n"
                                "{% endif %}"
                            ),
                        }
                    },
                }
            ]
        },
        root_where="card",
    )
    assert _dst(card, "entity", "media_player.living_room")[0].rel == "shows"
    for entity_id in (
        "sensor.office_temperature",
        "input_text.dashboard_on_shade",
        "sensor.plug_power",
        "sun.sun",
    ):
        found = _dst(card, "entity", entity_id)
        assert found and found[0].confidence == "template"
    assert _dst(card, "entity", "sensor.should_stay_out") == []
    assert [ref for ref in card if ref.confidence == "dynamic"] == []


def test_quoted_service_names_are_not_missing_entities():
    nodes, edges, _warnings = build_graph(
        {
            "entities": [
                {"entity_id": "automation.brief", "name": "Brief"},
                {"entity_id": "script.announce", "name": "Announce"},
            ],
            "states": [
                {"entity_id": "automation.brief", "state": "on", "attributes": {}},
                {"entity_id": "script.announce", "state": "off", "attributes": {}},
            ],
            "services": {
                "input_boolean": {"turn_on": {"name": "Turn on"}, "turn_off": {}},
                "script": {"announce": {}, "turn_on": {}, "reload": {}},
                "tts": {"speak": {}, "google_translate_say": {}},
                "media_player": {"join": {}, "play_media": {}},
            },
            "automation_index": [
                {
                    "entity_id": "automation.brief",
                    "config": {
                        "actions": [
                            {
                                "action": "{{ 'script.announce' if false else 'input_boolean.turn_on' }}",
                                "data": {
                                    "message": "{{ 'tts.google_translate_en_com' }}",
                                    "media_content_id": (
                                        "media-source://tts/tts.google_translate_en_com?message=hello"
                                    ),
                                },
                            }
                        ]
                    },
                }
            ],
        }
    )
    ids = {node.node_id for node in nodes}
    assert "entity:input_boolean.turn_on" not in ids
    assert "entity:tts.google" not in ids
    assert "entity:tts.google_translate_en_com" in ids
    assert "entity:script.announce" in ids
    assert any(edge.dst == "entity:script.announce" and edge.rel == "calls" for edge in edges)
    assert any(edge.dst == "entity:tts.google_translate_en_com" for edge in edges)


def test_navigation_links_are_not_what_breaks(tmp_path):
    db = Database(tmp_path / "map.db")
    db.migrate()
    db.apply_snapshot(
        [
            Node(
                "entity:media_player.speaker",
                "entity",
                "Speaker",
                domain="media_player",
                state_summary="playing",
                attrs={"entity_id": "media_player.speaker"},
            ),
            Node("view:wall/now", "view", "Now playing", attrs={"url_path": "wall", "view_path": "now"}),
            Node("view:wall/link", "view", "Link page", attrs={"url_path": "wall", "view_path": "link"}),
            Node("view:wall/far", "view", "Far page", attrs={"url_path": "wall", "view_path": "far"}),
        ],
        [
            Edge("entity:media_player.speaker", "view:wall/now", "shown_on", "card", "explicit"),
            Edge("view:wall/link", "view:wall/now", "navigates_to", "card", "explicit", "/wall/now"),
            Edge("view:wall/far", "view:wall/link", "navigates_to", "card", "explicit", "/wall/link"),
        ],
        ha_version="2026.12.2",
        duration_ms=1,
        warnings=[],
        record_changes=False,
    )
    with db._lock:
        result = impact(db._conn, "entity:media_player.speaker")
    direct = {row["node"]["node_id"] for row in result["direct"]}
    chain = {row["node"]["node_id"] for row in result["chain"]}
    links = {row["node"]["node_id"] for row in result["links"]}
    assert "view:wall/now" in direct
    assert "view:wall/link" not in direct | chain
    assert "view:wall/far" not in direct | chain
    by_id = {row["node"]["node_id"]: row for row in result["links"]}
    assert set(by_id) == {"view:wall/link", "view:wall/far"}
    assert by_id["view:wall/link"]["depth"] == 1
    assert by_id["view:wall/link"]["detail"] == "Now playing"
    assert by_id["view:wall/far"]["depth"] == 2
    assert by_id["view:wall/far"]["detail"] == "Link page → Now playing"
    assert "link page" not in result["summary"].lower()
    assert "far page" not in result["summary"].lower()


def test_if_and_wait_for_trigger_use_their_own_context():
    refs = extract_refs(
        {
            "actions": [
                {
                    "if": [
                        {"condition": "state", "entity_id": "input_boolean.guest_mode", "state": "on"}
                    ],
                    "then": [
                        {"action": "light.turn_on", "target": {"entity_id": "light.kitchen"}}
                    ],
                },
                {
                    "wait_for_trigger": [
                        {"trigger": "state", "entity_id": "binary_sensor.door", "to": "on"}
                    ]
                },
            ]
        }
    )
    assert _dst(refs, "entity", "input_boolean.guest_mode")[0].rel == "checks"
    assert _dst(refs, "entity", "light.kitchen")[0].rel == "controls"
    assert _dst(refs, "entity", "binary_sensor.door")[0].rel == "triggers"


def test_quoted_substring_is_not_an_entity_unless_it_is_real_or_an_argument():
    message = extract_refs(
        {
            "actions": [
                {
                    "action": "script.announce",
                    "data": {"message": "{{ 'tts.google' in cid_l }}"},
                }
            ]
        }
    )
    assert _dst(message, "entity", "tts.google") == []

    argument = extract_refs(
        {
            "actions": [
                {
                    "condition": "template",
                    "value_template": "{{ is_state('input_boolean.guest_mode', 'on') }}",
                },
                {"entity_id": "{{ 'light.kitchen' }}"},
                {"action": "{{ 'script.announce' if ready else 'script.other' }}"},
            ]
        }
    )
    assert _dst(argument, "entity", "input_boolean.guest_mode")
    assert _dst(argument, "entity", "light.kitchen")
    assert _dst(argument, "entity", "script.announce")[0].rel == "calls"
    assert _dst(argument, "entity", "script.other")[0].rel == "calls"

    nodes, edges, _warnings = build_graph(
        {
            "entities": [
                {"entity_id": "automation.brief", "name": "Brief"},
                {"entity_id": "light.kitchen", "name": "Kitchen"},
            ],
            "states": [
                {"entity_id": "automation.brief", "state": "on", "attributes": {}},
                {"entity_id": "light.kitchen", "state": "on", "attributes": {}},
            ],
            "services": {"tts": {"speak": {}}, "script": {"announce": {}}},
            "automation_index": [
                {
                    "entity_id": "automation.brief",
                    "config": {
                        "actions": [
                            {
                                "data": {
                                    "message": "{{ 'tts.google' in cid_l and 'light.kitchen' in names }}"
                                }
                            },
                            {"data": {"message": "{{ states('sensor.not_real') }}"}},
                        ]
                    },
                }
            ],
        }
    )
    ids = {node.node_id for node in nodes}
    assert "entity:tts.google" not in ids
    assert "entity:light.kitchen" in ids
    assert "entity:sensor.not_real" in ids
    assert any(edge.src == "entity:automation.brief" and edge.dst == "entity:light.kitchen" for edge in edges)
    assert not any(edge.dst == "entity:tts.google" for edge in edges)


def test_condition_step_inside_actions_is_a_check():
    refs = extract_refs(
        {
            "actions": [
                {"condition": "state", "entity_id": "binary_sensor.door", "state": "on"},
                {"action": "light.turn_on", "target": {"entity_id": "light.kitchen"}},
            ],
            "sequence": [
                {
                    "condition": "numeric_state",
                    "entity_id": "sensor.plug_power",
                    "above": 10,
                },
                {"action": "script.announce"},
            ],
        }
    )
    assert _dst(refs, "entity", "binary_sensor.door")[0].rel == "checks"
    assert _dst(refs, "entity", "light.kitchen")[0].rel == "controls"
    assert _dst(refs, "entity", "sensor.plug_power")[0].rel == "checks"
    assert _dst(refs, "entity", "script.announce")[0].rel == "calls"


def test_button_card_javascript_templates_yield_entity_refs():
    refs = extract_refs(
        {
            "cards": [
                {
                    "type": "custom:button-card",
                    "entity": "light.kitchen",
                    "name": "[[[ return states['sensor.plug_power'].state ]]]",
                    "label": "[[[ return states[\"sun.sun\"].state + ' ' + 'binary_sensor.door' ]]]",
                    "custom_fields": {
                        "note": "[[[ return 'tts.google' in cid_l ? states['sensor.grid_power'].state : '' ]]]"
                    },
                }
            ]
        },
        root_where="card",
    )
    assert _dst(refs, "entity", "light.kitchen")[0].rel == "shows"
    for entity_id in ("sensor.plug_power", "sun.sun", "binary_sensor.door", "sensor.grid_power"):
        found = _dst(refs, "entity", entity_id)
        assert found and found[0].rel == "reads_in_template" and found[0].confidence == "template"
    assert _dst(refs, "entity", "tts.google") == []

    jinja = extract_refs(
        {"actions": [{"data": {"message": "{{ 'tts.google' in cid_l }}"}}]}
    )
    assert _dst(jinja, "entity", "tts.google") == []


def test_pages_that_show_a_downstream_sensor_stay_in_the_chain(tmp_path):
    nodes = [
        Node("device:inverter", "device", "Inverter", state_summary="available"),
        Node(
            "entity:sensor.power",
            "entity",
            "Power",
            domain="sensor",
            state_summary="1",
            attrs={"entity_id": "sensor.power"},
        ),
    ]
    edges = [Edge("entity:sensor.power", "device:inverter", "belongs_to_device", "registry", "explicit")]
    previous = "entity:sensor.power"
    for index in range(1, 7):
        entity_id = f"sensor.hop_{index}"
        node_id = f"entity:{entity_id}"
        nodes.append(
            Node(node_id, "entity", f"Hop {index}", domain="sensor", attrs={"entity_id": entity_id})
        )
        edges.append(Edge(node_id, previous, "reads_in_template", "template", "template"))
        previous = node_id
    nodes.extend(
        [
            Node("view:energy/near", "view", "Near page", attrs={"url_path": "energy", "view_path": "near"}),
            Node("view:energy/deep", "view", "Deep page", attrs={"url_path": "energy", "view_path": "deep"}),
            Node("view:energy/link", "view", "Link page", attrs={"url_path": "energy", "view_path": "link"}),
            Node("view:energy/far", "view", "Far page", attrs={"url_path": "energy", "view_path": "far"}),
        ]
    )
    edges.extend(
        [
            Edge("entity:sensor.hop_1", "view:energy/near", "shown_on", "card", "explicit"),
            Edge("entity:sensor.hop_6", "view:energy/deep", "shown_on", "card", "explicit"),
            Edge("view:energy/deep", "view:energy/near", "navigates_to", "card", "explicit", "/energy/near"),
            Edge("view:energy/link", "view:energy/near", "navigates_to", "card", "explicit", "/energy/near"),
            Edge("view:energy/far", "view:energy/link", "navigates_to", "card", "explicit", "/energy/link"),
        ]
    )
    db = Database(tmp_path / "map.db")
    db.migrate()
    db.apply_snapshot(nodes, edges, ha_version="2026.12.2", duration_ms=1, warnings=[], record_changes=False)
    with db._lock:
        result = impact(db._conn, "device:inverter")
    direct = {row["node"]["node_id"]: row for row in result["direct"]}
    chain = {row["node"]["node_id"]: row for row in result["chain"]}
    links = {row["node"]["node_id"] for row in result["links"]}
    assert "view:energy/near" in chain
    assert chain["view:energy/near"]["rel"] == "shown_on"
    assert chain["view:energy/near"]["depth"] == 2
    assert "view:energy/deep" in chain
    assert chain["view:energy/deep"]["rel"] == "shown_on"
    assert chain["view:energy/deep"]["depth"] > 6
    assert "entity:sensor.hop_1" in direct
    assert "view:energy/link" not in direct and "view:energy/link" not in chain
    assert "view:energy/far" not in direct and "view:energy/far" not in chain
    by_link = {row["node"]["node_id"]: row for row in result["links"]}
    assert by_link["view:energy/link"]["depth"] == 1
    assert by_link["view:energy/far"]["depth"] == 2
    assert "Near page" in by_link["view:energy/far"]["detail"]
    assert "far page" not in result["summary"].lower()


def test_perform_action_is_read_like_a_service():
    refs = extract_refs(
        {
            "cards": [
                {
                    "type": "custom:button-card",
                    "entity": "media_player.sonos",
                    "tap_action": {
                        "action": "perform-action",
                        "perform_action": "script.sonos_toggle_mute",
                        "target": {"entity_id": "media_player.sonos"},
                        "data": {"entity_id": "media_player.kitchen"},
                    },
                    "hold_action": {
                        "action": "perform-action",
                        "perform_action": "script.hold_mute",
                        "target": {"entity_id": ["media_player.bedroom"]},
                    },
                    "double_tap_action": {
                        "action": "perform-action",
                        "perform_action": "{{ 'script.double_mute' }}",
                        "data": {"entity_id": "light.kitchen"},
                    },
                },
                {
                    "type": "tile",
                    "tap_action": {
                        "action": "perform-action",
                        "perform_action": "light.turn_on",
                        "target": {"entity_id": "light.sofa"},
                    },
                },
            ]
        },
        root_where="card",
    )
    assert _dst(refs, "entity", "media_player.sonos")
    assert any(ref.rel == "shows" for ref in _dst(refs, "entity", "media_player.sonos"))
    assert any(ref.rel == "controls" for ref in _dst(refs, "entity", "media_player.sonos"))
    assert _dst(refs, "entity", "script.sonos_toggle_mute")[0].rel == "calls"
    assert _dst(refs, "entity", "script.hold_mute")[0].rel == "calls"
    assert _dst(refs, "entity", "script.double_mute")[0].rel == "calls"
    assert _dst(refs, "entity", "media_player.kitchen")[0].rel == "controls"
    assert _dst(refs, "entity", "media_player.bedroom")[0].rel == "controls"
    assert _dst(refs, "entity", "light.kitchen")[0].rel == "controls"
    assert _dst(refs, "entity", "light.sofa")[0].rel == "controls"
    assert _dst(refs, "entity", "light.turn_on") == []
    assert all(ref.dst != "perform-action" for ref in refs)


def test_visibility_keeps_the_card_on_the_view_and_checks_the_condition():
    refs = extract_refs(
        {
            "cards": [
                {
                    "type": "tile",
                    "entity": "binary_sensor.kitchen_window",
                    "visibility": [
                        {"condition": "state", "entity": "binary_sensor.kitchen_window", "state": "on"},
                        {"condition": "numeric_state", "entity_id": "sensor.temperature", "above": 25},
                    ],
                },
                {
                    "type": "conditional",
                    "conditions": [
                        {"condition": "state", "entity": "light.bed_light", "state": "on"}
                    ],
                    "card": {
                        "type": "entities",
                        "entities": ["light.bed_light", "cover.kitchen_window"],
                    },
                },
                {
                    "type": "button",
                    "entity": "light.kitchen",
                    "visibility": [{"entity": "binary_sensor.door", "state": "on"}],
                },
                {
                    "type": "markdown",
                    "content": "Only a condition",
                    "visibility": [
                        {"condition": "state", "entity": "input_boolean.guest", "state": "on"}
                    ],
                },
                {
                    "type": "entities",
                    "entities": [
                        {
                            "type": "conditional",
                            "conditions": [
                                {"condition": "state", "entity": "input_boolean.show", "state": "on"}
                            ],
                            "row": {"entity": "light.hall"},
                        }
                    ],
                },
                {
                    "condition": "state",
                    "entity": "input_boolean.wrap",
                    "state": "on",
                    "row": {"entity": "light.wrapped"},
                },
            ]
        },
        root_where="card",
    )

    def rels(entity_id):
        return {ref.rel for ref in _dst(refs, "entity", entity_id)}

    assert rels("binary_sensor.kitchen_window") == {"shows", "checks"}
    assert rels("sensor.temperature") == {"checks"}
    assert rels("light.bed_light") == {"shows", "checks"}
    assert rels("cover.kitchen_window") == {"shows"}
    assert rels("light.kitchen") == {"shows"}
    assert rels("binary_sensor.door") == {"checks"}
    assert rels("input_boolean.guest") == {"checks"}
    assert rels("light.hall") == {"shows"}
    assert rels("input_boolean.show") == {"checks"}
    assert rels("light.wrapped") == {"shows"}
    assert rels("input_boolean.wrap") == {"checks"}


def test_navigation_links_follow_several_hops(tmp_path):
    sensor = Node(
        "entity:sensor.microwave_power",
        "entity",
        "Microwave power",
        domain="sensor",
        attrs={"entity_id": "sensor.microwave_power"},
    )
    device = Node("device:microwave", "device", "Microwave")
    pages = {
        "microwave": "Microwave",
        "space": "Space heater",
        "water": "Water heater",
        "energy": "Energy",
        "looneybin": "Looneybin",
        "hop3": "Hop three",
        "hop4": "Hop four",
        "hop5": "Hop five",
        "hop6": "Hop six",
    }
    nodes = [device, sensor]
    edges = [Edge(sensor.node_id, device.node_id, "belongs_to_device", "registry", "explicit")]
    for path, name in pages.items():
        nodes.append(Node(f"view:house/{path}", "view", name, attrs={"url_path": "house", "view_path": path}))
    for path in ("microwave", "space", "water"):
        edges.append(Edge(sensor.node_id, f"view:house/{path}", "shown_on", "card", "explicit"))
    for target in ("microwave", "space", "water"):
        edges.append(Edge(f"view:house/energy", f"view:house/{target}", "navigates_to", "card", "explicit", f"/house/{target}"))
    edges.extend(
        [
            Edge("view:house/looneybin", "view:house/energy", "navigates_to", "card", "explicit", "/house/energy"),
            Edge("view:house/energy", "view:house/looneybin", "navigates_to", "card", "explicit", "/house/looneybin"),
            Edge("view:house/hop3", "view:house/looneybin", "navigates_to", "card", "explicit"),
            Edge("view:house/hop4", "view:house/hop3", "navigates_to", "card", "explicit"),
            Edge("view:house/hop5", "view:house/hop4", "navigates_to", "card", "explicit"),
            Edge("view:house/hop6", "view:house/hop5", "navigates_to", "card", "explicit"),
        ]
    )
    db = Database(tmp_path / "map.db")
    db.migrate()
    db.apply_snapshot(nodes, edges, ha_version="2026.12.2", duration_ms=1, warnings=[], record_changes=False)
    with db._lock:
        result = impact(db._conn, "device:microwave")
    direct = {row["node"]["node_id"] for row in result["direct"]}
    chain = {row["node"]["node_id"] for row in result["chain"]}
    links = {row["node"]["node_id"]: row for row in result["links"]}
    for path in ("microwave", "space", "water"):
        assert f"view:house/{path}" in direct
        assert f"view:house/{path}" not in links
    assert "view:house/energy" not in direct | chain
    assert links["view:house/energy"]["depth"] == 1
    assert links["view:house/energy"]["detail"] in {"Microwave", "Space heater", "Water heater"}
    assert links["view:house/looneybin"]["depth"] == 2
    assert links["view:house/looneybin"]["detail"].startswith("Energy → ")
    assert links["view:house/hop3"]["depth"] == 3
    assert links["view:house/hop4"]["depth"] == 4
    assert links["view:house/hop5"]["depth"] == 5
    assert "view:house/hop6" not in links
    assert "looneybin" not in result["summary"].lower()
