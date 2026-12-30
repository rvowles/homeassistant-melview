"""However badly things go, MelView must not be flooded with requests."""

import asyncio
import contextlib
import itertools
from datetime import datetime, timedelta

import pytest
from homeassistant.exceptions import HomeAssistantError
from homeassistant.setup import async_setup_component
from homeassistant.util import dt as dt_util
from pytest_homeassistant_custom_component.common import async_fire_time_changed

from custom_components.mitsubishi_melview.throttle import BURST, PER_MINUTE, Throttle

from .conftest import settle
from .test_entities import CLIMATE, call

HOLD = "switch.kwong_pastry_manual_hold"
NEXT = "sensor.kwong_pastry_next_check"
AFTER_CHANGE = "number.kwong_pastry_after_a_change_check_every"
BY_DAY = "number.kwong_pastry_by_day_check_every"
AT_NIGHT = "number.kwong_pastry_at_night_check_every"
DAY = "time.kwong_pastry_day_checks_start_at"
NIGHT = "time.kwong_pastry_night_checks_start_at"


@pytest.fixture
def seconds(hass, freezer, unit):
    """Let seconds pass, doing something at each step."""

    async def _seconds(count, each=None, step=1):
        for second in range(0, count, step):
            freezer.tick(timedelta(seconds=step))
            async_fire_time_changed(hass)
            if each:
                await each(second)
            await settle(hass)

    return _seconds


async def gaps(cloud, seconds, hours) -> list[int]:
    """Return the seconds between checks while nothing else happens."""
    times = []

    async def note(second):
        if cloud.requests:
            times.append(second)
            cloud.requests.clear()

    cloud.requests.clear()
    await seconds(hours * 3600, note, step=5)
    return [b - a for a, b in itertools.pairwise(times)]


async def test_quiet_day_is_a_check_about_every_5_minutes(cloud, seconds) -> None:
    found = await gaps(cloud, seconds, 3)
    # 10% either way, seen in steps of 5 seconds.
    assert 265 <= min(found) < max(found) <= 340


async def test_quiet_night_is_a_check_about_every_15_minutes(
    hass, cloud, freezer, seconds
) -> None:
    freezer.move_to(datetime(2026, 4, 13, 23, tzinfo=dt_util.get_default_time_zone()))
    await seconds(30, step=5)
    found = await gaps(cloud, seconds, 6)
    assert 805 <= min(found) < max(found) <= 1000


async def test_day_rate_returns_in_the_morning(hass, cloud, freezer, seconds) -> None:
    await call(hass, "number", "set_value", AT_NIGHT, value=60)
    freezer.move_to(
        datetime(2026, 4, 14, 6, 50, tzinfo=dt_util.get_default_time_zone())
    )
    await seconds(30, step=5)
    due = dt_util.as_local(dt_util.parse_datetime(hass.states.get(NEXT).state))
    # Not 7:50.
    assert (due.hour, due.minute) in {(7, m) for m in range(8)}


async def test_checks_every_minute_for_a_while_after_a_change(
    hass, cloud, seconds
) -> None:
    await call(hass, "climate", "set_temperature", CLIMATE, temperature=21)
    cloud.requests.clear()
    await seconds(590)
    # One to confirm the command, then one a minute.
    assert 9 <= len(cloud.requests) <= 11
    await seconds(80)
    cloud.requests.clear()
    await seconds(1200, step=5)
    assert 3 <= len(cloud.requests) <= 5


async def test_check_settings_count_at_once(hass, cloud, seconds) -> None:
    async def minutes_to_next():
        due = dt_util.parse_datetime(hass.states.get(NEXT).state)
        return (due - dt_util.utcnow()).total_seconds() / 60

    await call(hass, "number", "set_value", BY_DAY, value=30)
    assert 26 < await minutes_to_next() < 34
    await call(hass, "number", "set_value", AT_NIGHT, value=50)
    # It is 14:00, so this makes it night.
    await call(hass, "time", "set_value", NIGHT, time="13:00:00")
    assert 44 < await minutes_to_next() < 56
    # A day that runs past midnight.
    await call(hass, "time", "set_value", DAY, time="13:30:00")
    assert 26 < await minutes_to_next() < 34
    await call(hass, "number", "set_value", AFTER_CHANGE, value=3)
    await call(hass, "climate", "set_temperature", CLIMATE, temperature=21)
    assert 2.9 < await minutes_to_next() < 3.1


async def test_settings_survive_a_reload(hass, unit) -> None:
    await call(hass, "number", "set_value", BY_DAY, value=7)
    await call(hass, "time", "set_value", NIGHT, time="21:15:00")
    await hass.config_entries.async_reload(unit.entry_id)
    await hass.async_block_till_done()
    assert float(hass.states.get(BY_DAY).state) == 7
    assert hass.states.get(NIGHT).state == "21:15:00"


async def test_sensor_control_looks_before_it_acts(hass, cloud, room, seconds) -> None:
    """Turned off at the wall between checks, just before sensor control would stop it."""
    await call(hass, "number", "set_value", BY_DAY, value=60)
    room("ling", 21)
    room("orm", 21)
    await seconds(290, step=5)
    cloud.state["power"] = 0
    await seconds(600, step=5)
    assert cloud.commands == []
    assert hass.states.get(HOLD).state == "on"
    room("orm", 30)
    await seconds(1800, step=5)
    assert cloud.commands == []


