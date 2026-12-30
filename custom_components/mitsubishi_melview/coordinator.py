"""Polls one unit and sends it commands."""

from __future__ import annotations

import asyncio
import logging
import random
from collections.abc import Mapping
from datetime import datetime, time, timedelta
from typing import TYPE_CHECKING

from homeassistant.config_entries import ConfigEntry
from homeassistant.core import CALLBACK_TYPE, HomeAssistant, callback
from homeassistant.exceptions import ConfigEntryAuthFailed, HomeAssistantError
from homeassistant.helpers.event import async_call_later
from homeassistant.helpers.update_coordinator import DataUpdateCoordinator, UpdateFailed
from homeassistant.util import dt as dt_util

from .api import MelViewAuthError, MelViewClient, MelViewError, UnitInfo, UnitState
from .const import (
    CONFIRM_DELAY,
    DOMAIN,
    FRESH,
    PENDING_TIMEOUT,
    POLL_JITTER,
    SETTLE_TIME,
    ZONE_SPILL,
)

if TYPE_CHECKING:
    from .controller import UnitSettings

_LOGGER = logging.getLogger(__name__)


def _within(now: time, start: time, end: time) -> bool:
    """Whether a time of day is in a period, which may run past midnight."""
    if start <= end:
        # Equal means the whole day.
        return start == end or start <= now < end
    return now >= start or now < end


class UnitCoordinator(DataUpdateCoordinator[UnitState]):
    """Keep the state of one unit.

    A command reaches the unit through the cloud, so for a while the cloud can still
    report the old state. Until it catches up (or PENDING_TIMEOUT passes) the commanded
    value is shown instead.
    """

    def __init__(
        self,
        hass: HomeAssistant,
        entry: ConfigEntry,
        client: MelViewClient,
        info: UnitInfo,
        settings: UnitSettings,
    ) -> None:
        """Set up the coordinator."""
        super().__init__(
            hass,
            _LOGGER,
            config_entry=entry,
            name=f"{DOMAIN} {info.id}",
        )
        self.settings = settings
        self.next_check: datetime | None = None
        self._last_command: datetime | None = None
        self._last_read: datetime | None = None
        self.client = client
        self.info = info
        # code -> (value, when it was sent)
        self._pending: dict[str, tuple[float, datetime]] = {}
        self._send_lock = asyncio.Lock()
        self._cancel_confirm: CALLBACK_TYPE | None = None

    def is_pending(self, code: str) -> bool:
        """Whether a command was sent that the unit has not confirmed yet."""
        return code in self._pending

    @property
    def is_fresh(self) -> bool:
        """Whether the state was read recently enough to act on."""
        return (
            self._last_read is not None and dt_util.utcnow() - self._last_read <= FRESH
        )

    @callback
    def _plan_next_check(self) -> None:
        """Choose when to read the unit next. Takes effect when that is scheduled."""
        now = dt_util.now()
        settings = self.settings
        day = time.fromisoformat(settings.day_start)
        night = time.fromisoformat(settings.night_start)
        if _within(now.time(), day, night):
            minutes = settings.day_every
        else:
            # A long night rate must not run on far into the day.
            morning = datetime.combine(now.date(), day, now.tzinfo)
            if morning <= now:
                morning = datetime.combine(
                    now.date() + timedelta(days=1), day, now.tzinfo
                )
            left = (morning - dt_util.utcnow()).total_seconds() / 60
            minutes = min(settings.night_every, left + settings.day_every)
        minutes *= random.uniform(1 - POLL_JITTER, 1 + POLL_JITTER)
        if self._last_command and now - self._last_command < timedelta(
            minutes=settings.fast_for
        ):
            minutes = min(minutes, settings.fast_every)
        self.update_interval = timedelta(minutes=minutes)
        self.next_check = dt_util.utcnow() + self.update_interval

    @callback
    def async_replan(self) -> None:
        """Apply changed settings now instead of after the next check."""
        self._plan_next_check()
        self._schedule_refresh()

    async def _async_update_data(self) -> UnitState:
        self._plan_next_check()
        async with self._send_lock:
            try:
                state = await self.client.unit_state(self.info)
            except MelViewAuthError as err:
                raise ConfigEntryAuthFailed(str(err)) from err
            except MelViewError as err:
                raise UpdateFailed(str(err)) from err
            self._last_read = dt_util.utcnow()
            return self._apply_pending(state)

    async def async_send(self, commands: Mapping[str, float]) -> None:
        """Send commands to the unit."""
        async with self._send_lock:
            commands = dict(commands)
            if any(c.startswith("Z") and v for c, v in commands.items()):
                # With a real zone open the spill is not needed; the app shuts it too.
                for zone in self.data.zones.values():
                    if zone.status == ZONE_SPILL:
                        commands.setdefault(f"Z{zone.id}", 0)
            try:
                state = await self.client.unit_state(self.info, commands)
            except MelViewError as err:
                raise HomeAssistantError(
                    f"{self.info.name}: command failed: {err}"
                ) from err
            sent = self._last_command = self._last_read = dt_util.utcnow()
            self._pending.update({c: (v, sent) for c, v in commands.items()})
            state = self._apply_pending(state)
        self._plan_next_check()
        self.async_set_updated_data(state)
        self._schedule_confirm()

    @callback
    def _apply_pending(self, state: UnitState) -> UnitState:
        now = dt_util.utcnow()
        for code, (value, sent) in list(self._pending.items()):
            if state.reflects(code, value):
                # The answer to a command can simply echo it, so only a later read counts.
                if now >= sent + SETTLE_TIME:
                    del self._pending[code]
            elif now >= sent + PENDING_TIMEOUT:
                _LOGGER.warning(
                    "%s did not act on command %s%g", self.info.name, code, value
                )
                del self._pending[code]
            else:
                state = state.with_command(code, value)
        return state

    @callback
    def _schedule_confirm(self) -> None:
        self.cancel_confirm()

        async def _confirm(_now: datetime) -> None:
            self._cancel_confirm = None
            await self.async_request_refresh()

        self._cancel_confirm = async_call_later(self.hass, CONFIRM_DELAY, _confirm)

    @callback
    def cancel_confirm(self) -> None:
        """Drop the planned re-read."""
        if self._cancel_confirm:
            self._cancel_confirm()
            self._cancel_confirm = None
