"""Cedar House, a fictional Home Assistant.

The dicts below are the unwrapped results of the read-only WebSocket and REST
calls. Addresses are from the documentation range 192.0.2.0/24, MAC addresses
are locally administered, and serial numbers start with DEMO-.
"""

from __future__ import annotations

import copy
from datetime import date, timedelta


def current_raw() -> dict:
    return _home(include_matter=True, include_solar=True, include_porch=False, motion_state="unavailable", nut_state="setup_retry")


def previous_raw(current: dict | None = None) -> dict:
    """The refresh before this one: a porch light that has since been removed,
    no Matter bulb yet, and the UPS integration still loaded.
    """
    raw = copy.deepcopy(current or current_raw())
    raw["devices"] = [device for device in raw["devices"] if device["id"] != "dev_matter_bed"]
    raw["entities"] = [
        entity
        for entity in raw["entities"]
        if entity["entity_id"] not in {"light.bedroom", "automation.solar_export_alert"}
        and entity.get("device_id") != "dev_matter_bed"
    ]
    raw["states"] = [
        state
        for state in raw["states"]
        if state["entity_id"] not in {"light.bedroom", "automation.solar_export_alert"}
    ]
    raw["automation_index"] = [
        item for item in raw["automation_index"] if item["config_id"] != "auto_solar"
    ]
    for state in raw["states"]:
        if state["entity_id"] == "binary_sensor.bedroom_motion":
            state["state"] = "off"
        if state["entity_id"] == "sensor.solar_power":
            state["state"] = "612"
        if state["entity_id"] == "sensor.battery_soc":
            state["state"] = "79"
        if state["entity_id"] == "sensor.office_temperature":
            state["state"] = "21.2"
    for entry in raw["config_entries"]:
        if entry["entry_id"] == "ce_nut":
            entry["state"] = "loaded"
            entry["reason"] = None
    for scene in raw["scene_index"]:
        if scene["config_id"] == "scene_night":
            scene["config"]["entities"].pop("light.bedroom", None)
    energy = raw["dashboard_configs"]["energy-dash"]
    cards = energy["views"][0]["sections"][0]["cards"]
    energy["views"][0]["sections"][0]["cards"] = [
        card for card in cards if card.get("entity") != "light.bedroom"
    ]
    raw["devices"].append(_porch_device())
    raw["entities"].append(
        _entity("light.porch", "Porch light", "shelly", device_id="dev_porch", config_entry_id="ce_shelly")
    )
    raw["states"].append(_state("light.porch", "on", friendly_name="Porch light"))
    raw["entities"].append(
        _entity(
            "automation.porch_welcome",
            "Porch welcome",
            "automation",
        )
    )
    raw["states"].append(
        _state(
            "automation.porch_welcome",
            "on",
            friendly_name="Porch welcome",
            id="auto_porch",
            last_triggered="2026-12-14T22:10:00+00:00",
        )
    )
    raw["automation_index"].append(
        {
            "entity_id": "automation.porch_welcome",
            "config_id": "auto_porch",
            "config": {
                "id": "auto_porch",
                "alias": "Porch welcome",
                "triggers": [
                    {"trigger": "state", "entity_id": "binary_sensor.hall_motion", "to": "on"}
                ],
                "actions": [
                    {"action": "light.turn_on", "target": {"entity_id": "light.porch"}}
                ],
            },
        }
    )
    return raw


def inventory_rows() -> list[dict]:
    today = date.today()
    return [
        _manual(
            "device:dev_hue_bridge",
            purchase=today - timedelta(days=700),
            store="Northwind Electric",
            order="NW-10021",
            price="59.99",
            warranty=today + timedelta(days=70),
            notes="Hall cupboard, documentation sample.",
        ),
        _manual(
            "device:dev_sunforge",
            purchase=today - timedelta(days=400),
            store="SunForge Direct",
            order="SF-42",
            price="420.00",
            warranty=today + timedelta(days=120),
            notes="Garage wall. Fictional installer.",
        ),
        _manual(
            "device:dev_ups",
            purchase=today - timedelta(days=900),
            store="PowerKeep Store",
            order="PK-9",
            price="189.00",
            warranty=today - timedelta(days=200),
            notes="Under the office desk.",
        ),
        _manual(
            "device:dev_shelly_fridge",
            purchase=today - timedelta(days=200),
            store="Example Parts Co",
            order="EP-5541",
            price="18.50",
            warranty=today + timedelta(days=400),
            notes="Garage fridge.",
        ),
        _manual(
            "device:dev_motion_hall",
            purchase=today - timedelta(days=30),
            store="Example Parts Co",
            order="EP-5600",
            price="15.00",
            warranty=today + timedelta(days=700),
            notes="",
        ),
        _manual(
            "device:dev_tv_local",
            purchase=today - timedelta(days=80),
            store="Example Parts Co",
            order="EP-5700",
            price="499.00",
            warranty=today + timedelta(days=280),
            notes="Living room cabinet. Documentation sample.",
        ),
        _manual(
            "device:dev_ups_snmp",
            purchase=today - timedelta(days=900),
            store="PowerKeep Store",
            order="PK-9",
            price="189.00",
            warranty=today - timedelta(days=200),
            notes="Same UPS as the NUT record.",
        ),
    ]


