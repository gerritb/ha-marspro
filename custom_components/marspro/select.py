"""Select platform for Mars Pro integration."""
import logging
from homeassistant.components.select import SelectEntity
from homeassistant.config_entries import ConfigEntry
from homeassistant.core import HomeAssistant
from homeassistant.helpers.entity_platform import AddEntitiesCallback
from homeassistant.helpers.entity import DeviceInfo
from .const import (
    DOMAIN,
    ACTUATORS_IHUB10,
    ACTUATORS_CB43,
    DEVICE_IHUB10,
    DEVICE_CB43,
    ENV_MODE_ACTUATORS,
    FAN_ANGLE_OFF,
    FAN_ANGLE_OPTIONS,
    FAN_ANGLE_TO_SHAKE,
    FAN_MODE_OPTIONS,
    FAN_MODE_TO_VALUE,
    FAN_SHAKE_TO_ANGLE,
    FAN_VALUE_TO_MODE,
    MODE_MANUAL,
    SOCKET_MODE_ACTUATORS,
    SOCKET_MODE_OPTIONS,
    SOCKET_MODE_TO_VALUE,
    SOCKET_VALUE_TO_MODE,
)
from .actuators import async_set_config_field, cached_block
from .entity import MarsProEntity

_LOGGER = logging.getLogger(__name__)


async def async_setup_entry(
    hass: HomeAssistant, entry: ConfigEntry, async_add_entities: AddEntitiesCallback
) -> None:
    """Set up Mars Pro selects."""
    state = hass.data[DOMAIN][entry.entry_id]
    entities = []

    for dev in state["devices"]:
        ptype = dev["productType"]
        if ptype not in (DEVICE_IHUB10, DEVICE_CB43):
            continue
        actuators = ACTUATORS_IHUB10 if ptype == DEVICE_IHUB10 else ACTUATORS_CB43
        # Only the oscillating clip fan has an oscillation angle; the inline
        # blower shares the `fan` domain but has no `shakeLevel`.
        if "fan" in actuators and actuators["fan"][0] == "fan":
            entities.append(MarsProFanAngleSelect(state, dev))

        for act_name, (domain, label) in actuators.items():
            if act_name in ENV_MODE_ACTUATORS:
                entities.append(MarsProModeSelect(
                    state, dev, act_name, label,
                    FAN_MODE_OPTIONS, FAN_MODE_TO_VALUE, FAN_VALUE_TO_MODE,
                ))
            elif act_name in SOCKET_MODE_ACTUATORS:
                entities.append(MarsProModeSelect(
                    state, dev, act_name, label,
                    SOCKET_MODE_OPTIONS, SOCKET_MODE_TO_VALUE, SOCKET_VALUE_TO_MODE,
                ))

    async_add_entities(entities)


class MarsProFanAngleSelect(MarsProEntity, SelectEntity):
    """Oscillation angle of the clip fan: Off / 45° / 90°.

    The angle is a config field (`device.fan.shakeLevel`), not part of the live
    `getDevSta` frame, and "off" is encoded by the field's *absence*. The
    matching fan entity can start/stop oscillation with one tap; this entity
    selects which sweep that means.
    """

    _attr_options = list(FAN_ANGLE_OPTIONS)
    _attr_icon = "mdi:rotate-3d-variant"

    def __init__(self, state: dict, device_info: dict):
        self._state = state
        self._serial = device_info["serial"]
        self._model = device_info["model"]
        self._attr_unique_id = f"marspro_{self._serial}_fan_oscillation_select"
        self._attr_name = f"{device_info['name']} Oscillation Angle"
        self._attr_device_info = DeviceInfo(
            identifiers={(DOMAIN, self._serial)},
            name=device_info["name"],
            model=device_info["productType"],
            manufacturer="Mars Hydro",
        )

    def _fan_config(self) -> dict | None:
        return cached_block(self._state, self._serial, ["device", "fan"])

    @property
    def current_option(self) -> str | None:
        config = self._fan_config()
        if config is None:
            return None
        return FAN_SHAKE_TO_ANGLE.get(config.get("shakeLevel"), FAN_ANGLE_OFF)

    @property
    def available(self):
        return self._serial in self._state["live_data"]

    async def async_select_option(self, option: str) -> None:
        if option == FAN_ANGLE_OFF:
            changes, drop = {}, ("shakeLevel",)
        else:
            changes, drop = {"shakeLevel": FAN_ANGLE_TO_SHAKE[option]}, ()
        self._check_sent(await async_set_config_field(
            self.hass, self._state, self._serial, self._model,
            ["device", "fan"],
            changes,
            drop=drop,
            require_current=True,
        ))


class MarsProModeSelect(MarsProEntity, SelectEntity):
    """Operating mode of an actuator.

    Environmental modes make the device regulate itself to the day/night
    targets (`configFile.target`): the inline fan and clip fan can use temp,
    humidity or both, with either a priority; the humidifier and dehumidifier
    have a single Environmental mode (modeType 4). Manual = no `modeType` field
    at all, which is why it is dropped rather than written as 0.
    """

    _attr_icon = "mdi:tune-variant"

    def __init__(self, state: dict, device_info: dict, actuator: str, label: str,
                 options, to_value: dict, from_value: dict):
        self._state = state
        self._serial = device_info["serial"]
        self._model = device_info["model"]
        self._actuator = actuator
        self._to_value = to_value
        self._from_value = from_value
        self._attr_options = list(options)
        self._attr_unique_id = f"marspro_{self._serial}_{actuator}_mode_select"
        self._attr_name = f"{device_info['name']} {label} Mode"
        self._attr_device_info = DeviceInfo(
            identifiers={(DOMAIN, self._serial)},
            name=device_info["name"],
            model=device_info["productType"],
            manufacturer="Mars Hydro",
        )

    @property
    def current_option(self) -> str | None:
        block = cached_block(self._state, self._serial, ["device", self._actuator])
        if block is None:
            return None
        return self._from_value.get(block.get("modeType"), MODE_MANUAL)

    @property
    def available(self):
        return self._serial in self._state["live_data"]

    async def async_select_option(self, option: str) -> None:
        if option == MODE_MANUAL:
            changes, drop = {}, ("modeType",)
        else:
            changes, drop = {"modeType": self._to_value[option]}, ()
        self._check_sent(await async_set_config_field(
            self.hass, self._state, self._serial, self._model,
            ["device", self._actuator],
            changes,
            drop=drop,
            require_current=True,
        ))
