"""Number platform for Mars Pro integration."""
import logging
from homeassistant.components.number import (
    NumberDeviceClass,
    NumberEntity,
    NumberMode,
    RestoreNumber,
)
from homeassistant.const import EntityCategory
from homeassistant.const import UnitOfTime
from homeassistant.config_entries import ConfigEntry
from homeassistant.core import HomeAssistant
from homeassistant.exceptions import HomeAssistantError
from homeassistant.helpers.entity_platform import AddEntitiesCallback
from homeassistant.helpers.entity import DeviceInfo
from .const import (
    DOMAIN,
    ACTUATORS_IHUB10,
    ACTUATORS_CB43,
    DEVICE_IHUB10,
    DEVICE_CB43,
    ENV_MODE_ACTUATORS,
)
from .actuators import async_set_config_field, cached_block, in_manual_mode, time_period, with_time_period
from .smart import COMP_GAIN, COMP_TAU, DEFAULT_GAINS, UNREACHABLE_CAP
from .climate_config import TARGET_NUMBERS as CONFIG_NUMBERS, WRITABLE_TYPES, config_value
from .entity import MarsProEntity

_LOGGER = logging.getLogger(__name__)

# Day/night climate setpoints, straight from configFile.target. Each entry lives
# in its own nested block, written on its own keyPath (the same depth-safe
# pattern the PS4 outlets use), so the neighbouring fields survive untouched.
TARGET_ICONS = {
    NumberDeviceClass.TEMPERATURE: "mdi:thermometer",
    NumberDeviceClass.HUMIDITY: "mdi:water-percent",
    NumberDeviceClass.CO2: "mdi:molecule-co2",
}

TARGET_NUMBERS = (
    ("target_temp_day", ["target", "temp"], "targetDay", "Day Temperature",
     NumberDeviceClass.TEMPERATURE, "°C", 0, 50, 1),
    ("target_temp_night", ["target", "temp"], "targetNight", "Night Temperature",
     NumberDeviceClass.TEMPERATURE, "°C", 0, 50, 1),
    ("target_temp_deadband", ["target", "temp"], "deadband", "Temperature Deadband",
     None, "°C", 0, 10, 1),
    ("target_humi_day", ["target", "humi"], "targetDay", "Day Humidity",
     NumberDeviceClass.HUMIDITY, "%", 0, 100, 1),
    ("target_humi_night", ["target", "humi"], "targetNight", "Night Humidity",
     NumberDeviceClass.HUMIDITY, "%", 0, 100, 1),
    ("target_humi_deadband", ["target", "humi"], "deadband", "Humidity Deadband",
     None, "%", 0, 20, 1),
    ("target_co2_day", ["target", "co2"], "targetDay", "Day CO2",
     NumberDeviceClass.CO2, "ppm", 0, 5000, 10),
    ("target_co2_night", ["target", "co2"], "targetNight", "Night CO2",
     NumberDeviceClass.CO2, "ppm", 0, 5000, 10),
    ("target_co2_deadband", ["target", "co2"], "deadband", "CO2 Deadband",
     None, "ppm", 0, 1000, 10),
)

# Environmental/Timer/Cycle modes use `maxSpeed` as the run speed (not
# `mLevel`, which is the Manual speed). `minSpeed` is presence-encoded:
# dropping it disables it, so 0 in the UI means "drop".
# On the blower `minSpeed` is the app's Minimum Speed: a floor obeyed with a
# fixed run speed and with Auto speed (= `maxSpeed` absent, see
# AUTO_SPEED_ACTUATORS). Setting Run Speed while Auto is on writes `maxSpeed`,
# i.e. switches back to a fixed speed — the same as picking a speed in the app.
ACTUATOR_SPEED_NUMBERS = {
    "fan": (
        ("run_speed", "maxSpeed", "Run Speed", 1, 10, 1, False),
        ("standby_speed", "minSpeed", "Standby Speed", 0, 10, 1, True),
    ),
    "blower": (
        ("run_speed", "maxSpeed", "Run Speed", 25, 100, 1, False),
        # unique_id suffix kept as "standby_speed" so existing entities and
        # their history survive the rename.
        ("standby_speed", "minSpeed", "Minimum Speed", 0, 100, 1, True),
    ),
}

