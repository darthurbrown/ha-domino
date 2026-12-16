from app.parser import extract_refs


def _dst(refs, kind, dst):
    return [ref for ref in refs if ref.dst_kind == kind and ref.dst == dst]


def test_direct_trigger_condition_action_and_script_call():
    refs = extract_refs(
        {
            "triggers": [{"trigger": "state", "entity_id": "binary_sensor.hall_motion", "to": "on"}],
            "conditions": [
                {"condition": "numeric_state", "entity_id": "sensor.hall_illuminance", "below": 30}
            ],
            "actions": [
                {"action": "script.evening_lights"},
                {"action": "light.turn_on", "target": {"entity_id": ["light.kitchen_main", "light.living_room"]}},
            ],
        }
    )
    assert _dst(refs, "entity", "binary_sensor.hall_motion")[0].rel == "triggers"
    assert _dst(refs, "entity", "binary_sensor.hall_motion")[0].confidence == "explicit"
    assert _dst(refs, "entity", "sensor.hall_illuminance")[0].rel == "checks"
    assert _dst(refs, "entity", "script.evening_lights")[0].rel == "calls"
    assert {ref.dst for ref in _dst(refs, "entity", "light.kitchen_main")}
    kitchen = _dst(refs, "entity", "light.kitchen_main")[0]
    assert kitchen.rel == "controls"
    assert kitchen.where_found == "action"


def test_old_style_service_and_platform_keys():
    refs = extract_refs(
        {
            "trigger": [{"platform": "state", "entity_id": "binary_sensor.hall_motion", "to": "on"}],
            "action": [{"service": "script.evening_lights"}],
        }
    )
    assert _dst(refs, "entity", "binary_sensor.hall_motion")[0].rel == "triggers"
    assert _dst(refs, "entity", "script.evening_lights")[0].rel == "calls"


def test_template_literals_are_not_treated_as_explicit_fields():
    refs = extract_refs(
        {
            "id": "auto_morning",
            "alias": "Morning brief",
            "triggers": [{"trigger": "time", "at": "07:30:00"}],
            "actions": [
                {
                    "action": "{{ 'script.announce' if is_state('input_boolean.guest_mode', 'off') else 'script.announce' }}",
                    "data": {
                        "message": (
                            "Office {{ states('sensor.office_temperature') }} "
                            "Grid {{ states.sensor.grid_power }} "
                            "Battery {{ state_attr('sensor.battery_soc', 'friendly_name') }}"
                        )
                    },
                }
            ],
        }
    )
    explicit = [ref for ref in refs if ref.confidence == "explicit" and ref.dst_kind == "entity"]
    assert explicit == []
    assert _dst(refs, "entity", "input_boolean.guest_mode")[0].confidence == "template"
    assert _dst(refs, "entity", "input_boolean.guest_mode")[0].rel == "reads_in_template"
    assert _dst(refs, "entity", "sensor.office_temperature")[0].confidence == "template"
    assert _dst(refs, "entity", "sensor.grid_power")[0].where_found == "template"
    assert _dst(refs, "entity", "sensor.battery_soc")[0].confidence == "template"
    calls = _dst(refs, "entity", "script.announce")
    assert calls and calls[0].rel == "calls" and calls[0].confidence == "template"


def test_dynamic_template_is_not_guessed():
    refs = extract_refs(
        {
            "actions": [
                {
                    "action": "script.announce",
                    "data": {
                        "message": (
                            "{% set area = 'office' %}"
                            "{{ states('sensor.office_temperature') }} "
                            "{{ states('sensor.' ~ area ~ '_temperature') }}"
                        )
                    },
                }
            ]
        }
    )
    dynamic = [ref for ref in refs if ref.confidence == "dynamic"]
    assert len(dynamic) == 1
    assert dynamic[0].dst_kind == "dynamic"
    assert "sensor." in dynamic[0].dst
    guessed = [
        ref
        for ref in refs
        if ref.dst_kind == "entity" and ref.dst not in {"sensor.office_temperature", "script.announce"}
    ]
    assert guessed == []
    assert _dst(refs, "entity", "sensor.office_temperature")[0].confidence == "template"