def _home(*, include_matter: bool, include_solar: bool, include_porch: bool, motion_state: str, nut_state: str) -> dict:
    devices = [
        _device(
            "dev_hue_bridge",
            "Hue Bridge",
            manufacturer="Signify",
            model="BSB002",
            area_id="hall",
            config_entries=["ce_hue"],
            sw_version="1.68.0",
            serial_number="DEMO-HUE-001",
            mac="02:00:00:00:00:01",
            ip="192.0.2.10",
        ),
        _device(
            "dev_hue_kitchen",
            "Kitchen main light",
            manufacturer="Signify",
            model="LCA001",
            area_id="kitchen",
            config_entries=["ce_hue"],
            via_device_id="dev_hue_bridge",
            serial_number="DEMO-HUE-010",
        ),
        _device(
            "dev_hue_living",
            "Living room light",
            manufacturer="Signify",
            model="LWB010",
            area_id="living",
            config_entries=["ce_hue"],
            via_device_id="dev_hue_bridge",
            serial_number="DEMO-HUE-011",
        ),
        _device(
            "dev_shelly_fridge",
            "Garage fridge plug",
            manufacturer="Shelly",
            model="SNPL-001",
            area_id="garage",
            config_entries=["ce_shelly"],
            sw_version="1.14.0",
            serial_number="DEMO-SH-021",
            mac="02:00:00:00:00:02",
            ip="192.0.2.21",
        ),
        _device(
            "dev_shelly_office",
            "Office lamp plug",
            manufacturer="Shelly",
            model="SNPL-001",
            area_id="office",
            config_entries=["ce_shelly"],
            serial_number="DEMO-SH-022",
            mac="02:00:00:00:00:03",
            ip="192.0.2.22",
        ),
        _device(
            "dev_020000c3da01",
            "Hall plug",
            manufacturer="Shelly",
            model="Plug US",
            area_id="hall",
            config_entries=["ce_shelly"],
            serial_number="DEMO-SH-088",
            mac="02:00:00:c3:da:01",
            ip="198.51.100.77",
        ),
        _device(
            "dev_zha",
            "Zigbee coordinator",
            manufacturer="Silicon Labs",
            model="ZBT-2",
            area_id="office",
            config_entries=["ce_zha"],
            serial_number="DEMO-ZB-001",
        ),
        _device(
            "dev_motion_hall",
            "Hall motion",
            manufacturer="Third Reality",
            model="3RMS16BZ",
            area_id="hall",
            config_entries=["ce_zha"],
            via_device_id="dev_zha",
            serial_number="DEMO-MO-001",
        ),
        _device(
            "dev_climate_office",
            "Office climate",
            manufacturer="Aqara",
            model="WSDCGQ11LM",
            area_id="office",
            config_entries=["ce_zha"],
            via_device_id="dev_zha",
            serial_number="DEMO-TH-001",
        ),
        _device(
            "dev_door_garage",
            "Garage door",
            manufacturer="Aqara",
            model="MCCGQ11LM",
            area_id="garage",
            config_entries=["ce_zha"],
            via_device_id="dev_zha",
            serial_number="DEMO-DR-001",
        ),
        _device(
            "dev_motion_bed",
            "Bedroom motion",
            manufacturer="Aqara",
            model="RTCGQ11LM",
            area_id="bedroom",
            config_entries=["ce_zha"],
            via_device_id="dev_zha",
            serial_number="DEMO-MO-002",
        ),
        _device(
            "dev_sunforge",
            "SunForge inverter",
            manufacturer="SunForge",
            model="SF-3",
            area_id="garage",
            config_entries=["ce_sunforge"],
            sw_version="3.2.0",
            serial_number="DEMO-SF-001",
            mac="02:00:00:00:00:0A",
            ip="192.0.2.40",
            labels=["critical"],
        ),
        {
            "id": "dev_sunforge_pv",
            "name": "PV channel 1",
            "manufacturer": "SunForge",
            "model": "SF-3 channel",
            "area_id": "garage",
            "parent_device_id": "dev_sunforge",
            "labels": [],
        },
        _device(
            "dev_ups",
            "PowerKeep UPS",
            manufacturer="PowerKeep",
            model="PK-1500",
            area_id="office",
            config_entries=["ce_nut"],
            serial_number="DEMO-UPS-001",
            mac="02:00:00:00:00:0B",
            ip="192.0.2.50",
            labels=["critical"],
        ),
        _device(
            "dev_ups_snmp",
            "PowerKeep UPS SNMP",
            manufacturer="PowerKeep",
            model="PK-1500",
            area_id="office",
            config_entries=["ce_snmp"],
            serial_number="DEMO-UPS-001",
            mac="02:00:00:00:00:0B",
            ip="192.0.2.50",
        ),
        _device(
            "dev_tv_local",
            "Living room TV",
            manufacturer="ExampleCast",
            model="EC-55",
            area_id="living",
            config_entries=["ce_cast"],
            serial_number="DEMO-TV-001",
            mac="02:00:00:00:00:10",
            ip="192.0.2.60",
        ),
        _device(
            "dev_tv_homekit",
            "Living Room Television",
            manufacturer="ExampleCast",
            model="EC-55",
            area_id="living",
            config_entries=["ce_homekit"],
            serial_number="DEMO-TV-001",
            mac="02:00:00:00:00:10",
            identifiers=[["homekit_controller", "demo-dev_tv_homekit"]],
        ),
        _device(
            "dev_phone",
            "Jordan's phone",
            manufacturer="Example",
            model="Phone",
            area_id=None,
            config_entries=["ce_mobile"],
        ),
        _device(
            "dev_shelf_charger",
            "Shelf charger",
            manufacturer="Example",
            model="Seasonal plug",
            area_id="living",
            config_entries=["ce_shelly"],
            labels=["occasional"],
        ),
        _device(
            "dev_smart_plug",
            "Smart Plug",
            manufacturer="Acme",
            model="Acme Plug 1",
            area_id="living",
            config_entries=["ce_shelly"],
            serial_number="DEMO-AC-001",
        ),
        _device(
            "dev_media_player",
            'Media Player "Living Room"',
            manufacturer="ExampleCast",
            model="EC-Sound",
            area_id="living",
            config_entries=["ce_cast"],
            serial_number="DEMO-MP-001",
        ),
        _device(
            "dev_ha_core",
            "Home Assistant Core",
            manufacturer="Home Assistant",
            model="Home Assistant Core",
            area_id=None,
            config_entries=["ce_core"],
            entry_type="service",
        ),
        _device(
            "dev_addon_mqtt",
            "Mosquitto broker",
            manufacturer="Home Assistant",
            model="Supervisor add-on",
            area_id=None,
            config_entries=["ce_hassio"],
            entry_type="service",
        ),
        _device(
            "dev_hass_bridge",
            "HASS Bridge: Demo",
            manufacturer="Home Assistant",
            model="HomeKit Bridge",
            area_id=None,
            config_entries=["ce_homekit_bridge"],
            identifiers=[["homekit", "demo-hass-bridge"]],
        ),
        _device(
            "dev_retired_plug",
            "Retired plug",
            manufacturer="Acme",
            model="Plug 0",
            area_id="garage",
            config_entries=["ce_smartthings"],
            disabled_by="user",
        ),
        _device(
            "dev_quoted_lamp",
            "Lamp &quot;Hall&quot; &amp; porch",
            manufacturer="Acme",
            model="Lamp 1",
            area_id="hall",
            config_entries=["ce_shelly"],
        ),
    ]
    if include_matter:
        devices.append(
            _device(
                "dev_matter_bed",
                "Bedroom light",
                manufacturer="DemoLight",
                model="Matter bulb",
                area_id="bedroom",
                config_entries=["ce_matter"],
                serial_number="DEMO-MT-001",
            )
        )

    entities = [
        _entity("light.kitchen_main", "Kitchen main light", "hue", device_id="dev_hue_kitchen", config_entry_id="ce_hue"),
        _entity("light.living_room", "Living room light", "hue", device_id="dev_hue_living", config_entry_id="ce_hue"),
        _entity("switch.garage_fridge", "Garage fridge", "shelly", device_id="dev_shelly_fridge", config_entry_id="ce_shelly"),
        _entity("sensor.garage_fridge_power", "Garage fridge power", "shelly", device_id="dev_shelly_fridge", config_entry_id="ce_shelly", device_class="power"),
        _entity("switch.office_lamp", "Office lamp", "shelly", device_id="dev_shelly_office", config_entry_id="ce_shelly"),
        _entity("sensor.office_plug_power", "Office plug power", "shelly", device_id="dev_shelly_office", config_entry_id="ce_shelly", device_class="power"),
        _entity(
            "sensor.shellyplug_020000c3da01_power",
            "Hall plug power",
            "shelly",
            device_id="dev_020000c3da01",
            config_entry_id="ce_shelly",
            device_class="power",
        ),
        _entity(
            "sensor.shellyplug_020000c3da01_ip",
            "Hall plug IP",
            "shelly",
            device_id="dev_020000c3da01",
            config_entry_id="ce_shelly",
        ),
        _entity(
            "sensor.shelly_c3da01_bssid",
            "Hall plug BSSID",
            "shelly",
            device_id="dev_020000c3da01",
            config_entry_id="ce_shelly",
        ),
        _entity("binary_sensor.hall_motion", "Hall motion", "zha", device_id="dev_motion_hall", config_entry_id="ce_zha", device_class="motion"),
        _entity("sensor.hall_illuminance", "Hall illuminance", "zha", device_id="dev_motion_hall", config_entry_id="ce_zha", device_class="illuminance"),
        _entity("sensor.office_temperature", "Office temperature", "zha", device_id="dev_climate_office", config_entry_id="ce_zha", device_class="temperature"),
        _entity("sensor.office_humidity", "Office humidity", "zha", device_id="dev_climate_office", config_entry_id="ce_zha", device_class="humidity", disabled_by="user"),
        _entity("binary_sensor.garage_door", "Garage door", "zha", device_id="dev_door_garage", config_entry_id="ce_zha", device_class="door"),
        _entity("binary_sensor.bedroom_motion", "Bedroom motion", "zha", device_id="dev_motion_bed", config_entry_id="ce_zha", device_class="motion"),
        _entity("sensor.solar_power", "Solar power", "sunforge", device_id="dev_sunforge", config_entry_id="ce_sunforge", device_class="power"),
        _entity("sensor.grid_power", "Grid power", "sunforge", device_id="dev_sunforge", config_entry_id="ce_sunforge", device_class="power"),
        _entity("sensor.battery_soc", "Battery", "sunforge", device_id="dev_sunforge", config_entry_id="ce_sunforge", device_class="battery"),
        _entity("sensor.battery_quantity", "Battery quantity", "sunforge", device_id="dev_sunforge", config_entry_id="ce_sunforge"),
        _entity("sensor.hall_motion_battery", "Battery", "zha", device_id="dev_motion_hall", config_entry_id="ce_zha", device_class="battery"),
        _entity("sensor.bedroom_motion_battery", "Battery", "zha", device_id="dev_motion_bed", config_entry_id="ce_zha", device_class="battery"),
        _entity("sensor.ups_snmp_status", "UPS SNMP status", "snmp", device_id="dev_ups_snmp", config_entry_id="ce_snmp"),
        _entity("media_player.living_room_tv", "Living room TV", "cast", device_id="dev_tv_local", config_entry_id="ce_cast"),
        _entity("sensor.living_room_tv_battery", "Battery", "cast", device_id="dev_tv_local", config_entry_id="ce_cast", device_class="battery"),
        _entity("media_player.living_room_television", "Living Room Television", "homekit", device_id="dev_tv_homekit", config_entry_id="ce_homekit"),
        _entity("remote.living_room_tv", "Living room TV remote", "homekit", device_id="dev_tv_homekit", config_entry_id="ce_homekit"),
        _entity("sensor.pv_channel_1_power", "PV channel 1 power", "sunforge", device_id="dev_sunforge_pv", device_class="power"),
        _entity("sensor.ups_status", "UPS status", "nut", device_id="dev_ups", config_entry_id="ce_nut"),
        _entity("sensor.ups_load", "UPS load", "nut", device_id="dev_ups", config_entry_id="ce_nut", device_class="power"),
        _entity("sensor.ups_battery", "UPS battery", "nut", device_id="dev_ups", config_entry_id="ce_nut", device_class="battery"),
        _entity("switch.shelf_charger", "Shelf charger", "shelly", device_id="dev_shelf_charger", config_entry_id="ce_shelly"),
        _entity("device_tracker.jordan_phone", "Jordan's phone", "mobile_app", device_id="dev_phone", config_entry_id="ce_mobile"),
        _entity("sensor.jordan_phone_battery", "Phone battery", "mobile_app", device_id="dev_phone", config_entry_id="ce_mobile", device_class="battery"),
        _entity("notify.cedar_phone", "Cedar phone", "mobile_app", device_id="dev_phone", config_entry_id="ce_mobile"),
        _entity("input_boolean.guest_mode", "Guest mode", "input_boolean"),
        _entity("input_boolean.loop_source", "Loop source", "input_boolean"),
        _entity("input_boolean.loop_relay", "Loop relay flag", "input_boolean"),
        _entity("input_boolean.loop_hold", "Loop hold", "input_boolean"),
        _entity("input_boolean.loop_parked_a", "Parked loop A", "input_boolean"),
        _entity("input_boolean.loop_parked_b", "Parked loop B", "input_boolean"),
        _entity("input_number.night_brightness", "Night brightness", "input_number"),
        _entity("input_datetime.quiet_hours_start", "Quiet hours start", "input_datetime"),
        _entity("input_datetime.last_seen_stamp", "Last seen stamp", "input_datetime"),
        _entity("counter.garage_door_opens", "Garage door opens", "counter"),
        _entity("timer.porch_light", "Porch light timer", "timer"),
        _entity("group.downstairs_lights", "Downstairs lights", "group"),
        _entity("sensor.daily_solar_energy", "Daily solar energy", "utility_meter", config_entry_id="ce_utility", device_class="energy"),
        _entity("sensor.solar_status", "Solar status", "template", config_entry_id="ce_template"),
        _entity("person.jordan_hale", "Jordan Hale", "person"),
        _entity("zone.home", "Home", "zone"),
    ]
    automations = [
        ("automation.evening_hall_lights", "Evening hall lights", "auto_evening", _evening()),
        ("automation.morning_brief", "Morning brief", "auto_morning", _morning()),
        ("automation.garage_door_chime", "Garage door chime", "auto_door", _door()),
        ("automation.doorbell", "Doorbell", "auto_doorbell", _doorbell()),
        ("automation.goodnight", "Goodnight", "auto_goodnight", _goodnight_auto()),
        ("automation.ups_alert", "UPS alert", "auto_ups", _ups_alert()),
        ("automation.room_temperature_check", "Room temperature check", "auto_dynamic", _dynamic()),
        ("automation.pantry_motion_light", "Pantry motion light", "auto_pantry", _pantry()),
        ("automation.loop_source_watch", "Loop source watch", "auto_loop_source", _loop_source()),
        ("automation.loop_relay_watch", "Loop relay watch", "auto_loop_relay", _loop_relay()),
        ("automation.loop_hold", "Loop hold", "auto_loop_hold", _loop_hold()),
        ("automation.night_mode_echo", "Night mode echo", "auto_night_echo", _night_echo()),
        ("automation.guest_office_off", "Guest office lamp off", "auto_guest_office", _guest_office_off()),
        ("automation.office_lamp_notice", "Office lamp notice", "auto_office_notice", _office_lamp_notice()),
        ("automation.parked_loop_a", "Parked loop A", "auto_parked_a", _parked_loop_a()),
        ("automation.parked_loop_b", "Parked loop B", "auto_parked_b", _parked_loop_b()),
    ]
    if include_solar:
        automations.append(("automation.solar_export_alert", "Solar export alert", "auto_solar", _solar()))
    if include_matter:
        entities.append(
            _entity("light.bedroom", "Bedroom light", "matter", device_id="dev_matter_bed", config_entry_id="ce_matter")
        )
    for entity_id, name, config_id, _config in automations:
        entities.append(_entity(entity_id, name, "automation"))
    scripts = [
        ("script.evening_lights", "Evening lights", "evening_lights", _script_evening()),
        ("script.announce", "Announce", "announce", _script_announce()),
        ("script.goodnight", "Goodnight", "goodnight", _script_goodnight()),
        ("script.ring_doorbell", "Ring doorbell", "ring_doorbell", _script_ring()),
        ("script.loop_relay", "Loop relay", "loop_relay", _script_loop_relay()),
    ]
    for entity_id, name, _config_id, _config in scripts:
        entities.append(_entity(entity_id, name, "script"))
    scenes = [
        ("scene.movie_time", "Movie time", "scene_movie", _scene_movie()),
        ("scene.night", "Night", "scene_night", _scene_night(include_bedroom=include_matter)),
    ]
    for entity_id, name, _config_id, _config in scenes:
        entities.append(_entity(entity_id, name, "scene"))

    states = [
        _state("light.kitchen_main", "on", friendly_name="Kitchen main light"),
        _state("light.living_room", "on", friendly_name="Living room light"),
        _state("switch.garage_fridge", "on", friendly_name="Garage fridge"),
        _state("sensor.garage_fridge_power", "42", friendly_name="Garage fridge power", unit_of_measurement="W", device_class="power"),
        _state("switch.office_lamp", "off", friendly_name="Office lamp"),
        _state("sensor.office_plug_power", "0", friendly_name="Office plug power", unit_of_measurement="W"),
        _state("sensor.shellyplug_020000c3da01_power", "4", friendly_name="Hall plug power", unit_of_measurement="W"),
        _state("sensor.shellyplug_020000c3da01_ip", "198.51.100.77", friendly_name="Hall plug IP"),
        _state("sensor.shelly_c3da01_bssid", "02:00:00:c3:da:01", friendly_name="Hall plug BSSID"),
        _state("binary_sensor.hall_motion", "off", friendly_name="Hall motion", device_class="motion"),
        _state("sensor.hall_illuminance", "12", friendly_name="Hall illuminance", unit_of_measurement="lx"),
        _state("sensor.office_temperature", "21.5", friendly_name="Office temperature", unit_of_measurement="°C"),
        _state("sensor.office_humidity", "unavailable", friendly_name="Office humidity"),
        _state("binary_sensor.garage_door", "off", friendly_name="Garage door"),
        _state("binary_sensor.bedroom_motion", motion_state, friendly_name="Bedroom motion"),
        _state("sensor.solar_power", "640", friendly_name="Solar power", unit_of_measurement="W"),
        _state("sensor.grid_power", "-120", friendly_name="Grid power", unit_of_measurement="W"),
        _state("sensor.battery_soc", "78", friendly_name="Battery", unit_of_measurement="%"),
        _state("sensor.battery_quantity", "1", friendly_name="Battery quantity"),
        _state("sensor.hall_motion_battery", "91", friendly_name="Battery", unit_of_measurement="%"),
        _state("sensor.bedroom_motion_battery", "84", friendly_name="Battery", unit_of_measurement="%"),
        _state("sensor.ups_snmp_status", "online", friendly_name="UPS SNMP status"),
        _state("media_player.living_room_tv", "idle", friendly_name="Living room TV"),
        _state("sensor.living_room_tv_battery", "100", friendly_name="Battery", unit_of_measurement="%"),
        _state("media_player.living_room_television", "idle", friendly_name="Living Room Television"),
        _state("remote.living_room_tv", "on", friendly_name="Living room TV remote"),
        _state("sensor.pv_channel_1_power", "640", friendly_name="PV channel 1 power", unit_of_measurement="W"),
        _state("sensor.ups_status", "unavailable", friendly_name="UPS status"),
        _state("sensor.ups_load", "unavailable", friendly_name="UPS load"),
        _state("sensor.ups_battery", "unavailable", friendly_name="UPS battery"),
        _state("switch.shelf_charger", "unavailable", friendly_name="Shelf charger"),
        _state(
            "device_tracker.jordan_phone",
            "home",
            friendly_name="Jordan's phone",
            latitude=40.0,
            longitude=-74.0,
            gps_accuracy=30,
            source_type="gps",
        ),
        _state("sensor.jordan_phone_battery", "80", friendly_name="Phone battery", unit_of_measurement="%"),
        _state("notify.cedar_phone", "unknown", friendly_name="Cedar phone"),
        _state("input_boolean.guest_mode", "off", friendly_name="Guest mode"),
        _state("input_boolean.loop_source", "off", friendly_name="Loop source"),
        _state("input_boolean.loop_relay", "off", friendly_name="Loop relay flag"),
        _state("input_boolean.loop_hold", "off", friendly_name="Loop hold"),
        _state("input_boolean.loop_parked_a", "off", friendly_name="Parked loop A"),
        _state("input_boolean.loop_parked_b", "off", friendly_name="Parked loop B"),
        _state("input_number.night_brightness", "30", friendly_name="Night brightness"),
        _state("input_datetime.quiet_hours_start", "22:00:00", friendly_name="Quiet hours start"),
        _state("input_datetime.last_seen_stamp", "2026-12-18T19:27:25.228194-05:00", friendly_name="Last seen stamp"),
        _state("counter.garage_door_opens", "4", friendly_name="Garage door opens"),
        _state("timer.porch_light", "idle", friendly_name="Porch light timer"),
        _group_state(),
        _state("sensor.daily_solar_energy", "4.2", friendly_name="Daily solar energy", unit_of_measurement="kWh"),
        _state("sensor.solar_status", "producing", friendly_name="Solar status"),
        _state(
            "person.jordan_hale",
            "home",
            friendly_name="Jordan Hale",
            latitude=40.0,
            longitude=-74.0,
            device_trackers=["device_tracker.jordan_phone"],
        ),
        _state("zone.home", "1", friendly_name="Home", latitude=40.0, longitude=-74.0, radius=100),
    ]
    if include_matter:
        states.append(_state("light.bedroom", "off", friendly_name="Bedroom light"))
    parked = {"automation.parked_loop_a", "automation.parked_loop_b"}
    for entity_id, name, config_id, _config in automations:
        states.append(
            _state(
                entity_id,
                "off" if entity_id in parked else "on",
                friendly_name=name,
                id=config_id,
                last_triggered="2026-12-15T23:00:00+00:00",
            )
        )
    for entity_id, name, config_id, _config in scripts:
        states.append(_state(entity_id, "off", friendly_name=name, last_triggered="2026-12-15T21:00:00+00:00"))
    for entity_id, name, _config_id, _config in scenes:
        states.append(_state(entity_id, "unknown", friendly_name=name))

    return {
        "ha_version": "2026.12.2",
        "ha_time_zone": "America/New_York",
        "warnings": [],
        "floors": [
            {"floor_id": "ground", "name": "Ground", "level": 1, "icon": "mdi:home-floor-1"},
            {"floor_id": "up", "name": "Upstairs", "level": 2, "icon": "mdi:home-floor-2"},
        ],
        "areas": [
            {"area_id": "kitchen", "name": "Kitchen", "floor_id": "ground", "icon": "mdi:pot-steam"},
            {"area_id": "living", "name": "Living room", "floor_id": "ground", "icon": "mdi:sofa"},
            {"area_id": "hall", "name": "Hall", "floor_id": "ground", "icon": "mdi:floor-lamp"},
            {"area_id": "garage", "name": "Garage", "floor_id": "ground", "icon": "mdi:garage"},
            {"area_id": "office", "name": "Office", "floor_id": "up", "icon": "mdi:desk"},
            {"area_id": "bedroom", "name": "Bedroom", "floor_id": "up", "icon": "mdi:bed"},
        ],
        "labels": [
            {"label_id": "critical", "name": "Critical", "color": "red", "icon": "mdi:alert"},
            {"label_id": "night", "name": "Night lights", "color": "indigo", "icon": "mdi:weather-night"},
            {"label_id": "occasional", "name": "Occasional", "color": "amber", "icon": "mdi:calendar-clock"},
        ],
        "config_entries": [
            {"entry_id": "ce_hue", "domain": "hue", "title": "Hue Bridge", "state": "loaded", "source": "zeroconf"},
            {"entry_id": "ce_shelly", "domain": "shelly", "title": "Shelly", "state": "loaded", "source": "zeroconf"},
            {
                "entry_id": "ce_ignore_plug",
                "domain": "shelly",
                "title": "Spare plug",
                "state": "not_loaded",
                "source": "ignore",
            },
            {"entry_id": "ce_mqtt", "domain": "mqtt", "title": "Cedar MQTT", "state": "loaded", "source": "user"},
            {"entry_id": "ce_sunforge", "domain": "sunforge", "title": "SunForge inverter", "state": "loaded", "source": "mqtt"},
            {
                "entry_id": "ce_nut",
                "domain": "nut",
                "title": "PowerKeep UPS",
                "state": nut_state,
                "source": "user",
                "reason": None if nut_state == "loaded" else "Connection refused",
            },
            {"entry_id": "ce_snmp", "domain": "snmp", "title": "PowerKeep SNMP", "state": "loaded", "source": "user"},
            {"entry_id": "ce_cast", "domain": "cast", "title": "Living room TV", "state": "loaded", "source": "zeroconf"},
            {"entry_id": "ce_homekit", "domain": "homekit_controller", "title": "HomeKit Controller", "state": "loaded", "source": "zeroconf"},
            {"entry_id": "ce_homekit_bridge", "domain": "homekit", "title": "HomeKit Bridge", "state": "loaded", "source": "user"},
            {"entry_id": "ce_smartthings", "domain": "smartthings", "title": "smartthings", "state": "loaded", "source": "user"},
            {"entry_id": "ce_mcp", "domain": "mcp", "title": "mcp", "state": "loaded", "source": "user"},
            {"entry_id": "ce_matter", "domain": "matter", "title": "Matter Server", "state": "loaded", "source": "zeroconf"},
            {"entry_id": "ce_zha", "domain": "zha", "title": "Zigbee stick", "state": "loaded", "source": "usb"},
            {"entry_id": "ce_utility", "domain": "utility_meter", "title": "Daily solar", "state": "loaded", "source": "user"},
            {"entry_id": "ce_template", "domain": "template", "title": "Solar status", "state": "loaded", "source": "user"},
            {"entry_id": "ce_mobile", "domain": "mobile_app", "title": "Jordan's phone", "state": "loaded", "source": "registration"},
            {"entry_id": "ce_core", "domain": "homeassistant", "title": 'Home Assistant "Core"', "state": "loaded", "source": "system"},
            {"entry_id": "ce_hassio", "domain": "hassio", "title": "Supervisor", "state": "loaded", "source": "system"},
        ],
        "manifests": [
            {"domain": "hue", "name": "Philips Hue", "dependencies": ["zeroconf"], "iot_class": "local_push"},
            {"domain": "shelly", "name": "Shelly", "dependencies": ["zeroconf"], "iot_class": "local_push"},
            {"domain": "mqtt", "name": "MQTT", "dependencies": [], "iot_class": "local_push"},
            {"domain": "sunforge", "name": "SunForge", "dependencies": ["mqtt"], "iot_class": "local_push"},
            {"domain": "nut", "name": "Network UPS Tools", "dependencies": [], "iot_class": "local_polling"},
            {"domain": "snmp", "name": "SNMP", "dependencies": [], "iot_class": "local_polling"},
            {"domain": "cast", "name": "Google Cast", "dependencies": ["zeroconf"], "iot_class": "local_push"},
            {"domain": "homekit_controller", "name": "HomeKit Controller", "dependencies": ["zeroconf"], "iot_class": "local_push"},
            {"domain": "homekit", "name": "homekit", "dependencies": [], "iot_class": "local_push"},
            {"domain": "smartthings", "name": "smartthings", "dependencies": [], "iot_class": "cloud_push"},
            {"domain": "mcp", "name": "mcp", "dependencies": [], "iot_class": "local_push"},
            {"domain": "matter", "name": "Matter", "dependencies": ["zeroconf"], "iot_class": "local_push"},
            {"domain": "zha", "name": "Zigbee Home Automation", "dependencies": [], "iot_class": "local_polling"},
            {"domain": "zeroconf", "name": "Zero-configuration networking", "dependencies": [], "iot_class": "local_push"},
            {"domain": "template", "name": "Template", "dependencies": [], "iot_class": "local_push"},
            {"domain": "utility_meter", "name": "Utility Meter", "dependencies": [], "iot_class": "local_push"},
            {"domain": "mobile_app", "name": "Mobile App", "dependencies": [], "iot_class": "cloud_push"},
            {"domain": "homeassistant", "name": "Home Assistant", "dependencies": [], "iot_class": "local_push"},
            {"domain": "hassio", "name": "Home Assistant Supervisor", "dependencies": [], "iot_class": "local_push"},
            {"domain": "frontend", "name": "Frontend", "dependencies": ["http"], "iot_class": "local_push"},
            {"domain": "http", "name": "HTTP", "dependencies": [], "iot_class": "local_push"},
        ],
        "devices": devices,
        "entities": entities,
        "states": states,
        "dashboards": [
            {"id": "wall", "url_path": "wall-home", "title": "Wall", "mode": "storage", "show_in_sidebar": True},
            {"id": "energy", "url_path": "energy-dash", "title": "Energy", "mode": "storage", "show_in_sidebar": True},
            {"id": "map", "url_path": "map", "title": "Map", "mode": "storage", "show_in_sidebar": False},
        ],
        "dashboard_configs": {
            "wall-home": _wall_dashboard(),
            "energy-dash": _energy_dashboard(),
            "map": {"strategy": {"type": "map"}},
        },
        "automation_index": [
            {"entity_id": entity_id, "config_id": config_id, "config": config}
            for entity_id, _name, config_id, config in automations
        ],
        "script_index": [
            {"entity_id": entity_id, "config_id": config_id, "config": config}
            for entity_id, _name, config_id, config in scripts
        ],
        "scene_index": [
            {"entity_id": entity_id, "config_id": config_id, "config": config}
            for entity_id, _name, config_id, config in scenes
        ],
        "helpers": {
            "input_boolean": [
                {"id": "guest_mode", "name": "Guest mode", "initial": False},
                {"id": "loop_source", "name": "Loop source", "initial": False},
                {"id": "loop_relay", "name": "Loop relay flag", "initial": False},
                {"id": "loop_hold", "name": "Loop hold", "initial": False},
                {"id": "loop_parked_a", "name": "Parked loop A", "initial": False},
                {"id": "loop_parked_b", "name": "Parked loop B", "initial": False},
            ],
            "input_number": [{"id": "night_brightness", "name": "Night brightness", "min": 1, "max": 100, "initial": 30}],
            "input_datetime": [
                {"id": "quiet_hours_start", "name": "Quiet hours start", "has_time": True},
                {"id": "last_seen_stamp", "name": "Last seen stamp", "has_time": True, "has_date": True},
            ],
            "counter": [{"id": "garage_door_opens", "name": "Garage door opens", "initial": 0, "step": 1}],
            "timer": [{"id": "porch_light", "name": "Porch light timer", "duration": "0:05:00"}],
        },
        "blueprints": {
            "automation": {"homeassistant/motion_light.yaml": {"name": "Motion-activated light"}},
            "script": {},
        },
        "apps": [
            {
                "name": "Mosquitto broker",
                "slug": "core_mosquitto",
                "state": "started",
                "version": "6.5.1",
                "description": "MQTT broker for Cedar House.",
                "repository": "core",
            },
            {
                "name": "Matter Server",
                "slug": "core_matter_server",
                "state": "started",
                "version": "8.1.1",
                "description": "Matter controller.",
                "repository": "core",
            },
            {
                "name": "PowerKeep UPS monitor",
                "slug": "local_powerkeep_nut",
                "state": "started",
                "version": "0.14.0",
                "description": "NUT client for the office UPS.",
                "repository": "local",
            },
            {
                "name": "File editor",
                "slug": "core_configurator",
                "state": "started",
                "version": "5.8.0",
                "description": "Edit configuration files.",
                "repository": "core",
            },
            {
                "name": "Domino for Home Assistant",
                "slug": "local_domino",
                "state": "started",
                "version": "1.1.3",
                "description": "This app.",
                "repository": "local",
            },
        ],
    }


