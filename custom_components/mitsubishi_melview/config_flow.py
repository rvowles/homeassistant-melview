"""Sign in, then choose the power meter and room sensors of each unit."""

from __future__ import annotations

import logging
from collections.abc import Mapping
from typing import Any

import voluptuous as vol
from homeassistant.components.sensor import SensorDeviceClass
from homeassistant.config_entries import (
    ConfigEntryState,
    ConfigFlow,
    ConfigFlowResult,
    OptionsFlowWithReload,
)
from homeassistant.const import CONF_EMAIL, CONF_PASSWORD, Platform
from homeassistant.core import callback
from homeassistant.helpers.aiohttp_client import async_create_clientsession
from homeassistant.helpers.selector import (
    EntitySelector,
    EntitySelectorConfig,
    SelectOptionDict,
    SelectSelector,
    SelectSelectorConfig,
    TextSelector,
    TextSelectorConfig,
    TextSelectorType,
)

from . import MelViewConfigEntry
from .api import MelViewAuthError, MelViewClient, MelViewError, UnitInfo
from .const import CONF_POWER_SENSOR, CONF_UNITS, CONF_ZONES, DOMAIN

_LOGGER = logging.getLogger(__name__)

CONF_UNIT = "unit"

PASSWORD = TextSelector(
    TextSelectorConfig(type=TextSelectorType.PASSWORD, autocomplete="current-password")
)
EMAIL = TextSelector(
    TextSelectorConfig(type=TextSelectorType.EMAIL, autocomplete="username")
)


class MelViewConfigFlow(ConfigFlow, domain=DOMAIN):
    """Sign in to MelView."""

    VERSION = 1

    @staticmethod
    @callback
    def async_get_options_flow(config_entry: MelViewConfigEntry) -> MelViewOptionsFlow:
        """Return the flow behind the Configure button."""
        return MelViewOptionsFlow()

    async def _login_error(self, email: str, password: str) -> str | None:
        client = MelViewClient(async_create_clientsession(self.hass), email, password)
        try:
            await client.login()
        except MelViewAuthError:
            return "invalid_auth"
        except MelViewError as err:
            _LOGGER.warning("Could not sign in to MelView: %s", err)
            return "cannot_connect"
        return None

    async def async_step_user(
        self, user_input: dict[str, Any] | None = None
    ) -> ConfigFlowResult:
        """Ask for the account."""
        errors = {}
        if user_input is not None:
            email = user_input[CONF_EMAIL].strip()
            await self.async_set_unique_id(email.lower())
            self._abort_if_unique_id_configured()
            error = await self._login_error(email, user_input[CONF_PASSWORD])
            if error is None:
                return self.async_create_entry(
                    title=email, data={**user_input, CONF_EMAIL: email}
                )
            errors["base"] = error
        schema = vol.Schema(
            {vol.Required(CONF_EMAIL): EMAIL, vol.Required(CONF_PASSWORD): PASSWORD}
        )
        return self.async_show_form(
            step_id="user",
            data_schema=self.add_suggested_values_to_schema(schema, user_input),
            errors=errors,
        )

    async def async_step_reauth(
        self, entry_data: Mapping[str, Any]
    ) -> ConfigFlowResult:
        """Start again after the password stopped working."""
        return await self.async_step_reauth_confirm()

    async def async_step_reauth_confirm(
        self, user_input: dict[str, Any] | None = None
    ) -> ConfigFlowResult:
        """Ask for the new password."""
        errors = {}
        entry = self._get_reauth_entry()
        if user_input is not None:
            password = user_input[CONF_PASSWORD]
            error = await self._login_error(entry.data[CONF_EMAIL], password)
            if error is None:
                return self.async_update_reload_and_abort(
                    entry, data_updates={CONF_PASSWORD: password}
                )
            errors["base"] = error
        return self.async_show_form(
            step_id="reauth_confirm",
            data_schema=vol.Schema({vol.Required(CONF_PASSWORD): PASSWORD}),
            description_placeholders={"email": entry.data[CONF_EMAIL]},
            errors=errors,
        )


class MelViewOptionsFlow(OptionsFlowWithReload):
    """Choose the power meter and the room sensors of a unit."""

    _unit: UnitInfo

    async def async_step_init(
        self, user_input: dict[str, Any] | None = None
    ) -> ConfigFlowResult:
        """Choose a unit, when there is more than one."""
        if self.config_entry.state is not ConfigEntryState.LOADED:
            return self.async_abort(reason="not_loaded")
        units = {
            c.coordinator.info.id: c.coordinator.info
            for c in self.config_entry.runtime_data.controls
        }
        if not units:
            return self.async_abort(reason="no_units")
        if user_input is None and len(units) > 1:
            options = [
                SelectOptionDict(value=u.id, label=u.name) for u in units.values()
            ]
            return self.async_show_form(
                step_id="init",
                data_schema=vol.Schema(
                    {
                        vol.Required(CONF_UNIT): SelectSelector(
                            SelectSelectorConfig(options=options)
                        )
                    }
                ),
            )
        self._unit = (
            units[user_input[CONF_UNIT]] if user_input else [*units.values()][0]
        )
        return await self.async_step_sensors()

    async def async_step_sensors(
        self, user_input: dict[str, Any] | None = None
    ) -> ConfigFlowResult:
        """Choose the sensors."""
        saved = self.config_entry.options.get(CONF_UNITS, {})
        if user_input is not None:
            mapping: dict[str, Any] = {
                CONF_ZONES: {
                    str(z): user_input[f"zone_{z}"]
                    for z in self._unit.zones
                    if user_input.get(f"zone_{z}")
                }
            }
            if power := user_input.get(CONF_POWER_SENSOR):
                mapping[CONF_POWER_SENSOR] = power
            return self.async_create_entry(
                data={CONF_UNITS: {**saved, self._unit.id: mapping}}
            )

        own = saved.get(self._unit.id, {})
        suggested = {f"zone_{z}": s for z, s in own.get(CONF_ZONES, {}).items()}
        suggested[CONF_POWER_SENSOR] = own.get(CONF_POWER_SENSOR)
        schema: dict[vol.Marker, Any] = {
            vol.Optional(CONF_POWER_SENSOR): _sensor(SensorDeviceClass.POWER)
        }
        for zone in self._unit.zones:
            schema[vol.Optional(f"zone_{zone}")] = _sensor(
                SensorDeviceClass.TEMPERATURE
            )
        return self.async_show_form(
            step_id="sensors",
            data_schema=self.add_suggested_values_to_schema(
                vol.Schema(schema), suggested
            ),
            # The labels of the zone fields use these.
            description_placeholders={
                "unit": self._unit.name,
                **{f"zone_{z}": name for z, name in self._unit.zones.items()},
            },
        )


def _sensor(device_class: SensorDeviceClass) -> EntitySelector:
    return EntitySelector(
        EntitySelectorConfig(domain=Platform.SENSOR, device_class=device_class)
    )
