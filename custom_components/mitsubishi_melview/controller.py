"""Sensor control: opens and shuts zones from room sensors, and stops and starts the unit.

The rules:

* An open zone is shut once its sensor has been at the threshold for "shut after".
* A zone that sensor control shut is reopened once its sensor has drifted past the
  threshold by the restart margin for "reopen after".
* When every mapped zone has been shut for "unit off after", the unit is turned off,
  whoever shut them.
* A unit that sensor control turned off is turned on again when one of its zones needs
  it, but not before it has rested for the minimum off time.

Sensor control only reopens what it shut and only restarts what it stopped ("held"
below), so anything a person turns off stays off.

The unit itself only knows its own sensor, and idles once that reaches the set
temperature, however hot the rooms are. "Follow the rooms" therefore keeps the set
temperature a little past the unit's own reading while a mapped room is open, and puts
the original back afterwards.

The manual hold is separate, and is there for automations as well: when a person turns
the unit off, by whatever means, the hold is on until a set time of day. Nothing here
starts the unit during a hold, and automations can check it before they do.
"""

from __future__ import annotations

import asyncio
import logging
import math
from collections.abc import Mapping
from dataclasses import asdict, dataclass, field
from datetime import datetime, time, timedelta
from enum import StrEnum
from typing import Any

from homeassistant.const import ATTR_UNIT_OF_MEASUREMENT, UnitOfTemperature
from homeassistant.core import CALLBACK_TYPE, Event, HomeAssistant, callback
from homeassistant.exceptions import HomeAssistantError
from homeassistant.helpers.event import (
    async_track_point_in_utc_time,
    async_track_state_change_event,
    async_track_time_interval,
)
from homeassistant.util import dt as dt_util
from homeassistant.util.unit_conversion import TemperatureConverter

from .const import (
    CONTROL_INTERVAL,
    CONTROL_SPACING,
    FOLLOW_DRIFT,
    FOLLOW_GAP,
    FOLLOW_LINGER,
    MIN_HOLD,
    MODE_AUTO,
    MODE_COOL,
    MODE_HEAT,
    ZONE_ON,
)
from .coordinator import UnitCoordinator

_LOGGER = logging.getLogger(__name__)


@dataclass
class ZoneSettings:
    """Settings and memory for one mapped zone."""

    enabled: bool = True
    # Sensor control shut this zone, so it may reopen it.
    held: bool = False
    threshold: float = 22.0
    margin: float = 1.0
    shut_after: float = 5
    reopen_after: float = 5


@dataclass
class UnitSettings:
    """Settings and memory for one unit."""

    enabled: bool = True
    # Sensor control turned the unit off, so it may turn it on.
    held: bool = False
    off_since: str | None = None
    off_after: float = 2
    min_off: float = 10
    # Follow the rooms: whether it is wanted, and whether a person has since chosen a
    # temperature, which then stands until the unit next starts.
    follow: bool = False
    follow_paused: bool = False
    # While following: the temperature to put back, and the one last sent.
    follow_from: float | None = None
    follow_sent: float | None = None
    # Whether the unit was last seen on. Cleared when it is told to turn off, so if this
    # is set and the unit is off, somebody turned it off at the wall or in the app.
    seen_on: bool = False
    hold_until: str | None = None
    # Time of day a manual hold ends.
    hold_end: str = "06:00:00"
    # Minutes between readings: for fast_for minutes after a command, by day and at night.
    fast_every: float = 1
    fast_for: float = 10
    day_every: float = 5
    night_every: float = 15
    day_start: str = "07:00:00"
    night_start: str = "22:00:00"
    zones: dict[int, ZoneSettings] = field(default_factory=dict)

    @classmethod
    def load(cls, data: Mapping[str, Any] | None) -> UnitSettings:
        """Read what as_dict() saved."""
        data = dict(data or {})
        zones = {int(k): ZoneSettings(**v) for k, v in data.pop("zones", {}).items()}
        return cls(**data, zones=zones)

    def as_dict(self) -> dict[str, Any]:
        """Return a form that can be saved."""
        return asdict(self)


