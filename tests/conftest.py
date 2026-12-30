"""Shared fixtures."""

import asyncio
import json
from datetime import datetime, timedelta

import pytest
from homeassistant.util import dt as dt_util
from pytest_homeassistant_custom_component.common import (
    MockConfigEntry,
    async_fire_time_changed,
)
from pytest_homeassistant_custom_component.test_util.aiohttp import (
    AiohttpClientMockResponse,
)

from custom_components.mitsubishi_melview.const import API_BASE, DOMAIN

from .fake_melview import EMAIL, PASSWORD, FakeMelView

OPTIONS = {
    "units": {
        "7": {
            "power_sensor": "sensor.chago_meter",
            "zones": {"1": "sensor.ling_room", "2": "sensor.orm_room"},
        }
    }
}


@pytest.fixture(autouse=True)
def _custom_integrations(enable_custom_integrations):
    """Let Home Assistant load the integration."""


@pytest.fixture(autouse=True)
def afternoon(hass, freezer):
    """Start at 14:00 local time, before anything is set up."""
    freezer.move_to(datetime(2026, 4, 13, 14, tzinfo=dt_util.get_default_time_zone()))


@pytest.fixture
def cloud(aioclient_mock):
    """Answer for MelView."""
    fake = FakeMelView()

    async def respond(method, url, data):
        status, answer = fake.handle(url.name, json.loads(data) if data else None)
        return AiohttpClientMockResponse(
            method, url, status=status, text=json.dumps(answer)
        )

    aioclient_mock.get(f"{API_BASE}rooms.aspx", side_effect=respond)
    for path in ("login", "unitcapabilities", "unitcommand"):
        aioclient_mock.post(f"{API_BASE}{path}.aspx", side_effect=respond)
    return fake


@pytest.fixture
def entry(hass):
    """An account with sensors mapped to two of the three zones."""
    entry = MockConfigEntry(
        domain=DOMAIN,
        unique_id=EMAIL,
        data={"email": EMAIL, "password": PASSWORD},
        options=OPTIONS,
    )
    entry.add_to_hass(hass)
    return entry


@pytest.fixture
def room(hass):
    """Set a room's temperature."""

    def _set(name, value, unit="°C"):
        hass.states.async_set(
            f"sensor.{name}_room",
            str(value),
            {"unit_of_measurement": unit, "device_class": "temperature"},
        )

    return _set


@pytest.fixture
async def unit(hass, cloud, entry, room):
    """The integration, running, with both rooms neither hot nor cold."""
    hass.states.async_set("sensor.chago_meter", "1.5", {"unit_of_measurement": "kW"})
    room("ling", 22.5)
    room("orm", 22.5)
    assert await hass.config_entries.async_setup(entry.entry_id)
    await hass.async_block_till_done()
    return entry


async def settle(hass):
    """Let everything that is due run.

    Not async_block_till_done, which would also sit out an automation's delays.
    """
    for _ in range(60):
        await asyncio.sleep(0)


@pytest.fixture
def wait(hass, freezer, unit):
    """Let minutes pass, half a minute at a time."""

    async def _wait(minutes):
        for _ in range(round(minutes * 2)):
            freezer.tick(timedelta(seconds=30))
            async_fire_time_changed(hass)
            await settle(hass)

    return _wait
