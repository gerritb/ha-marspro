"""Sensor platform for Mars Pro integration."""
import logging
from homeassistant.components.sensor import SensorEntity, SensorDeviceClass, SensorStateClass
from homeassistant.config_entries import ConfigEntry
from homeassistant.core import HomeAssistant
from homeassistant.helpers.entity_platform import AddEntitiesCallback
from homeassistant.helpers.entity import DeviceInfo
from .const import ACTUATORS_CB43, ACTUATORS_IHUB10, RUNNING_SENSOR_ACTUATORS, DOMAIN, MAX_PLAUSIBLE_A_RAW, SENSOR_FIELDS, SENSOR_CB43_EXTRA, SENSOR_NAMES, DEVICE_IHUB10, DEVICE_CB43
from .entity import MarsProEntity
from .actuators import cached_block
from .daywindow import device_timezone, next_occurrence
from homeassistant.util import dt as dt_util

_LOGGER = logging.getLogger(__name__)

async def async_setup_entry(
    hass: HomeAssistant, entry: ConfigEntry, async_add_entities: AddEntitiesCallback
) -> None:
    """Set up Mars Pro sensors."""
    state = hass.data[DOMAIN][entry.entry_id]
    entities = []

    for dev in state["devices"]:
        serial = dev["serial"]
        ptype = dev["productType"]
        # Only controllers (iHub, CB43) have sensors. Lights have none.
        if ptype not in (DEVICE_IHUB10, DEVICE_CB43):
            continue
        # Common sensors (sensor block)
        for field, (dev_class, unit, _) in SENSOR_FIELDS.get("sensor", {}).items():
            entities.append(MarsProSensor(state, serial, dev, "sensor", field, dev_class, unit))

        # Outlet sensors (power)
        for field, (dev_class, unit, _) in SENSOR_FIELDS.get("outlet", {}).items():
            entities.append(MarsProSensor(state, serial, dev, "outlet", field, dev_class, unit))

        # Extra sensors: PPFD and the soil probes. Both controllers report them,
        # and only when the probes are actually wired — an iHub Pro exposing
        # them used to get no entity at all. Without the probes the fields are
        # simply absent and the entities stay unknown.
        for field, (dev_class, unit, _) in SENSOR_CB43_EXTRA.items():
            entities.append(MarsProSensor(state, serial, dev, "sensor", field, dev_class, unit))

        # When the day and night targets next take over, as timestamps an
        # automation can trigger on (`trigger: time`, `at: sensor....`).
        entities.append(MarsProDayWindowSensor(
            state, dev, "startTime", "Day Start", "mdi:weather-sunset-up"))
        entities.append(MarsProDayWindowSensor(
            state, dev, "endTime", "Night Start", "mdi:weather-sunset-down"))

        if dev["serial"] in state.get("smart", {}):
            entities.append(MarsProSmartDemandSensor(state, dev))

        # The speed each fan actually runs at right now, as a graphable sensor
        # (the same value is only an attribute elsewhere).
        actuators = ACTUATORS_IHUB10 if ptype == DEVICE_IHUB10 else ACTUATORS_CB43
        for actuator in RUNNING_SENSOR_ACTUATORS:
            if actuator in actuators:
                entities.append(MarsProSpeedSensor(state, dev, actuator, actuators[actuator][1]))

    async_add_entities(entities)


class MarsProSensor(MarsProEntity, SensorEntity):
    """Sensor for Mars Pro device data."""

    def __init__(self, state: dict, serial: str, device_info: dict, block: str, field: str, dev_class, unit):
        self._state = state
        self._serial = serial
        self._block = block
        self._field = field
        self._attr_unique_id = f"marspro_{serial}_{SENSOR_NAMES.get(field, field).lower().replace(' ', '_')}"
        self._attr_name = f"{device_info['name']} {SENSOR_NAMES.get(field, field)}"
        self._attr_native_unit_of_measurement = unit
        if dev_class:
            self._attr_device_class = dev_class
        if field == "energy":
            self._attr_state_class = SensorStateClass.TOTAL_INCREASING
        else:
            self._attr_state_class = SensorStateClass.MEASUREMENT
        self._attr_device_info = DeviceInfo(
            identifiers={(DOMAIN, serial)},
            name=device_info["name"],
            model=device_info["productType"],
            manufacturer="Mars Hydro",
        )

    @property
    def native_value(self):
        data = self._state["live_data"].get(self._serial, {})
        devsta = data.get("getDevSta", {}).get("data", {})
        block_data = devsta.get(self._block, {})
        val = block_data.get(self._field)
        if val is not None and self._field == "energy":
            return round(val / 1000.0, 3)  # Wh → kWh
        if val is not None and self._field == "aRms":
            # Reported in centiamps, not amps: 105 means 1.05 A. Taking it as
            # amps gives an impossible reading (105 A × 236 V = 24 kW on a
            # socket). See MAX_PLAUSIBLE_A_RAW in const.py for the derivation
            # and for why an implausible frame is dropped rather than shown.
            if val > MAX_PLAUSIBLE_A_RAW:
                return None
            return round(val / 100.0, 2)
        return val

    @property
    def available(self):
        return self._serial in self._state["live_data"]


