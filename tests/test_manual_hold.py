"""The manual hold, and the solar automation that respects it.

The unit starts out running, at 2 in the afternoon.
"""

from datetime import timedelta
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
    await wait(6)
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
    await wait(6)
    assert hass.states.get(CLIMATE).state == "unavailable"
    cloud.state |= {"fault": "", "power": 1}
    await wait(6)
    assert hass.states.get(CLIMATE).state == "cool"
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


async def test_automation_that_acts_at_once_does_not_hold(hass, cloud, unit) -> None:
    """Triggered by a state change, it can act before it is announced."""
    assert await async_setup_component(
        hass,
        "automation",
        {
            "automation": {
                "triggers": {"trigger": "state", "entity_id": "sensor.char_siu"},
                "actions": {
                    "action": "climate.turn_off",
                    "target": {"entity_id": CLIMATE},
                },
            }
        },
    )
    await hass.async_block_till_done()
    hass.states.async_set("sensor.char_siu", "ready")
    await settle(hass)
    assert cloud.commands == ["PW0"]
    assert hold(hass) == "off"


# The solar automation


@pytest.fixture
def solar_inputs(request):
    """Extra blueprint inputs, for tests that need them."""
    return getattr(request, "param", {})


@pytest.fixture(autouse=True)
async def automations_off(hass):
    """Stop the recheck's clock at the end, which would otherwise outlive the test."""
    yield
    for automation in hass.states.async_entity_ids("automation"):
        await call(hass, "automation", "turn_off", automation)


async def add_solar(hass, started=False, inputs=None) -> None:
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
    filled = BlueprintInputs(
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
                    **(inputs or {}),
                },
            }
        },
    )
    filled.validate()
    assert await async_setup_component(
        hass, "automation", {"automation": [filled.async_substitute()]}
    )
    await hass.async_block_till_done()
    assert hass.states.async_entity_ids("automation")


@pytest.fixture
async def solar(hass, cloud, unit, room, wait, solar_inputs):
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
    await add_solar(hass, inputs=solar_inputs)
    return _sun


START = ["PW1,MD3,TS21"]


def onoff(cloud) -> list[str]:
    """Return the commands sent, leaving out the fan."""
    return [c for c in cloud.commands if not c.startswith("FS")]


async def test_solar_starts_and_stops(hass, cloud, solar, wait) -> None:
    solar(3000)
    await wait(9)
    assert onoff(cloud) == []
    await wait(2)
    assert onoff(cloud) == START
    assert hass.states.get(STARTED).state == "on"
    # A cloud shorter than 15 minutes changes nothing.
    solar(-1000)
    await wait(10)
    solar(500)
    await wait(30)
    assert onoff(cloud) == START
    solar(-1000)
    await wait(16)
    assert onoff(cloud) == [*START, "PW0"]
    assert hass.states.get(STARTED).state == "off"
    assert hold(hass) == "off"


async def test_solar_runs_for_the_minimum_time(cloud, solar, wait) -> None:
    solar(3000)
    await wait(10.5)
    solar(-1000)
    await wait(28)
    assert onoff(cloud) == START
    await wait(3)
    assert onoff(cloud) == [*START, "PW0"]


async def test_solar_waits_for_heat(cloud, room, solar, wait) -> None:
    room("isaan", 23)
    solar(3000)
    await wait(20)
    assert onoff(cloud) == []
    room("isaan", 24.5)
    await wait(6)
    assert onoff(cloud) == START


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
    assert onoff(cloud) == []

    # The next day it may start again.
    solar(-500)
    await jump(hass, freezer, hours=17)
    assert hold(hass) == "off"
    solar(3000)
    await wait(12)
    assert onoff(cloud) == START


async def test_solar_leaves_alone_what_a_person_started(
    hass, cloud, solar, wait
) -> None:
    await call(hass, "climate", "turn_on", CLIMATE)
    solar(3000)
    await wait(15)
    solar(-1000)
    await wait(40)
    assert onoff(cloud) == ["PW1"]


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
    assert onoff(cloud) == []


async def test_solar_stops_when_the_meter_goes_silent(cloud, solar, wait) -> None:
    solar(3000)
    await wait(50)
    solar("unavailable")
    await wait(16)
    assert onoff(cloud) == [*START, "PW0"]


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
    assert onoff(cloud) == []
    await wait(2)
    assert onoff(cloud) == ["PW0"]
    assert hass.states.get(STARTED).state == "off"


async def test_solar_ramps_up_and_down(hass, cloud, solar, wait) -> None:
    solar(3000)
    await wait(10.5)
    # The unit now uses part of it, but plenty is left.
    assert cloud.commands == [*START, "FS2"]
    solar(1500)
    await wait(9)
    assert len(cloud.commands) == 2
    await wait(2)
    assert cloud.commands[2:] == ["FS0"]
    # Short: slower first, off only if that is not enough.
    solar(-800)
    await wait(4)
    assert len(cloud.commands) == 3
    await wait(2)
    assert cloud.commands[3:] == ["FS2"]
    solar(100)
    await wait(20)
    assert len(cloud.commands) == 4
    # Sun again, and then gone for good.
    solar(900)
    await wait(11)
    assert cloud.commands[4:] == ["FS0"]
    solar(-1000)
    await wait(16)
    assert cloud.commands[5:] == ["FS2", "PW0"]


