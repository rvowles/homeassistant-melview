"""Zones opened and shut by room sensors, and the unit stopped and started.

Defaults: threshold 22, margin 1, shut and reopen after 5 minutes, unit off after 2
minutes with all zones shut, at least 10 minutes off. The unit starts out cooling with
zones 1 (Ling) and 2 (Orm) open and mapped, and 3 (Tofu) shut and not mapped.
"""

from datetime import timedelta

import pytest
from pytest_homeassistant_custom_component.common import async_fire_time_changed

from .test_entities import CLIMATE, call

STATUS = "sensor.kwong_pastry_sensor_control_status"
ORM = "switch.kwong_pastry_orm"


@pytest.fixture
def wait(hass, freezer, unit):
    """Let minutes pass, half a minute at a time."""

    async def _wait(minutes):
        for _ in range(round(minutes * 2)):
            freezer.tick(timedelta(seconds=30))
            async_fire_time_changed(hass)
            await hass.async_block_till_done(wait_background_tasks=True)

    return _wait


async def test_shuts_a_zone_at_its_threshold(hass, cloud, room, wait) -> None:
    room("orm", 22)
    await wait(4.5)
    assert cloud.commands == []
    await wait(1)
    assert cloud.commands == ["Z20"]
    assert hass.states.get(ORM).attributes["shut_by_sensor_control"]
    assert hass.states.get(CLIMATE).state == "cool"


async def test_wait_starts_again_if_the_room_drifts_back(cloud, room, wait) -> None:
    room("orm", 22)
    await wait(4)
    room("orm", 22.3)
    await wait(1)
    room("orm", 22)
    await wait(4)
    assert cloud.commands == []


async def test_reopens_past_the_margin(hass, cloud, room, wait) -> None:
    room("orm", 21)
    await wait(6)
    room("orm", 22.9)
    await wait(10)
    assert cloud.commands == ["Z20"]
    room("orm", 23)
    await wait(6)
    assert cloud.commands == ["Z20", "Z21"]
    assert not hass.states.get(ORM).attributes["shut_by_sensor_control"]


async def test_stops_and_restarts_the_unit(hass, cloud, room, wait) -> None:
    room("ling", 21)
    room("orm", 21)
    await wait(6)
    assert cloud.commands == ["Z10,Z20"]
    await wait(2)
    assert cloud.commands == ["Z10,Z20", "PW0"]
    assert hass.states.get(STATUS).state == "standby"

    # Hot again at once: long enough to reopen, but the unit has not rested yet.
    room("orm", 25)
    await wait(8)
    assert len(cloud.commands) == 2
    await wait(3)
    assert cloud.commands[2:] == ["PW1,Z21"]
    await wait(2)
    assert hass.states.get(STATUS).state == "running"
    assert cloud.zones == {1: 0, 2: 1, 3: 0}


async def test_heating_works_the_other_way(cloud, room, wait) -> None:
    cloud.state["setmode"] = 1
    room("ling", 20)
    room("orm", 22)
    await wait(7)
    assert cloud.commands == ["Z20"]
    room("orm", 21)
    await wait(6)
    assert cloud.commands == ["Z20", "Z21"]


@pytest.mark.parametrize(("auto_mode", "commands"), [(3, ["Z20"]), (0, [])])
async def test_auto_follows_the_direction(
    cloud, room, wait, auto_mode, commands
) -> None:
    cloud.state |= {"setmode": 8, "automode": auto_mode}
    await wait(2)
    room("orm", 20)
    await wait(6)
    assert cloud.commands == commands


async def test_a_unit_turned_off_by_hand_stays_off(hass, cloud, room, wait) -> None:
    await call(hass, "climate", "turn_off", CLIMATE)
    room("orm", 30)
    await wait(30)
    assert cloud.commands == ["PW0"]
    assert hass.states.get(STATUS).state == "unit_off"


async def test_off_by_hand_during_standby_stays_off(hass, cloud, room, wait) -> None:
    room("ling", 21)
    room("orm", 21)
    await wait(8)
    await call(hass, "climate", "turn_off", CLIMATE)
    room("orm", 30)
    await wait(30)
    assert cloud.commands == ["Z10,Z20", "PW0", "PW0"]


async def test_a_zone_shut_by_hand_stays_shut(hass, cloud, room, wait) -> None:
    await call(hass, "switch", "turn_off", ORM)
    room("orm", 30)
    await wait(15)
    assert cloud.commands == ["Z20"]


