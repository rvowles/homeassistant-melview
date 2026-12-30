# Mitsubishi MelView for Home Assistant

A Home Assistant integration for Mitsubishi Electric air conditioners that use the
**Wi-Fi Control** app (MelView, Australia and New Zealand). It gives you:

- the unit: on/off, mode, temperature and fan speed;
- a switch for each zone;
- a dashboard card that shows the unit's power, fan speed and zones on one chart;
- **sensor control**: temperature sensors in the rooms open and shut their zones, turn the
  unit off when all of those zones are shut, and turn it back on when a room needs it;
- a **manual hold**, so that automations do not turn the unit back on after somebody turned it off;
- a ready-made automation that runs the unit on spare solar power.

Units reported as Lossnay ventilation or hot water are left out.

## Install

You need a recent Home Assistant (it was built and tested on 2026.10).

1. Copy the folder `custom_components/mitsubishi_melview` into the `custom_components`
   folder beside your `configuration.yaml`. Create that folder if there is none.
2. Restart Home Assistant.
3. Go to **Settings > Devices & services > Add integration** and choose **Mitsubishi MelView**.
4. Sign in with the email address and password you use in the Wi-Fi Control app.

Home Assistant stores the password in its own configuration storage, and sends it only to
`api.melview.net`.

## Choose the power meter and sensors

Go to **Settings > Devices & services > Mitsubishi MelView** and press the gear beside your
account.

- **Power meter**: the one sensor that measures the whole unit's power, in W or kW. This can
  be a circuit meter such as a Shelly EM, or anything else that appears as a power sensor.
- **A temperature sensor for each zone**: only the zones you give a sensor are *mapped*, which
  means sensor control looks after them. Leave the others empty.

A sensor missing from the list has no device class. The list only offers sensors whose device
class is *power* or *temperature*; for a template sensor, set `device_class` on it.

## What you get

For a unit called "Ducted" with a zone called "Bedroom":

