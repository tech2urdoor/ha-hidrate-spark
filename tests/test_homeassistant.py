"""The integration set up in a real Home Assistant, reading the pretend bottle in tests/fake_bottle.py.

The other tests stand in for Home Assistant, so they can't see it refuse something or warn that something is on its
way out. These can. Needs `pytest-homeassistant-custom-component` and what tests/check_imports.py --requirements prints.

    pytest -q
"""
from __future__ import annotations

import json
from datetime import timedelta
from types import SimpleNamespace
from unittest.mock import patch

import pytest
from homeassistant.config_entries import SOURCE_BLUETOOTH, SOURCE_USER, ConfigEntryState
from homeassistant.const import STATE_UNKNOWN
from homeassistant.core import HomeAssistant
from homeassistant.data_entry_flow import FlowResultType
from homeassistant.exceptions import HomeAssistantError
from homeassistant.helpers import device_registry as dr
from homeassistant.helpers import entity_registry as er
from homeassistant.util import dt as dt_util
from pytest_homeassistant_custom_component.common import MockConfigEntry, async_fire_time_changed

from custom_components.hidrate_spark import config_flow, coordinator, diagnostics, protocol
from custom_components.hidrate_spark.const import CONF_WEBHOOK_ID, DEFAULTS, DOMAIN, DUE_CHECK_SECONDS
from fake_bottle import ADDRESS, NAME, PROXY, SERIAL, advert, sip

ENTITIES = {
    "binary_sensor": ["charging"],
    "button": ["find", "sync_now", "mark_empty", "mark_full", "calibrate_empty", "calibrate_full"],
    "number": ["goal_ml", "glow_frequency_min"],
    "select": ["glow_colour", "glow_light"],
    "sensor": ["today", "yesterday", "goal_progress", "last_sip", "water_left", "last_refill", "battery",
               "battery_state", "last_charged", "last_sync"],
    "switch": ["manage_reminders", "glow_always"],
    "time": ["wake_time", "sleep_time"],
}


async def add_bottle(hass: HomeAssistant, **options) -> MockConfigEntry:
    entry = MockConfigEntry(domain=DOMAIN, data={"address": ADDRESS}, options={"size_ml": 621, **options},
                            unique_id=ADDRESS, title="Water Bottle")
    entry.add_to_hass(hass)
    assert await hass.config_entries.async_setup(entry.entry_id)
    await settle(hass)
    assert entry.state is ConfigEntryState.LOADED
    return entry


async def settle(hass: HomeAssistant) -> None:
    await hass.async_block_till_done(wait_background_tasks=True)


def entity_id(hass: HomeAssistant, platform: str, key: str) -> str:
    found = er.async_get(hass).async_get_entity_id(platform, DOMAIN, f"{ADDRESS}_{key}")
    assert found, f"no {platform} entity for {key}"
    return found


def state(hass: HomeAssistant, platform: str, key: str):
    return hass.states.get(entity_id(hass, platform, key))


async def press(hass: HomeAssistant, key: str) -> None:
    await hass.services.async_call("button", "press", {"entity_id": entity_id(hass, "button", key)}, blocking=True)
    await settle(hass)


# ---- adding a bottle ----


async def test_found_by_bluetooth_then_added(hass: HomeAssistant, bottle) -> None:
    result = await hass.config_entries.flow.async_init(DOMAIN, context={"source": SOURCE_BLUETOOTH}, data=advert())
    assert (result["type"], result["step_id"]) == (FlowResultType.FORM, "confirm")
    # The bottle pads its name with zeros, which show as boxes on a card.
    assert result["description_placeholders"] == {"name": NAME}
    (flow,) = hass.config_entries.flow.async_progress()
    assert flow["context"]["title_placeholders"] == {"name": NAME}
    result = await hass.config_entries.flow.async_configure(result["flow_id"], {"size_ml": 946})
    await settle(hass)
    assert result["type"] is FlowResultType.CREATE_ENTRY
    assert (result["data"], result["options"]) == ({"address": ADDRESS}, {"size_ml": 946})
    assert result["result"].state is ConfigEntryState.LOADED


async def test_picked_by_hand(hass: HomeAssistant, bottle) -> None:
    with patch.object(config_flow, "async_discovered_service_info", return_value=[advert()]):
        result = await hass.config_entries.flow.async_init(DOMAIN, context={"source": SOURCE_USER})
    assert (result["type"], result["step_id"]) == (FlowResultType.FORM, "user")
    assert result["data_schema"].schema["address"].container == {ADDRESS: f"{NAME} ({ADDRESS})"}
    result = await hass.config_entries.flow.async_configure(result["flow_id"], {"address": ADDRESS, "size_ml": 621})
    await settle(hass)
    assert result["type"] is FlowResultType.CREATE_ENTRY


async def test_none_heard(hass: HomeAssistant) -> None:
    with patch.object(config_flow, "async_discovered_service_info", return_value=[]):
        result = await hass.config_entries.flow.async_init(DOMAIN, context={"source": SOURCE_USER})
    assert (result["type"], result["reason"]) == (FlowResultType.ABORT, "no_devices_found")