# Cycle mode settings (`device.<actuator>.cycleTime`): run for `openDur`, pause
# for `closeDur` (both in seconds, shown in minutes), `times` cycles a day, on
# the days of `weekmask` (127 = every day; kept as an attribute, not edited).
# Seen on a CB43 (firmware 4.4): blower 600/1200 s x 48, clip fan 1800/1800 s
# x 24 — both exactly 24 h, so the app may derive `times` from the durations.
CYCLE_NUMBERS = (
    # suffix, field, label, unit, min, max, step, seconds per unit
    ("cycle_on", "openDur", "Cycle On Time", UnitOfTime.MINUTES, 1, 1440, 1, 60),
    ("cycle_off", "closeDur", "Cycle Off Time", UnitOfTime.MINUTES, 1, 1440, 1, 60),
    ("cycle_repeats", "times", "Cycle Repeats", None, 1, 1440, 1, 1),
)

# Tuning of the climate entity's "Smart (HA PID)" preset (smart.py). Units:
# Kp = % blower speed per unit of error (%RH or °C), Ki = the same per second,
# Kd = % per (unit/s). Values survive restarts (RestoreNumber).
SMART_GAIN_RANGES = {
    "kp": (0.0, 100.0, 0.5),
    "ki": (0.0, 1.0, 0.001),
    "kd": (0.0, 1000.0, 1.0),
}


# Temperature used for the RH* conversion (smart.TempSplit): slow part in full,
# fast part (heater pulses) weighted. suffix, label, default, min, max, step, unit
SMART_COMPENSATION_NUMBERS = (
    ("comp_gain", "Smart RH* Fast Temperature Weight", COMP_GAIN, 0.0, 1.0, 0.05, None),
    ("comp_tau", "Smart RH* Temperature Time Constant", COMP_TAU, 0, 1800, 30,
     UnitOfTime.SECONDS),
)


async def async_setup_entry(
    hass: HomeAssistant, entry: ConfigEntry, async_add_entities: AddEntitiesCallback
) -> None:
    """Set up Mars Pro target setpoints."""
    state = hass.data[DOMAIN][entry.entry_id]
    entities = []

    for dev in state["devices"]:
        ptype = dev["productType"]
        if ptype not in (DEVICE_IHUB10, DEVICE_CB43):
            continue
        for spec in TARGET_NUMBERS:
            entities.append(MarsProTargetNumber(state, dev, *spec))
        # climate_config also lists the targets, but those are the entities
        # just above (and the deadband unique_ids would collide): only its
        # alarm bands are added here.
        for key, spec in CONFIG_NUMBERS.items():
            if key[0] == "alarm":
                entities.append(MarsProAlarmNumber(state, dev, key, spec))

        actuators = ACTUATORS_IHUB10 if ptype == DEVICE_IHUB10 else ACTUATORS_CB43
        for actuator, specs in ACTUATOR_SPEED_NUMBERS.items():
            if actuator not in actuators:
                continue
            label = actuators[actuator][1]
            for suffix, field, what, minimum, maximum, step, drop_zero in specs:
                entities.append(MarsProActuatorNumber(
                    state, dev, actuator, label, suffix, field, what,
                    minimum, maximum, step, drop_zero,
                ))

        if "light" in actuators:
            entities.append(MarsProLightTimerBrightness(state, dev))

        if dev["serial"] in state.get("smart", {}):
            for kind, kind_label in (("humi", "Humidity"), ("temp", "Temperature")):
                for gain, (minimum, maximum, step) in SMART_GAIN_RANGES.items():
                    entities.append(MarsProSmartGain(state, dev, kind, kind_label, gain,
                                                     minimum, maximum, step))
            entities.append(MarsProSmartCap(state, dev))
            for spec in SMART_COMPENSATION_NUMBERS:
                entities.append(MarsProSmartCompensation(state, dev, *spec))

        for actuator in ENV_MODE_ACTUATORS:
            if actuator not in actuators:
                continue
            label = actuators[actuator][1]
            for spec in CYCLE_NUMBERS:
                entities.append(MarsProCycleNumber(state, dev, actuator, label, *spec))

    async_add_entities(entities)


