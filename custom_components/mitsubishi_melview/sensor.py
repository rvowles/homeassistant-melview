"""Sensors, chiefly the ones to graph against each other."""

from __future__ import annotations

from collections.abc import Callable
from dataclasses import dataclass
from datetime import datetime

from homeassistant.components.sensor import (
    SensorDeviceClass,
    SensorEntity,
    SensorEntityDescription,
    SensorStateClass,
)
from homeassistant.const import (
    ATTR_UNIT_OF_MEASUREMENT,
    PERCENTAGE,
    EntityCategory,
    UnitOfPower,
    UnitOfTemperature,
)
from homeassistant.core import Event, EventStateChangedData, HomeAssistant, callback
from homeassistant.exceptions import HomeAssistantError
from homeassistant.helpers.entity_platform import AddConfigEntryEntitiesCallback
from homeassistant.helpers.event import async_track_state_change_event
from homeassistant.util.unit_conversion import PowerConverter

from . import MelViewConfigEntry
from .const import FAN_STAGES, ZONE_OFF
from .controller import SensorControl, Status
from .entity import MelViewEntity, SettingEntity


def _fan_speed(control: SensorControl) -> int | None:
    """Fan speed as a share of full speed; unknown on auto, which reports no speed."""
    state = control.coordinator.data
    if not state.power:
        return 0
    speeds = list(FAN_STAGES.get(control.coordinator.info.fan_stages, {}))
    if state.fan not in speeds:
        return None
    return round(100 * (speeds.index(state.fan) + 1) / len(speeds))


def _open_zones(control: SensorControl) -> int:
    """Count the zones getting air, including one opened as a spill."""
    state = control.coordinator.data
    if not state.power:
        return 0
    return sum(zone.status != ZONE_OFF for zone in state.zones.values())


@dataclass(frozen=True, kw_only=True)
class MelViewSensorDescription(SensorEntityDescription):
    """A sensor worked out from the unit's state."""

    value: Callable[[SensorControl], float | str | None]
    exists: Callable[[SensorControl], bool] = lambda _: True


SENSORS = (
    MelViewSensorDescription(
        key="fan_speed",
        translation_key="fan_speed",
        native_unit_of_measurement=PERCENTAGE,
        state_class=SensorStateClass.MEASUREMENT,
        value=_fan_speed,
        exists=lambda c: c.coordinator.info.fan_stages > 0,
    ),
    MelViewSensorDescription(
        key="open_zones",
        translation_key="open_zones",
        native_unit_of_measurement="zones",
        state_class=SensorStateClass.MEASUREMENT,
        value=_open_zones,
        exists=lambda c: bool(c.coordinator.info.zones),
    ),
    MelViewSensorDescription(
        key="room_temperature",
        translation_key="room_temperature",
        device_class=SensorDeviceClass.TEMPERATURE,
        native_unit_of_measurement=UnitOfTemperature.CELSIUS,
        state_class=SensorStateClass.MEASUREMENT,
        value=lambda c: c.coordinator.data.room_temp,
    ),
    MelViewSensorDescription(
        key="outdoor_temperature",
        translation_key="outdoor_temperature",
        device_class=SensorDeviceClass.TEMPERATURE,
        native_unit_of_measurement=UnitOfTemperature.CELSIUS,
        state_class=SensorStateClass.MEASUREMENT,
        value=lambda c: c.coordinator.data.outdoor_temp,
        exists=lambda c: c.coordinator.data.outdoor_temp is not None,
    ),
    MelViewSensorDescription(
        key="control_status",
        translation_key="control_status",
        device_class=SensorDeviceClass.ENUM,
        options=[s.value for s in Status],
        value=lambda c: c.status.value,
        exists=lambda c: bool(c.sensors),
    ),
)


async def async_setup_entry(
    hass: HomeAssistant,
    entry: MelViewConfigEntry,
    async_add_entities: AddConfigEntryEntitiesCallback,
) -> None:
    """Add the sensors."""
    entities: list[SensorEntity] = []
    for control in entry.runtime_data.controls:
        entities += [MelViewSensor(control, d) for d in SENSORS if d.exists(control)]
        entities.append(NextCheckSensor(control))
        if control.power_sensor:
            entities.append(PowerSensor(control, control.power_sensor))
    async_add_entities(entities)


class MelViewSensor(MelViewEntity, SensorEntity):
    """A sensor worked out from the unit's state."""

    entity_description: MelViewSensorDescription

    def __init__(
        self, control: SensorControl, description: MelViewSensorDescription
    ) -> None:
        """Set up the sensor."""
        super().__init__(control, description.key)
        self.entity_description = description

    @property
    def native_value(self) -> float | str | None:
        """The current value."""
        return self.entity_description.value(self.control)


class NextCheckSensor(SettingEntity, SensorEntity):
    """When MelView will next be asked about the unit."""

    _attr_translation_key = "next_check"
    _attr_device_class = SensorDeviceClass.TIMESTAMP
    _attr_entity_category = EntityCategory.DIAGNOSTIC

    def __init__(self, control: SensorControl) -> None:
        """Set up the sensor."""
        super().__init__(control, "next_check")

    @property
    def native_value(self) -> datetime | None:
        """The time of the next check."""
        return self.coordinator.next_check


class PowerSensor(MelViewEntity, SensorEntity):
    """The power meter chosen for this unit, shown on its device in watts."""

    _attr_translation_key = "power"
    _attr_device_class = SensorDeviceClass.POWER
    _attr_state_class = SensorStateClass.MEASUREMENT
    _attr_native_unit_of_measurement = UnitOfPower.WATT
    _attr_suggested_display_precision = 0

    def __init__(self, control: SensorControl, source: str) -> None:
        """Set up the sensor."""
        super().__init__(control, "power")
        self._source = source
        self._attr_extra_state_attributes = {"source": source}

    async def async_added_to_hass(self) -> None:
        """Follow the power meter."""
        await super().async_added_to_hass()

        @callback
        def _changed(_event: Event[EventStateChangedData]) -> None:
            self.async_write_ha_state()

        self.async_on_remove(
            async_track_state_change_event(self.hass, self._source, _changed)
        )

    @property
    def available(self) -> bool:
        """Whether the meter has a reading, whatever the unit is doing."""
        return self.native_value is not None

    @property
    def native_value(self) -> float | None:
        """The meter's reading in watts."""
        if (state := self.hass.states.get(self._source)) is None:
            return None
        try:
            return PowerConverter.convert(
                float(state.state),
                state.attributes.get(ATTR_UNIT_OF_MEASUREMENT, UnitOfPower.WATT),
                UnitOfPower.WATT,
            )
        except (ValueError, HomeAssistantError):
            return None
