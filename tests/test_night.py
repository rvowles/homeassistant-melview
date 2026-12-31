"""The night automation.

The unit starts out running, at 2 in the afternoon, with Ling and Orm open and Tofu shut.
By day Ling and Tofu are to be open, at night only Orm. Night runs from 22:00 to 06:00.
"""

from datetime import datetime
from pathlib import Path

import pytest
from homeassistant.components.automation.config import AUTOMATION_BLUEPRINT_SCHEMA
from homeassistant.components.blueprint.models import Blueprint, BlueprintInputs
from homeassistant.setup import async_setup_component
from homeassistant.util import dt as dt_util
from homeassistant.util.yaml import load_yaml

from .test_entities import CLIMATE, call
from .test_sensor_control import STATUS

HOLD = "switch.kwong_pastry_manual_hold"
STARTED = "input_boolean.night_started"
NIGHT_ON = "input_boolean.night_on"
SOLAR = "input_boolean.solar_started"
BLUEPRINT = (
    Path(__file__).parents[1] / "blueprints/automation/mitsubishi_melview/night.yaml"
)
DAY = {1: 1, 2: 0, 3: 1}
NIGHT = {1: 0, 2: 1, 3: 0}


def is_on(hass, entity_id) -> bool:
    return hass.states.get(entity_id).state == "on"


def battery(hass, level) -> None:
    hass.states.async_set("sensor.battery", str(level), {"unit_of_measurement": "%"})


@pytest.fixture
async def night(hass, cloud, unit, room, freezer, wait):
    """Everything set up at 21:50 with the unit off and Orm warm.

    Returns a way to go on to a time of day.
    """
    zones = {"ling": 1, "orm": 2, "tofu": 3}
    # By unique id, as one of the zones has a Thai name.
    names = {
        name: next(
            s.entity_id
            for s in hass.states.async_all("switch")
            if s.attributes.get("zone_id") == zone
        )
        for name, zone in zones.items()
    }
    numbers = {
        name: names[name].replace("switch.", "number.") + "_threshold"
        for name in ("ling", "orm")
    }
    helpers = {"night_on": {}, "night_started": {}, "solar_started": {}}
    for name, zone in zones.items():
        helpers[f"{name}_day"] = {"initial": bool(DAY[zone])}
        helpers[f"{name}_night"] = {"initial": bool(NIGHT[zone])}
    for domain, config in {
        "input_boolean": helpers,
        "input_number": {"floor": {"min": 0, "max": 100, "initial": 30}},
        "input_datetime": {
            "from": {"has_time": True, "initial": "22:00:00"},
            "until": {"has_time": True, "initial": "06:00:00"},
        },
    }.items():
        assert await async_setup_component(hass, domain, {domain: config})

    tz = dt_util.get_default_time_zone()
    battery(hass, 80)
    room("ling", 22.5)
    room("orm", 25)
    await call(hass, "climate", "turn_off", CLIMATE)
    await call(hass, "switch", "turn_off", HOLD)
    await wait(2)
    freezer.move_to(datetime(2026, 4, 13, 21, 50, tzinfo=tz))
    await wait(1)

    rooms = []
    for name, entity_id in names.items():
        entry = {
            "zone": entity_id,
            "by_day": f"input_boolean.{name}_day",
            "at_night": f"input_boolean.{name}_night",
        }
        if name in numbers:
            assert hass.states.get(numbers[name])
            entry |= {"temperature": f"sensor.{name}_room", "limit": numbers[name]}
        rooms.append(entry)
    blueprint = Blueprint(
        load_yaml(str(BLUEPRINT)),
        expected_domain="automation",
        schema=AUTOMATION_BLUEPRINT_SCHEMA,
    )
    filled = BlueprintInputs(
        blueprint,
        {
            "use_blueprint": {
                "path": "night.yaml",
                "input": {
                    "climate": CLIMATE,
                    "hold": HOLD,
                    "rooms": rooms,
                    "from": "input_datetime.from",
                    "until": "input_datetime.until",
                    "battery": "sensor.battery",
                    "floor": "input_number.floor",
                    "night_on": NIGHT_ON,
                    "started": STARTED,
                    "solar_started": SOLAR,
                },
            }
        },
    )
    filled.validate()
    assert await async_setup_component(
        hass, "automation", {"automation": [filled.async_substitute()]}
    )
    await hass.async_block_till_done()
    (automation,) = hass.states.async_entity_ids("automation")
    cloud.commands.clear()

    async def _until(hour, minute=0):
        now = dt_util.now()
        then = now.replace(hour=hour, minute=minute, second=0)
        await wait(((then - now).total_seconds() / 60) % (24 * 60) + 0.5)

    yield _until
    await call(hass, "automation", "turn_off", automation)


