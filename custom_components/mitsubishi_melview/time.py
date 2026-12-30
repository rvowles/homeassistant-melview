"""The time of day a manual hold ends."""

from datetime import time

from homeassistant.components.time import TimeEntity
from homeassistant.const import EntityCategory
from homeassistant.core import HomeAssistant
from homeassistant.helpers.entity_platform import AddConfigEntryEntitiesCallback

from . import MelViewConfigEntry
from .controller import SensorControl
from .entity import SettingEntity


async def async_setup_entry(
    hass: HomeAssistant,
    entry: MelViewConfigEntry,
    async_add_entities: AddConfigEntryEntitiesCallback,
) -> None:
    """Add the setting for each unit."""
    async_add_entities(HoldEndTime(c) for c in entry.runtime_data.controls)


class HoldEndTime(SettingEntity, TimeEntity):
    """The time of day a manual hold ends."""

    _attr_translation_key = "hold_end"
    _attr_entity_category = EntityCategory.CONFIG

    def __init__(self, control: SensorControl) -> None:
        """Set up the setting."""
        super().__init__(control, "hold_end")

    @property
    def native_value(self) -> time:
        """The setting."""
        return time.fromisoformat(self.control.settings.hold_end)

    async def async_set_value(self, value: time) -> None:
        """Change the setting."""
        self.control.async_set_hold_end(value)