async def test_chatty_sensors_cost_nothing(cloud, room, seconds) -> None:
    cloud.requests.clear()

    async def chatter(second):
        room("ling", 22.4 + second % 2 / 10)

    await seconds(600, chatter)
    assert len(cloud.requests) <= 10


async def test_refused_commands_are_not_retried_at_every_sensor_change(
    cloud, room, seconds
) -> None:
    cloud.broken["commands"] = 500
    cloud.requests.clear()

    async def chatter(second):
        room("ling", 20 + second % 2 / 10)
        room("orm", 24 + second % 2 / 10)

    await seconds(900, chatter)
    # 15 polls, and about 10 minutes of trying to shut the zone.
    assert len(cloud.requests) <= 30


async def test_flapping_sensor_does_not_flap_the_zone(
    hass, cloud, room, seconds
) -> None:
    for setting in ("shut_after", "reopen_after", "restart_margin"):
        entity = next(
            e for e in hass.states.async_entity_ids("number") if e.endswith(setting)
        )
        low = hass.states.get(entity).attributes["min"]
        await call(hass, "number", "set_value", entity, value=low)
    cloud.requests.clear()

    async def flap(second):
        room("ling", 18 if second % 2 else 30)

    await seconds(600, flap)
    assert len(cloud.commands) <= 10
    assert len(cloud.requests) <= 30


@pytest.mark.parametrize("status", [429, 500, 503])
async def test_backs_off_while_the_service_is_down(cloud, seconds, status) -> None:
    cloud.broken["unitcommand.aspx"] = status
    cloud.requests.clear()
    await seconds(3600, step=5)
    # Not 60, or 180 with a new sign-in each time.
    assert len(cloud.requests) <= 33
    cloud.broken.clear()
    await seconds(1000, step=5)
    assert cloud.requests[-1] == "unitcommand.aspx"


async def test_recovers_by_itself(hass, cloud, seconds) -> None:
    cloud.broken["unitcommand.aspx"] = 503
    await seconds(1800, step=5)
    assert hass.states.get(CLIMATE).state == "unavailable"
    cloud.broken.clear()
    await seconds(1000, step=5)
    assert hass.states.get(CLIMATE).state == "cool"


async def test_runaway_automation_is_cut_off(hass, cloud, seconds) -> None:
    cloud.requests.clear()
    refused = 0

    async def runaway(second):
        nonlocal refused
        for _ in range(5):
            try:
                await call(hass, "climate", "turn_on", CLIMATE)
            except HomeAssistantError:
                refused += 1

    await seconds(300, runaway)
    assert len(cloud.requests) <= BURST + 5 * PER_MINUTE
    assert refused > 1000
    # Reading the state still works, so nothing shows as unavailable.
    assert hass.states.get(CLIMATE).state == "cool"


async def test_a_scene_for_every_zone_goes_through(hass, cloud, unit) -> None:
    zones = [
        e.entity_id
        for e in hass.states.async_all("switch")
        if "zone_id" in e.attributes or "shut_by_sensor_control" in e.attributes
    ]
    assert zones
    await asyncio.gather(*(call(hass, "switch", "turn_off", z) for z in zones * 4))
    assert len(cloud.commands) == len(zones) * 4


async def test_wrong_password_is_tried_once(hass, cloud, seconds) -> None:
    cloud.password = "keep-silent"
    cloud.signed_in = False
    cloud.logins = 0

    async def press(second):
        if second % 10 == 0:
            # Once unavailable, Home Assistant does not even pass the command on.
            with contextlib.suppress(HomeAssistantError):
                await call(hass, "climate", "turn_on", CLIMATE)

    await seconds(600, press)
    assert cloud.logins == 1


async def test_reloading_does_not_get_around_the_pause(
    hass, cloud, unit, freezer, seconds
) -> None:
    cloud.broken["unitcommand.aspx"] = 503
    await seconds(1200, step=5)
    # Past the pause, so that one reload gets through, with a sign-in that works.
    freezer.tick(601)
    cloud.requests.clear()
    for _ in range(20):
        await hass.config_entries.async_reload(unit.entry_id)
    assert len(cloud.requests) <= 6


async def test_asking_for_updates_is_limited(hass, cloud, seconds) -> None:
    assert await async_setup_component(hass, "homeassistant", {})
    cloud.requests.clear()

    async def ask(second):
        await hass.services.async_call(
            "homeassistant", "update_entity", {"entity_id": [CLIMATE]}, blocking=False
        )

    await seconds(300, ask)
    assert len(cloud.requests) <= 32


async def test_service_can_ask_for_quiet(freezer) -> None:
    throttle = Throttle()
    throttle.failed(retry_after=900)
    freezer.tick(890)
    assert throttle.refusal()
    freezer.tick(20)
    assert throttle.refusal() is None
    # But not for longer than an hour.
    throttle.failed(retry_after=999999)
    freezer.tick(3601)
    assert throttle.refusal() is None


async def test_one_failure_does_not_pause(freezer) -> None:
    throttle = Throttle()
    throttle.failed()
    assert throttle.refusal() is None
    throttle.failed()
    assert throttle.refusal()