async def test_solar_stays_low_with_little_to_spare(cloud, solar, wait) -> None:
    solar(2100)
    await wait(10.5)
    solar(200)
    await wait(40)
    assert cloud.commands == [*START, "FS2"]


async def test_solar_leaves_a_fan_speed_a_person_chose(
    hass, cloud, solar, wait
) -> None:
    solar(2100)
    await wait(10.5)
    solar(200)
    await call(hass, "climate", "set_fan_mode", CLIMATE, fan_mode="medium")
    solar(3000)
    await wait(20)
    solar(-800)
    await wait(8)
    assert cloud.commands == [*START, "FS2", "FS3"]
    await wait(8)
    assert cloud.commands[3:] == ["PW0"]


def battery(hass, level) -> None:
    hass.states.async_set("sensor.battery", str(level), {"unit_of_measurement": "%"})


@pytest.mark.parametrize("solar_inputs", [{"battery": "sensor.battery"}], indirect=True)
async def test_solar_waits_for_the_battery(hass, cloud, solar, wait) -> None:
    battery(hass, 89)
    solar(5000)
    await wait(40)
    assert cloud.commands == []
    battery(hass, 90)
    await wait(11)
    assert onoff(cloud) == START
    # Down again while there is still sun: off after the usual wait.
    await wait(30)
    battery(hass, 89)
    await wait(14)
    assert onoff(cloud) == START
    await wait(2)
    assert onoff(cloud) == [*START, "PW0"]


@pytest.mark.parametrize("solar_inputs", [{"battery": "sensor.battery"}], indirect=True)
@pytest.mark.parametrize("level", ["unknown", "unavailable"])
async def test_solar_does_not_guess_the_battery(
    hass, cloud, solar, wait, level
) -> None:
    battery(hass, level)
    solar(5000)
    await wait(40)
    assert cloud.commands == []


@pytest.fixture
async def late(hass, solar):
    """The automation, switched off. Returns a way to switch it on."""
    (automation,) = hass.states.async_entity_ids("automation")
    await call(hass, "automation", "turn_off", automation)

    async def _on():
        await call(hass, "automation", "turn_on", automation)
        return automation

    return _on


async def test_solar_starts_when_switched_on_in_the_sun(
    hass, cloud, solar, late, wait
) -> None:
    """Nothing changes any more, yet everything is right."""
    solar(3000)
    await wait(20)
    await late()
    # Still 10 minutes of sun first, which it cannot know about from before.
    await wait(9)
    assert onoff(cloud) == []
    await wait(8)
    assert onoff(cloud) == START
    assert hass.states.get(STARTED).state == "on"
    await wait(30)
    assert cloud.commands == [*START, "FS2", "FS0"]


async def test_solar_looks_again_after_a_cloud(cloud, solar, late, wait) -> None:
    solar(3000)
    await late()
    await wait(8)
    solar(1000)
    await wait(1)
    solar(3000)
    await wait(9)
    assert onoff(cloud) == []
    await wait(8)
    assert onoff(cloud) == START


@pytest.mark.parametrize("why", ["hold", "cool", "dark"])
async def test_solar_looks_again_in_vain(
    hass, cloud, room, solar, late, wait, why
) -> None:
    """It does not start, nor fill the logbook with runs that do nothing."""
    solar(1000 if why == "dark" else 3000)
    if why == "hold":
        await call(hass, "switch", "turn_on", HOLD)
    if why == "cool":
        room("isaan", 23)
    automation = await late()
    await wait(40)
    assert cloud.commands == []
    assert hass.states.get(automation).attributes["last_triggered"] is None


async def test_solar_looks_again_but_a_person_was_first(
    hass, cloud, solar, late, wait
) -> None:
    """Turned on by hand during the wait: not ours to run or to turn off."""
    solar(3000)
    await late()
    await wait(7)
    await call(hass, "climate", "turn_on", CLIMATE)
    await wait(20)
    assert "PW1,MD3,TS21" not in cloud.commands
    assert hass.states.get(STARTED).state == "off"


@pytest.mark.parametrize("solar_inputs", [{"enough_for": 60}], indirect=True)
async def test_solar_rechecks_do_not_pile_up(hass, cloud, solar, late, wait) -> None:
    """Too many at once would leave no room for the run that turns the unit off."""
    solar(3000)
    automation = await late()
    await wait(40)
    assert hass.states.get(automation).attributes["current"] == 1
    await wait(27)
    assert onoff(cloud) == START
