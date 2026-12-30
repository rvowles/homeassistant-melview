"""The manual hold, and the solar automation that respects it.

The unit starts out running, at 2 in the afternoon.
"""

from datetime import datetime, timedelta
from pathlib import Path

import pytest
from homeassistant.components.automation.config import AUTOMATION_BLUEPRINT_SCHEMA
from homeassistant.components.blueprint.models import Blueprint, BlueprintInputs
from homeassistant.core import Context, CoreState
from homeassistant.setup import async_setup_component
from homeassistant.util import dt as dt_util
from homeassistant.util.yaml import load_yaml
from pytest_homeassistant_custom_component.common import async_fire_time_changed

from .conftest import settle
from .test_entities import CLIMATE, call
from .test_sensor_control import STATUS

HOLD = "switch.kwong_pastry_manual_hold"
ENDS = "time.kwong_pastry_manual_hold_ends_at"
STARTED = "input_boolean.solar_started"
BLUEPRINT = (
    Path(__file__).parents[1] / "blueprints/automation/mitsubishi_melview/solar.yaml"
)


@pytest.fixture(autouse=True)
def afternoon(hass, freezer):
    """Start at 14:00 local time, before anything is set up."""
    freezer.move_to(datetime(2026, 4, 13, 14, tzinfo=dt_util.get_default_time_zone()))


def hold(hass) -> str:
    return hass.states.get(HOLD).state


def until(hass) -> str:
    return dt_util.as_local(hass.states.get(HOLD).attributes["until"]).strftime(
        "%d %H:%M"
    )


async def jump(hass, freezer, **delta) -> None:
    """Let time pass in one go."""
    freezer.tick(timedelta(**delta))
    async_fire_time_changed(hass)
    await settle(hass)


async def test_off_by_a_person_holds_until_morning(hass, freezer, unit) -> None:
    assert hold(hass) == "off"
    await call(hass, "climate", "turn_off", CLIMATE)
    assert (hold(hass), until(hass)) == ("on", "14 06:00")
    await jump(hass, freezer, hours=15, minutes=59)
    assert hold(hass) == "on"
    await jump(hass, freezer, minutes=2)
    assert hold(hass) == "off"
    # The hold is over, but sensor control still does not start what a person stopped.
    assert hass.states.get(STATUS).state == "unit_off"


async def test_off_at_the_wall_holds(hass, cloud, unit, wait) -> None:
    cloud.state["power"] = 0
    await wait(1.5)
    assert hold(hass) == "on"
    assert hass.states.get(STATUS).state == "manual_hold"


async def test_turning_on_ends_the_hold(hass, cloud, unit, wait) -> None:
    await call(hass, "climate", "turn_off", CLIMATE)
    await wait(2)
    cloud.state["power"] = 1
    await wait(1.5)
    assert hold(hass) == "off"
    await call(hass, "climate", "turn_off", CLIMATE)
    await call(hass, "climate", "turn_on", CLIMATE)
    assert hold(hass) == "off"


async def test_losing_the_unit_is_not_turning_it_off(hass, cloud, unit, wait) -> None:
    cloud.state |= {"fault": "COMM", "power": 0}
    await wait(3)
    cloud.state |= {"fault": "", "power": 1}
    await wait(3)
    assert hold(hass) == "off"


async def test_sensor_control_does_not_hold(hass, unit, room, wait) -> None:
    room("ling", 21)
    room("orm", 21)
    await wait(12)
    assert hass.states.get(STATUS).state == "standby"
    assert hold(hass) == "off"


async def test_command_the_unit_ignored_does_not_hold(hass, cloud, unit, wait) -> None:
    await call(hass, "climate", "turn_off", CLIMATE)
    await call(hass, "switch", "turn_off", HOLD)
    await wait(2)
    cloud.ignore_commands = True
    await call(hass, "climate", "turn_on", CLIMATE)
    await wait(3)
    assert hass.states.get(CLIMATE).state == "off"
    assert hold(hass) == "off"


