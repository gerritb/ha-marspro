"""Fan platform for Mars Pro integration."""
import logging
from homeassistant.components.fan import FanEntity, FanEntityFeature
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
    FAN_ANGLE_90,
    FAN_ANGLE_TO_SHAKE,
    FAN_PRESET_NATURAL,
    FAN_PRESET_NORMAL,
    FAN_PRESETS,
)
from .actuators import async_set_config_field, cached_block
from .entity import MarsProEntity

_LOGGER = logging.getLogger(__name__)

async def async_setup_entry(
    hass: HomeAssistant, entry: ConfigEntry, async_add_entities: AddEntitiesCallback
) -> None:
    """Set up Mars Pro fans."""
    state = hass.data[DOMAIN][entry.entry_id]
    entities = []

    for dev in state["devices"]:
        ptype = dev["productType"]
        if ptype not in (DEVICE_IHUB10, DEVICE_CB43):
            continue
        actuators = ACTUATORS_IHUB10 if ptype == DEVICE_IHUB10 else ACTUATORS_CB43
        for act_name, (domain, label) in actuators.items():
            if domain == "fan":
                entities.append(MarsProFan(state, dev, act_name, label))

    async_add_entities(entities)


class MarsProFan(MarsProEntity, FanEntity):
    """Fan (inline blower, oscillating)."""

    # TURN_ON / TURN_OFF are advertised because the service calls are refused
    # by Home Assistant otherwise, even though the methods below exist: a
    # `fan.turn_on` on this entity used to raise "does not support action
    # fan.turn_on" and aborted the calling automation mid-way (any post-outage
    # resync sequence died there, leaving lights and blower unrestored).
    _attr_supported_features = (
        FanEntityFeature.SET_SPEED
        | FanEntityFeature.TURN_ON
        | FanEntityFeature.TURN_OFF
    )

    def __init__(self, state: dict, device_info: dict, actuator: str, label: str):
        self._state = state
        self._serial = device_info["serial"]
        self._model = device_info["model"]
        self._actuator = actuator
        # Only the oscillating clip fan (`fan`) has the natural-wind flag and
        # the 45°/90° shake level. The inline blower is a plain speed fan.
        self._has_options = actuator == "fan"
        if self._has_options:
            self._attr_supported_features |= (
                FanEntityFeature.OSCILLATE | FanEntityFeature.PRESET_MODE
            )
        self._attr_preset_modes = list(FAN_PRESETS) if self._has_options else None
        self._attr_unique_id = f"marspro_{self._serial}_{actuator}_fan"
        self._attr_name = f"{device_info['name']} {label}"
        self._attr_device_info = DeviceInfo(
            identifiers={(DOMAIN, self._serial)},
            name=device_info["name"],
            model=device_info["productType"],
            manufacturer="Mars Hydro",
        )

    def _fan_config(self) -> dict | None:
        """The actuator's cached config block (None until a config read lands)."""
        return cached_block(self._state, self._serial, ["device", self._actuator])

    @property
    def _is_oscillating_fan(self) -> bool:
        """The clip fan reports a 1-10 gear; the blower reports 0-100 %."""
        return self._actuator == "fan"

    def _level_to_percentage(self, level: int) -> int:
        """Convert a live `level` to a Home Assistant percentage.

        The clip fan's `level` is a gear (1-10), not a percentage. Returning it
        raw made gear 1 show as 1 %, which Home Assistant rounds down to speed
        step 0 — i.e. a running fan that reads "off". The blower already
        reports percent, so it is passed through unchanged.
        """
        if self._is_oscillating_fan:
            return max(0, min(100, level * 10))
        return max(0, min(100, level))

    def _percentage_to_level(self, percentage: int) -> int:
        """Convert a Home Assistant percentage to the actuator's own scale."""
        if self._is_oscillating_fan:
            return max(1, min(10, round(percentage / 10)))
        return max(25, min(100, round(percentage)))

    def _natural_wind(self) -> bool | None:
        """Natural-wind flag, or None when the config has not been read yet."""
        if not self._has_options:
            return False
        config = self._fan_config()
        if config is None:
            return None
        return int(config.get("natural", 0) or 0) == 1

    @property
    def is_on(self):
        data = self._state["live_data"].get(self._serial, {})
        devsta = data.get("getDevSta", {}).get("data", {})
        act = devsta.get(self._actuator, {})
        if act.get("on", 0):
            return True
        # In natural-wind mode the fan does not report a usable `on`/`level`
        # anymore (the modulation happens in the motor). The config block keeps
        # the power flag, so trust it until the mode is switched off.
        config = self._fan_config() or {}
        return bool(config.get("mOnOff")) and self._natural_wind() is True

    @property
    def percentage(self):
        data = self._state["live_data"].get(self._serial, {})
        devsta = data.get("getDevSta", {}).get("data", {})
        act = devsta.get(self._actuator, {})
        level = int(act.get("level", 0) or 0)
        if level == 0 and self._natural_wind() is True:
            # Natural wind pins the live level at 0; the set gear lives in the
            # config, and that is the speed the fan returns to when it ends.
            level = int((self._fan_config() or {}).get("mLevel", 0) or 0)
        return self._level_to_percentage(level)

    @property
    def oscillating(self) -> bool | None:
        if not self._has_options:
            return None
        config = self._fan_config()
        if config is None:
            return None
        return config.get("shakeLevel") in (5, 10)

    @property
    def preset_mode(self) -> str | None:
        if not self._has_options:
            return None  # the blower advertises no presets
        natural = self._natural_wind()
        if natural is None:
            return None
        return FAN_PRESET_NATURAL if natural else FAN_PRESET_NORMAL

    @property
    def speed_count(self):
        return 10 if "fan" in self._actuator else 100

    @property
    def available(self):
        return self._serial in self._state["live_data"]

    async def async_turn_on(self, percentage=None, preset_mode=None, **kwargs):
        """Allume l'actionneur et applique la vitesse.

        The signature MUST take ``(percentage, preset_mode)`` **positionally**:
        that is how Home Assistant's ``fan.turn_on`` service calls the entity
        (``components/fan/__init__.py``, ``async_handle_turn_on_service``:
        ``await self.async_turn_on(percentage, preset_mode, **kwargs)``). With
        only ``(percentage=None, **kwargs)`` the call raised a TypeError, i.e.
        HTTP 500 — advertising the feature was not enough to make it usable.

        ``preset_mode`` is applied afterwards for the oscillating fan (its only
        preset is Natural Wind); the blower advertises no preset.
        """
        level = self._percentage_to_level(
            int(percentage) if percentage is not None else 50
        )
        self._check_sent(await async_set_config_field(
            self.hass, self._state, self._serial, self._model,
            ["device", self._actuator],
            {"mOnOff": 1, "mLevel": level},
        ))
        if preset_mode is not None and self._has_options:
            await self.async_set_preset_mode(preset_mode)

    async def async_turn_off(self, **kwargs):
        self._check_sent(await async_set_config_field(
            self.hass, self._state, self._serial, self._model,
            ["device", self._actuator],
            {"mLevel": 0},
            drop=("mOnOff",),
        ))

    async def async_set_percentage(self, percentage: int):
        await self.async_turn_on(percentage=percentage)

    async def async_oscillate(self, oscillating: bool) -> None:
        """Start/stop horizontal oscillation.

        Turning it on defaults to the wide 90° sweep, but keeps 45° if that is
        the angle already selected — the angle itself is a separate select
        entity. "Off" drops the field: on this platform a missing `shakeLevel`
        means 0°, it is not written as a zero.
        """
        if not self._has_options:
            return
        if oscillating:
            shake = (self._fan_config() or {}).get("shakeLevel")
            if shake not in (5, 10):
                shake = FAN_ANGLE_TO_SHAKE[FAN_ANGLE_90]
            changes, drop = {"shakeLevel": shake}, ()
        else:
            changes, drop = {}, ("shakeLevel",)
        self._check_sent(await async_set_config_field(
            self.hass, self._state, self._serial, self._model,
            ["device", self._actuator],
            changes,
            drop=drop,
            require_current=True,
        ))

    async def async_set_preset_mode(self, preset_mode: str) -> None:
        """Enable/disable natural wind (the fan's only preset)."""
        if not self._has_options:
            return
        if preset_mode == FAN_PRESET_NATURAL:
            changes, drop = {"natural": 1}, ()
        else:
            changes, drop = {}, ("natural",)
        self._check_sent(await async_set_config_field(
            self.hass, self._state, self._serial, self._model,
            ["device", self._actuator],
            changes,
            drop=drop,
            require_current=True,
        ))
