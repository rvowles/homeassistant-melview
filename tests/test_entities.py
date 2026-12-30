"""The unit, its zones and the sensors to graph."""

import json

import pytest
from homeassistant.config_entries import ConfigEntryState
from homeassistant.exceptions import HomeAssistantError
from homeassistant.helpers import entity_registry as er

from custom_components.mitsubishi_melview.diagnostics import (
    async_get_config_entry_diagnostics,
)

from .conftest import settle
from .fake_melview import EMAIL, PASSWORD

CLIMATE = "climate.kwong_pastry"


async def call(hass, domain, service, entity_id, **data):
    await hass.services.async_call(
        domain, service, {"entity_id": entity_id, **data}, blocking=True
    )
    await settle(hass)


async def test_climate_shows_the_unit(hass, unit) -> None:
    state = hass.states.get(CLIMATE)
    assert state.state == "cool"
    assert state.attributes["temperature"] == 20
    assert state.attributes["current_temperature"] == 24
    assert state.attributes["fan_mode"] == "medium"
    assert state.attributes["fan_modes"] == ["low", "medium", "high", "auto"]
    assert state.attributes["min_temp"] == 16
    # The Lossnay on the same account is left out.
    assert len(hass.states.async_entity_ids("climate")) == 1


async def test_climate_commands(hass, unit, cloud) -> None:
    await call(hass, "climate", "turn_off", CLIMATE)
    assert hass.states.get(CLIMATE).state == "off"
    await call(hass, "climate", "set_hvac_mode", CLIMATE, hvac_mode="heat")
    await call(hass, "climate", "set_temperature", CLIMATE, temperature=23)
    await call(hass, "climate", "set_fan_mode", CLIMATE, fan_mode="high")
    await call(hass, "climate", "set_fan_mode", CLIMATE, fan_mode="auto")
    assert cloud.commands == ["PW0", "PW1,MD1", "TS23", "FS5", "FS0"]
    # The speed the fan really runs at is not reported on auto.
    assert hass.states.get("sensor.kwong_pastry_fan_speed").state == "unknown"


async def test_zones(hass, unit, cloud) -> None:
    tofu = "switch.kwong_pastry_tofu"
    assert hass.states.get(tofu).state == "off"
    await call(hass, "switch", "turn_on", tofu)
    assert hass.states.get(tofu).state == "on"
    await call(hass, "switch", "turn_off", tofu)
    assert cloud.commands == ["Z31", "Z30"]


async def test_spill_zone_is_off_and_shut_when_another_opens(hass, unit, cloud) -> None:
    cloud.zones = {1: 0, 2: 0, 3: 2}
    await unit.runtime_data.controls[0].coordinator.async_refresh()
    state = hass.states.get("switch.kwong_pastry_tofu")
    assert (state.state, state.attributes["spill_open"]) == ("off", True)
    assert hass.states.get("sensor.kwong_pastry_open_zones").state == "1"
    await call(hass, "switch", "turn_on", "switch.kwong_pastry_orm")
    assert cloud.commands == ["Z21,Z30"]


async def test_graph_sensors(hass, unit) -> None:
    assert hass.states.get("sensor.kwong_pastry_power").state == "1500.0"
    assert hass.states.get("sensor.kwong_pastry_fan_speed").state == "67"
    assert hass.states.get("sensor.kwong_pastry_open_zones").state == "2"
    await call(hass, "climate", "turn_off", CLIMATE)
    assert hass.states.get("sensor.kwong_pastry_fan_speed").state == "0"
    assert hass.states.get("sensor.kwong_pastry_open_zones").state == "0"
    hass.states.async_set("sensor.chago_meter", "8", {"unit_of_measurement": "W"})
    await hass.async_block_till_done()
    assert hass.states.get("sensor.kwong_pastry_power").state == "8.0"


async def test_unit_not_communicating_is_unavailable(hass, unit, cloud) -> None:
    cloud.state["fault"] = "COMM"
    await unit.runtime_data.controls[0].coordinator.async_refresh()
    await hass.async_block_till_done()
    assert hass.states.get(CLIMATE).state == "unavailable"
    assert hass.states.get("sensor.kwong_pastry_power").state == "1500.0"
    assert hass.states.get("number.kwong_pastry_orm_threshold").state == "22.0"


async def test_expired_session_signs_in_again(hass, unit, cloud) -> None:
    cloud.signed_in = False
    await call(hass, "climate", "turn_off", CLIMATE)
    assert cloud.logins == 2
    assert cloud.commands == ["PW0"]


async def test_changed_password_asks_to_sign_in(hass, unit, cloud) -> None:
    cloud.signed_in = False
    cloud.password = "keep-silent"
    with pytest.raises(HomeAssistantError):
        await call(hass, "climate", "turn_off", CLIMATE)
    await unit.runtime_data.controls[0].coordinator.async_refresh()
    await hass.async_block_till_done()
    assert [f["step_id"] for f in hass.config_entries.flow.async_progress()] == [
        "reauth_confirm"
    ]


async def test_unmapping_removes_entities(hass, unit) -> None:
    hass.config_entries.async_update_entry(unit, options={})
    await hass.config_entries.async_reload(unit.entry_id)
    await hass.async_block_till_done()
    assert unit.state is ConfigEntryState.LOADED
    left = {
        e.unique_id
        for e in er.async_entries_for_config_entry(er.async_get(hass), unit.entry_id)
    }
    assert left == {
        "7_climate",
        "7_day_every",
        "7_day_start",
        "7_fan_speed",
        "7_fast_every",
        "7_fast_for",
        "7_hold_end",
        "7_manual_hold",
        "7_next_check",
        "7_night_every",
        "7_night_start",
        "7_open_zones",
        "7_outdoor_temperature",
        "7_room_temperature",
        "7_zone_1",
        "7_zone_2",
        "7_zone_3",
    }


async def test_diagnostics_leave_out_the_account(hass, unit) -> None:
    text = json.dumps(await async_get_config_entry_diagnostics(hass, unit))
    assert EMAIL not in text
    assert PASSWORD not in text