class MarsProTargetNumber(MarsProEntity, NumberEntity):
    """One day/night climate setpoint of the controller."""

    _attr_mode = NumberMode.BOX
    _attr_has_entity_name = False

    def __init__(self, state: dict, device_info: dict, key_suffix: str,
                 key_path: list, field: str, label: str, device_class,
                 unit: str, minimum: float, maximum: float, step: float):
        self._state = state
        self._serial = device_info["serial"]
        self._model = device_info["model"]
        self._key_path = key_path
        self._field = field
        self._attr_unique_id = f"marspro_{self._serial}_{key_suffix}"
        self._attr_name = f"{device_info['name']} {label}"
        self._attr_native_min_value = minimum
        self._attr_native_max_value = maximum
        self._attr_native_step = step
        self._attr_native_unit_of_measurement = unit
        if device_class is not None:
            self._attr_device_class = device_class
        self._attr_icon = TARGET_ICONS.get(device_class, "mdi:tune-variant")
        self._attr_device_info = DeviceInfo(
            identifiers={(DOMAIN, self._serial)},
            name=device_info["name"],
            model=device_info["productType"],
            manufacturer="Mars Hydro",
        )

    @property
    def native_value(self):
        block = cached_block(self._state, self._serial, self._key_path)
        if block is None:
            return None
        value = block.get(self._field)
        if value is None:
            return None
        try:
            return int(value)
        except (TypeError, ValueError):
            return None

    @property
    def available(self):
        return self._serial in self._state["live_data"]

    async def async_set_native_value(self, value: float) -> None:
        self._check_sent(await async_set_config_field(
            self.hass, self._state, self._serial, self._model,
            self._key_path,
            {self._field: int(round(value))},
            require_current=True,
        ))


class MarsProActuatorNumber(MarsProEntity, NumberEntity):
    """Run/standby speed stored in an actuator's config block (`maxSpeed`)."""

    _attr_mode = NumberMode.BOX
    _attr_icon = "mdi:fan"
    _attr_native_unit_of_measurement = None

    def __init__(self, state: dict, device_info: dict, actuator: str,
                 actuator_label: str, suffix: str, field: str, label: str,
                 minimum: float, maximum: float, step: float, drop_zero: bool):
        self._state = state
        self._serial = device_info["serial"]
        self._model = device_info["model"]
        self._actuator = actuator
        self._field = field
        self._drop_zero = drop_zero
        self._attr_unique_id = (
            f"marspro_{self._serial}_{actuator}_{suffix}_number"
        )
        self._attr_name = f"{device_info['name']} {actuator_label} {label}"
        self._attr_native_min_value = minimum
        self._attr_native_max_value = maximum
        self._attr_native_step = step
        self._attr_device_info = DeviceInfo(
            identifiers={(DOMAIN, self._serial)},
            name=device_info["name"],
            model=device_info["productType"],
            manufacturer="Mars Hydro",
        )

    def _block(self) -> dict | None:
        return cached_block(self._state, self._serial, ["device", self._actuator])

    @property
    def native_value(self):
        block = self._block()
        if block is None:
            return None
        value = block.get(self._field)
        if value is None:
            # Both fields are presence-encoded (CB43 firmware 4.4 blower):
            # an absent minSpeed means "no minimum", which the UI writes as 0,
            # so it reads back as 0. An absent maxSpeed means Auto speed: there
            # is no fixed run speed to show, hence unknown.
            return 0 if self._drop_zero else None
        try:
            return int(value)
        except (TypeError, ValueError):
            return None

    @property
    def available(self):
        # Only meaningful in an automatic mode: in Manual the controller runs
        # at the fan entity's own speed and ignores this setting.
        return (self._serial in self._state["live_data"]
                and not in_manual_mode(self._block_for_mode()))

    def _block_for_mode(self) -> dict | None:
        return cached_block(self._state, self._serial, ["device", self._actuator])

    async def async_set_native_value(self, value: float) -> None:
        value = int(round(value))
        if self._drop_zero and value <= 0:
            changes, drop = {}, (self._field,)
        else:
            changes, drop = {self._field: value}, ()
        self._check_sent(await async_set_config_field(
            self.hass, self._state, self._serial, self._model,
            ["device", self._actuator],
            changes,
            drop=drop,
            require_current=True,
        ))