async def test_zones_all_shut_by_hand_stop_the_unit(hass, cloud, wait) -> None:
    await call(hass, "switch", "turn_off", ORM)
    await call(hass, "switch", "turn_off", ling_switch(hass))
    await wait(3)
    assert cloud.commands[-1] == "PW0"


def ling_switch(hass) -> str:
    return next(
        s.entity_id
        for s in hass.states.async_all("switch")
        if s.attributes.get("zone_id") == 1
    )


async def test_unit_started_by_hand_waits_for_a_hot_zone(
    hass, cloud, room, wait
) -> None:
    room("ling", 21)
    room("orm", 21)
    await wait(8)
    room("orm", 25)
    await call(hass, "climate", "turn_on", CLIMATE)
    await wait(6)
    # Orm's room is on its way to reopening, so the unit is not stopped meanwhile.
    assert cloud.commands[2:] == ["PW1", "Z21"]


async def test_turning_control_on_arms_a_unit_that_is_off(
    hass, cloud, room, wait
) -> None:
    await call(hass, "climate", "turn_off", CLIMATE)
    switch = "switch.kwong_pastry_sensor_control"
    await call(hass, "switch", "turn_off", switch)
    assert hass.states.get(STATUS).state == "disabled"
    await call(hass, "switch", "turn_on", switch)
    assert hass.states.get(STATUS).state == "standby"
    room("orm", 25)
    await wait(6)
    assert cloud.commands == ["PW0", "PW1,Z21"]


async def test_disabled_does_nothing(hass, cloud, room, wait) -> None:
    await call(hass, "switch", "turn_off", "switch.kwong_pastry_sensor_control")
    room("ling", 18)
    room("orm", 18)
    await wait(20)
    assert cloud.commands == []


async def test_zone_out_of_control_keeps_the_unit_on(hass, cloud, room, wait) -> None:
    await call(hass, "switch", "turn_off", "switch.kwong_pastry_orm_sensor_control")
    room("ling", 18)
    room("orm", 18)
    await wait(20)
    assert cloud.commands == ["Z10"]


@pytest.mark.parametrize("reading", ["unavailable", "unknown"])
async def test_lost_sensor_changes_nothing(cloud, room, wait, reading) -> None:
    room("orm", reading)
    await wait(20)
    assert cloud.commands == []


async def test_fahrenheit_sensor(cloud, room, wait) -> None:
    room("orm", 71, "°F")  # 21.7 °C
    await wait(6)
    assert cloud.commands == ["Z20"]


async def test_changed_threshold_and_wait(hass, cloud, room, wait) -> None:
    await call(
        hass, "number", "set_value", "number.kwong_pastry_orm_threshold", value=24
    )
    await call(
        hass, "number", "set_value", "number.kwong_pastry_orm_shut_after", value=1
    )
    await wait(1.5)
    assert cloud.commands == ["Z20"]


async def test_command_the_unit_ignored_is_sent_again(cloud, room, wait) -> None:
    room("ling", 21)
    room("orm", 21)
    await wait(6)
    cloud.ignore_commands = True
    await wait(2)
    assert cloud.commands[-1] == "PW0"
    cloud.ignore_commands = False
    await wait(6)
    assert cloud.commands == ["Z10,Z20", "PW0", "PW0"]
    assert cloud.state["power"] == 0


async def test_ignored_restart_is_sent_again(cloud, room, wait) -> None:
    room("ling", 21)
    room("orm", 21)
    await wait(19)
    cloud.ignore_commands = True
    room("orm", 25)
    await wait(6)
    assert cloud.commands[-1] == "PW1,Z21"
    # It is not repeated while the unit may still be acting on it.
    assert cloud.commands.count("PW1,Z21") == 1
    cloud.ignore_commands = False
    await wait(10)
    assert cloud.commands.count("PW1,Z21") == 2
    assert cloud.state["power"] == 1
    assert cloud.zones[2] == 1


async def test_standby_survives_a_reload(hass, cloud, room, wait, unit) -> None:
    room("ling", 21)
    room("orm", 21)
    await wait(9)
    await hass.config_entries.async_reload(unit.entry_id)
    await hass.async_block_till_done()
    assert hass.states.get(STATUS).state == "standby"
    room("orm", 25)
    await wait(12)
    assert cloud.commands[-1] == "PW1,Z21"
