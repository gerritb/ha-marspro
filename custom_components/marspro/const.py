"""Constants for Mars Pro integration."""

DOMAIN = "marspro"

# Mars Pro cloud infrastructure (public — documented by iClint/MarsHydroAPIDocs)
REST_API_HOST = "mars-pro.api.lgledsolutions.com"
REST_API_URL = f"https://{REST_API_HOST}"
MQTT_HOST = "mars-pro.mqtt.lgledsolutions.com"
MQTT_PORT = 8883

# REST endpoints
LOGIN_PATH = "/api/android/ulogin/mailLogin/v1"
DEVICE_LIST_PATH = "/api/android/udm/getDeviceList/v1"

# MQTT topics pattern: MHPRO/{model}/API/{UP|DOWN}/{serial}
MQTT_TOPIC_UP = "MHPRO/{model}/API/UP/{serial}"
MQTT_TOPIC_DOWN = "MHPRO/{model}/API/DOWN/{serial}"

# App info for systemdata header (matches Mars Pro v2.1.0)
APP_VERSION = "2.1.0"
OS_TYPE = "android"
OS_VERSION = "14"

# Device classes (productType)
DEVICE_IHUB10 = "MH-IHUB10"
DEVICE_CB43 = "MH-CB43"

# The global master of an iHub Pro is outlet 0. It is switched with `setOutlet`
# (num = outlet index, on = 0/1). `outlet.masterOn` is READ-ONLY on the device:
# the vendor app's deserialiser stores it and nothing writes it, so a
# `setConfigField` on ["outlet"] is acknowledged (`code: 200`) then ignored.
# Verified on real hardware, 2026-10-26.
MASTER_OUTLET = 0

# Device types that are known to expose NO entities through this integration:
# they never answer an MQTT request, so there is nothing to read and nothing to
# write. These are reported discreetly at setup — they are expected, not errors.
#
# NOTE: MZU001 is shared by more than one product (grow-light fixtures, but also
# dimmer boxes belonging to other users), so this must describe the *observed
# behaviour* rather than a product family — the earlier wording ("BLE-only
# fixture") asserted more than was ever verified.
KNOWN_NO_ENTITY_TYPES = {
    "MZU001": "no reply to MQTT requests (no cloud actuators via this integration)",
}

# Device support report (service marspro.generate_device_report).
# The report is written inside the Home Assistant config directory so the user
# can open it with the File Editor and paste it into a GitHub issue.
SERVICE_GENERATE_REPORT = "generate_device_report"
SERVICE_FETCH_ALARM_FEED = "fetch_alarm_feed"
REPORT_FILENAME = "marspro_device_report.txt"
SUPPORTED_TYPES = (DEVICE_IHUB10, DEVICE_CB43)

# Home Assistant event fired once per new device alarm (issue #5). An iHub Pro
# reports no alarm state inside its actuator blocks, only the sticky `alarmLast`
# marker, so an event — not a binary sensor — is the honest primitive there.
EVENT_ALARM = f"{DOMAIN}_alarm"

# Server-side notification / alarm log (read-only). The device frame carries no
# alarm cause on an iHub, so this feed is the only documented place where one
# could be found (`alarmType`). Endpoint named by iClint/MarsHydroAPIDocs; the
# path follows the same `/api/android/{section}/{action}/v1` shape as LOGIN_PATH
# and DEVICE_LIST_PATH.
ALARM_FEED_PATH = "/api/android/notice_msg/queryMessageList/v1"

# `outlet.aRms` is reported in centiamps (0.01 A), while `vRms` is in volts and
# `wattP` in watts. No document states it; the factor is derived from the
# physics and holds on two installations:
#   105 raw / 236 V / 159 W  -> 1.05 A gives PF 0.64 (plausible); raw would be 24 kW
#   525 raw / 235 V / 1198 W -> 5.25 A gives PF 0.97 (plausible); raw would be 123 kW
#   3   raw / 232 V / 3 W    -> 0.03 A gives PF 0.43 (plausible); raw would be PF 0.004
# A garbage frame must not enter long-term statistics, so anything above this
# bound (100 A after scaling) is reported as unknown instead of as a value.
# It is a plausibility guard, NOT a specification: no controller socket of this
# class carries 100 A.
MAX_PLAUSIBLE_A_RAW = 10000