def _evening() -> dict:
    return {
        "id": "auto_evening",
        "alias": "Evening hall lights",
        "description": "Turn on the evening lights when the hall sees motion after dark.",
        "triggers": [
            {"trigger": "state", "entity_id": "binary_sensor.hall_motion", "to": "on"},
            {
                "trigger": "device",
                "domain": "binary_sensor",
                "device_id": "dev_motion_hall",
                "entity_id": "binary_sensor.hall_motion",
                "type": "motion",
            },
        ],
        "conditions": [
            {"condition": "numeric_state", "entity_id": "sensor.hall_illuminance", "below": 30},
            {
                "condition": "template",
                "value_template": "{{ is_state('input_boolean.guest_mode', 'off') }}",
            },
        ],
        "actions": [{"action": "script.evening_lights"}],
        "mode": "single",
    }


def _morning() -> dict:
    # No entity_id fields at all. A Related lookup that only reads direct
    # fields comes back empty; the references are inside the template.
    return {
        "id": "auto_morning",
        "alias": "Morning brief",
        "triggers": [{"trigger": "time", "at": "07:30:00"}],
        "actions": [
            {
                "action": "{{ 'script.announce' if is_state('input_boolean.guest_mode', 'off') else 'script.announce' }}",
                "data": {
                    "message": (
                        "Morning. Office {{ states('sensor.office_temperature') }} C. "
                        "Solar {{ states('sensor.solar_power') }} W. "
                        "Battery {{ state_attr('sensor.battery_soc', 'friendly_name') }} "
                        "at {{ states('sensor.battery_soc') }}. "
                        "Grid {{ states.sensor.grid_power }}."
                    )
                },
            }
        ],
        "mode": "single",
    }