class MarsProCycleNumber(MarsProEntity, NumberEntity):
    """One Cycle-mode setting of a fan (`cycleTime.openDur/closeDur/times`).

    Written through the actuator block (`["device", <actuator>]`) with the
    whole `cycleTime` mapping, so its other fields — and the actuator's mode,
    speeds and schedules — are preserved. The settings only take effect while
    the actuator's mode is Cycle.
    """

    _attr_mode = NumberMode.BOX

    def __init__(self, state: dict, device_info: dict, actuator: str,
                 actuator_label: str, suffix: str, field: str, label: str,
                 unit, minimum: float, maximum: float, step: float, scale: int):
        self._state = state
        self._serial = device_info["serial"]
        self._model = device_info["model"]
        self._actuator = actuator
        self._field = field
        self._scale = scale
        self._attr_unique_id = f"marspro_{self._serial}_{actuator}_{suffix}_number"
        self._attr_name = f"{device_info['name']} {actuator_label} {label}"
        self._attr_native_unit_of_measurement = unit
        if unit is not None:
            self._attr_device_class = NumberDeviceClass.DURATION
        self._attr_icon = "mdi:repeat" if field == "times" else "mdi:timer-outline"
        self._attr_native_min_value = minimum
        self._attr_native_max_value = maximum
        self._attr_native_step = step
        self._attr_device_info = DeviceInfo(
            identifiers={(DOMAIN, self._serial)},
            name=device_info["name"],
            model=device_info["productType"],
            manufacturer="Mars Hydro",
        )

    def _cycle(self) -> dict | None:
        block = cached_block(self._state, self._serial, ["device", self._actuator])
        if block is None:
            return None
        cycle = block.get("cycleTime")
        return cycle if isinstance(cycle, dict) else None

    @property
    def native_value(self):
        cycle = self._cycle()
        if cycle is None or cycle.get(self._field) is None:
            return None
        try:
            value = float(cycle[self._field]) / self._scale
        except (TypeError, ValueError):
            return None
        return int(value) if value.is_integer() else round(value, 1)

    @property
    def extra_state_attributes(self) -> dict | None:
        cycle = self._cycle()
        if cycle is None:
            return None
        weekmask = cycle.get("weekmask")
        return {"weekmask": weekmask, "every_day": weekmask == 127}

    @property
    def available(self):
        return self._serial in self._state["live_data"]

    async def async_set_native_value(self, value: float) -> None:
        self._check_sent(await async_set_config_field(
            self.hass, self._state, self._serial, self._model,
            ["device", self._actuator],
            {self._field: int(round(value * self._scale))},
            require_current=True,
            sub_key="cycleTime",
        ))


class MarsProSmartGain(MarsProEntity, RestoreNumber):
    """One gain (Kp/Ki/Kd) of one Smart loop (humidity or temperature)."""

    _attr_mode = NumberMode.BOX
    _attr_entity_category = EntityCategory.CONFIG
    _attr_icon = "mdi:tune"

    def __init__(self, state: dict, device_info: dict, kind: str, kind_label: str,
                 gain: str, minimum: float, maximum: float, step: float):
        self._state = state
        self._serial = device_info["serial"]
        self._kind = kind
        self._gain = gain
        self._default = DEFAULT_GAINS[kind][gain]
        self._value = self._default
        self._attr_unique_id = f"marspro_{self._serial}_smart_{kind}_{gain}"
        self._attr_name = f"{device_info['name']} Smart {kind_label} {gain.capitalize()}"
        self._attr_native_min_value = minimum
        self._attr_native_max_value = maximum
        self._attr_native_step = step
        self._attr_device_info = DeviceInfo(
            identifiers={(DOMAIN, self._serial)},
            name=device_info["name"],
            model=device_info["productType"],
            manufacturer="Mars Hydro",
        )

    def _apply(self) -> None:
        controller = self._state["smart"].get(self._serial)
        if controller is not None:
            controller.set_gain(self._kind, self._gain, self._value)

    async def async_added_to_hass(self) -> None:
        await super().async_added_to_hass()
        last = await self.async_get_last_number_data()
        if last is not None and last.native_value is not None:
            self._value = float(last.native_value)
        self._apply()

    @property
    def native_value(self):
        return self._value

    @property
    def available(self):
        return True  # a setting of Home Assistant, not of the device

    async def async_set_native_value(self, value: float) -> None:
        self._value = float(value)
        self._apply()
        self.async_write_ha_state()