# Known actuator mapping per device class
ACTUATORS_IHUB10 = {
    "light":        ("light", "Light 1"),
    "light2":       ("light", "Light 2"),
    "blower":       ("fan", "Blower (Inline Fan)"),
    "fan":          ("fan", "Oscillating Fan"),
    "heater":       ("switch", "Heater"),
    "humidifier":   ("switch", "Humidifier"),
    "dehumidifier": ("switch", "Dehumidifier"),
    "watering":     ("switch", "Watering"),
    "device1":      ("switch", "Device 1"),
    "device2":      ("switch", "Device 2"),
}

ACTUATORS_CB43 = {
    "light":        ("light", "Light"),
    "light2":       ("light", "Light 2"),
    "fan":          ("fan", "Oscillating Fan"),
    "blower":       ("fan", "Blower (Inline Fan)"),
    "humidifier":   ("switch", "Humidifier"),
    "dehumidifier": ("switch", "Dehumidifier"),
}

# The four switched outlets some CB43 units carry (`device.ps4`). They are not
# siblings of the other actuators: each channel is written on its own keyPath
# (["device", "ps4", "O1"]), because writing the parent key replaces the whole
# block and would wipe the neighbouring channels' settings.
PS4_OUTPUTS = ("O1", "O2", "O3", "O4")

# Oscillating fan options. `shakeLevel` is presence-encoded: 5 = 45°, 10 = 90°,
# and "off" means the field is dropped (not written as 0). `natural` is likewise
# present (=1) when natural-wind mode is on, and absent when off. Both live in
# `configFile.device.fan`; the live `getDevSta` frame does not carry them.
# Source: iClint/MarsHydroAPIDocs (Controller 43, firmware 4.4).
FAN_ANGLE_OFF = "Off"
FAN_ANGLE_45 = "45°"
FAN_ANGLE_90 = "90°"
FAN_ANGLE_OPTIONS = (FAN_ANGLE_OFF, FAN_ANGLE_45, FAN_ANGLE_90)
FAN_ANGLE_TO_SHAKE = {FAN_ANGLE_45: 5, FAN_ANGLE_90: 10}
FAN_SHAKE_TO_ANGLE = {5: FAN_ANGLE_45, 10: FAN_ANGLE_90}
FAN_PRESET_NORMAL = "Normal"
FAN_PRESET_NATURAL = "Natural Wind"
FAN_PRESETS = (FAN_PRESET_NORMAL, FAN_PRESET_NATURAL)

# ---------------------------------------------------------------------------
# Day/night climate targets (configFile.target)
# ---------------------------------------------------------------------------
# The controller regulates to these setpoints when an actuator is in an
# environmental mode; Home Assistant only writes the setpoints and the mode,
# the regulation itself stays on the device.
# `dayTime.startTime`/`endTime` are seconds since local midnight; outside that
# window the `*Night` targets apply. `deadband` is the hysteresis around each
# target. Source: iClint/MarsHydroAPIDocs, configFile.target.
TARGET_SECTION = "target"

# Actuator modes. Manual = the `modeType` field is dropped, never written as 0.
MODE_MANUAL = "Manual"
FAN_MODE_OPTIONS = (
    MODE_MANUAL,
    "Timer",
    "Cycle",
    "Temp only",
    "Humidity only",
    "Temp priority",
    "Humidity priority",
    "Temp & Humidity",
)
FAN_MODE_TO_VALUE = {
    "Timer": 1,
    "Cycle": 2,
    "Temp only": 3,
    "Humidity only": 4,
    "Temp priority": 7,
    "Humidity priority": 8,
    "Temp & Humidity": 13,
}
FAN_VALUE_TO_MODE = {value: label for label, value in FAN_MODE_TO_VALUE.items()}

SOCKET_MODE_OPTIONS = (MODE_MANUAL, "Environmental")
SOCKET_MODE_TO_VALUE = {"Environmental": 4}
SOCKET_VALUE_TO_MODE = {4: "Environmental"}

# Actuators that get a separate power switch (the `mOnOff` setting) and a
# "running" binary sensor (the live `on` flag). In an automatic mode the device
# switches the blower on and off by itself, so the fan entity's on/off — which
# follows the live flag — can neither show nor set "disabled".
POWER_SWITCH_ACTUATORS = ("blower",)