def _solar() -> dict:
    return {
        "id": "auto_solar",
        "alias": "Solar export alert",
        "triggers": [
            {
                "trigger": "template",
                "value_template": "{{ states('sensor.grid_power') | float < -500 and states('sensor.solar_power') | float > 1000 }}",
            }
        ],
        "actions": [
            {
                "action": "script.announce",
                "data": {"message": "Exporting {{ states('sensor.grid_power') }} W"},
            }
        ],
        "mode": "single",
    }


def _door() -> dict:
    return {
        "id": "auto_door",
        "alias": "Garage door chime",
        "triggers": [
            {"trigger": "state", "entity_id": "binary_sensor.garage_door", "from": "off", "to": "on"}
        ],
        "actions": [
            {"action": "counter.increment", "target": {"entity_id": "counter.garage_door_opens"}},
            {"action": "script.announce", "data": {"message": "Garage door opened."}},
        ],
        "mode": "single",
    }


def _doorbell() -> dict:
    return {
        "id": "auto_doorbell",
        "alias": "Doorbell",
        "triggers": [{"trigger": "event", "event_type": "doorbell_pressed"}],
        "actions": [{"action": "script.announce", "data": {"message": "Someone is at the door."}}],
        "mode": "single",
    }


def _goodnight_auto() -> dict:
    return {
        "id": "auto_goodnight",
        "alias": "Goodnight",
        "triggers": [{"trigger": "time", "at": "23:00:00"}],
        "actions": [{"action": "script.goodnight"}],
        "mode": "single",
    }


