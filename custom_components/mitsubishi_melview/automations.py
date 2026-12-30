"""Tells what automations do from what people do."""

from collections import OrderedDict

from homeassistant.components.automation import EVENT_AUTOMATION_TRIGGERED
from homeassistant.core import Context, Event, HomeAssistant, callback
from homeassistant.util.hass_dict import HassKey

from .const import DOMAIN

# Contexts of recent automation runs. A run can act long after it started, so keep plenty.
KEEP = 10000
RUNS: HassKey[OrderedDict[str, None]] = HassKey(f"{DOMAIN}_automation_runs")


@callback
def async_watch_automations(hass: HomeAssistant) -> None:
    """Remember the context of every automation that runs."""
    runs = hass.data[RUNS] = OrderedDict()

    @callback
    def _triggered(event: Event) -> None:
        runs[event.context.id] = None
        if len(runs) > KEEP:
            runs.popitem(last=False)

    hass.bus.async_listen(EVENT_AUTOMATION_TRIGGERED, _triggered)


@callback
def is_automation(hass: HomeAssistant, context: Context | None) -> bool:
    """Whether an action came from an automation, or a script or scene it ran."""
    return context is not None and context.id in hass.data[RUNS]