async def test_every_entity_and_the_device(hass: HomeAssistant, bottle) -> None:
    entry = await add_bottle(hass)
    await press(hass, "sync_now")
    registered = er.async_entries_for_config_entry(er.async_get(hass), entry.entry_id)
    assert sorted((e.domain, e.unique_id) for e in registered) == sorted(
        (platform, f"{ADDRESS}_{key}") for platform, keys in ENTITIES.items() for key in keys)
    (device,) = dr.async_entries_for_config_entry(dr.async_get(hass), entry.entry_id)
    assert (device.manufacturer, device.name, device.sw_version) == ("HidrateSpark", "Water Bottle", "90.11")
    assert device.serial_number == SERIAL
    assert (dr.CONNECTION_BLUETOOTH, ADDRESS) in device.connections


async def test_unloading_leaves_nothing_running(hass: HomeAssistant, bottle) -> None:
    entry = await add_bottle(hass)
    assert await hass.config_entries.async_unload(entry.entry_id)
    await settle(hass)
    assert entry.state is ConfigEntryState.NOT_LOADED
    async_fire_time_changed(hass, dt_util.utcnow() + timedelta(seconds=DUE_CHECK_SECONDS + 1))
    await settle(hass)
    assert bottle.connects == 0


# ---- reading it ----


async def test_it_syncs_by_itself_once_heard(hass: HomeAssistant, bottle) -> None:
    await add_bottle(hass)
    bottle.sips = [sip()]
    async_fire_time_changed(hass, dt_util.utcnow() + timedelta(seconds=DUE_CHECK_SECONDS + 1))
    await settle(hass)
    assert bottle.connects == 1
    assert float(state(hass, "sensor", "today").state) == pytest.approx(155, abs=1)
    assert state(hass, "sensor", "battery").state == "77"
    assert state(hass, "sensor", "battery_state").state == "not_charging"
    assert state(hass, "binary_sensor", "charging").state == "off"
    assert state(hass, "sensor", "last_sync").state != STATE_UNKNOWN
    # Reminders are off, so asking for the sips is the only thing written.
    assert bottle.writes == [(protocol.SIPS, b"\x57")]


async def test_sync_now_says_why_it_failed(hass: HomeAssistant, bottle) -> None:
    await add_bottle(hass)
    bottle.in_range = False
    with pytest.raises(HomeAssistantError, match="Couldn't sync the bottle: .*failed to connect"):
        await press(hass, "sync_now")
    assert "failed to connect" in state(hass, "sensor", "last_sync").attributes["last_error"]


async def test_a_bottle_that_stops_answering_doesnt_look_fine(hass: HomeAssistant, bottle) -> None:
    await add_bottle(hass)
    await press(hass, "sync_now")
    synced = state(hass, "sensor", "last_sync").state
    bottle.silent = True
    with pytest.raises(HomeAssistantError, match="didn't answer when asked for its sips"):
        await press(hass, "sync_now")
    last_sync = state(hass, "sensor", "last_sync")
    assert last_sync.state == synced
    assert "didn't answer" in last_sync.attributes["last_error"]


async def test_readings_that_fail_show_as_unknown(hass: HomeAssistant, bottle) -> None:
    bottle.reads[protocol.COMMANDS] = bytes.fromhex("80200000")
    await add_bottle(hass)
    await press(hass, "sync_now")
    assert state(hass, "binary_sensor", "charging").state == "on"
    del bottle.reads[protocol.COMMANDS]
    bottle.reads[protocol.BATTERY_LEVEL] = bytes((200,))
    await press(hass, "sync_now")
    for platform, key in (("binary_sensor", "charging"), ("sensor", "battery_state"), ("sensor", "battery")):
        assert state(hass, platform, key).state == STATE_UNKNOWN, key


async def test_what_it_read_survives_a_reload(hass: HomeAssistant, bottle) -> None:
    entry = await add_bottle(hass)
    bottle.sips = [sip(seconds=5)]
    await press(hass, "sync_now")
    before = {key: state(hass, "sensor", key).state for key in ("today", "battery", "last_sync", "last_sip")}
    assert await hass.config_entries.async_reload(entry.entry_id)
    await settle(hass)
    assert {key: state(hass, "sensor", key).state for key in before} == before


# ---- controls and settings ----


async def test_the_controls_change_the_settings(hass: HomeAssistant, bottle) -> None:
    entry = await add_bottle(hass)
    for platform, service, key, data in (
        ("number", "set_value", "goal_ml", {"value": 2500}),
        ("switch", "turn_on", "manage_reminders", {}),
        ("select", "select_option", "glow_light", {"option": "low"}),
        ("time", "set_value", "wake_time", {"time": "06:30:00"}),
    ):
        await hass.services.async_call(
            platform, service, {"entity_id": entity_id(hass, platform, key), **data}, blocking=True)
    await settle(hass)
    assert entry.options == {"size_ml": 621, "goal_ml": 2500, "manage_reminders": True, "glow_light": "low",
                             "wake_time": "06:30:00"}
    await press(hass, "sync_now")
    # Reminders are on now, so the day's total and the schedule follow the request for the sips.
    assert {uuid for uuid, _ in bottle.writes[1:]} == {protocol.COMMANDS, protocol.SCHEDULE}