async def test_cools_the_night_rooms_and_puts_the_day_back(hass, cloud, night) -> None:
    await night(21, 59)
    assert cloud.commands == []
    await night(22, 1)
    assert cloud.state["power"] == 1
    assert cloud.state["setmode"] == 3
    assert float(cloud.state["settemp"]) == 21
    assert cloud.state["setfan"] == 2
    assert cloud.zones == NIGHT
    assert is_on(hass, NIGHT_ON) and is_on(hass, STARTED)
    await night(5, 59)
    assert cloud.state["power"] == 1
    await night(6, 1)
    assert cloud.state["power"] == 0
    assert cloud.zones == DAY
    assert not is_on(hass, NIGHT_ON) and not is_on(hass, STARTED)
    # The next day's automations are free to start it.
    assert not is_on(hass, HOLD)


async def test_rests_when_the_rooms_are_cool(hass, cloud, night, room, wait) -> None:
    await night(22, 5)
    room("orm", 22)
    await wait(9)
    assert cloud.state["power"] == 0
    assert hass.states.get(STATUS).state == "standby"
    assert is_on(hass, STARTED)
    # Ling is not for the night, however warm it gets.
    room("ling", 27)
    await wait(20)
    assert cloud.state["power"] == 0
    room("orm", 23)
    await wait(7)
    assert cloud.state["power"] == 1
    assert cloud.zones == NIGHT


async def test_keeps_shut_what_sensor_control_shut_by_day(
    hass, cloud, night, room, wait
) -> None:
    """Sensor control may reopen what it shut, but not at night in a day room."""
    await call(hass, "climate", "turn_on", CLIMATE)
    room("ling", 21)
    await wait(6)
    assert cloud.zones[1] == 0
    await night(22, 2)
    room("ling", 27)
    await wait(20)
    assert cloud.zones == NIGHT


@pytest.mark.parametrize("paused", [False, True])
async def test_stops_at_the_battery_limit(
    hass, cloud, night, room, wait, paused
) -> None:
    await night(22, 5)
    if paused:
        room("orm", 21)
        await wait(10)
        assert hass.states.get(STATUS).state == "standby"
    battery(hass, 31)
    await wait(20)
    assert is_on(hass, STARTED)
    battery(hass, 30)
    await wait(6)
    assert cloud.state["power"] == 0
    assert not is_on(hass, STARTED)
    assert not is_on(hass, HOLD)
    # Not again for a wobble, nor through sensor control.
    battery(hass, 32)
    room("orm", 27)
    await wait(60)
    assert cloud.state["power"] == 0
    assert cloud.zones == (NIGHT if not paused else {1: 0, 2: 0, 3: 0})


async def test_a_moment_without_a_battery_reading(hass, cloud, night, wait) -> None:
    await night(22, 9)
    battery(hass, "unavailable")
    await wait(3)
    battery(hass, 70)
    await wait(10)
    assert cloud.state["power"] == 1
    battery(hass, "unavailable")
    await wait(6)
    assert cloud.state["power"] == 0


@pytest.mark.parametrize("why", ["cool", "battery"])
async def test_does_not_start(hass, cloud, night, room, wait, why) -> None:
    if why == "cool":
        room("orm", 22)
        room("ling", 27)
    if why == "battery":
        battery(hass, 33)
    await night(22, 1)
    assert cloud.zones == NIGHT
    await wait(30)
    assert cloud.state["power"] == 0
    # The zones are set, and that was all.
    assert cloud.commands == ["Z10"]
    if why == "cool":
        room("orm", 22.5)
        await wait(6)
        assert cloud.state["power"] == 1


async def test_a_person_turns_it_off_for_the_night(hass, cloud, night, wait) -> None:
    await night(23)
    await call(hass, "climate", "turn_off", CLIMATE)
    await wait(1)
    assert not is_on(hass, STARTED)
    await night(6, 10)
    assert cloud.state["power"] == 0
    assert cloud.zones == DAY