def _ups_alert() -> dict:
    return {
        "id": "auto_ups",
        "alias": "UPS alert",
        "triggers": [
            {
                "trigger": "template",
                "value_template": "{{ states('sensor.ups_battery') | float(100) < 30 }}",
            }
        ],
        "conditions": [
            {
                "condition": "template",
                "value_template": "{{ states('sensor.ups_load') | float(0) > 20 }}",
            }
        ],
        "actions": [
            {
                "action": "script.announce",
                "data": {
                    "message": "UPS battery {{ states('sensor.ups_battery') }} percent, status {{ states('sensor.ups_status') }}."
                },
            }
        ],
        "mode": "single",
    }


def _dynamic() -> dict:
    return {
        "id": "auto_dynamic",
        "alias": "Room temperature check",
        "triggers": [{"trigger": "time_pattern", "minutes": "/30"}],
        "actions": [
            {
                "action": "script.announce",
                "data": {
                    "message": (
                        "{% set area = 'office' %}"
                        "Office sensor {{ states('sensor.office_temperature') }}. "
                        "Dynamic {{ states('sensor.' ~ area ~ '_temperature') }}."
                    )
                },
            }
        ],
        "mode": "single",
    }


def _pantry() -> dict:
    return {
        "id": "auto_pantry",
        "alias": "Pantry motion light",
        "use_blueprint": {
            "path": "homeassistant/motion_light.yaml",
            "input": {
                "motion_entity": "binary_sensor.hall_motion",
                "light_target": {"entity_id": "light.kitchen_main"},
            },
        },
    }


