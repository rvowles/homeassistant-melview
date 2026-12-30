"""Client for the MelView (Mitsubishi Wi-Fi Control) cloud API."""

from __future__ import annotations

import asyncio
import json
from collections.abc import AsyncIterator, Mapping
from contextlib import asynccontextmanager
from dataclasses import dataclass, field, replace
from typing import Any

import aiohttp

from .const import API_BASE, API_VERSION, APP_VERSION, ZONE_OFF
from .throttle import Throttle

TIMEOUT = aiohttp.ClientTimeout(total=20)
# The service answers 503 (and sometimes 401) when the session cookie is no longer valid.
SESSION_EXPIRED = {401, 403, 503}
MAX_REDIRECTS = 2


class MelViewError(Exception):
    """The service could not be reached or gave an unusable answer."""


class MelViewBusyError(MelViewError):
    """The request was not made, to spare the service."""


class MelViewAuthError(MelViewError):
    """The email address or password was not accepted."""


def _int(value: Any, default: int = 0) -> int:
    try:
        return int(float(value))
    except (TypeError, ValueError):
        return default


def _float(value: Any) -> float | None:
    try:
        return float(value)
    except (TypeError, ValueError):
        return None


@dataclass(frozen=True)
class Zone:
    """One damper zone. Status is 0 (shut), 1 (open) or 2 (opened by the unit as a spill)."""

    id: int
    name: str
    status: int


@dataclass(frozen=True)
class UnitInfo:
    """What a unit is called and what it can do."""

    id: str
    name: str
    unit_type: str
    fan_stages: int
    has_auto_fan: bool
    has_auto_mode: bool
    has_dry_mode: bool
    cool_only: bool
    half_degrees: bool
    limits: dict[int, tuple[float, float]]
    zones: dict[int, str]

    @classmethod
    def parse(cls, unit_id: str, name: str, data: Mapping[str, Any]) -> UnitInfo:
        """Read a unitcapabilities.aspx answer."""
        limits = {}
        for mode, limit in (data.get("max") or {}).items():
            low, high = _float(limit.get("min")), _float(limit.get("max"))
            if low is not None and high is not None:
                limits[_int(mode)] = (low, high)
        return cls(
            id=unit_id,
            name=data.get("unitname") or name,
            unit_type=data.get("unittype") or "",
            fan_stages=_int(data.get("fanstage")),
            has_auto_fan=_int(data.get("hasautofan")) == 1,
            has_auto_mode=_int(data.get("hasautomode")) == 1,
            has_dry_mode=_int(data.get("hasdrymode")) == 1,
            cool_only=_int(data.get("hascoolonly")) == 1,
            half_degrees=_int(data.get("halfdeg")) == 1,
            limits=limits,
            zones={
                _int(z["zoneid"]): z.get("name") or f"Zone {z['zoneid']}"
                for z in data.get("zones") or []
            },
        )


@dataclass(frozen=True)
class UnitState:
    """What a unit is doing now."""

    power: bool = False
    mode: int = 0
    auto_mode: int = 0
    fan: int = 0
    target_temp: float | None = None
    room_temp: float | None = None
    outdoor_temp: float | None = None
    fault: str = ""
    error: str = "ok"
    zones: dict[int, Zone] = field(default_factory=dict)

    @property
    def online(self) -> bool:
        """Whether the service is really talking to the unit."""
        return self.error == "ok" and self.fault not in ("COMM", "INTERNET")

    @classmethod
    def parse(cls, data: Mapping[str, Any], names: Mapping[int, str]) -> UnitState:
        """Read a unitcommand.aspx answer."""
        outdoor = _float(data.get("outdoortemp"))
        zones = {}
        for item in data.get("zones") or []:
            zone_id = _int(item.get("zoneid"))
            name = item.get("name") or names.get(zone_id) or f"Zone {zone_id}"
            zones[zone_id] = Zone(zone_id, name, _int(item.get("status")))
        fault = str(data.get("fault") or "")
        return cls(
            power=_int(data.get("power")) == 1,
            mode=_int(data.get("setmode")),
            auto_mode=_int(data.get("automode")),
            fan=_int(data.get("setfan")),
            target_temp=_float(data.get("settemp")),
            room_temp=_float(data.get("roomtemp")),
            outdoor_temp=None if outdoor == -99 else outdoor,
            fault="" if fault in (":0000", "0000") else fault,
            error=str(data.get("error") or "ok"),
            zones=zones,
        )

    def reflects(self, code: str, value: float) -> bool:
        """Whether this state shows the result of a command."""
        if code == "PW":
            return self.power == bool(value)
        if code == "MD":
            return self.mode == value
        if code == "FS":
            return self.fan == value
        if code == "TS":
            return self.target_temp == value
        zone = self.zones.get(int(code[1:]))
        # A spill zone is one nobody asked for, so it counts as shut.
        return zone is None or (zone.status == 1) == bool(value)

    def with_command(self, code: str, value: float) -> UnitState:
        """Return this state as it will be once a command has taken effect."""
        if self.reflects(code, value):
            return self
        if code == "PW":
            return replace(self, power=bool(value))
        if code == "MD":
            return replace(self, mode=int(value))
        if code == "FS":
            return replace(self, fan=int(value))
        if code == "TS":
            return replace(self, target_temp=value)
        zone = self.zones[int(code[1:])]
        status = int(value) if value else ZONE_OFF
        return replace(
            self, zones={**self.zones, zone.id: replace(zone, status=status)}
        )