def test_dynamic_service_name_is_not_resolved():
    refs = extract_refs({"actions": [{"action": "{{ 'script.' ~ which }}"}]})
    assert all(ref.dst_kind != "entity" for ref in refs)
    assert any(ref.confidence == "dynamic" and ref.rel == "calls" for ref in refs)


def test_scene_entity_keys_and_dashboard_cards():
    scene = extract_refs(
        {"entities": {"light.kitchen_main": "off", "light.living_room": {"state": "on", "brightness": 40}}},
        root_where="action",
    )
    assert {ref.dst for ref in scene if ref.dst_kind == "entity"} == {"light.kitchen_main", "light.living_room"}

    dashboard = extract_refs(
        {
            "title": "Home",
            "path": "home",
            "cards": [
                {"type": "markdown", "content": "Now {{ states('sensor.office_temperature') }} [Garage](/wall-home/garage)"},
                {
                    "type": "entities",
                    "entities": ["light.kitchen_main", {"entity": "binary_sensor.hall_motion"}],
                },
                {
                    "type": "horizontal-stack",
                    "cards": [
                        {
                            "type": "button",
                            "entity": "script.goodnight",
                            "tap_action": {"action": "call-service", "service": "script.ring_doorbell"},
                        }
                    ],
                },
                {
                    "type": "custom:mushroom-template-card",
                    "primary": "{{ states('sensor.battery_soc') }}%",
                    "entity": "sensor.battery_soc",
                },
                {
                    "type": "sections",
                    "sections": [{"cards": [{"type": "custom:apexcharts-card", "series": [{"entity": "sensor.grid_power"}]}]}],
                },
            ],
        },
        root_where="card",
    )
    assert _dst(dashboard, "entity", "sensor.office_temperature")[0].confidence == "template"
    assert _dst(dashboard, "navigation", "/wall-home/garage")
    shown = _dst(dashboard, "entity", "light.kitchen_main")[0]
    assert shown.rel == "shows" and shown.where_found == "card"
    assert _dst(dashboard, "entity", "script.goodnight")[0].rel == "shows"
    assert _dst(dashboard, "entity", "script.ring_doorbell")[0].rel == "calls"
    assert _dst(dashboard, "entity", "sensor.battery_soc")
    assert _dst(dashboard, "entity", "sensor.grid_power")[0].rel == "shows"


def test_events_blueprint_and_device_trigger():
    refs = extract_refs(
        {
            "triggers": [{"trigger": "event", "event_type": "doorbell_pressed"}],
            "actions": [{"event": "house_mode_changed", "event_data": {"mode": "night"}}],
        }
    )
    listen = _dst(refs, "event", "doorbell_pressed")[0]
    fire = _dst(refs, "event", "house_mode_changed")[0]
    assert listen.rel == "listens_event"
    assert fire.rel == "fires_event"

    blueprint = extract_refs(
        {
            "use_blueprint": {
                "path": "homeassistant/motion_light.yaml",
                "input": {
                    "motion_entity": "binary_sensor.hall_motion",
                    "light_target": {"entity_id": "light.kitchen_main", "area_id": "kitchen"},
                },
            }
        }
    )
    assert _dst(blueprint, "blueprint", "homeassistant/motion_light.yaml")[0].rel == "based_on"
    assert _dst(blueprint, "entity", "binary_sensor.hall_motion")
    assert _dst(blueprint, "entity", "light.kitchen_main")
    assert _dst(blueprint, "area", "kitchen")

    device = extract_refs(
        {"triggers": [{"trigger": "device", "device_id": "dev_motion_hall", "type": "motion"}]}
    )
    assert _dst(device, "device", "dev_motion_hall")[0].rel == "triggers"