def _loop_source() -> dict:
    return {
        "id": "auto_loop_source",
        "alias": "Loop source watch",
        "triggers": [{"trigger": "state", "entity_id": "input_boolean.loop_source", "to": "on"}],
        "actions": [{"action": "script.loop_relay"}],
        "mode": "parallel",
    }


def _loop_relay() -> dict:
    return {
        "id": "auto_loop_relay",
        "alias": "Loop relay watch",
        "triggers": [{"trigger": "state", "entity_id": "input_boolean.loop_relay", "to": "on"}],
        "actions": [{"action": "input_boolean.turn_on", "target": {"entity_id": "input_boolean.loop_source"}}],
        "mode": "parallel",
    }


def _loop_hold() -> dict:
    return {
        "id": "auto_loop_hold",
        "alias": "Loop hold",
        "triggers": [{"trigger": "state", "entity_id": "input_boolean.loop_hold", "to": "on"}],
        "conditions": [{"condition": "state", "entity_id": "input_boolean.guest_mode", "state": "off"}],
        "actions": [
            {"delay": {"seconds": 1}},
            {"action": "input_boolean.turn_on", "target": {"entity_id": "input_boolean.loop_hold"}},
        ],
        "mode": "single",
    }


def _night_echo() -> dict:
    return {
        "id": "auto_night_echo",
        "alias": "Night mode echo",
        "triggers": [{"trigger": "event", "event_type": "house_mode_changed"}],
        "actions": [{"action": "script.goodnight"}],
        "mode": "restart",
    }