async def test_the_options_screen(hass: HomeAssistant, bottle) -> None:
    entry = await add_bottle(hass)
    result = await hass.config_entries.options.async_init(entry.entry_id)
    assert (result["type"], result["step_id"]) == (FlowResultType.FORM, "init")
    wanted = {**DEFAULTS, "goal_ml": 1800}
    result = await hass.config_entries.options.async_configure(result["flow_id"], wanted)
    await settle(hass)
    assert result["type"] is FlowResultType.CREATE_ENTRY
    assert entry.options == wanted
    assert float(state(hass, "number", "goal_ml").state) == 1800


async def test_the_phone_relay_answers_only_while_its_on(
    hass: HomeAssistant, bottle, hass_client_no_auth
) -> None:
    hass.config.external_url = "https://example.com"
    entry = await add_bottle(hass)
    result = await hass.config_entries.options.async_init(entry.entry_id)
    result = await hass.config_entries.options.async_configure(result["flow_id"], {**DEFAULTS, "phone_relay": True})
    assert result["step_id"] == "phone_relay"
    webhook_id = entry.data[CONF_WEBHOOK_ID]
    assert result["description_placeholders"]["address"].endswith(f"/api/webhook/{webhook_id}")
    result = await hass.config_entries.options.async_configure(result["flow_id"], {})
    await settle(hass)
    assert result["type"] is FlowResultType.CREATE_ENTRY

    client = await hass_client_no_auth()
    reply = await client.post(f"/api/webhook/{webhook_id}", json={"step": "begin", "firmware": "90.11"})
    assert (await reply.json())["go"] is True
    received = dt_util.utcnow().timestamp()
    reply = await client.post(f"/api/webhook/{webhook_id}", json={
        "step": "sips", "firmware": "90.11", "connected": True, "battery": 60, "commands": "80000000",
        "records": [{"hex": sip().hex(), "received": received}]})
    assert (await reply.json())["saved"] == 1
    await settle(hass)
    assert state(hass, "sensor", "battery").state == "60"

    assert await hass.config_entries.async_unload(entry.entry_id)
    reply = await client.post(f"/api/webhook/{webhook_id}", json={"step": "begin", "firmware": "90.11"})
    assert await reply.text() == ""  # what Home Assistant says for a webhook it doesn't have


# ---- what goes in a bug report ----


def assert_nothing_private(report, entry: MockConfigEntry) -> None:
    text = json.dumps(report).lower()
    octets = ADDRESS.lower().split(":")
    for secret in (ADDRESS, "".join(octets), "".join(reversed(octets)), NAME, NAME[3:], SERIAL, SERIAL.encode().hex(),
                   PROXY, entry.data.get(CONF_WEBHOOK_ID)):
        assert secret is None or secret.lower() not in text, secret


async def test_both_downloads(hass: HomeAssistant, bottle) -> None:
    entry = await add_bottle(hass)
    bottle.sips = [sip()]
    await press(hass, "sync_now")
    (device,) = dr.async_entries_for_config_entry(dr.async_get(hass), entry.entry_id)
    for diag in (await diagnostics.async_get_config_entry_diagnostics(hass, entry),
                 await diagnostics.async_get_device_diagnostics(hass, entry, device)):
        assert_nothing_private(diag, entry)
        assert (diag["bottle"]["firmware"], diag["bottle"]["battery"]) == ("90.11", 77)
        assert diag["bottle"]["last_sync_worked"] is True
        assert diag["bottle"]["says_when_empty"] is True or diag["sips"]["held"] == 1


async def test_the_probe(hass: HomeAssistant, bottle) -> None:
    entry = await add_bottle(hass)
    report = await hass.services.async_call(DOMAIN, "probe", {}, blocking=True, return_response=True)
    assert report["firmware"]["text"] == "90.11"
    assert report["heard"] == {"rssi": -60, "name": "h2o****"}
    assert report["weight"].keys() == {"error"}
    assert bottle.writes == []
    assert_nothing_private(report, entry)


async def test_a_failed_probe_names_no_proxy(hass: HomeAssistant, bottle) -> None:
    """The error can quote any proxy that was tried, not only the one that hears the bottle now."""
    entry = await add_bottle(hass)
    bottle.in_range = False
    known = [SimpleNamespace(name=f"{PROXY} (AA:BB:CC:DD:EE:FF)", source="AA:BB:CC:DD:EE:FF")]
    with (
        patch.object(coordinator.bluetooth, "async_current_scanners", return_value=known, create=True),
        pytest.raises(HomeAssistantError, match="failed to connect") as raised,
    ):
        await hass.services.async_call(DOMAIN, "probe", {}, blocking=True, return_response=True)
    assert_nothing_private(str(raised.value), entry)
