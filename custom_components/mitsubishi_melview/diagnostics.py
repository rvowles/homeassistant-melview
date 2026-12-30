"""Diagnostics, for working out what a unit reports."""

from dataclasses import asdict
from typing import Any

from homeassistant.core import HomeAssistant

from . import MelViewConfigEntry


async def async_get_config_entry_diagnostics(
    hass: HomeAssistant, entry: MelViewConfigEntry
) -> dict[str, Any]:
    """Return what is known, without the account."""
    return {
        "options": dict(entry.options),
        "units": [
            {
                "info": asdict(c.coordinator.info),
                "state": asdict(c.coordinator.data),
                "last_update_success": c.coordinator.last_update_success,
                "sensor_control": c.settings.as_dict(),
            }
            for c in entry.runtime_data.controls
        ],
    }