def _guest_office_off() -> dict:
    return {
        "id": "auto_guest_office",
        "alias": "Guest office lamp off",
        "triggers": [{"trigger": "state", "entity_id": "input_boolean.guest_mode", "to": "on"}],
        "actions": [{"action": "switch.turn_off", "target": {"entity_id": "switch.office_lamp"}}],
        "mode": "single",
    }


def _office_lamp_notice() -> dict:
    return {
        "id": "auto_office_notice",
        "alias": "Office lamp notice",
        "triggers": [{"trigger": "state", "entity_id": "switch.office_lamp", "to": "on"}],
        "actions": [{"action": "script.announce", "data": {"message": "Office lamp is on."}}],
        "mode": "single",
    }


def _parked_loop_a() -> dict:
    return {
        "id": "auto_parked_a",
        "alias": "Parked loop A",
        "triggers": [{"trigger": "state", "entity_id": "input_boolean.loop_parked_a", "to": "on"}],
        "actions": [{"action": "input_boolean.turn_on", "target": {"entity_id": "input_boolean.loop_parked_b"}}],
        "mode": "queued",
    }


def _parked_loop_b() -> dict:
    return {
        "id": "auto_parked_b",
        "alias": "Parked loop B",
        "triggers": [{"trigger": "state", "entity_id": "input_boolean.loop_parked_b", "to": "on"}],
        "actions": [{"action": "input_boolean.turn_on", "target": {"entity_id": "input_boolean.loop_parked_a"}}],
        "mode": "queued",
    }


def _script_loop_relay() -> dict:
    return {
        "alias": "Loop relay",
        "sequence": [
            {"action": "input_boolean.turn_on", "target": {"entity_id": "input_boolean.loop_relay"}},
        ],
        "mode": "queued",
    }


def _script_evening() -> dict:
    return {
        "alias": "Evening lights",
        "sequence": [
            {
                "action": "light.turn_on",
                "target": {"entity_id": ["light.kitchen_main", "light.living_room"]},
                "data": {"brightness_pct": "{{ states('input_number.night_brightness') | int }}"},
            }
        ],
        "mode": "single",
    }


def _script_announce() -> dict:
    return {
        "alias": "Announce",
        "fields": {"message": {"description": "Text to send", "example": "Dinner is ready"}},
        "sequence": [
            {
                "action": "notify.send_message",
                "target": {"entity_id": "notify.cedar_phone"},
                "data": {"message": "{{ message | default('Notice from Cedar House') }}"},
            }
        ],
        "mode": "queued",
    }


def _script_goodnight() -> dict:
    return {
        "alias": "Goodnight",
        "sequence": [
            {"action": "script.announce", "data": {"message": "Good night."}},
            {"action": "scene.turn_on", "target": {"entity_id": "scene.night"}},
            {"action": "light.turn_off", "target": {"entity_id": "group.downstairs_lights"}},
            {"action": "input_boolean.turn_off", "target": {"entity_id": "input_boolean.guest_mode"}},
            {"event": "house_mode_changed", "event_data": {"mode": "night"}},
        ],
        "mode": "single",
    }


def _script_ring() -> dict:
    return {
        "alias": "Ring doorbell",
        "sequence": [
            {"event": "doorbell_pressed"},
            {"action": "script.announce", "data": {"message": "Someone is at the door."}},
        ],
        "mode": "single",
    }


def _scene_movie() -> dict:
    return {
        "id": "scene_movie",
        "name": "Movie time",
        "entities": {
            "light.living_room": {"state": "on", "brightness": 40},
            "light.kitchen_main": "off",
        },
    }


def _scene_night(include_bedroom: bool) -> dict:
    entities = {"light.kitchen_main": "off", "light.living_room": "off"}
    if include_bedroom:
        entities["light.bedroom"] = {"state": "on", "brightness": 20}
    return {"id": "scene_night", "name": "Night", "entities": entities}