| Entity | What it is |
|---|---|
| `climate.ducted` | On/off, mode, temperature, fan speed |
| `switch.ducted_bedroom` | Opens and shuts the zone |
| `sensor.ducted_power` | The power meter you chose, in W |
| `sensor.ducted_fan_speed` | Fan speed in % of its top speed, 0 when off |
| `sensor.ducted_open_zones` | How many zones are getting air, 0 when off |
| `sensor.ducted_room_temperature` | The unit's own temperature reading |
| `sensor.ducted_outdoor_temperature` | If the unit reports it |
| `switch.ducted_manual_hold` | On after a person turns the unit off, see [Manual hold](#manual-hold) |
| `time.ducted_manual_hold_ends_at` | Time of day the hold ends, 06:00 to start with |

With mapped zones there is also:

| Entity | What it is | Starts at |
|---|---|---|
| `switch.ducted_sensor_control` | Sensor control for the whole unit | on |
| `sensor.ducted_sensor_control_status` | Running, standby, held off by hand, turned off or disabled | |
| `number.ducted_bedroom_threshold` | Temperature at which the zone has had enough | 22 °C |
| `number.ducted_bedroom_restart_margin` | How far past the threshold before it reopens | 1 °C |
| `number.ducted_bedroom_shut_after` | Minutes at the threshold before it shuts | 5 |
| `number.ducted_bedroom_reopen_after` | Minutes past the margin before it reopens | 5 |
| `switch.ducted_bedroom_sensor_control` | Sensor control for this zone only | on |
| `number.ducted_turn_off_after_all_zones_shut_for` | Minutes with all mapped zones shut before the unit turns off | 2 |
| `number.ducted_minimum_off_time` | Minutes the unit then rests before it may restart | 10 |

## How sensor control behaves

Suppose the unit is cooling, the bedroom threshold is 22 °C and everything else is as above.

1. The bedroom reaches 22 °C and stays there for 5 minutes: its zone shuts.
2. It warms to 23 °C and stays there for 5 minutes: the zone reopens.
3. If every mapped zone is shut for 2 minutes, the unit turns off (*Standby*).
4. When a room then needs air for its 5 minutes, and the unit has been off for at least 10,
   the unit starts with that zone open.

Heating is the mirror image: a zone shuts at 22 °C or above and reopens at 21 °C or below. In
auto mode it follows whichever way the unit says it is running. In dry and fan modes the
temperature sensors do nothing.

Things worth knowing:

- **What you turn off stays off.** Sensor control only reopens zones that it shut, and only
  restarts the unit if it stopped it.
- **To have it look after something that is off now**, turn its sensor control switch off and
  on again. The zone's switch covers the zone; the unit's switch covers the unit.
- **To keep the unit off while it is on standby**, turn it off in Home Assistant or turn on
  `switch.ducted_manual_hold`.
  Turning the unit off in the Wi-Fi Control app does nothing then, as it is already off.
- **Only mapped zones count.** When they are all shut the unit turns off even if a zone without
  a sensor is open. Give every zone you care about a sensor.
- **All mapped zones shut always means off**, even if you shut them yourself.
- **Set the unit's own temperature past your thresholds**, for instance 20 °C when cooling to
  22 °C. Otherwise the unit can idle, satisfied, before the rooms are.
- **If a sensor has no reading**, its zone is left as it is.
- **Remove the rules in the Wi-Fi Control app** that switch the same unit. They run in the cloud
  and would work against this.

If the unit has a spill zone, it opens that zone itself when all others are shut. The switch then
still shows off, with the attribute `spill_open` set, and the zone counts as open in
`sensor.ducted_open_zones`.

## Manual hold

When a person turns the unit off, `switch.ducted_manual_hold` turns on and stays on until 06:00.
It does not matter whether they use Home Assistant, the Wi-Fi Control app or the wall controller,
though the last two take up to a minute to be noticed.

- **It ends early** when the unit is turned on, by anyone or anything, or when you turn the
  switch off.
- **You can start one yourself** by turning the switch on. That also turns the unit off.
- **To end it at another time of day**, change `time.ducted_manual_hold_ends_at`. A hold always
  lasts at least an hour, so one that starts shortly before that time runs on to the next day.
- **Automations do not start a hold** when they turn the unit off, and neither does sensor
  control. Rules in the Wi-Fi Control app do, as they look the same as a person using it.
- **When it ends, the unit stays off** until a person or an automation turns it on.

**Your own automations have to check it.** The hold does not block a command to turn the unit on,
because that is also how a person ends it. Add this condition to every automation that starts the
unit:

```yaml
conditions:
  - condition: state
    entity_id: switch.ducted_manual_hold
    state: "off"
```

## Run it on spare solar power

[solar.yaml](blueprints/automation/mitsubishi_melview/solar.yaml) is a blueprint: an automation
you fill in on a form. It turns the unit on when a room is hot and there is spare solar power, and
off when the sun goes. It respects the manual hold.

You need a sensor for **spare power** in W, above 0 while you export and below 0 while you import.
If your meter counts the other way round, make a template sensor under **Settings > Devices &
services > Helpers** with the device class *Power*, the unit W and this template:

```jinja
{{ -(states('sensor.grid_power') | float) }}
```

1. Copy the folder `blueprints/automation/mitsubishi_melview` into `blueprints/automation` beside
   your `configuration.yaml`.
2. Create a **Toggle** helper, for instance "Solar started the aircon". The automation uses it to
   remember that it started the unit.
3. Go to **Settings > Automations & scenes > Blueprints**. If **Air conditioner on spare solar
   power** is not there, restart Home Assistant. Select it and fill in the form.

| Setting | Starts at | What it does |
|---|---|---|
| Turn on above | 24 °C | How hot the room must be |
| Spare power to turn on | 2000 W for 10 minutes | Set it to about what the unit uses |
| Spare power to turn off | -300 W for 15 minutes | Shorter clouds change nothing |
| Run for at least | 30 minutes | Even if the sun goes |
| Mode, Set the unit to | Cool, 21 °C | How the unit is started |

- **It turns off only what it started.** If a person turned the unit on, it is left running.
- **To keep the unit running after the sun has gone**, turn the toggle helper off.
- **It does not stop when the room is cool.** The unit's own thermostat or sensor control does
  that.
- **With sensor control**, rooms still open and shut their zones. If they pause the unit, it only
  restarts while there is sun.

## Graph zones and fan against power

The integration comes with a dashboard card, **MelView power**. There is nothing else to install.

1. Open a dashboard, press the pencil, then **Add card**.
2. Search for **MelView power** and choose your air conditioner.

If it is not in the list, reload the page; in the mobile app, close and reopen it.

- **The line is power**, and the scale on the left is for it alone.
- **The shading behind it is the fan**, stronger for a faster speed.
- **Each zone has a lane below.** A solid bar means open; a faint one means open while the unit is
  off.
- **Point at or touch the chart** to read everything at that moment. With a keyboard, use the arrow
  keys.
- **Table** shows the average power for each fan speed and number of open zones, and how long each
  lasted. This is the quickest way to see what a zone or a fan speed costs you.

In YAML:

```yaml
type: custom:melview-power-card
entity: climate.ducted
title: Air conditioner power   # optional
hours_to_show: 24              # optional, up to 240
```

Choose the power meter first (see above); without one the card shows only the fan and the zones.

**The fan is grey while it is on auto.** The unit then does not report the speed it is running at.
To compare speeds, use fixed ones.

Home Assistant keeps detailed history for 10 days by default, and the card cannot show more than is
kept. Power, fan speed and open zones are also kept as hourly averages for good; use the
**Statistics graph** card for those.

[docs/dashboard.yaml](docs/dashboard.yaml) is a full dashboard with this card and the controls. To
use it, add a new dashboard from scratch under **Settings > Dashboards**, open it, press the pencil,
then the three dots, then **Raw configuration editor**. Paste the file, change the entity ids to
yours, and save.

## Do more with automations

The switches and the climate entity work in ordinary automations, which can replace the schedules
in the Wi-Fi Control app. Create one under **Settings > Automations & scenes**, choose **Edit in
YAML**, and paste.

**Schedule: cool the bedroom in the evening**

```yaml
alias: Bedroom cooling in the evening
triggers:
  - trigger: time
    at: "20:30:00"
actions:
  - action: climate.set_temperature
    target: { entity_id: climate.ducted }
    data: { hvac_mode: cool, temperature: 20 }
  - action: switch.turn_on
    target: { entity_id: switch.ducted_bedroom }
```

**Different threshold at night**

```yaml
alias: Warmer bedroom threshold at night
triggers:
  - trigger: time
    at: "23:00:00"
actions:
  - action: number.set_value
    target: { entity_id: number.ducted_bedroom_threshold }
    data: { value: 24 }
```

**Shut a zone while its window is open.** Any other sensor (window, motion, presence) can work a
zone this way. Turning off the zone's sensor control stops it from being reopened, and turning it
on again hands the zone back: it reopens when the room next needs it.

```yaml
alias: Study zone follows the window
triggers:
  - trigger: state
    entity_id: binary_sensor.study_window
    to: "on"
    for: "00:02:00"
    id: opened
  - trigger: state
    entity_id: binary_sensor.study_window
    to: "off"
    id: closed
actions:
  - choose:
      - conditions: { condition: trigger, id: opened }
        sequence:
          - action: switch.turn_off
            target:
              entity_id:
                - switch.ducted_study_sensor_control
                - switch.ducted_study
      - conditions: { condition: trigger, id: closed }
        sequence:
          - action: switch.turn_on
            target: { entity_id: switch.ducted_study_sensor_control }
```

This example is for a zone with a temperature sensor. If the zone has none, leave out the
`_sensor_control` lines and turn `switch.ducted_study` on again yourself.

## Limits

- It works through the MelView cloud, as the app does, so it needs the internet. The state is read
  once a minute, so a change made in the app or on the wall can take that long to appear.
- MelView has no public API. This follows what the app (version 6.4) does, and a change by
  Mitsubishi could break it.
- After a command, the new value is shown at once. If the unit has not taken it up after 90
  seconds the real value returns, the log says so, and sensor control tries again.

## If something is wrong

- **Everything is unavailable**: check that the app still reaches the unit.
- **A zone or the unit does not do what you expect**: look at
  `sensor.ducted_sensor_control_status`, and at the zone switch's attribute
  `shut_by_sensor_control`.
- **To see what the unit reports**: open the account's three-dot menu and choose **Download
  diagnostics**. The file has no email address or password in it.
- **For a detailed log**, add this to `configuration.yaml` and restart:

  ```yaml
  logger:
    logs:
      custom_components.mitsubishi_melview: debug
  ```

## Development

```bash
pip install -r requirements_test.txt
```

```bash
pytest
```

```bash
node --test tests/*.test.mjs
```

The tests use a stand-in for the cloud, [tests/fake_melview.py](tests/fake_melview.py), so they need
no account. After changing the card, raise `version` in `manifest.json`, or browsers keep using the
old copy.
