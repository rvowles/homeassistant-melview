"""Zone switches, and switches for sensor control."""

from typing import Any

from homeassistant.components.switch import SwitchEntity
from homeassistant.const import EntityCategory
from homeassistant.core import HomeAssistant
from homeassistant.helpers.entity_platform import AddConfigEntryEntitiesCallback

from . import MelViewConfigEntry
from .const import ZONE_ON, ZONE_SPILL
from .controller import SensorControl
from .entity import MelViewEntity, SettingEntity


async def async_setup_entry(
    hass: HomeAssistant,
    entry: MelViewConfigEntry,
    async_add_entities: AddConfigEntryEntitiesCallback,
) -> None:
    """Add the switches."""
    entities: list[SwitchEntity] = []
    for control in entry.runtime_data.controls:
        entities += [ZoneSwitch(control, z) for z in control.coordinator.info.zones]
        entities.append(ManualHoldSwitch(control))
        if control.sensors:
            entities += [UnitControlSwitch(control), FollowSwitch(control)]
        entities += [ZoneControlSwitch(control, z) for z in control.sensors]
    async_add_entities(entities)


class ZoneSwitch(MelViewEntity, SwitchEntity):
    """Opens and shuts a zone."""

    _attr_translation_key = "zone"

    def __init__(self, control: SensorControl, zone_id: int) -> None:
        """Set up the switch."""
        super().__init__(control, f"zone_{zone_id}")
        self._zone_id = zone_id
        self._attr_name = self.coordinator.info.zones[zone_id]

    @property
    def available(self) -> bool:
        """Whether the unit reports this zone."""
        return super().available and self._zone_id in self.coordinator.data.zones

    @property
    def is_on(self) -> bool:
        """Whether the zone is open because it was asked for."""
        return self.coordinator.data.zones[self._zone_id].status == ZONE_ON

    @property
    def extra_state_attributes(self) -> dict[str, Any]:
        """Say why a zone is shut, or blowing although it is off."""
        zone = self.control.settings.zones.get(self._zone_id)
        return {
            "zone_id": self._zone_id,
            "spill_open": self.coordinator.data.zones[self._zone_id].status
            == ZONE_SPILL,
            "shut_by_sensor_control": bool(zone and zone.held),
        }

    async def async_turn_on(self, **kwargs: Any) -> None:
        """Open the zone."""
        await self.control.async_user_command({f"Z{self._zone_id}": 1})

    async def async_turn_off(self, **kwargs: Any) -> None:
        """Shut the zone."""
        await self.control.async_user_command({f"Z{self._zone_id}": 0})


class ManualHoldSwitch(SettingEntity, SwitchEntity):
    """On while the unit is to stay off because a person turned it off."""

    _attr_translation_key = "manual_hold"

    def __init__(self, control: SensorControl) -> None:
        """Set up the switch."""
        super().__init__(control, "manual_hold")

    @property
    def is_on(self) -> bool:
        """Whether there is a hold."""
        return self.control.hold_active

    @property
    def extra_state_attributes(self) -> dict[str, Any]:
        """When the hold ends."""
        return {"until": self.control.hold_until}

    async def async_turn_on(self, **kwargs: Any) -> None:
        """Turn the unit off and keep it off."""
        await self.control.async_hold()

    async def async_turn_off(self, **kwargs: Any) -> None:
        """Let automations start the unit again."""
        self.control.async_release_hold()


class UnitControlSwitch(SettingEntity, SwitchEntity):
    """Turns sensor control of the whole unit on and off."""

    _attr_translation_key = "control"

    def __init__(self, control: SensorControl) -> None:
        """Set up the switch."""
        super().__init__(control, "control")

    @property
    def is_on(self) -> bool:
        """Whether sensor control is on."""
        return self.control.settings.enabled

    async def async_turn_on(self, **kwargs: Any) -> None:
        """Start sensor control."""
        self.control.async_enable_unit(True)

    async def async_turn_off(self, **kwargs: Any) -> None:
        """Stop sensor control."""
        self.control.async_enable_unit(False)


class FollowSwitch(SettingEntity, SwitchEntity):
    """Keeps the unit going for as long as an open room needs it."""

    _attr_translation_key = "follow"

    def __init__(self, control: SensorControl) -> None:
        """Set up the switch."""
        super().__init__(control, "follow")

    @property
    def is_on(self) -> bool:
        """Whether following is wanted."""
        return self.control.settings.follow

    @property
    def extra_state_attributes(self) -> dict[str, Any]:
        """What following is doing."""
        settings = self.control.settings
        return {
            "following": settings.follow_from is not None,
            "original_temperature": settings.follow_from,
            "paused_by_hand": settings.follow_paused,
        }

    async def async_turn_on(self, **kwargs: Any) -> None:
        """Start following."""
        self.control.async_enable_follow(True)

    async def async_turn_off(self, **kwargs: Any) -> None:
        """Stop following and put the original temperature back."""
        self.control.async_enable_follow(False)


class ZoneControlSwitch(SettingEntity, SwitchEntity):
    """Puts one zone under sensor control or takes it out."""

    _attr_translation_key = "zone_control"
    _attr_entity_category = EntityCategory.CONFIG

    def __init__(self, control: SensorControl, zone_id: int) -> None:
        """Set up the switch."""
        super().__init__(control, f"zone_{zone_id}_control")
        self._zone_id = zone_id
        self._attr_translation_placeholders = {
            "zone": self.coordinator.info.zones[zone_id]
        }

    @property
    def is_on(self) -> bool:
        """Whether sensor control looks after this zone."""
        return self.control.settings.zones[self._zone_id].enabled

    async def async_turn_on(self, **kwargs: Any) -> None:
        """Let sensor control open and shut this zone."""
        self.control.async_enable_zone(self._zone_id, True)

    async def async_turn_off(self, **kwargs: Any) -> None:
        """Leave this zone to people."""
        self.control.async_enable_zone(self._zone_id, False)