class MelViewClient:
    """Talk to MelView as one user. Needs a session with its own cookie jar."""

    def __init__(
        self,
        session: aiohttp.ClientSession,
        email: str,
        password: str,
        throttle: Throttle,
    ) -> None:
        """Set up the client."""
        self._session = session
        self._email = email
        self._password = password
        self._throttle = throttle
        self._lock = asyncio.Lock()
        self._rejected = False
        # What the service last asked for in a Retry-After header, in seconds.
        self._retry_after = 0.0

    async def login(self) -> None:
        """Sign in. The session cookie it returns is kept by the aiohttp session."""
        async with self._allowed():
            await self._login()

    @asynccontextmanager
    async def _allowed(
        self, command: bool = False, proof: bool = False
    ) -> AsyncIterator[None]:
        """Do one exchange at a time, if it may be done now, and note how it went.

        Only a success that is proof the units work ends a run of failures. Signing in
        can go well while everything else is down.
        """
        async with self._lock:
            if self._rejected:
                # Asking again with the same password is useless and could lock the
                # account. A new password comes with a new client.
                raise MelViewAuthError("Email address or password not accepted")
            if refusal := self._throttle.refusal(command=command):
                raise MelViewBusyError(refusal)
            self._retry_after = 0.0
            try:
                yield
            except MelViewAuthError:
                self._rejected = True
                raise
            except MelViewError:
                self._throttle.failed(self._retry_after)
                raise
            if proof:
                self._throttle.succeeded()

    async def _login(self) -> None:
        status, data = await self._send(
            "login.aspx",
            {"user": self._email, "pass": self._password, "appversion": APP_VERSION},
        )
        if status != 200:
            raise MelViewError(f"Login answered HTTP {status}")
        if not isinstance(data, dict) or _int(data.get("id")) <= 0:
            raise MelViewAuthError("Email address or password not accepted")
        if _int(data.get("exitapp")) == 1:
            raise MelViewAuthError("This MelView account is disabled")

    async def units(self) -> list[tuple[str, str]]:
        """Return (id, name) of each air conditioner on the account."""
        buildings = await self._request("rooms.aspx")
        return [
            (str(unit["unitid"]), unit.get("room") or f"Unit {unit['unitid']}")
            for building in buildings or []
            for unit in building.get("units") or []
            # Leave out Lossnay ventilation (ERV) and hot water (ATW) units.
            if unit.get("type", "ATA") not in ("ERV", "ATW")
        ]

    async def unit_info(self, unit_id: str, name: str) -> UnitInfo:
        """Return what a unit can do."""
        data = await self._request("unitcapabilities.aspx", {"unitid": unit_id})
        return UnitInfo.parse(unit_id, name, self._mapping(data))

    async def unit_state(
        self, info: UnitInfo, commands: Mapping[str, float] | None = None
    ) -> UnitState:
        """Read a unit's state, first sending any commands, such as {"PW": 1, "Z2": 0}."""
        payload: dict[str, Any] = {"unitid": info.id, "v": API_VERSION}
        if commands:
            payload["commands"] = ",".join(f"{c}{v:g}" for c, v in commands.items())
        data = self._mapping(await self._request("unitcommand.aspx", payload))
        if "power" not in data and "fault" not in data and "error" not in data:
            raise MelViewError("The answer held no unit state")
        return UnitState.parse(data, info.zones)

    @staticmethod
    def _mapping(data: Any) -> dict[str, Any]:
        if not isinstance(data, dict):
            raise MelViewError("Unexpected answer from the service")
        return data

    async def _request(self, path: str, payload: dict[str, Any] | None = None) -> Any:
        async with self._allowed(
            command=bool(payload and "commands" in payload),
            proof=path == "unitcommand.aspx",
        ):
            status, data = await self._send(path, payload)
            if status in SESSION_EXPIRED:
                await self._login()
                status, data = await self._send(path, payload)
            if status != 200:
                raise MelViewError(f"{path} answered HTTP {status}")
            return data

    async def _send(self, path: str, payload: dict[str, Any] | None) -> tuple[int, Any]:
        self._throttle.spend()
        try:
            if payload is None:
                request = self._session.get(
                    API_BASE + path, timeout=TIMEOUT, max_redirects=MAX_REDIRECTS
                )
            else:
                # The app sends JSON text labelled as a form, so this does too.
                request = self._session.post(
                    API_BASE + path,
                    data=json.dumps(payload),
                    headers={
                        "Content-Type": "application/x-www-form-urlencoded; charset=UTF-8"
                    },
                    timeout=TIMEOUT,
                    max_redirects=MAX_REDIRECTS,
                )
            async with request as response:
                if response.status != 200:
                    # The header can also hold a date; that is treated as absent.
                    self._retry_after = (
                        _float(response.headers.get("Retry-After")) or 0.0
                    )
                    return response.status, None
                return 200, await response.json(content_type=None)
        except (aiohttp.ClientError, TimeoutError, ValueError) as err:
            raise MelViewError(f"{path} failed: {err or type(err).__name__}") from err