async def test_off_while_home_assistant_was_down_holds(hass, cloud, unit) -> None:
    await hass.config_entries.async_unload(unit.entry_id)
    cloud.state["power"] = 0
    await hass.config_entries.async_setup(unit.entry_id)
    await hass.async_block_till_done()
    assert hold(hass) == "on"


async def test_hold_survives_a_reload(hass, unit) -> None:
    await call(hass, "climate", "turn_off", CLIMATE)
    await hass.config_entries.async_reload(unit.entry_id)
    await hass.async_block_till_done()
    assert (hold(hass), until(hass)) == ("on", "14 06:00")


async def test_hold_can_be_put_on_by_hand(hass, cloud, unit) -> None:
    await call(hass, "switch", "turn_on", HOLD)
    assert cloud.commands == ["PW0"]
    assert hold(hass) == "on"


async def test_hold_stops_standby_from_restarting(
    hass, cloud, unit, room, wait
) -> None:
    room("ling", 21)
    room("orm", 21)
    await wait(9)
    await call(hass, "switch", "turn_on", HOLD)
    room("orm", 30)
    await wait(20)
    assert cloud.commands == ["Z10,Z20", "PW0"]


async def test_changing_when_holds_end(hass, unit) -> None:
    await call(hass, "climate", "turn_off", CLIMATE)
    await call(hass, "time", "set_value", ENDS, time="18:30:00")
    assert until(hass) == "13 18:30"
    # Less than an hour away means the next day.
    await call(hass, "time", "set_value", ENDS, time="14:30:00")
    assert until(hass) == "14 14:30"


async def test_only_automations_do_not_hold(hass, unit) -> None:
    script = {
        "sequence": [{"action": "climate.turn_off", "target": {"entity_id": CLIMATE}}]
    }
    assert await async_setup_component(hass, "script", {"script": {"off": script}})
    assert await async_setup_component(
        hass,
        "automation",
        {
            "automation": [
                {
                    "triggers": {"trigger": "event", "event_type": event},
                    "actions": {"action": action, "target": {"entity_id": target}},
                }
                for event, action, target in (
                    ("chago", "climate.turn_off", CLIMATE),
                    ("tofu", "script.turn_on", "script.off"),
                )
            ]
        },
    )
    for event in ("chago", "tofu"):
        # The event's own context is a person's, as when they press a button.
        hass.bus.async_fire(event, context=Context(user_id="fiona"))
        await hass.async_block_till_done()
        assert hass.states.get(CLIMATE).state == "off"
        assert hold(hass) == "off"
        await call(hass, "climate", "turn_on", CLIMATE)
    # The same script run by a person does hold.
    await call(hass, "script", "turn_on", "script.off")
    assert hold(hass) == "on"


# The solar automation


async def add_solar(hass, started=False) -> None:
    """Set up the blueprint as a user would."""
    assert await async_setup_component(
        hass,
        "input_boolean",
        {"input_boolean": {"solar_started": {"initial": started}}},
    )
    blueprint = Blueprint(
        load_yaml(str(BLUEPRINT)),
        expected_domain="automation",
        schema=AUTOMATION_BLUEPRINT_SCHEMA,
    )
    inputs = BlueprintInputs(
        blueprint,
        {
            "use_blueprint": {
                "path": "solar.yaml",
                "input": {
                    "climate": CLIMATE,
                    "hold": HOLD,
                    "started": STARTED,
                    "room": "sensor.isaan_room",
                    "spare": "sensor.spare",
                },
            }
        },
    )
    inputs.validate()
    assert await async_setup_component(
        hass, "automation", {"automation": [inputs.async_substitute()]}
    )
    await hass.async_block_till_done()
    assert hass.states.async_entity_ids("automation")


@pytest.fixture
async def solar(hass, cloud, unit, room, wait):
    """The blueprint, with the unit off and nobody holding it. Returns a way to set the sun."""

    def _sun(watts) -> None:
        hass.states.async_set("sensor.spare", str(watts), {"unit_of_measurement": "W"})

    # Warm enough for solar, but not for sensor control to shut any zone.
    room("isaan", 25)
    _sun(-500)
    await call(hass, "climate", "turn_off", CLIMATE)
    await call(hass, "switch", "turn_off", HOLD)
    await wait(2)
    cloud.commands.clear()
    await add_solar(hass)
    return _sun