class Status(StrEnum):
    """What sensor control is doing."""

    DISABLED = "disabled"
    RUNNING = "running"
    # Shut down by sensor control, and will restart by itself.
    STANDBY = "standby"
    # Turned off by a person, and nothing may start it until the hold ends.
    MANUAL_HOLD = "manual_hold"
    # Turned off by somebody or something else, and will stay off.
    UNIT_OFF = "unit_off"


class SensorControl:
    """Sensor control for one unit. All commands to the unit go through here."""

    def __init__(
        self,
        hass: HomeAssistant,
        coordinator: UnitCoordinator,
        settings: UnitSettings,
        sensors: Mapping[int, str],
        power_sensor: str | None,
        save: CALLBACK_TYPE,
    ) -> None:
        """Set up control of a unit from {zone id: temperature sensor}."""
        self.hass = hass
        self.coordinator = coordinator
        self.settings = settings
        self.sensors = {z: s for z, s in sensors.items() if z in coordinator.info.zones}
        self.power_sensor = power_sensor
        self._save = save
        # When each condition being timed became true.
        self._since: dict[str, datetime] = {}
        self._lock = asyncio.Lock()
        self._cancel_hold_end: CALLBACK_TYPE | None = None
        self._last_sent: datetime | None = None
        # The last temperature sent got no answer, so it may not have arrived.
        self._follow_unsure = False
        for zone_id in self.sensors:
            settings.zones.setdefault(zone_id, ZoneSettings())

    @callback
    def async_start(self) -> list[CALLBACK_TYPE]:
        """Start watching. Returns the callbacks that stop it."""
        self._schedule_hold_end()
        self._observe()
        stops = [
            self.coordinator.async_add_listener(self._observe),
            self._stop_hold_timer,
        ]
        if not self.sensors:
            return stops

        @callback
        def _changed(_event: Event | datetime | None = None) -> None:
            self._schedule()

        self._schedule()
        return [
            *stops,
            self.coordinator.async_add_listener(_changed),
            async_track_state_change_event(
                self.hass, list(self.sensors.values()), _changed
            ),
            async_track_time_interval(self.hass, _changed, CONTROL_INTERVAL),
        ]

    @callback
    def _schedule(self) -> None:
        # A run in progress is left alone: the interval picks up anything it misses.
        if not self._lock.locked():
            self.coordinator.config_entry.async_create_task(
                self.hass, self.async_evaluate(), "melview sensor control"
            )

    @property
    def status(self) -> Status:
        """What sensor control is doing."""
        if not self.settings.enabled:
            return Status.DISABLED
        if self.coordinator.data.power:
            return Status.RUNNING
        if self.hold_active:
            return Status.MANUAL_HOLD
        return Status.STANDBY if self.settings.held else Status.UNIT_OFF

    # The manual hold

    @property
    def hold_until(self) -> datetime | None:
        """When the manual hold ends, or None if there is none."""
        if not self.settings.hold_until:
            return None
        until = dt_util.parse_datetime(self.settings.hold_until, raise_on_error=True)
        return until if until > dt_util.utcnow() else None

    @property
    def hold_active(self) -> bool:
        """Whether nothing may start the unit by itself."""
        return self.hold_until is not None

    @callback
    def _set_hold(self, on: bool) -> None:
        """Start a hold, or end it."""
        until = None
        if on:
            end = time.fromisoformat(self.settings.hold_end)
            earliest = dt_util.now() + MIN_HOLD
            until = datetime.combine(earliest.date(), end, earliest.tzinfo)
            if until < earliest:
                until = datetime.combine(
                    earliest.date() + timedelta(days=1), end, earliest.tzinfo
                )
        self.settings.hold_until = until and until.isoformat()
        self._schedule_hold_end()

    @callback
    def _stop_hold_timer(self) -> None:
        if self._cancel_hold_end:
            self._cancel_hold_end()
            self._cancel_hold_end = None

    @callback
    def _schedule_hold_end(self) -> None:
        self._stop_hold_timer()

        @callback
        def _ended(_now: datetime) -> None:
            self._cancel_hold_end = None
            self.settings.hold_until = None
            self.async_changed()

        if until := self.hold_until:
            self._cancel_hold_end = async_track_point_in_utc_time(
                self.hass, _ended, until
            )

    async def async_hold(self) -> None:
        """Keep the unit off until the hold ends, turning it off if it is on."""
        if self.coordinator.data.power:
            await self.async_user_command({"PW": 0})
            return
        self.settings.held = False
        self._set_hold(True)
        self.async_changed()

    @callback
    def async_release_hold(self) -> None:
        """Let automations start the unit again."""
        self._set_hold(False)
        self.async_changed()

    @callback
    def async_set_period_start(self, key: str, start: time) -> None:
        """Change when the day or the night rate of reading the unit starts."""
        setattr(self.settings, key, start.isoformat())
        self.coordinator.async_replan()
        self.async_changed()

    @callback
    def async_set_hold_end(self, end: time) -> None:
        """Change the time of day holds end, including one that is on now."""
        self.settings.hold_end = end.isoformat()
        if self.hold_active:
            self._set_hold(True)
        self.async_changed()

    @callback
    def _observe(self) -> None:
        """Notice the unit being turned on or off outside Home Assistant."""
        state = self.coordinator.data
        if (
            not self.coordinator.last_update_success
            or not state.online
            # Until the unit confirms it, this is only what we asked for.
            or self.coordinator.is_pending("PW")
            or state.power == self.settings.seen_on
        ):
            return
        self.settings.seen_on = state.power
        self.settings.held = False
        self._set_hold(not state.power)
        self.async_changed()

    # Things people do

    async def async_user_command(
        self, commands: Mapping[str, float], *, by_person: bool = True
    ) -> None:
        """Send a command somebody asked for, which sensor control then respects.

        An automation can ask too. Then turning the unit off does not start a hold.
        """
        async with self._lock:
            power = commands.get("PW")
            was_on = self.coordinator.data.power
            if power == 0:
                self.settings.seen_on = False
                commands = self._with_original_temperature(commands)
            await self.coordinator.async_send(commands)
            if "TS" in commands:
                self._forget_original_temperature()
                if power is None and was_on and by_person:
                    self.settings.follow_paused = True
            if power == 0:
                self.settings.held = False
            if power == 1 or (power == 0 and by_person):
                self._set_hold(power == 0)
            for zone_id, zone in self.settings.zones.items():
                if f"Z{zone_id}" in commands:
                    zone.held = False
        self.async_changed()

    @callback
    def async_enable_unit(self, enabled: bool) -> None:
        """Turn sensor control on or off. Turning it on lets it start the unit."""
        self.settings.enabled = enabled
        self.settings.held = enabled and not self.coordinator.data.power
        self._since.clear()
        self.async_changed()

    @callback
    def async_enable_follow(self, enabled: bool) -> None:
        """Turn following the rooms on or off."""
        self.settings.follow = enabled
        self.settings.follow_paused = False
        self.async_changed()

    @callback
    def async_enable_zone(self, zone_id: int, enabled: bool) -> None:
        """Put a zone under sensor control or take it out."""
        zone = self.settings.zones[zone_id]
        zone.enabled = enabled
        zone.held = enabled and not self._is_open(zone_id)
        self.async_changed()

    @callback
    def async_changed(self) -> None:
        """Save, show and act on changed settings."""
        self._save()
        self.coordinator.async_update_listeners()

    # Deciding

    async def async_evaluate(self) -> None:
        """Look at the unit and the sensors and do what is due."""
        async with self._lock:
            before = self.settings.as_dict()
            try:
                if await self._evaluate():
                    await self._evaluate()
            except HomeAssistantError as err:
                # The timers still stand, so the next run tries again.
                _LOGGER.warning("Sensor control: %s", err)
            changed = self.settings.as_dict() != before
            if changed:
                self._save()
                # Still locked, so this only updates the entities.
                self.coordinator.async_update_listeners()

    async def _evaluate(self) -> bool:
        """Do what is due. Return True if the unit was read again first instead."""
        settings = self.settings
        state = self.coordinator.data
        if not self.coordinator.last_update_success or not state.online:
            self._since.clear()
            return False
        if not state.power:
            settings.follow_paused = False
        if not settings.enabled:
            self._since.clear()
            return state.power and await self._send_running({}, self._follow())

        # Something held that is now seen running was started by somebody else.
        if state.power and not self.coordinator.is_pending("PW"):
            settings.held = False
        for zone_id in self.sensors:
            if self._is_open(zone_id) and not self.coordinator.is_pending(
                f"Z{zone_id}"
            ):
                settings.zones[zone_id].held = False

        shut: list[int] = []
        wanted: list[int] = []
        waiting = False
        for zone_id in self.sensors:
            zone = settings.zones[zone_id]
            is_open = self._is_open(zone_id)
            satisfied, needs_air = self._demand(zone_id)
            # An open zone only needs anything if the unit itself is off.
            can_open = not state.power if is_open else zone.held
            waiting |= zone.enabled and can_open and needs_air
            if self._lasted(
                f"shut {zone_id}",
                zone.enabled and state.power and is_open and satisfied,
                zone.shut_after,
            ):
                shut.append(zone_id)
            if self._lasted(
                f"open {zone_id}",
                zone.enabled and can_open and needs_air,
                zone.reopen_after,
            ):
                wanted.append(zone_id)

        if state.power:
            commands: dict[str, float] = {f"Z{z}": 0 for z in shut}
            commands |= {f"Z{z}": 1 for z in wanted}
            any_open = any(
                commands.get(f"Z{z}", self._is_open(z)) for z in self.sensors
            )
            stop = self._lasted("off", not any_open and not waiting, settings.off_after)
            if stop:
                commands["PW"] = 0
            return await self._send_running(commands, self._follow())
        else:
            self._since.pop("off", None)
            if (
                settings.held
                and wanted
                and self._rested()
                and not self.hold_active
                and self._may_send()
            ):
                if await self._read_again():
                    return True
                # "held" is cleared once the unit and zones are seen to be on.
                await self.coordinator.async_send(
                    {"PW": 1} | {f"Z{z}": 1 for z in wanted}
                )

        return False

    async def _send_running(
        self, commands: dict[str, float], temperature: float | None
    ) -> bool:
        """Send what is due to a running unit. Return True if it was read again instead."""
        settings = self.settings
        if not (commands or temperature is not None) or not self._may_send():
            return False
        if await self._read_again():
            return True
        # Noted before sending: if the answer gets lost the unit may still have acted.
        # If it has not, it is seen to be on and this is undone.
        for code, value in commands.items():
            if code.startswith("Z") and not value:
                settings.zones[int(code[1:])].held = True
        if "PW" in commands:
            commands = self._with_original_temperature(commands)
            settings.held = True
            settings.seen_on = False
            settings.off_since = dt_util.utcnow().isoformat()
        elif temperature is not None:
            commands["TS"] = temperature
            if temperature != settings.follow_from:
                if settings.follow_from is None:
                    settings.follow_from = self.coordinator.data.target_temp
                settings.follow_sent = temperature
        self._follow_unsure = "TS" in commands
        await self.coordinator.async_send(commands)
        self._follow_unsure = False
        if "TS" in commands and commands["TS"] == settings.follow_from:
            self._forget_original_temperature()
        return False

    # Following the rooms

    def _with_original_temperature(
        self, commands: Mapping[str, float]
    ) -> dict[str, float]:
        """Add putting the original temperature back, if it was changed."""
        if self.settings.follow_from is None:
            return dict(commands)
        return {"TS": self.settings.follow_from, **commands}

    def _forget_original_temperature(self) -> None:
        self.settings.follow_from = self.settings.follow_sent = None

    def _follow(self) -> float | None:
        """Return the temperature the running unit has to be set to, if any."""
        settings = self.settings
        state = self.coordinator.data
        if self.coordinator.is_pending("TS") or state.target_temp is None:
            return None
        original = settings.follow_from
        if original is not None and state.target_temp != settings.follow_sent:
            # Changed at the wall or in the app, unless our own command got lost.
            settings.follow_paused = not (
                self._follow_unsure and state.target_temp == original
            )
            self._forget_original_temperature()
            return None

        wanted = settings.enabled and settings.follow and not settings.follow_paused
        if not (
            wanted
            and state.mode in (MODE_HEAT, MODE_COOL)
            and state.room_temp is not None
            and any(
                settings.zones[z].enabled
                and self._is_open(z)
                and self.zone_temperature(z) is not None
                for z in self.sensors
            )
        ):
            if original is None:
                return None
            # Not at once, as a sensor can drop out for a moment.
            done = self._lasted("unfollow", True, FOLLOW_LINGER)
            return original if done or not wanted else None
        self._since.pop("unfollow", None)

        info = self.coordinator.info
        step = 0.5 if info.half_degrees else 1
        if original is None:
            original = state.target_temp
        # Never less than what the person asked for.
        if state.mode == MODE_COOL:
            target = math.floor((state.room_temp - FOLLOW_GAP) / step) * step
            target = min(target, original)
        else:
            target = math.ceil((state.room_temp + FOLLOW_GAP) / step) * step
            target = max(target, original)
        if limits := info.limits.get(state.mode):
            target = min(max(target, limits[0]), limits[1])
        change = abs(target - state.target_temp)
        if change == 0 or (settings.follow_from is not None and change < FOLLOW_DRIFT):
            return None
        return target

    async def _read_again(self) -> bool:
        """Read the unit again if what is known is old.

        Somebody may have used the wall controller since, and acting on the old state
        could undo that, or take a unit they turned off for one stopped here.
        """
        if self.coordinator.is_fresh:
            return False
        self._last_sent = None
        await self.coordinator.async_refresh()
        return True

    def _may_send(self) -> bool:
        """Whether a command may go out now. If so, it counts as sent.

        Without this a command that fails would be retried at every sensor change.
        """
        now = dt_util.utcnow()
        if self._last_sent and now - self._last_sent < CONTROL_SPACING:
            return False
        self._last_sent = now
        return True

    def _is_open(self, zone_id: int) -> bool:
        zone = self.coordinator.data.zones.get(zone_id)
        return zone is not None and zone.status == ZONE_ON

    def _rested(self) -> bool:
        if not self.settings.off_since:
            return True
        off_since = dt_util.parse_datetime(self.settings.off_since, raise_on_error=True)
        return dt_util.utcnow() - off_since >= timedelta(minutes=self.settings.min_off)

    def _demand(self, zone_id: int) -> tuple[bool, bool]:
        """Return (at the threshold, past the restart margin) for a zone.

        Between the two, or with no reading, or in a mode that neither heats nor
        cools, both are False and the zone is left as it is.
        """
        temperature = self.zone_temperature(zone_id)
        state = self.coordinator.data
        mode = state.mode
        if mode == MODE_AUTO:
            # Which way auto is running: 3 is cooling, 1 or 2 heating.
            mode = {1: MODE_HEAT, 2: MODE_HEAT, 3: MODE_COOL}.get(state.auto_mode, 0)
        if temperature is None or mode not in (MODE_HEAT, MODE_COOL):
            return False, False
        zone = self.settings.zones[zone_id]
        drift = temperature - zone.threshold
        if mode == MODE_HEAT:
            drift = -drift
        return drift <= 0, drift >= zone.margin

    def zone_temperature(self, zone_id: int) -> float | None:
        """Read a zone's sensor, in °C."""
        if (state := self.hass.states.get(self.sensors[zone_id])) is None:
            return None
        try:
            return TemperatureConverter.convert(
                float(state.state),
                state.attributes.get(
                    ATTR_UNIT_OF_MEASUREMENT, UnitOfTemperature.CELSIUS
                ),
                UnitOfTemperature.CELSIUS,
            )
        except (ValueError, HomeAssistantError):
            return None

    def _lasted(self, key: str, condition: bool, minutes: float) -> bool:
        """Whether a condition has now been true for this many minutes."""
        if not condition:
            self._since.pop(key, None)
            return False
        since = self._since.setdefault(key, dt_util.utcnow())
        return dt_util.utcnow() - since >= timedelta(minutes=minutes)