async def test_a_hold_from_the_day_ends(hass, cloud, night) -> None:
    """Turned off by hand in the evening, which must not cost the whole night."""
    await call(hass, "switch", "turn_on", HOLD)
    await night(22, 1)
    assert not is_on(hass, HOLD)
    assert cloud.state["power"] == 1
    assert is_on(hass, STARTED)


async def test_a_hold_from_the_night_stays(hass, cloud, night, wait) -> None:
    await night(22, 30)
    await call(hass, "climate", "turn_off", CLIMATE)
    assert is_on(hass, HOLD)
    await wait(120)
    assert is_on(hass, HOLD)
    assert cloud.state["power"] == 0


async def set_time(hass, helper, time) -> None:
    await call(
        hass, "input_datetime", "set_datetime", f"input_datetime.{helper}", time=time
    )


async def test_start_moved_to_before_now(hass, cloud, night, wait) -> None:
    await night(21, 51)
    await set_time(hass, "from", "21:45:00")
    await wait(1)
    assert cloud.state["power"] == 1
    assert cloud.zones == NIGHT


async def test_end_moved_to_before_now(hass, cloud, night, wait) -> None:
    await night(23, 1)
    assert cloud.state["power"] == 1
    await set_time(hass, "until", "23:00:00")
    await wait(1)
    assert cloud.state["power"] == 0
    assert cloud.zones == DAY


async def test_takes_over_what_a_person_starts_later(
    hass, cloud, night, room, wait
) -> None:
    room("orm", 22)
    await night(22, 11)
    await call(hass, "climate", "turn_on", CLIMATE)
    await wait(1)
    assert is_on(hass, STARTED)
    assert cloud.state["power"] == 1
    room("orm", 22.3)
    await night(6, 1)
    assert cloud.state["power"] == 0
    assert cloud.zones == DAY


async def test_battery_limit_for_what_a_person_started(
    hass, cloud, night, room, wait
) -> None:
    room("orm", 22)
    await night(22, 11)
    await call(hass, "climate", "turn_on", CLIMATE)
    room("orm", 25)
    await wait(1)
    battery(hass, 30)
    await wait(6)
    assert cloud.state["power"] == 0


async def test_a_paused_unit_does_not_come_back_in_the_morning(
    hass, cloud, night, room, wait
) -> None:
    """Turned on by hand, paused at night, and then the day opens a warm room."""
    room("orm", 22)
    await night(22, 11)
    await call(hass, "climate", "turn_on", CLIMATE)
    room("orm", 25)
    await wait(5)
    room("orm", 21)
    await wait(10)
    assert hass.states.get(STATUS).state == "standby"
    room("ling", 27)
    await night(6, 1)
    assert cloud.zones == DAY
    await wait(30)
    assert cloud.state["power"] == 0


async def test_turned_on_by_hand_while_paused(hass, cloud, night, room, wait) -> None:
    await night(22, 5)
    await call(hass, "input_boolean", "turn_off", STARTED)
    room("orm", 21)
    await wait(10)
    assert hass.states.get(STATUS).state == "standby"
    await call(hass, "climate", "turn_on", CLIMATE)
    await wait(1)
    assert is_on(hass, STARTED)


async def test_takes_over_from_solar(hass, cloud, night) -> None:
    await call(hass, "climate", "turn_on", CLIMATE)
    await call(hass, "input_boolean", "turn_on", SOLAR)
    await night(22, 1)
    assert is_on(hass, STARTED) and not is_on(hass, SOLAR)
    assert cloud.zones == NIGHT
    assert not any("PW" in c for c in cloud.commands[1:])
    await night(6, 1)
    assert cloud.state["power"] == 0


async def test_switched_on_in_the_middle_of_the_night(hass, cloud, night, wait) -> None:
    (automation,) = hass.states.async_entity_ids("automation")
    await call(hass, "automation", "turn_off", automation)
    await night(23, 1)
    assert cloud.commands == []
    await call(hass, "automation", "turn_on", automation)
    await wait(5)
    assert cloud.state["power"] == 1
    assert cloud.zones == NIGHT


async def test_tries_again_when_melview_is_down(hass, cloud, night, wait) -> None:
    await night(23)
    cloud.broken["commands"] = 500
    await night(6, 1)
    assert is_on(hass, NIGHT_ON)
    cloud.broken.clear()
    await wait(30)
    assert cloud.state["power"] == 0
    assert cloud.zones == DAY
    assert not is_on(hass, NIGHT_ON)
