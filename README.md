<p align="center">
  <img src="assets/banner.jpg" alt="Mars Pro — Smart growing. Fully connected. Home Assistant integration" width="100%">
</p>

# Mars Hydro — Home Assistant Integration

[![Open your Home Assistant instance and open a repository in the Marketplace.](https://my.home-assistant.io/badges/marketplace_repository.svg)](https://my.home-assistant.io/redirect/hacs_repository/?owner=gerritb&repository=ha-marspro&category=integration)
[![GitHub release](https://img.shields.io/github/v/release/gerritb/ha-marspro)](https://github.com/gerritb/ha-marspro/releases)
[![License](https://img.shields.io/github/license/gerritb/ha-marspro)](LICENSE)

Connect your Mars Hydro / Mars Pro devices (iHub Pro, iController, lamps, fans) to Home Assistant — sensors, switches, lights, and fans all discovered automatically.

> **Fork:** this is [gerritb/ha-marspro](https://github.com/gerritb/ha-marspro), a fork of [inzemix/ha-marspro](https://github.com/inzemix/ha-marspro) adding climate control, the Smart (HA PID) preset, external-heater coordination and a set of fixes.

> **Credit:** The Mars Pro cloud API foundation (REST login, MQTT topic scheme and broker authentication) was reverse-engineered by [iClint/MarsHydroAPIDocs](https://github.com/iClint/MarsHydroAPIDocs), verified there against a **Controller 43 (`MH-CB43`)**. This integration is built on top of that work. The **iHub Pro (`MH-IHUB10`)** protocol is *not* covered by that documentation — it was reverse-engineered separately for this project by observing the device's live MQTT traffic.

## Supported Devices

| Device | Product Type | Entities |
|---|---|---|
| **iHub Pro** | `MH-IHUB10` | T°, RH, VPD, power/energy, soil probes, 10 outlets, 2 dimmers, fans |
| **iController Pro** | `MH-CB43` | T°, RH, VPD, PPFD, soil sensors, light, fan, blower, sockets |
| Grow lights (FC / TS series) | `MZU001` | ⚠️ **None of their own** — BLE-only devices that expose nothing through the cloud API. Their brightness is controlled through the iHub/iController dimmer port they are plugged into. |

Entities are only created for the two controller types listed above. Any other device type triggers a notification with a ready-to-send diagnostic report — see below.

## Adding support for another device

A controller that is not listed above can only be supported once its protocol has actually been observed — that is how iHub Pro support was added in the first place.

**You have nothing to install and nothing to run.** When the integration finds a device it does not support yet, it probes it once and shows a notification in Home Assistant with a link to the report:

1. It asks the device to describe itself — strictly read-only by default (`getDevSta`, `getSysSta`, `getConfigFile`). **Nothing is ever switched on or off.**
2. The report is written to `marspro_device_report.txt` in your Home Assistant configuration folder and served through a **private link that expires after 7 days**.
3. Send it to us in an issue and support can be added.

The report is built to avoid a long back and forth, so it also contains:

- the **actuators the device reports** (each one becomes a Home Assistant entity) and how they are driven (`setConfigField`);
- the **exact requests** that were sent, and which ones the device did **not** answer;
- a short **checklist of questions** about your setup to fill in.

**Please review the report before sending it**: it contains your device names, serial numbers and their raw state payloads (never your credentials).

You can also run it on demand: **Developer tools → Actions → `marspro.generate_device_report`**. It accepts an optional experimental *Test write commands* switch, which checks whether the device accepts commands by rewriting the values it just reported (nothing changes state) — leave it off unless we ask you to turn it on.

Note: a type already known to produce no entities (for example a grow light that only talks Bluetooth) is **not** probed automatically — opening a second connection to the vendor's broker for a device that already works in the Mars Pro app is not a risk worth taking. Use the action above if you want a report for such a device.

What the report answers is the key question: does the device answer on the cloud broker at all?

- **It answers** (like the iHub Pro): its data blocks become visible, and support can be added.
- **No reply** (like the FC series grow lights): the device is most likely Bluetooth-only. It talks to the Mars Pro app over BLE and exposes nothing through the cloud, so this integration cannot reach it.

`tools/discover_device.py` does the same from any computer (Windows, macOS, Linux) using **only the Python standard library — nothing to install**, handy when your Home Assistant is not reachable. Run it on a normal computer, **not** on your Home Assistant server: Home Assistant OS has no usable Python/pip environment.

```bash
python3 discover_device.py      # macOS / Linux
python discover_device.py       # Windows
```

Paste its output in a new issue.

### Checking a report before acting on it

`tools/audit_units.py` cross-checks the numbers in a report against a second, independent physical
quantity: power factor from V × I vs P, VPD recomputed from temperature and humidity, energy
magnitude, and plausible ranges for CO₂, PPFD and the soil probes. Standard library only, nothing to
install, exit code 1 when something is inconsistent:

```bash
python3 audit_units.py marspro_device_report.txt
```

A mismatch means the mapping the integration uses for that field is probably wrong. This exists
because **a healthy entity is not a true value**: `outlet.aRms` was reported in centiamps and
exposed as amps for weeks — the sensor was available and updating, and displayed 103 A for a 1.03 A
load. Presence, liveness and "0 unavailable" cannot catch that; only arithmetic on the numbers can.

## Installation

### Via the Marketplace (Home Assistant 2026.11 and newer)

Starting with Home Assistant 2026.11, HACS ships built in as the **Marketplace**.

1. Go to **Settings** → **Marketplace**
2. In the upper-right corner, select **Add from link**
3. Enter `https://github.com/gerritb/ha-marspro` (or `gerritb/ha-marspro`)
4. Select **Add**, open the repository, then **Install**
5. Restart Home Assistant

Adding a repository from a link requires a GitHub connection. Once connected, the Marketplace keeps it up to date; without one, a repository added from a link is not updated.

### Via HACS (Home Assistant 2026.10 and older)

1. Open HACS → Integrations → ⋮ → Custom repositories
2. URL: `https://github.com/gerritb/ha-marspro`
3. Category: **Integration**
4. Install → Restart Home Assistant

### Manual

Copy `custom_components/marspro/` to `<config>/custom_components/marspro/`

## Setup

1. **Settings** → **Devices & Services** → **Add Integration** → **Mars Pro**
2. Enter your Mars Pro account **email** and **password**
3. The integration automatically discovers all your devices

Adding the same account twice is refused. If you change your Mars Pro password, Home Assistant
asks you to **re-authenticate** (Settings → Devices & Services) instead of leaving the integration
failed.

## Features

- 🌡️ Live sensor data (temperature, humidity, VPD, power, energy)
- 🌱 Soil probes: the controller's averaged reading, plus separate entities for every physical probe (`Soil Probe <id> …`)
- 💡 Light control with brightness (dimming over RJ12 / 0-10V)
- 🔌 Individual outlet switching (replaces Zigbee plugs!)
- 🌀 Fan speed control (inline blower, oscillating)
- ↔️ Oscillating clip fan: 0° / 45° / 90° angle and **natural wind** mode (`Natural Wind` preset)
- 🌗 Day/night climate targets: day window, day/night temperature, humidity and CO₂ setpoints + deadbands
- 🎛️ Operating mode per actuator: Manual / Timer / Cycle / environmental (temp-only, humidity-only, or priority)
- ⚙️ Fan run and standby speed (the speeds environmental/timer modes actually use)
- 🎯 Active climate targets as sensors, and alarm bands as entities (editable on the CB43, read-only elsewhere)
- 📊 Per-device configuration via `setConfigField`
- ⚠️ Device fault alarms (dehumidifier bucket full, humidifier tank empty) as a `problem` binary sensor
- 🔄 Automatic reconnection with exponential backoff
- ⚡ Entities update the moment the device pushes a frame (no 30 s polling delay); settings changed
  in the vendor app (modes, setpoints, day window, fan angle) are re-read every 5 minutes
- 🩺 Automatic read-only diagnostic when an unsupported device is found, with a ready-to-send report
- 📐 **Recipe included:** compute DLI (daily light integral) from the PPFD sensor — see [below](#dli--daily-light-integral-from-ppfd)

## Day/night climate control

**`climate.<device>_climate`** puts the controller's climate regulation in one card:

| Climate field | On the controller |
|---|---|
| Current temperature / humidity | the controller's sensor |
| Target temperature / humidity | the targets in force **now** (day or night period); changing one writes that period's target. Both periods, the deadbands and the blower's speeds are attributes. |
| HVAC mode `auto` / `fan_only` / `off` | inline blower in an automatic mode / Manual / switched off |
| Preset | which automatic mode: Timer, Cycle, Temp only, Humidity only, Temp priority, Humidity priority, Temp & Humidity |
| Fan mode `auto` / `low` / `medium` / `high` / `full` | Auto speed, or a fixed speed of 40/60/80/100 % (the high speed in `auto`, the manual speed in `fan_only`) |
| Action `fan` / `idle` / `off` | the blower pushes above its minimum speed / sits at its minimum / is off |

### External heater

The blower can only cool. If a separate heater warms the tent, choose its thermostat (for example a
Generic Thermostat) under **Settings → Devices & Services → Mars Pro → Configure**. It is then set
to the controller's temperature target — day or night, whichever is in force — so **the target is
what the tent gets**: the heater holds it, and the blower only cools above *target + the
controller's temperature deadband* (as the controller's own environmental modes do). Only the
setpoint is written, never the heater's mode. Keep the deadband larger than the heater's own
overshoot (a Generic Thermostat overshoots by its hot tolerance).

### Day cycle device

A separate on/off device, such as an air pump, can run in a cycle during the day period only. Choose it
in the same **Configure** dialog with its on and off minutes (default 10 / 50). Cycles are
aligned to midnight, so 10 / 50 means the first 10 minutes of every hour. At night, or while the
controller's day/night flag is unknown, the device is off. The state is only written when the
cycle changes (and once after a start), so switching the device by hand holds until the next
edge. The climate entity shows `day_cycle_on` and `day_cycle_sync`.

### Dehumidifier (second humidity stage)

A dehumidifier in the tent can be switched by Smart as a second stage beside the blower. Choose
its power switch in the **Configure** dialog. Put the device itself in a continuous (always dry)
mode: Smart only switches it on and off, using the controller's RH* rather than the device's own
sensor. That sensor sits in the unit and reads its own exhaust; in one tent it read 10 % above
and 14 % below the controller, depending on whether the compressor ran.

- It is **two-point control with minimum times**. It switches on once RH* is above the humidity
  target by *on above* (default 1 %) and off once it is below the target by *off below*
  (default 2 %). A change waits for the minimum on time (15 min) or minimum off time (10 min),
  which protects the compressor.
- The time held is taken from the entity's last change, so switching the device by hand also
  starts the minimum time. The input is the humidity loop's filtered RH*, so sensor noise does
  not switch it.
- The blower PI stays the fine stage: switching the dehumidifier is a step disturbance that its
  integrator takes up. A dehumidifier releases its power draw plus the latent heat as warmth
  (several hundred watts), so while it runs the tent heater has less to do.
- When Smart is switched off, the dehumidifier is switched on and left to its own mode. On a
  reload or shutdown it is left as it is. The climate entity shows `dehumidifier_on`,
  `dehumidifier_reason` and `dehumidifier_sync`.

### Smart (HA PID) preset

Choosing the climate preset **Smart (HA PID)** lets Home Assistant regulate instead of the
controller. The blower is put in Manual and given a speed computed by two PID loops — humidity and
temperature, each above its current target asks for more air, and the larger demand wins. Writes
are throttled (at most every 30 s, only for changes of 3 points or more — or 1 point after 2 min
without a write) and stop on stale data. Measurements pass a first-order prefilter (τ = 30 s); the
integrator state is clamped to [0, span] and only frozen at the top, so it neither winds up nor
ratchets.

- **Leaving Smart** (another mode or preset, a reload, or Home Assistant shutting down) writes back
  the blower settings it had before; if it was in Manual, the controller's Temp & Humidity mode
  with a fixed 70 % high speed takes over. Changing the blower mode in the app makes Smart stand
  down. If Home Assistant crashes, the blower keeps its last Smart speed.
  Choosing **Auto** while Smart runs changes nothing (Smart is an Auto preset). After **Off** or
  **Fan only** interrupted Smart, Auto (or turning the entity on) brings Smart back, not the old
  controller preset. Whenever Smart is switched off by something other than a restart, a
  notification says why; it disappears when Smart starts again.
- **Saturation and day/night:** while the blower is (practically) at 100 % and it is still too humid
  or warm, the integrator does not grow. If that lasts 10 minutes the target is flagged
  *unreachable* (attribute and log). For temperature the integrator then decays (τ 10 min), so
  the loop falls back to P-only instead of cooling against the heater for hours; for humidity it
  is only frozen (more air still helps a capacity limit, and the room-air floor already handles a
  physically unreachable target); while unreachable the output is also capped at
  `number.<device>_smart_unreachable_cap` (default 100 % = no cap).
  Target changes that ask for **more** air (the day → night switch) are ramped (0.2 %RH/min,
  0.1 °C/min); changes that ask for **less** (night → day) apply at once and reset the loop's
  integrator, so the cooling threshold moves together with the heater's setpoint.
- **Humidity is measured at the target temperature.** The loop uses RH\* — the relative
  humidity the tent's actual water content would have at the current temperature target — so a
  heater pulse (−3 %RH in a minute) or the light-off cooling (+4 %RH) no longer looks like a
  humidity change. At target temperature RH\* equals RH; the card still shows the raw value.
  The temperature used for that conversion takes slow changes in full but fast ones only partly
  (low-pass τ = 180 s, fast part × 0.4): the probe's thermistor sees a heater pulse far more
  strongly than its RH element, and the raw temperature turned every pulse into an RH\* spike and
  a blower burst. Tunable via `number.<device>_smart_rh_fast_temperature_weight` (1 = raw) and
  `number.<device>_smart_rh_temperature_time_constant`; the value in use is the
  `humidity_compensation_temp` attribute of the Smart demand sensor.
- **Reachable target (room sensors).** Ventilation cannot make the tent drier than the air it
  draws in. With a room temperature and humidity sensor configured (**Configure** on the
  integration), the target Smart regulates to is raised to the room air's RH\* plus a margin
  (default 3 %) whenever the requested one is out of reach — e.g. 47 % at 20 °C at night when the
  room air itself is 47 %. The demand sensor shows `humidity_requested`, `humidity_reachable_floor`,
  `humidity_effective_target` and `humidity_rh_at_target_temp`.
- **Tuning:** `number.<device>_smart_humidity_kp/ki/kd` and `…_smart_temperature_kp/ki/kd`
  (configuration entities, kept across restarts). Kp = % speed per %RH or °C above target,
  Ki = the same per second, Kd = % per (unit/s). Defaults: humidity 10 / 0.02 / 0,
  temperature 10 / 0.01 / 0.
- **Monitoring:** `sensor.<device>_smart_demand` is the speed Smart asks for, with the P, I and D
  terms, the leading loop and why a value was or was not written as attributes.

**`sensor.<device>_blower_inline_fan_speed`** and **`…_oscillating_fan_speed`** show the speed the
controller commands right now (blower in %, clip fan as gear 1–10), as a graphable sensor.

How the blower regulates in the environmental modes (measured on a CB43): with a fixed speed it is
a two-point control — the high speed above *target + deadband*, the minimum speed once the target is
reached; with **Auto speed** it ramps up from the minimum by about 1 % every 30 s while it is too
humid or too warm, and drops back to the minimum at the target.

The controller runs its own climate loop. Home Assistant writes the setpoints and the mode; it does
not run the regulation itself, so the tent keeps regulating even if Home Assistant is offline.

- **Day Start / Day End** (time entities) — the day window. Outside it the `*Night` targets apply.
- **Next Day Start / Next Night Start** (timestamp sensors) — the next moment the controller
  switches to its day or night targets, in the controller's own timezone. Use them as time
  triggers, e.g. to follow the same day/night schedule with a device Mars Pro does not control.
- **Day Targets Active** (binary sensor) — on while the controller applies its day targets.
- **Day/Night Temperature**, **Day/Night Humidity**, **Day/Night CO₂** — the targets themselves.
- **Temperature/Humidity/CO₂ Deadband** — the hysteresis around each target before an actuator reacts.
- **<device> … Mode** (select) — `Manual`, `Timer`, `Cycle`, or an environmental mode. The inline
  fan and clip fan offer temp-only, humidity-only, temp-priority, humidity-priority and both; the
  humidifier and dehumidifier have a single `Environmental` mode.
- **Blower Power** (switch) — enables or disables the inline blower whatever its mode. Off keeps
  the mode and speeds, so turning it back on resumes where it was.
- **Blower Running** / **Oscillating Fan Running** (binary sensors) — whether the fan is actually
  blowing right now. In an
  automatic mode the controller starts and stops it by itself; the speed and mode it runs at are
  attributes.
- **Cycle On Time** / **Cycle Off Time** / **Cycle Repeats** (inline fan and clip fan) — the
  Cycle mode settings: run for *on* minutes, pause for *off* minutes, *repeats* times a day. They
  only apply while the mode is `Cycle`. The days they run on are shown as the `weekmask` attribute
  (127 = every day).
- **Run Speed** / **Standby Speed** — the fan speeds used by environmental/timer/cycle modes
  (`maxSpeed`/`minSpeed`). Setting Standby Speed to 0 disables standby.
- **Blower Auto Speed** (switch) — the app's "Auto" speed: in an automatic mode the controller picks
  the blower speed from the temperature/humidity demand. Off = the fixed **Run Speed**. Setting Run
  Speed switches Auto off, just like picking a speed in the app.
- **Blower Minimum Speed** — the floor the blower never goes below, with Auto or a fixed speed
  (0 = no minimum).
- Run Speed, Standby/Minimum Speed and Auto Speed only apply in the automatic modes (Timer, Cycle,
  environmental); they show as *unavailable* while the mode is `Manual`. In Manual the speed is the
  fan entity's own slider. The manual fan percentage
  (`mLevel`) is only used in Manual mode.

Example — follow the controller's day/night schedule with another humidity setpoint:

```yaml
automation:
  - alias: "Dehumidifier follows the tent's day/night targets"
    triggers:
      - trigger: time
        at: sensor.mabel_next_day_start
        id: day
      - trigger: time
        at: sensor.mabel_next_night_start
        id: night
    actions:
      - action: humidifier.set_humidity
        target:
          entity_id: humidifier.my_dehumidifier
        data:
          humidity: "{{ 60 if trigger.id == 'day' else 50 }}"
```

**Light schedule.** The day window above picks the day or night *targets*; the lamp itself follows
its own Timer schedule. Both are in Home Assistant: `time.<device>_light_on` / `_light_off` and
`number.<device>_light_timer_brightness` (the brightness during the timer phase — the light
entity's slider sets the Manual level instead). With `switch.<device>_light_follows_day_window`
on (default), changing Day Start/End also moves the light timer, so lamp and targets stay in step.

`Manual` is encoded by the *absence* of `modeType`, which is why the integration drops the field
instead of writing 0.

If a setting cannot be written safely — the device did not answer the configuration read, and
sending a partial block would erase its other settings — Home Assistant now shows an error instead
of silently doing nothing. Try again a moment later.

## Active targets and alarm bands

- **`Target Temperature` / `Target Humidity` / `Target CO2`** sensors — the target in force right now
  (day or night, as the controller itself decides). Attributes: `target_day`, `target_night`,
  `deadband`, `low_day/high_day`, `low_night/high_night`, `phase`, `day_start`, `day_end`. To change
  the targets, use the day/night number entities above.
- **Alarm bands** (number entities: `Alarm Temperature Min/Max`, `Alarm VPD Min/Max`, …) — the limits
  outside which the controller raises an alarm. Editable on the CB43 only, where writing was
  validated on real hardware; other controllers show them **read-only**.


## Fault alarms

Devices report faults in two different ways. The integration exposes both, but they are **not**
equivalent — this section says exactly what each one gives you.

### 1. Per-actuator `alarm` field — `<device> Alarm` binary sensor

Some devices put the fault in the actuator block concerned, as an `alarm` code:

| Block | `alarm` | Meaning |
|---|---|---|
| `dehumidifier` | `5` | Water bucket full |
| `humidifier` | `4` | Tank empty / needs refill |

Those are exposed as one `problem` binary sensor per controller, `<device> Alarm`. The field is
carried by every `getDevSta` frame (polled every 60 s) while the fault is active, so the sensor
returns to `off` by itself once the bucket is emptied. Attributes: `alarms` (raw snapshot, a
reported `0` is kept), `active` (decoded code + meaning), `alarm_last`, and
**`reports_alarm_field`** — which says whether this device actually reports the field at all.

⚠️ **A fault is transient.** On an iHub Pro the field appears while the fault is active and is gone
again afterwards: measured on real hardware, it was present for 6 s, 24 s and about three hours
across three bucket-full events, and absent from every steady-state frame. So a device report taken
minutes later shows nothing — that is expected, not a sign that the hub never reports it. The event
below is the reliable trigger; this sensor is the live state, and it can be brief.

### 2. `alarmLast` marker — `marspro_alarm` event

Every device carries a sticky `alarmLast` marker (`{id, epoch, devType}`) pointing at its most
recent alarm. The integration fires a **`marspro_alarm` event** once per new alarm — i.e. when the
marker's `id` changes. The first frame after startup only sets the baseline, so an alarm raised
while Home Assistant was down never triggers a notification storm.

Event data: `serial`, `name`, `alarm_id`, `epoch`, `dev_type`, `device` (a hint of *which* device
alarmed, e.g. `dehumidifier` / `inline fan`), and — when the device answered — `alarm_type` and
`cause` (`5` → *Water bucket full*, `3` → *Device disconnected*).

⚠️ **`alarmLast` itself carries no cause** — `devType 26` identifies the dehumidifier, but the marker
alone cannot tell a full bucket from a defrost. The **cause comes from the device**: on a new alarm
the integration asks the hub for its own record (`getAlarmLog`), which answers
`{"alarmType": 5, "devType": 26, …}`, and adds `alarm_type` and `cause` to the event when it gets
one. So an automation can target the actual reason:

```yaml
    triggers:
      - trigger: event
        event_type: marspro_alarm
        event_data:
          cause: Water bucket full
```

If the device does not answer within a few seconds, the event still fires — without `cause`. The
alarm is never delayed or lost for a missing detail. Verified on an iHub-10 Pro (v1.0.47): the hub
answers `getAlarmLog` from the integration and the event carries `cause: Water bucket full`.

A second, cloud-side route exists — the **`marspro.fetch_alarm_feed`** action, read-only — but on the
iHub account it was tested against it returned `count: 0` even right after a confirmed alarm, so
`count: 0` is a possible answer, not a malfunction. `getAlarmLog` is the route that works.

```yaml
automation:
  - alias: Dehumidifier alarm
    triggers:
      - trigger: event
        event_type: marspro_alarm
        event_data:
          device: dehumidifier
    actions:
      - action: notify.mobile_app_your_phone
        data:
          title: Mars Pro
          message: "{{ trigger.event.data.name }} — alarm #{{ trigger.event.data.alarm_id }}"
```

## Recipes

Things you can build on top of the entities, without touching any code.

### DLI — daily light integral, from PPFD

DLI (mol/m²/day) is the total light your plants actually receive over the lit period — the integral of PPFD over time. That is what drives growth; the instantaneous PPFD reading is only the ingredient.

> **Requires a PPFD probe.** The `ppfd` entity only carries a value if your controller has the sensor fitted. If it stays `unknown`, this recipe produces nothing meaningful.

Home Assistant computes it with three built-in helpers — no code, no custom component. Add this to `configuration.yaml`:

```yaml
sensor:
  # 1 — accumulate the PPFD samples into a running total
  - platform: integration
    source: sensor.mh_ihub10_xxxxxxxxxxxx_ppfd    # replace with your own PPFD entity
    name: "PPFD integral"
    method: left
    unit_time: h

utility_meter:
  # 2 — slice that running total into days
  dli_daily:
    source: sensor.ppfd_integral
    cycle: daily

template:
  # 3 — scale to physical units
  - sensor:
      - name: "DLI"
        unique_id: mars_pro_dli
        unit_of_measurement: "mol/m²"
        state: "{{ (states('sensor.dli_daily') | float(0) * 0.0036) | round(2) }}"
        availability: "{{ states('sensor.dli_daily') not in ['unknown', 'unavailable'] }}"
```

**About `0.0036`** — it looks like a magic number, so here it is taken apart: it is `3600 × 1e-6`. Because step 1 runs with `unit_time: h`, its total is expressed in µmol × hours; multiplying by 3600 brings it back to seconds, and by 1e-6 it becomes moles instead of µmoles. Together: 0.0036.

**Expected values.** 12 h of light at ~450 µmol/m²/s lands around 19–20 mol/m² for the day — a normal figure for a grow tent under LED.

**Three things worth knowing:**

- **It survives a Home Assistant restart.** The `integration` helper is a `RestoreEntity` — it restores its accumulated total, and the meter recomputes the day's delta from that monotonic source. No custom persistence is involved.
- **It resets at local midnight** (`cycle: daily`). That is the correct boundary whenever the lit period does not cross midnight — a 08:00–20:00 schedule, for example. If your photoperiod *does* cross midnight, use the controller's own day/night window instead (`target.dayTime`, visible in the diagnostic report) so that a lit period is never split across two DLI days. Whichever you pick, document it.
- **The result depends on how often PPFD is sampled.** `getDevSta` only carries the instantaneous PPFD — the controller keeps no daily accumulation of its own, so there is nothing better to read. A steady polling interval gives an accurate figure; a long integration outage will slightly under-count.

> **Credit:** this recipe was contributed and verified on real hardware (iHub Pro + CB43) by [stefanr09](https://github.com/stefanr09) — see [issue #4](https://github.com/inzemix/ha-marspro/issues/4).

## Security

- Credentials stored encrypted by Home Assistant (config entry)
- MQTT connection uses TLS encryption
- Per-account ACLs enforced by Mars Hydro's broker
- **No personal data, keys, or tokens in this repository**

## FAQ

**Q: Does this work without the Mars Hydro cloud?**
A: No. Devices communicate through Mars Hydro's MQTT broker (`mars-pro.mqtt.lgledsolutions.com`). The firmware project [ihub-pro-open](https://github.com/thorstendjthb-glitch/ihub-pro-open) enables fully local control for iHub Pro.

**Q: My device doesn't appear in Home Assistant.**
A: Home Assistant shows a notification titled **"Mars Pro — unsupported device"** containing a link to a diagnostic report you can send us. The log also contains a line like:

```
Mars Pro: UNSUPPORTED device '<name>' (productType=<type>, serial=<serial>) — probing it now (read-only) so support can be added.
```

It tells you the exact device type found on your account. Entities are only created for `MH-IHUB10` and `MH-CB43`; other controllers (for example iConnect / iControl, which replaced the older Controller 43) were never reverse-engineered and therefore cannot be supported — see the credit note above for why. Also make sure the device is online and visible in the Mars Pro app first.

**Q: I have several soil probes. Which one do the `Soil Temperature` / `Soil Humidity` / `Soil EC` entities show?**
A: None in particular: with several probes wired, the controller reports their **average** there. Each physical probe also gets its own entities, named after the last four characters of its hardware id (`… Soil Probe 0718 Temperature`) — the id, not a position, so the readings of one pot never continue under the name of another when a probe is unplugged. They appear within about a minute of the probe being reported and become `unavailable` when it is unplugged. Rename them to the pot they sit in. Verified on an iHub Pro (firmware 3.1) with two probes; other controllers get the same entities if they report the same `sensors` list.

**Q: Can I control intensity/brightness?**
A: Yes, for lights connected via the RJ12 dimmer port (iHub Pro) or the CB43 light channel. Standard 230V outlets are on/off only.

## License

MIT © 2026 Xavier Clement