def _wall_dashboard() -> dict:
    return {
        "views": [
            {
                "title": "Home",
                "path": "home",
                "cards": [
                    {
                        "type": "markdown",
                        "content": "Cedar House is {{ states('sensor.office_temperature') }} C. [Garage](/wall-home/garage)",
                    },
                    {
                        "type": "entities",
                        "title": "Downstairs",
                        "entities": [
                            "light.kitchen_main",
                            "light.living_room",
                            {"entity": "binary_sensor.hall_motion", "name": "Hall"},
                            "sensor.solar_power",
                        ],
                        "visibility": [
                            {
                                "condition": "numeric_state",
                                "entity": "sensor.office_temperature",
                                "above": "sensor.hall_illuminance",
                            }
                        ],
                    },
                    {
                        "type": "horizontal-stack",
                        "cards": [
                            {
                                "type": "button",
                                "name": "Goodnight",
                                "entity": "script.goodnight",
                                "tap_action": {"action": "call-service", "service": "script.goodnight"},
                            },
                            {
                                "type": "button",
                                "name": "Garage",
                                "tap_action": {"action": "navigate", "navigation_path": "/wall-home/garage"},
                            },
                        ],
                    },
                    {
                        "type": "custom:mushroom-template-card",
                        "primary": "{{ states('sensor.battery_soc') }}%",
                        "secondary": "{{ states('sensor.solar_power') }} W",
                        "entity": "sensor.battery_soc",
                    },
                ],
            },
            {
                "title": "Garage",
                "path": "garage",
                "cards": [
                    {
                        "type": "entities",
                        "entities": [
                            "switch.garage_fridge",
                            "sensor.garage_fridge_power",
                            "binary_sensor.garage_door",
                            "sensor.solar_power",
                            "sensor.pv_channel_1_power",
                        ],
                    },
                    {
                        "type": "button",
                        "name": "Doorbell",
                        "tap_action": {"action": "call-service", "service": "script.ring_doorbell"},
                    },
                ],
            },
        ]
    }


def _energy_dashboard() -> dict:
    return {
        "views": [
            {
                "type": "sections",
                "title": "Overview",
                "path": "overview",
                "visibility": [
                    {"condition": "state", "entity": "binary_sensor.bedroom_motion", "state": "off"},
                ],
                "badges": [
                    {
                        "type": "entity",
                        "entity": "person.jordan_hale",
                        "visibility": [
                            {
                                "condition": "state",
                                "entity_id": "device_tracker.jordan_phone",
                                "state": "home",
                            }
                        ],
                    }
                ],
                "sections": [
                    {
                        "type": "grid",
                        "visibility": [
                            {
                                "condition": "and",
                                "conditions": [
                                    {
                                        "condition": "state",
                                        "entity": "input_boolean.guest_mode",
                                        "state": "off",
                                    },
                                    {
                                        "condition": "or",
                                        "conditions": {
                                            "condition": "numeric_state",
                                            "entity_id": "sensor.battery_soc",
                                            "above": 20,
                                        },
                                    },
                                    {
                                        "condition": "not",
                                        "conditions": [
                                            {
                                                "condition": "state",
                                                "entity_id": ["binary_sensor.garage_door"],
                                                "state": "on",
                                            }
                                        ],
                                    },
                                ],
                            }
                        ],
                        "cards": [
                            {
                                "type": "sensor",
                                "entity": "sensor.solar_power",
                                "visibility": [
                                    {
                                        "condition": "numeric_state",
                                        "entity_id": "sensor.grid_power",
                                        "below": "sensor.solar_status",
                                    },
                                    {
                                        "condition": "state",
                                        "entity": "input_boolean.guest_mode",
                                        "state_not": ["on", "binary_sensor.hall_motion"],
                                    },
                                    {
                                        "condition": "template",
                                        "value_template": "{{ states('sensor.ups_status') not in ['unavailable', 'unknown'] }}",
                                    },
                                    {
                                        "condition": "zone",
                                        "entity_id": "person.jordan_hale",
                                        "zone": "zone.home",
                                    },
                                ],
                            },
                            {"type": "sensor", "entity": "sensor.grid_power"},
                            {"type": "sensor", "entity": "sensor.daily_solar_energy"},
                            {"type": "sensor", "entity": "sensor.solar_status"},
                            {
                                "type": "custom:apexcharts-card",
                                "series": [
                                    {"entity": "sensor.solar_power"},
                                    {"entity": "sensor.grid_power"},
                                ],
                            },
                            {
                                "type": "custom:button-card",
                                "entity": "light.bedroom",
                                "name": "Bedroom {{ states('sensor.battery_soc') }}",
                            },
                            {
                                "type": "button",
                                "name": "Back to the wall",
                                "tap_action": {"action": "navigate", "navigation_path": "/wall-home/home"},
                            },
                        ]
                    }
                ],
            }
        ]
    }


def _device(
    device_id: str,
    name: str,
    *,
    manufacturer: str,
    model: str,
    area_id: str | None,
    config_entries: list[str],
    via_device_id: str | None = None,
    sw_version: str | None = None,
    serial_number: str | None = None,
    mac: str | None = None,
    ip: str | None = None,
    labels: list[str] | None = None,
    entry_type: str | None = None,
    disabled_by: str | None = None,
    identifiers: list | None = None,
) -> dict:
    device = {
        "id": device_id,
        "name": name,
        "name_by_user": None,
        "manufacturer": manufacturer,
        "model": model,
        "sw_version": sw_version,
        "hw_version": None,
        "serial_number": serial_number,
        "area_id": area_id,
        "config_entries": config_entries,
        "connections": [],
        "identifiers": identifiers or [[config_entries[0].removeprefix("ce_"), f"demo-{device_id}"]],
        "via_device_id": via_device_id,
        "disabled_by": disabled_by,
        "labels": labels or [],
        "entry_type": entry_type,
    }
    if mac:
        device["connections"].append(["mac", mac])
    if ip:
        device["connections"].append(["ip", ip])
        device["configuration_url"] = f"http://{ip}/"
    return device


def _porch_device() -> dict:
    return _device(
        "dev_porch",
        "Porch light",
        manufacturer="Shelly",
        model="SNPL-001",
        area_id="hall",
        config_entries=["ce_shelly"],
        serial_number="DEMO-SH-099",
        mac="02:00:00:00:00:09",
        ip="192.0.2.19",
    )


def _entity(
    entity_id: str,
    name: str,
    platform: str,
    *,
    device_id: str | None = None,
    config_entry_id: str | None = None,
    device_class: str | None = None,
    disabled_by: str | None = None,
) -> dict:
    return {
        "entity_id": entity_id,
        "unique_id": entity_id.replace(".", "_"),
        "platform": platform,
        "device_id": device_id,
        "area_id": None,
        "disabled_by": disabled_by,
        "hidden_by": None,
        "entity_category": None,
        "name": name,
        "original_name": name,
        "icon": None,
        "labels": [],
        "config_entry_id": config_entry_id,
        "device_class": device_class,
        "options": {},
    }


def _group_state() -> dict:
    state = _state("group.downstairs_lights", "on", friendly_name="Downstairs lights")
    state["attributes"]["entity_id"] = ["light.kitchen_main", "light.living_room"]
    return state


def _state(entity_id: str, value: str, **attributes) -> dict:
    return {
        "entity_id": entity_id,
        "state": value,
        "attributes": attributes,
        "last_changed": "2026-12-16T03:00:00+00:00",
        "last_updated": "2026-12-16T03:00:00+00:00",
    }


def _manual(node_id: str, *, purchase: date, store: str, order: str, price: str, warranty: date, notes: str) -> dict:
    return {
        "node_id": node_id,
        "purchase_date": purchase.isoformat(),
        "store": store,
        "order_number": order,
        "price": price,
        "warranty_end": warranty.isoformat(),
        "notes": notes,
    }