# Actuators whose speed can be set to "Auto" in an automatic mode. Observed on
# a CB43 blower (firmware 4.4), Temp & Humidity mode, the app's speed set to a
# fixed 25 %, then to Auto with a 25 % minimum:
#   fixed 25         -> {"maxSpeed": 25}          (no minSpeed)
#   Auto, min 25     -> {"minSpeed": 25}          (no maxSpeed), live level 26
# So Auto = `maxSpeed` absent, and `minSpeed` is a separate floor that the
# controller obeys in both cases (absent = no minimum).
AUTO_SPEED_ACTUATORS = ("blower",)

# Actuators that get a "running" binary sensor (the live `on` flag).
RUNNING_SENSOR_ACTUATORS = ("blower", "fan")

# Which actuators use which mode table.
ENV_MODE_ACTUATORS = ("fan", "blower")
SOCKET_MODE_ACTUATORS = ("humidifier", "dehumidifier")

SENSOR_NAMES = {
    "temp": "Temperature",
    "humi": "Humidity",
    "vpd": "VPD",
    "vRms": "Voltage",
    "aRms": "Current",
    "wattP": "Power",
    "energy": "Energy",
    "ppfd": "PPFD",
    "tempSoil": "Soil Temperature",
    "humiSoil": "Soil Humidity",
    "ECSoil": "Soil EC",
    "co2": "CO2",
}

# Sensors common to all devices
SENSOR_FIELDS = {
    "sensor": {
        "temp": ("temperature", "°C", "temperature"),
        "humi": ("humidity", "%", "humidity"),
        "vpd":  (None, "kPa", None),
        "co2":  ("carbon_dioxide", "ppm", "carbon_dioxide"),
    },
    "outlet": {
        "vRms":   ("voltage", "V", "voltage"),
        "aRms":   ("current", "A", "current"),
        "wattP":  ("power", "W", "power"),
        "energy": ("energy", "kWh", "energy"),
    },
}

# CB43-specific extra sensors
SENSOR_CB43_EXTRA = {
    "ppfd": (None, "µmol/m²/s", "illuminance"),
    "tempSoil": ("temperature", "°C", "temperature"),
    "humiSoil": ("humidity", "%", "humidity"),
    "ECSoil": (None, "mS/cm", None),
}

# Reconnection backoff (seconds)
RECONNECT_BASE = 30
RECONNECT_MAX = 600

# Options: an external heater thermostat whose setpoint follows the
# controller's temperature target, so the heater holds the target and the
# blower only cools above target + the controller's temperature deadband.
# Generic Thermostat or any climate entity with a single target temperature.
CONF_HEATER = "heater_entity"

# Options: room air sensors (outside the tent, where the intake air comes
# from). Ventilation cannot make the tent drier than the room air, so the
# humidity target Smart regulates to is raised to the room's humidity at the
# tent's target temperature plus a margin when the requested one is out of
# reach.
CONF_ROOM_TEMP = "room_temperature_entity"
CONF_ROOM_HUMI = "room_humidity_entity"
CONF_ROOM_MARGIN = "room_margin"
DEFAULT_ROOM_MARGIN = 3.0

# Options: a day cycle for an extra on/off device (e.g. an air pump): during
# the day period it runs `on` minutes, then rests `off` minutes, aligned to
# midnight (10/50 = the first 10 minutes of every hour); at night it is off.
CONF_CYCLE_ENTITY = "day_cycle_entity"
CONF_CYCLE_ON = "day_cycle_on_minutes"
CONF_CYCLE_OFF = "day_cycle_off_minutes"
DEFAULT_CYCLE_ON = 10
DEFAULT_CYCLE_OFF = 50

# Options: a dehumidifier switched by Smart as a second humidity stage, on
# the controller's RH* (its own sensor is not used — leave the device in a
# continuous/always-dry mode). On above target + on_above, off below
# target - off_below, with minimum on/off times for the compressor.
CONF_DEHUM_ENTITY = "dehumidifier_entity"
CONF_DEHUM_ON_ABOVE = "dehumidifier_on_above"
CONF_DEHUM_OFF_BELOW = "dehumidifier_off_below"
CONF_DEHUM_MIN_ON = "dehumidifier_min_on_minutes"
CONF_DEHUM_MIN_OFF = "dehumidifier_min_off_minutes"
DEFAULT_DEHUM_ON_ABOVE = 1.0
DEFAULT_DEHUM_OFF_BELOW = 2.0
DEFAULT_DEHUM_MIN_ON = 15
DEFAULT_DEHUM_MIN_OFF = 10
