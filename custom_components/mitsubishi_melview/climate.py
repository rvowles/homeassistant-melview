"""The unit itself: power, mode, temperature and fan speed."""

from typing import Any

from homeassistant.components.climate import (
    ATTR_HVAC_MODE,
    ClimateEntity,
    ClimateEntityFeature,
    HVACMode,
)
from homeassistant.const import ATTR_TEMPERATURE, UnitOfTemperature
from homeassistant.core import HomeAssistant
from homeassistant.helpers.entity_platform import AddConfigEntryEntitiesCallback

from . import MelViewConfigEntry
from .automations import async_is_automation
from .const import (
    FAN_AUTO,
    FAN_STAGES,
    MODE_AUTO,
    MODE_COOL,
    MODE_DRY,
    MODE_FAN,
    MODE_HEAT,
)
from .controller import SensorControl
from .entity import MelViewEntity

HVAC_MODES = {
    MODE_HEAT: HVACMode.HEAT,
    MODE_COOL: HVACMode.COOL,
    MODE_AUTO: HVACMode.HEAT_COOL,
    MODE_DRY: HVACMode.DRY,
    MODE_FAN: HVACMode.FAN_ONLY,
}
MODE_CODES = {v: k for k, v in HVAC_MODES.items()}
DEFAULT_LIMITS = (16.0, 31.0)


async def async_setup_entry(
    hass: HomeAssistant,
    entry: MelViewConfigEntry,
    async_add_entities: AddConfigEntryEntitiesCallback,
) -> None:
    """Add a climate entity for each unit."""
    async_add_entities(MelViewClimate(c) for c in entry.runtime_data.controls)


class MelViewClimate(MelViewEntity, ClimateEntity):
    """An air conditioner."""

    _attr_name = None
    _attr_translation_key = "unit"
    _attr_native_temperature_unit = UnitOfTemperature.CELSIUS

    def __init__(self, control: SensorControl) -> None:
        """Set up what this unit can do."""
        super().__init__(control, "climate")
        info = self.coordinator.info
        modes = [HVACMode.OFF, HVACMode.COOL, HVACMode.FAN_ONLY]
        if not info.cool_only:
            modes.append(HVACMode.HEAT)
        if info.has_auto_mode:
            modes.append(HVACMode.HEAT_COOL)
        if info.has_dry_mode:
            modes.append(HVACMode.DRY)
        self._attr_hvac_modes = modes
        self._fans = dict(FAN_STAGES.get(info.fan_stages, {}))
        if info.has_auto_fan:
            self._fans[FAN_AUTO] = "auto"
        self._attr_fan_modes = list(self._fans.values())
        self._attr_target_temperature_step = 0.5 if info.half_degrees else 1.0
        self._attr_supported_features = (
            ClimateEntityFeature.TARGET_TEMPERATURE
            | ClimateEntityFeature.TURN_ON
            | ClimateEntityFeature.TURN_OFF
        )
        if self._fans:
            self._attr_supported_features |= ClimateEntityFeature.FAN_MODE

    @property
    def hvac_mode(self) -> HVACMode | None:
        """Mode, or off."""
        state = self.coordinator.data
        return HVAC_MODES.get(state.mode) if state.power else HVACMode.OFF

    @property
    def native_current_temperature(self) -> float | None:
        """Temperature measured by the unit."""
        return self.coordinator.data.room_temp

    @property
    def native_target_temperature(self) -> float | None:
        """Temperature the unit is set to."""
        return self.coordinator.data.target_temp

    @property
    def min_temp(self) -> float:
        """Lowest setting in this mode."""
        return self._limits[0]

    @property
    def max_temp(self) -> float:
        """Highest setting in this mode."""
        return self._limits[1]

    @property
    def _limits(self) -> tuple[float, float]:
        return self.coordinator.info.limits.get(
            self.coordinator.data.mode, DEFAULT_LIMITS
        )

    @property
    def fan_mode(self) -> str | None:
        """Fan speed the unit is set to."""
        return self._fans.get(self.coordinator.data.fan)

    @property
    def extra_state_attributes(self) -> dict[str, Any]:
        """What sensor control is doing, for automations that stop the unit."""
        if not self.control.sensors:
            return {}
        return {"sensor_control": self.control.status.value}

    async def async_set_hvac_mode(self, hvac_mode: HVACMode) -> None:
        """Change mode, turning the unit on or off as needed."""
        if hvac_mode == HVACMode.OFF:
            await self.async_turn_off()
        else:
            await self.control.async_user_command(
                {"PW": 1, "MD": MODE_CODES[hvac_mode]}
            )

    async def async_turn_on(self) -> None:
        """Turn on in the mode last used."""
        await self.control.async_user_command({"PW": 1})

    async def async_turn_off(self) -> None:
        """Turn off."""
        await self.control.async_user_command(
            {"PW": 0}, by_person=not await async_is_automation(self.hass, self._context)
        )

    async def async_set_temperature(self, **kwargs: Any) -> None:
        """Set the temperature, and the mode if one is given."""
        mode = kwargs.get(ATTR_HVAC_MODE)
        temperature = kwargs.get(ATTR_TEMPERATURE)
        if mode == HVACMode.OFF:
            await self.async_turn_off()
            return
        commands: dict[str, float] = {}
        if mode is not None:
            commands |= {"PW": 1, "MD": MODE_CODES[mode]}
        if temperature is not None:
            commands["TS"] = temperature
        if commands:
            await self.control.async_user_command(
                commands,
                by_person=not await async_is_automation(self.hass, self._context),
            )

    async def async_set_fan_mode(self, fan_mode: str) -> None:
        """Set the fan speed."""
        code = next(c for c, name in self._fans.items() if name == fan_mode)
        await self.control.async_user_command({"FS": code})
