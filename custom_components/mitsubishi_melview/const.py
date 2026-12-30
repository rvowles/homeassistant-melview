"""Constants for the Mitsubishi MelView integration."""

from datetime import timedelta

from homeassistant.const import Platform

DOMAIN = "mitsubishi_melview"

# The dashboard card, served from the integration itself.
CARD_FILE = "melview-power-card.js"
CARD_URL = f"/{DOMAIN}/{CARD_FILE}"

PLATFORMS = [
    Platform.CLIMATE,
    Platform.NUMBER,
    Platform.SENSOR,
    Platform.SWITCH,
    Platform.TIME,
]

API_BASE = "https://api.melview.net/api/"
# Sent by the app this integration was derived from (app 6.4, revision 1977).
API_VERSION = 4
APP_VERSION = "6.4.1977a"

# Times between readings vary at random by this share, so that installations do not all
# ask at the same moment.
POLL_JITTER = 0.1
# Sensor control reads the unit again before acting on anything older than this.
FRESH = timedelta(seconds=75)
# How often sensor control re-checks its timers between state changes.
CONTROL_INTERVAL = timedelta(seconds=30)
# Sensor control sends a unit no more than one command in this time, failed or not.
CONTROL_SPACING = timedelta(seconds=60)
# "Follow the rooms" sets the unit this many degrees past its own reading, and again once
# that is out by FOLLOW_DRIFT.
FOLLOW_GAP = 2
FOLLOW_DRIFT = 1
# Minutes without an open room to follow before the original temperature is put back.
FOLLOW_LINGER = 2
# After a command, read the unit again this soon.
CONFIRM_DELAY = 10
# How long to believe a command we sent over what the cloud still reports.
PENDING_TIMEOUT = timedelta(seconds=90)
# Agreement from the cloud sooner than this may just be our command echoed back.
SETTLE_TIME = timedelta(seconds=20)

# Keys in the config entry options:
# {"units": {unit_id: {"power_sensor": entity_id, "zones": {zone_id: entity_id}}}}
CONF_UNITS = "units"
CONF_POWER_SENSOR = "power_sensor"
CONF_ZONES = "zones"

# A manual hold always lasts at least this long, so one that starts just before its usual
# end runs on to the next day.
MIN_HOLD = timedelta(hours=1)

MODE_HEAT = 1
MODE_DRY = 2
MODE_COOL = 3
MODE_FAN = 7
MODE_AUTO = 8

ZONE_OFF = 0
ZONE_ON = 1
# The unit opened this zone itself, to give the air somewhere to go.
ZONE_SPILL = 2

FAN_AUTO = 0
# Number of fan speeds the unit has -> {code sent to the unit: name}
FAN_STAGES: dict[int, dict[int, str]] = {
    1: {5: "on"},
    2: {2: "low", 5: "high"},
    3: {2: "low", 3: "medium", 5: "high"},
    4: {2: "low", 3: "medium_low", 5: "medium_high", 6: "high"},
    5: {1: "low", 2: "medium_low", 3: "medium", 5: "medium_high", 6: "high"},
}
