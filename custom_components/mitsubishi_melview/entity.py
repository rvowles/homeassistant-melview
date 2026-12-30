"""Base entity."""

from homeassistant.helpers.device_registry import DeviceInfo
from homeassistant.helpers.update_coordinator import CoordinatorEntity

from .const import DOMAIN
from .controller import SensorControl
from .coordinator import UnitCoordinator


class MelViewEntity(CoordinatorEntity[UnitCoordinator]):
    """An entity on a unit's device."""

    _attr_has_entity_name = True

    def __init__(self, control: SensorControl, key: str) -> None:
        """Set up the entity."""
        super().__init__(control.coordinator)
        self.control = control
        info = control.coordinator.info
        self._attr_unique_id = f"{info.id}_{key}"
        self._attr_device_info = DeviceInfo(
            identifiers={(DOMAIN, info.id)},
            manufacturer="Mitsubishi Electric",
            model="MelView Wi-Fi Control",
            name=info.name,
        )

    @property
    def available(self) -> bool:
        """Whether the unit itself can be reached."""
        return super().available and self.coordinator.data.online


class SettingEntity(MelViewEntity):
    """An entity for a setting held in Home Assistant, usable while the unit is offline."""

    @property
    def available(self) -> bool:
        """Settings do not depend on the unit."""
        return True
