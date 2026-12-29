"""Time platform for Mars Pro integration."""
import logging
from datetime import time as dt_time
from homeassistant.components.time import TimeEntity
from homeassistant.config_entries import ConfigEntry
from homeassistant.const import EntityCategory
from homeassistant.core import HomeAssistant
from homeassistant.helpers.entity_platform import AddEntitiesCallback
from homeassistant.helpers.entity import DeviceInfo
from .const import DOMAIN, DEVICE_IHUB10, DEVICE_CB43
from .actuators import async_set_config_field, cached_block, time_period, with_time_period
from .entity import MarsProEntity

_LOGGER = logging.getLogger(__name__)

# The controller stores the day window as seconds since local midnight.
DAY_WINDOW_FIELDS = (
    ("startTime", "Day Start", "mdi:weather-sunset-up"),
    ("endTime", "Day End", "mdi:weather-sunset-down"),
)

# The lamp's Timer schedule (`device.light.timePeriod[0]`) — a separate
# setting from the day window above: the day window picks the day or night
# TARGETS, this one switches the LAMP. By default they move together (switch
# "Light Follows Day Window").
LIGHT_PATH = ["device", "light"]
LIGHT_TIMER_FIELDS = (
    ("startTime", "Light On", "mdi:lightbulb-on-outline"),
    ("endTime", "Light Off", "mdi:lightbulb-off-outline"),
)


def _to_time(seconds) -> dt_time | None:
    try:
        seconds = int(seconds)
    except (TypeError, ValueError):
        return None
    if not 0 <= seconds < 86400:
        return None
    return dt_time(seconds // 3600, (seconds % 3600) // 60, seconds % 60)


def _to_seconds(value: dt_time) -> int:
    return value.hour * 3600 + value.minute * 60 + value.second


async def async_write_light_timer(hass, state: dict, serial: str, model: str,
                                  field: str, seconds: int) -> bool:
    """Set start or end of the lamp's Timer schedule (entry 0), nothing else."""
    return await async_set_config_field(
        hass, state, serial, model, LIGHT_PATH,
        transform=lambda block: with_time_period(block, 0, **{field: seconds}),
        require_current=True,
    )


async def async_setup_entry(
    hass: HomeAssistant, entry: ConfigEntry, async_add_entities: AddEntitiesCallback
) -> None:
    """Set up the day/night window times."""
    state = hass.data[DOMAIN][entry.entry_id]
    entities = []

    for dev in state["devices"]:
        if dev["productType"] not in (DEVICE_IHUB10, DEVICE_CB43):
            continue
        for field, label, icon in DAY_WINDOW_FIELDS:
            entities.append(MarsProDayWindow(state, dev, field, label, icon))
        for field, label, icon in LIGHT_TIMER_FIELDS:
            entities.append(MarsProLightTimer(state, dev, field, label, icon))

    async_add_entities(entities)


class MarsProDayWindow(MarsProEntity, TimeEntity):
    """One edge (start or end) of the controller's day period.

    Outside this window the controller applies the `*Night` temperature,
    humidity and CO2 targets.
    """

    # A setting, not a control: listed under "Configuration" on the device
    # page. Still usable on any dashboard and in automations.
    _attr_entity_category = EntityCategory.CONFIG

    def __init__(self, state: dict, device_info: dict, field: str, label: str,
                 icon: str):
        self._state = state
        self._serial = device_info["serial"]
        self._model = device_info["model"]
        self._field = field
        self._attr_unique_id = f"marspro_{self._serial}_target_daytime_{field}"
        self._attr_name = f"{device_info['name']} {label}"
        self._attr_icon = icon
        self._attr_device_info = DeviceInfo(
            identifiers={(DOMAIN, self._serial)},
            name=device_info["name"],
            model=device_info["productType"],
            manufacturer="Mars Hydro",
        )

    @property
    def native_value(self) -> dt_time | None:
        block = cached_block(self._state, self._serial, ["target", "dayTime"])
        if block is None:
            return None
        seconds = block.get(self._field)
        if seconds is None:
            return None
        try:
            seconds = int(seconds)
        except (TypeError, ValueError):
            return None
        if not 0 <= seconds < 86400:
            return None
        return dt_time(seconds // 3600, (seconds % 3600) // 60, seconds % 60)

    @property
    def available(self):
        return self._serial in self._state["live_data"]

    async def async_set_value(self, value: dt_time) -> None:
        seconds = _to_seconds(value)
        self._check_sent(await async_set_config_field(
            self.hass, self._state, self._serial, self._model,
            ["target", "dayTime"],
            {self._field: seconds},
            require_current=True,
        ))
        # One setting for both: the lamp follows the day window unless the
        # "Light Follows Day Window" switch is off.
        if self._state.get("light_follow", {}).get(self._serial, True):
            self._check_sent(await async_write_light_timer(
                self.hass, self._state, self._serial, self._model, self._field, seconds))


class MarsProLightTimer(MarsProEntity, TimeEntity):
    """Start or end of the lamp's Timer schedule (`device.light.timePeriod[0]`).

    Only used while the light is in Timer mode (the app's schedule). Set it
    directly, or let it follow Day Start/End.
    """

    _attr_entity_category = EntityCategory.CONFIG

    def __init__(self, state: dict, device_info: dict, field: str, label: str, icon: str):
        self._state = state
        self._serial = device_info["serial"]
        self._model = device_info["model"]
        self._field = field
        self._attr_unique_id = f"marspro_{self._serial}_light_timer_{field}"
        self._attr_name = f"{device_info['name']} {label}"
        self._attr_icon = icon
        self._attr_device_info = DeviceInfo(
            identifiers={(DOMAIN, self._serial)},
            name=device_info["name"],
            model=device_info["productType"],
            manufacturer="Mars Hydro",
        )

    @property
    def native_value(self) -> dt_time | None:
        period = time_period(cached_block(self._state, self._serial, LIGHT_PATH))
        return _to_time(period.get(self._field)) if period else None

    @property
    def available(self):
        return self._serial in self._state["live_data"]

    async def async_set_value(self, value: dt_time) -> None:
        self._check_sent(await async_write_light_timer(
            self.hass, self._state, self._serial, self._model, self._field, _to_seconds(value)))