START = ["PW1,MD3", "TS21"]


async def test_solar_starts_and_stops(hass, cloud, solar, wait) -> None:
    solar(3000)
    await wait(9)
    assert cloud.commands == []
    await wait(2)
    assert cloud.commands == START
    assert hass.states.get(STARTED).state == "on"
    # A cloud shorter than 15 minutes changes nothing.
    solar(-1000)
    await wait(10)
    solar(500)
    await wait(30)
    assert cloud.commands == START
    solar(-1000)
    await wait(16)
    assert cloud.commands == [*START, "PW0"]
    assert hass.states.get(STARTED).state == "off"
    assert hold(hass) == "off"


async def test_solar_runs_for_the_minimum_time(cloud, solar, wait) -> None:
    solar(3000)
    await wait(10.5)
    solar(-1000)
    await wait(28)
    assert cloud.commands == START
    await wait(3)
    assert cloud.commands == [*START, "PW0"]


async def test_solar_waits_for_heat(cloud, room, solar, wait) -> None:
    room("isaan", 23)
    solar(3000)
    await wait(20)
    assert cloud.commands == []
    room("isaan", 24.5)
    await wait(6)
    assert cloud.commands == START


@pytest.mark.parametrize("where", ["home assistant", "wall"])
async def test_solar_leaves_it_off_after_a_person_turns_it_off(
    hass, freezer, cloud, solar, wait, where
) -> None:
    """A cloud passing must not turn the unit on against somebody's wishes."""
    solar(3000)
    await wait(12)
    if where == "wall":
        cloud.state["power"] = 0
        await wait(1.5)
    else:
        await call(hass, "climate", "turn_off", CLIMATE)
    assert hold(hass) == "on"
    await wait(1)
    assert hass.states.get(STARTED).state == "off"
    cloud.commands.clear()
    for _ in range(3):
        solar(-1000)
        await wait(20)
        solar(3000)
        await wait(20)
    assert cloud.commands == []

    # The next day it may start again.
    solar(-500)
    await jump(hass, freezer, hours=17)
    assert hold(hass) == "off"
    solar(3000)
    await wait(12)
    assert cloud.commands == START


async def test_solar_leaves_alone_what_a_person_started(
    hass, cloud, solar, wait
) -> None:
    await call(hass, "climate", "turn_on", CLIMATE)
    solar(3000)
    await wait(15)
    solar(-1000)
    await wait(40)
    assert cloud.commands == ["PW1"]


async def test_solar_ends_a_pause_when_the_sun_goes(
    hass, cloud, room, solar, wait
) -> None:
    """Paused by sensor control, the unit must not restart without sun."""
    solar(3000)
    await wait(12)
    room("ling", 21)
    room("orm", 21)
    await wait(10)
    assert hass.states.get(STATUS).state == "standby"
    assert hass.states.get(STARTED).state == "on"
    solar(-1000)
    await wait(31)
    assert hass.states.get(STATUS).state == "unit_off"
    assert hass.states.get(STARTED).state == "off"
    cloud.commands.clear()
    room("orm", 30)
    await wait(20)
    assert cloud.commands == []


async def test_solar_stops_when_the_meter_goes_silent(cloud, solar, wait) -> None:
    solar(3000)
    await wait(50)
    solar("unavailable")
    await wait(16)
    assert cloud.commands == [*START, "PW0"]


async def test_solar_stops_after_a_restart_in_the_dark(
    hass, cloud, unit, room, wait
) -> None:
    """The sun went while Home Assistant was down, so nothing changes to say so."""
    room("isaan", 25)
    hass.states.async_set("sensor.spare", "-1000", {"unit_of_measurement": "W"})
    hass.set_state(CoreState.not_running)
    await add_solar(hass, started=True)
    await hass.async_start()
    await wait(29)
    assert cloud.commands == []
    await wait(2)
    assert cloud.commands == ["PW0"]
    assert hass.states.get(STARTED).state == "off"
