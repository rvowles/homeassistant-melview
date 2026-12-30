"""Mitsubishi air conditioners with a MelView (Wi-Fi Control) adapter."""

from __future__ import annotations

from dataclasses import dataclass
from pathlib import Path
from typing import Any

from homeassistant.components.frontend import add_extra_js_url
from homeassistant.components.http import StaticPathConfig
from homeassistant.config_entries import ConfigEntry
from homeassistant.const import CONF_EMAIL, CONF_PASSWORD
from homeassistant.core import HomeAssistant, callback
from homeassistant.exceptions import ConfigEntryAuthFailed, ConfigEntryNotReady
from homeassistant.helpers import config_validation as cv
from homeassistant.helpers import entity_registry as er
from homeassistant.helpers.aiohttp_client import async_create_clientsession
from homeassistant.helpers.storage import Store
from homeassistant.helpers.typing import ConfigType
from homeassistant.loader import async_get_integration
from homeassistant.util.hass_dict import HassKey

from .api import MelViewAuthError, MelViewClient, MelViewError
from .automations import async_watch_automations
from .const import (
    CARD_FILE,
    CARD_URL,
    CONF_POWER_SENSOR,
    CONF_UNITS,
    CONF_ZONES,
    DOMAIN,
    PLATFORMS,
)
from .controller import SensorControl, UnitSettings
from .coordinator import UnitCoordinator
from .throttle import Throttle

SAVE_DELAY = 5
THROTTLES: HassKey[dict[str, Throttle]] = HassKey(f"{DOMAIN}_throttles")

CONFIG_SCHEMA = cv.config_entry_only_config_schema(DOMAIN)


@dataclass
class RuntimeData:
    """What is kept while the entry is loaded."""

    controls: list[SensorControl]
    store: Store[dict[str, Any]]


type MelViewConfigEntry = ConfigEntry[RuntimeData]


def _store(hass: HomeAssistant, entry: MelViewConfigEntry) -> Store[dict[str, Any]]:
    return Store(hass, 1, f"{DOMAIN}.{entry.entry_id}")


@callback
def async_create_client(
    hass: HomeAssistant, email: str, password: str
) -> MelViewClient:
    """Return a client with a session of its own, because that holds the login cookie."""
    # Kept outside the entry, so that reloading does not start the limits afresh.
    throttles = hass.data.setdefault(THROTTLES, {})
    throttle = throttles.setdefault(email.lower(), Throttle())
    return MelViewClient(async_create_clientsession(hass), email, password, throttle)


async def async_setup(hass: HomeAssistant, config: ConfigType) -> bool:
    """Set up what all accounts share."""
    async_watch_automations(hass)
    path = Path(__file__).parent / "www" / CARD_FILE
    await hass.http.async_register_static_paths(
        [StaticPathConfig(CARD_URL, str(path), True)]
    )
    # Browsers may cache the card, so its address changes with each version.
    integration = await async_get_integration(hass, DOMAIN)
    add_extra_js_url(hass, f"{CARD_URL}?v={integration.version}")
    return True


async def async_setup_entry(hass: HomeAssistant, entry: MelViewConfigEntry) -> bool:
    """Sign in and set up every unit on the account."""
    client = async_create_client(
        hass, entry.data[CONF_EMAIL], entry.data[CONF_PASSWORD]
    )
    try:
        await client.login()
        infos = [await client.unit_info(*unit) for unit in await client.units()]
    except MelViewAuthError as err:
        raise ConfigEntryAuthFailed(str(err)) from err
    except MelViewError as err:
        raise ConfigEntryNotReady(str(err)) from err

    store = _store(hass, entry)
    saved = await store.async_load() or {}
    controls: list[SensorControl] = []

    @callback
    def _data() -> dict[str, Any]:
        return saved | {c.coordinator.info.id: c.settings.as_dict() for c in controls}

    @callback
    def _save() -> None:
        store.async_delay_save(_data, SAVE_DELAY)

    for info in infos:
        settings = UnitSettings.load(saved.get(info.id))
        coordinator = UnitCoordinator(hass, entry, client, info, settings)
        await coordinator.async_config_entry_first_refresh()
        entry.async_on_unload(coordinator.cancel_confirm)
        mapping = entry.options.get(CONF_UNITS, {}).get(info.id, {})
        controls.append(
            SensorControl(
                hass,
                coordinator,
                settings,
                {int(z): s for z, s in mapping.get(CONF_ZONES, {}).items()},
                mapping.get(CONF_POWER_SENSOR),
                _save,
            )
        )

    entry.runtime_data = RuntimeData(controls, store)
    _remove_unmapped_entities(hass, entry)
    await hass.config_entries.async_forward_entry_setups(entry, PLATFORMS)
    for control in controls:
        for stop in control.async_start():
            entry.async_on_unload(stop)
    return True


@callback
def _remove_unmapped_entities(hass: HomeAssistant, entry: MelViewConfigEntry) -> None:
    """Remove the entities of sensors that are no longer mapped."""
    gone: set[str] = set()
    for control in entry.runtime_data.controls:
        unit = control.coordinator.info.id
        if not control.power_sensor:
            gone.add(f"{unit}_power")
        if not control.sensors:
            gone |= {
                f"{unit}_{key}"
                for key in (
                    "control",
                    "control_status",
                    "follow",
                    "off_after",
                    "min_off",
                )
            }
        for zone in control.coordinator.info.zones:
            if zone not in control.sensors:
                gone |= {
                    f"{unit}_zone_{zone}_{key}"
                    for key in (
                        "control",
                        "threshold",
                        "margin",
                        "shut_after",
                        "reopen_after",
                    )
                }
    registry = er.async_get(hass)
    for entity in er.async_entries_for_config_entry(registry, entry.entry_id):
        if entity.unique_id in gone:
            registry.async_remove(entity.entity_id)


async def async_unload_entry(hass: HomeAssistant, entry: MelViewConfigEntry) -> bool:
    """Unload, writing settings now so that a reload reads them back."""
    if not await hass.config_entries.async_unload_platforms(entry, PLATFORMS):
        return False
    data = entry.runtime_data
    saved = await data.store.async_load() or {}
    await data.store.async_save(
        saved | {c.coordinator.info.id: c.settings.as_dict() for c in data.controls}
    )
    return True


async def async_remove_entry(hass: HomeAssistant, entry: MelViewConfigEntry) -> None:
    """Forget the settings of a removed account."""
    await _store(hass, entry).async_remove()
