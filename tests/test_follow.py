"""Follow the rooms: the unit is kept going until the rooms, not its own sensor, are done.

The unit starts out cooling, set to 20 and reading 24, with ling and orm open at 22.5.
"""

import pytest

from .test_entities import CLIMATE, call

FOLLOW = "switch.kwong_pastry_follow_the_rooms"


@pytest.fixture
async def following(hass, cloud, unit, wait):
    """A unit set to 23, following the rooms."""
    cloud.state |= {"settemp": "23", "roomtemp": "24.5"}
    await wait(6)
    await call(hass, "switch", "turn_on", FOLLOW)
    await wait(1.5)
    return cloud


def target(hass) -> float:
    return hass.states.get(CLIMATE).attributes["temperature"]


def shown(hass) -> tuple:
    attributes = hass.states.get(FOLLOW).attributes
    return attributes["following"], attributes["original_temperature"]


async def test_does_nothing_unless_turned_on(hass, cloud, unit, wait) -> None:
    cloud.state["settemp"] = "23"
    await wait(20)
    assert hass.states.get(FOLLOW).state == "off"
    assert cloud.commands == []


async def test_stays_ahead_of_the_units_own_sensor(hass, following, wait) -> None:
    # Whole degrees on this unit: 24.5 - 2, rounded down.
    assert following.commands == ["TS22"]
    assert shown(hass) == (True, 23)
    following.state["roomtemp"] = "23.5"
    await wait(6)
    assert following.commands == ["TS22", "TS21"]
    following.state["roomtemp"] = "23"
    await wait(12)
    assert len(following.commands) == 2
    # Never past what the unit can do, 16 here.
    following.state["roomtemp"] = "17"
    await wait(12)
    assert following.commands[2:] == ["TS16"]


async def test_puts_the_temperature_back_when_the_rooms_are_done(
    hass, following, room, wait
) -> None:
    room("ling", 21)
    room("orm", 21)
    await wait(12)
    assert following.commands == ["TS22", "Z10,Z20", "TS23,PW0"]
    assert shown(hass) == (False, None)
    # And follows again when it restarts by itself.
    room("orm", 25)
    await wait(14)
    assert following.commands[3:] == ["PW1,Z21", "TS22"]


async def test_never_asks_for_less_than_the_person_did(hass, cloud, unit, wait) -> None:
    await call(hass, "switch", "turn_on", FOLLOW)
    await wait(12)
    # Set to 20, which is already past 24 - 2.
    assert cloud.commands == []


async def test_heating_goes_the_other_way(hass, cloud, unit, wait) -> None:
    cloud.state |= {"setmode": 1, "settemp": "20", "roomtemp": "20.5"}
    await wait(6)
    await call(hass, "switch", "turn_on", FOLLOW)
    await wait(2)
    assert cloud.commands == ["TS23"]


@pytest.mark.parametrize("mode", [2, 7, 8])
async def test_leaves_other_modes_alone(hass, cloud, unit, wait, mode) -> None:
    cloud.state |= {"setmode": mode, "settemp": "24"}
    await wait(6)
    await call(hass, "switch", "turn_on", FOLLOW)
    await wait(12)
    assert cloud.commands == []


async def test_a_person_changing_it_in_home_assistant_wins(
    hass, following, wait
) -> None:
    await call(hass, "climate", "set_temperature", CLIMATE, temperature=25)
    await wait(20)
    assert following.commands == ["TS22", "TS25"]
    assert hass.states.get(FOLLOW).attributes["paused_by_hand"]
    # Until the unit next starts.
    await call(hass, "climate", "turn_off", CLIMATE)
    await wait(2)
    await call(hass, "climate", "turn_on", CLIMATE)
    await wait(2)
    assert following.commands[2:] == ["PW0", "PW1", "TS22"]
    assert shown(hass) == (True, 25)


async def test_a_person_changing_it_at_the_wall_wins(hass, following, wait) -> None:
    await wait(2)
    following.state["settemp"] = "25"
    await wait(20)
    assert following.commands == ["TS22"]
    assert target(hass) == 25


async def test_setting_it_while_starting_is_not_a_change_of_mind(
    hass, following, wait
) -> None:
    await call(hass, "climate", "turn_off", CLIMATE)
    assert following.commands == ["TS22", "TS23,PW0"]
    await wait(2)
    await call(
        hass, "climate", "set_temperature", CLIMATE, temperature=24, hvac_mode="cool"
    )
    await wait(3)
    assert following.commands[2:] == ["PW1,MD3,TS24", "TS22"]


@pytest.mark.parametrize("switch", [FOLLOW, "switch.kwong_pastry_sensor_control"])
async def test_turning_it_off_puts_the_temperature_back(
    hass, following, wait, switch
) -> None:
    await call(hass, "switch", "turn_off", switch)
    await wait(2)
    assert following.commands == ["TS22", "TS23"]
    await wait(12)
    assert len(following.commands) == 2


async def test_lost_answers_do_not_lose_the_original(hass, cloud, unit, wait) -> None:
    cloud.state |= {"settemp": "23", "roomtemp": "24.5"}
    await wait(6)
    cloud.broken["commands"] = 500
    await call(hass, "switch", "turn_on", FOLLOW)
    await wait(3)
    cloud.broken.clear()
    await wait(8)
    assert cloud.commands == ["TS22"]
    assert shown(hass) == (True, 23)


async def test_survives_a_reload(hass, following, unit, wait) -> None:
    await wait(1)
    await hass.config_entries.async_reload(unit.entry_id)
    await hass.async_block_till_done()
    assert shown(hass) == (True, 23)
    await call(hass, "switch", "turn_off", FOLLOW)
    await wait(3)
    assert following.commands == ["TS22", "TS23"]


async def test_a_sensor_dropping_out_for_a_moment_changes_nothing(
    hass, following, room, wait
) -> None:
    for state in ("unavailable", 24):
        room("ling", state)
        room("orm", state)
        await wait(1)
    assert following.commands == ["TS22"]
    # But with no reading at all the unit goes back to looking after itself.
    room("ling", "unavailable")
    room("orm", "unavailable")
    await wait(4)
    assert following.commands == ["TS22", "TS23"]


async def test_a_room_without_sensor_control_is_not_followed(
    hass, following, wait
) -> None:
    for name in ("orm", "หลิงหลิง"):
        zone = next(
            e.entity_id
            for e in hass.states.async_all("switch")
            if e.name.lower().endswith(f"{name} sensor control")
        )
        await call(hass, "switch", "turn_off", zone)
    await wait(4)
    assert following.commands == ["TS22", "TS23"]