class MarsProSmartCap(MarsProEntity, RestoreNumber):
    """Highest blower speed Smart may use for a target it cannot reach.

    When a loop has been pinned at 100 % with its error still positive for
    10 minutes, its target is flagged unreachable (e.g. 47 %RH at night when
    the room air itself is wetter) and its output is limited to this value:
    more air past that point only cools the tent and burns heater energy.
    100 = no cap.
    """

    _attr_mode = NumberMode.BOX
    _attr_entity_category = EntityCategory.CONFIG
    _attr_icon = "mdi:speedometer-slow"
    _attr_native_min_value = 25
    _attr_native_max_value = 100
    _attr_native_step = 5
    _attr_native_unit_of_measurement = "%"

    def __init__(self, state: dict, device_info: dict):
        self._state = state
        self._serial = device_info["serial"]
        self._value = UNREACHABLE_CAP
        self._attr_unique_id = f"marspro_{self._serial}_smart_unreachable_cap"
        self._attr_name = f"{device_info['name']} Smart Unreachable Cap"
        self._attr_device_info = DeviceInfo(
            identifiers={(DOMAIN, self._serial)},
            name=device_info["name"],
            model=device_info["productType"],
            manufacturer="Mars Hydro",
        )

    def _apply(self) -> None:
        controller = self._state["smart"].get(self._serial)
        if controller is not None:
            controller.set_unreachable_cap(self._value)

    async def async_added_to_hass(self) -> None:
        await super().async_added_to_hass()
        last = await self.async_get_last_number_data()
        if last is not None and last.native_value is not None:
            self._value = float(last.native_value)
        self._apply()

    @property
    def native_value(self):
        return self._value

    @property
    def available(self):
        return True

    async def async_set_native_value(self, value: float) -> None:
        self._value = float(value)
        self._apply()
        self.async_write_ha_state()


class MarsProLightTimerBrightness(MarsProEntity, NumberEntity):
    """Lamp brightness during its Timer schedule (`timePeriod[0].brightness`).

    This is what the lamp runs at in Timer mode — the light entity's slider
    sets the Manual level instead. Other fields and periods stay untouched.
    """

    _attr_mode = NumberMode.SLIDER
    _attr_icon = "mdi:brightness-6"
    _attr_native_min_value = 0
    _attr_native_max_value = 100
    _attr_native_step = 1
    _attr_native_unit_of_measurement = "%"

    def __init__(self, state: dict, device_info: dict):
        self._state = state
        self._serial = device_info["serial"]
        self._model = device_info["model"]
        self._attr_unique_id = f"marspro_{self._serial}_light_timer_brightness"
        self._attr_name = f"{device_info['name']} Light Timer Brightness"
        self._attr_device_info = DeviceInfo(
            identifiers={(DOMAIN, self._serial)},
            name=device_info["name"],
            model=device_info["productType"],
            manufacturer="Mars Hydro",
        )

    @property
    def native_value(self):
        period = time_period(cached_block(self._state, self._serial, ["device", "light"]))
        if not period or period.get("brightness") is None:
            return None
        try:
            return int(period["brightness"])
        except (TypeError, ValueError):
            return None

    @property
    def available(self):
        return self._serial in self._state["live_data"]

    async def async_set_native_value(self, value: float) -> None:
        level = int(round(value))
        self._check_sent(await async_set_config_field(
            self.hass, self._state, self._serial, self._model, ["device", "light"],
            transform=lambda block: with_time_period(block, 0, brightness=level),
            require_current=True,
        ))


