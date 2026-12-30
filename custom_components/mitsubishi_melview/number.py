"""Thresholds and waiting times for sensor control."""

from __future__ import annotations

from dataclasses import dataclass

from homeassistant.components.number import (
    NumberDeviceClass,
    NumberEntity,
    NumberEntityDescription,
    NumberMode,
)
from homeassistant.const import EntityCategory, UnitOfTemperature, UnitOfTime
from homeassistant.core import HomeAssistant
from homeassistant.helpers.entity_platform import AddConfigEntryEntitiesCallback

from . import MelViewConfigEntry
from .controller import SensorControl, UnitSettings, ZoneSettings
from .entity import SettingEntity


@dataclass(frozen=True, kw_only=True)
class SettingDescription(NumberEntityDescription):
    """A setting. The key is the field it is kept in."""

    entity_category: EntityCategory | None = EntityCategory.CONFIG
    mode: NumberMode | None = NumberMode.BOX


def _minutes(
    key: str, low: float = 0, high: float = 240, step: float = 1
) -> SettingDescription:
    return SettingDescription(
        key=key,
        translation_key=key,
        native_unit_of_measurement=UnitOfTime.MINUTES,
        native_min_value=low,
        native_max_value=high,
        native_step=step,
    )


CHECK_SETTINGS = (
    _minutes("fast_every", 1, 60),
    _minutes("fast_for", 0, 60),
    _minutes("day_every", 1, 60),
    _minutes("night_every", 1, 60),
)
UNIT_SETTINGS = (_minutes("off_after"), _minutes("min_off"))
ZONE_SETTINGS = (
    SettingDescription(
        key="threshold",
        translation_key="threshold",
        device_class=NumberDeviceClass.TEMPERATURE,
        native_unit_of_measurement=UnitOfTemperature.CELSIUS,
        native_min_value=5,
        native_max_value=40,
        native_step=0.5,
        entity_category=None,
    ),
    # Not a temperature device class: a difference must not be converted like a reading.
    SettingDescription(
        key="margin",
        translation_key="margin",
        native_unit_of_measurement=UnitOfTemperature.CELSIUS,
        native_min_value=0.1,
        native_max_value=10,
        native_step=0.1,
    ),
    _minutes("shut_after"),
    _minutes("reopen_after"),
)


async def async_setup_entry(
    hass: HomeAssistant,
    entry: MelViewConfigEntry,
    async_add_entities: AddConfigEntryEntitiesCallback,
) -> None:
    """Add settings for the units and zones that have sensors."""
    entities: list[SettingNumber] = []
    for control in entry.runtime_data.controls:
        entities += [CheckNumber(control, d) for d in CHECK_SETTINGS]
        if control.sensors:
            entities += [SettingNumber(control, d) for d in UNIT_SETTINGS]
        entities += [
            SettingNumber(control, d, z) for z in control.sensors for d in ZONE_SETTINGS
        ]
    async_add_entities(entities)


class SettingNumber(SettingEntity, NumberEntity):
    """One setting of a unit or zone."""

    entity_description: SettingDescription

    def __init__(
        self,
        control: SensorControl,
        description: SettingDescription,
        zone_id: int | None = None,
    ) -> None:
        """Set up the setting."""
        key = description.key
        super().__init__(control, key if zone_id is None else f"zone_{zone_id}_{key}")
        self.entity_description = description
        self._settings: UnitSettings | ZoneSettings = control.settings
        if zone_id is not None:
            self._settings = control.settings.zones[zone_id]
            self._attr_translation_placeholders = {
                "zone": self.coordinator.info.zones[zone_id]
            }

    @property
    def native_value(self) -> float:
        """The setting."""
        return getattr(self._settings, self.entity_description.key)

    async def async_set_native_value(self, value: float) -> None:
        """Change the setting."""
        setattr(self._settings, self.entity_description.key, value)
        self.control.async_changed()


class CheckNumber(SettingNumber):
    """A setting for how often the unit is read."""

    async def async_set_native_value(self, value: float) -> None:
        """Change the setting and plan the next check by it."""
        setattr(self._settings, self.entity_description.key, value)
        self.coordinator.async_replan()
        self.control.async_changed()