class MarsProDayWindowSensor(MarsProEntity, SensorEntity):
    """Next moment the controller switches to its day (or night) targets.

    Reads `configFile.target.dayTime` (seconds after the controller's local
    midnight). The controller's own timezone, from the account's device list,
    is used when it is known, so the timestamp stays right even if Home
    Assistant runs in another zone. The edit side is the `time` entity of the
    same name; this one exists to be triggered on.
    """

    _attr_device_class = SensorDeviceClass.TIMESTAMP

    def __init__(self, state: dict, device_info: dict, field: str, label: str,
                 icon: str):
        self._state = state
        self._serial = device_info["serial"]
        self._field = field
        self._timezone = None
        if tz_name := device_timezone(device_info):
            self._timezone = dt_util.get_time_zone(tz_name)
        self._attr_unique_id = f"marspro_{self._serial}_daywindow_{field}_timestamp"
        self._attr_name = f"{device_info['name']} Next {label}"
        self._attr_icon = icon
        self._attr_device_info = DeviceInfo(
            identifiers={(DOMAIN, self._serial)},
            name=device_info["name"],
            model=device_info["productType"],
            manufacturer="Mars Hydro",
        )

    @property
    def native_value(self):
        block = cached_block(self._state, self._serial, ["target", "dayTime"])
        if block is None:
            return None
        now = dt_util.now(self._timezone) if self._timezone else dt_util.now()
        return next_occurrence(block.get(self._field), now)

    @property
    def available(self):
        return self._serial in self._state["live_data"]


class MarsProSpeedSensor(MarsProEntity, SensorEntity):
    """Live speed of a fan (`getDevSta.<actuator>.level`).

    The inline blower reports percent (25-100); the clip fan a gear (1-10).
    Whatever drives it — Manual, the two-point humidity control, Auto speed —
    this is what the controller commands right now.
    """

    _attr_state_class = SensorStateClass.MEASUREMENT
    _attr_icon = "mdi:fan"

    def __init__(self, state: dict, device_info: dict, actuator: str, label: str):
        self._state = state
        self._serial = device_info["serial"]
        self._actuator = actuator
        self._attr_unique_id = f"marspro_{self._serial}_{actuator}_speed"
        self._attr_name = f"{device_info['name']} {label} Speed"
        self._attr_native_unit_of_measurement = "%" if actuator == "blower" else None
        self._attr_device_info = DeviceInfo(
            identifiers={(DOMAIN, self._serial)},
            name=device_info["name"],
            model=device_info["productType"],
            manufacturer="Mars Hydro",
        )

    @property
    def native_value(self):
        data = self._state["live_data"].get(self._serial, {})
        block = ((data.get("getDevSta", {}) or {}).get("data") or {}).get(self._actuator)
        if not isinstance(block, dict):
            return None
        if not block.get("on"):
            return 0
        try:
            return int(block.get("level") or 0)
        except (TypeError, ValueError):
            return None

    @property
    def available(self):
        return self._serial in self._state["live_data"]


class MarsProSmartDemandSensor(MarsProEntity, SensorEntity):
    """What the Smart (HA PID) preset asks of the blower, with the PID terms.

    Unknown while Smart is off. Graph it next to the blower speed and the
    humidity to tune the gains.
    """

    _attr_state_class = SensorStateClass.MEASUREMENT
    _attr_native_unit_of_measurement = "%"
    _attr_icon = "mdi:chart-bell-curve"

    def __init__(self, state: dict, device_info: dict):
        self._state = state
        self._serial = device_info["serial"]
        self._attr_unique_id = f"marspro_{self._serial}_smart_demand"
        self._attr_name = f"{device_info['name']} Smart Demand"
        self._attr_device_info = DeviceInfo(
            identifiers={(DOMAIN, self._serial)},
            name=device_info["name"],
            model=device_info["productType"],
            manufacturer="Mars Hydro",
        )

    def _status(self) -> dict | None:
        return self._state.get("smart_status", {}).get(self._serial)

    @property
    def native_value(self):
        status = self._status()
        return status.get("demand") if status else None

    @property
    def extra_state_attributes(self):
        status = self._status()
        if not status:
            return None
        flat = {"sent": status.get("sent"), "leader": status.get("leader"),
                "reason": status.get("reason")}
        for kind in ("humi", "temp"):
            for key, value in (status.get(kind) or {}).items():
                flat[f"{kind}_{key}"] = value
        return flat

    @property
    def available(self):
        return self._serial in self._state["live_data"]