class MarsProSmartCompensation(MarsProEntity, RestoreNumber):
    """How RH* is computed: weight of fast temperature swings, and what counts
    as fast (smart.TempSplit). 1 / 0 s = the raw temperature."""

    _attr_mode = NumberMode.BOX
    _attr_entity_category = EntityCategory.CONFIG
    _attr_icon = "mdi:thermometer-water"

    def __init__(self, state: dict, device_info: dict, suffix: str, label: str,
                 default: float, minimum: float, maximum: float, step: float, unit):
        self._state = state
        self._serial = device_info["serial"]
        self._suffix = suffix
        self._value = default
        self._attr_unique_id = f"marspro_{self._serial}_smart_{suffix}"
        self._attr_name = f"{device_info['name']} {label}"
        self._attr_native_min_value = minimum
        self._attr_native_max_value = maximum
        self._attr_native_step = step
        self._attr_native_unit_of_measurement = unit
        self._attr_device_info = DeviceInfo(
            identifiers={(DOMAIN, self._serial)},
            name=device_info["name"],
            model=device_info["productType"],
            manufacturer="Mars Hydro",
        )

    def _apply(self) -> None:
        controller = self._state["smart"].get(self._serial)
        if controller is None:
            return
        if self._suffix == "comp_gain":
            controller.set_compensation(gain=self._value)
        else:
            controller.set_compensation(tau=self._value)

    async def async_added_to_hass(self) -> None:
        await super().async_added_to_hass()
        last = await self.async_get_last_number_data()
        if last is not None and last.native_value is not None:
            self._value = float(last.native_value)
        self._apply()

    @property
    def native_value(self):
        return self._value

    @property
    def available(self):
        return True

    async def async_set_native_value(self, value: float) -> None:
        self._value = float(value)
        self._apply()
        self.async_write_ha_state()


class MarsProAlarmNumber(MarsProEntity, NumberEntity):
    """One bound of an alarm band (``configFile.alarm.<block>.<vmin|vmax>``).

    Editable only where writing has been validated (WRITABLE_TYPES); elsewhere
    it is a read-only diagnostic.
    """

    _attr_mode = NumberMode.BOX

    def __init__(self, state: dict, device_info: dict, key: tuple, spec: tuple):
        name, unit, vmin, vmax, step = spec
        self._state = state
        self._serial = device_info["serial"]
        self._model = device_info["model"]
        self._writable = device_info["productType"] in WRITABLE_TYPES
        self._section, self._block, self._field = key
        self._attr_unique_id = f"marspro_{self._serial}_{self._section}_{self._block}_{self._field}"
        self._attr_name = f"{device_info['name']} {name}"
        self._attr_native_unit_of_measurement = unit
        self._attr_native_min_value = vmin
        self._attr_native_max_value = vmax
        self._attr_native_step = step
        self._attr_entity_category = (
            EntityCategory.CONFIG if self._writable else EntityCategory.DIAGNOSTIC)
        self._attr_device_info = DeviceInfo(
            identifiers={(DOMAIN, self._serial)},
            name=device_info["name"],
            model=device_info["productType"],
            manufacturer="Mars Hydro",
        )

    @property
    def native_value(self):
        return config_value(self._state, self._serial, self._section, self._block, self._field)

    @property
    def native_min_value(self) -> float:
        # Never clamp a value the device itself reports.
        value = self.native_value
        vmin = self._attr_native_min_value
        return min(vmin, value) if isinstance(value, (int, float)) else vmin

    @property
    def native_max_value(self) -> float:
        value = self.native_value
        vmax = self._attr_native_max_value
        return max(vmax, value) if isinstance(value, (int, float)) else vmax

    @property
    def available(self):
        return self.native_value is not None

    async def async_set_native_value(self, value: float) -> None:
        if not self._writable:
            raise HomeAssistantError(
                f"Writing {self._section}.{self._block}.{self._field} is only "
                f"validated on {', '.join(WRITABLE_TYPES)} so far (read-only here)."
            )
        # Whole numbers stay integers on the wire, as the vendor app sends them.
        if float(self._attr_native_step).is_integer():
            value = int(round(value))
        else:
            value = round(value, 2)
        self._check_sent(await async_set_config_field(
            self.hass, self._state, self._serial, self._model,
            [self._section, self._block], {self._field: value}, strict=True,
        ))
