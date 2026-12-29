"""Switch platform for Mars Pro integration."""
import logging
from homeassistant.components.switch import SwitchEntity
from homeassistant.config_entries import ConfigEntry
from homeassistant.core import HomeAssistant
from homeassistant.helpers.entity_platform import AddEntitiesCallback
from homeassistant.helpers.entity import DeviceInfo
from .const import (
    DOMAIN,
    ACTUATORS_IHUB10,
    ACTUATORS_CB43,
    AUTO_SPEED_ACTUATORS,
    DEVICE_IHUB10,
    DEVICE_CB43,
    POWER_SWITCH_ACTUATORS,
    PS4_OUTPUTS,
)
from .actuators import async_set_config_field, async_set_outlet, cached_block, in_manual_mode
from homeassistant.const import EntityCategory
from homeassistant.helpers.restore_state import RestoreEntity
from .entity import MarsProEntity

_LOGGER = logging.getLogger(__name__)

ACTUATOR_SWITCHES = {**ACTUATORS_IHUB10, **ACTUATORS_CB43}

async def async_setup_entry(
    hass: HomeAssistant, entry: ConfigEntry, async_add_entities: AddEntitiesCallback
) -> None:
    """Set up Mars Pro switches."""
    state = hass.data[DOMAIN][entry.entry_id]
    entities = []

    for dev in state["devices"]:
        ptype = dev["productType"]
        if ptype not in (DEVICE_IHUB10, DEVICE_CB43):
            continue  # skip non-controller devices (lights, etc.)
        actuators = ACTUATORS_IHUB10 if ptype == DEVICE_IHUB10 else ACTUATORS_CB43
        for act_name, (domain, label) in actuators.items():
            if domain == "switch":
                entities.append(MarsProSwitch(state, dev, act_name, label))
            if act_name in POWER_SWITCH_ACTUATORS:
                entities.append(MarsProPowerSwitch(state, dev, act_name, label))
            if act_name in AUTO_SPEED_ACTUATORS:
                entities.append(MarsProAutoSpeedSwitch(state, dev, act_name, label))
        if "light" in actuators:
            entities.append(MarsProLightFollowSwitch(state, dev))
        # Switch général (outlet.masterOn) — « réveille » l'iHub après coupure
        entities.append(MarsProMasterSwitch(state, dev))

        # The four switched outlets some CB43 units carry (device.ps4). Each
        # channel is its own switch, written on its own keyPath — see the note
        # on PS4_OUTPUTS in const.py.
        if ptype == DEVICE_CB43:
            for channel in PS4_OUTPUTS:
                entities.append(MarsProPs4Switch(state, dev, channel))

    async_add_entities(entities)


class MarsProSwitch(MarsProEntity, SwitchEntity):
    """Switch for Mars Pro outlet."""

    def __init__(self, state: dict, device_info: dict, actuator: str, label: str):
        self._state = state
        self._serial = device_info["serial"]
        self._model = device_info["model"]
        self._actuator = actuator
        self._attr_unique_id = f"marspro_{self._serial}_{actuator}_switch"
        self._attr_name = f"{device_info['name']} {label}"
        self._attr_device_info = DeviceInfo(
            identifiers={(DOMAIN, self._serial)},
            name=device_info["name"],
            model=device_info["productType"],
            manufacturer="Mars Hydro",
        )

    @property
    def is_on(self):
        data = self._state["live_data"].get(self._serial, {})
        devsta = data.get("getDevSta", {}).get("data", {})
        act = devsta.get(self._actuator, {})
        return bool(act.get("on", 0))

    @property
    def available(self):
        return self._serial in self._state["live_data"]

    async def async_turn_on(self, **kwargs):
        self._check_sent(await async_set_config_field(
            self.hass, self._state, self._serial, self._model,
            ["device", self._actuator],
            {"mOnOff": 1},
        ))

    async def async_turn_off(self, **kwargs):
        # "Off" means the mOnOff key is *absent* on this platform: writing a 0
        # is not the same thing, so the field is dropped instead.
        self._check_sent(await async_set_config_field(
            self.hass, self._state, self._serial, self._model,
            ["device", self._actuator],
            {"mLevel": 0},
            drop=("mOnOff",),
        ))


class MarsProMasterSwitch(MarsProEntity, SwitchEntity):
    """Switch général de l'iHub (outlet.masterOn).

    Après une coupure de courant, l'iHub redémarre avec masterOn=0 et ignore
    toutes les commandes d'actuateurs tant qu'on ne l'a pas « réveillé ».
    Ce switch expose le masterOn : turn_on le réveille, turn_off coupe tout.
    """

    _attr_icon = "mdi:power"

    def __init__(self, state: dict, device_info: dict):
        self._state = state
        self._serial = device_info["serial"]
        self._model = device_info["model"]
        self._attr_unique_id = f"marspro_{self._serial}_master_switch"
        self._attr_name = f"{device_info['name']} Master"
        self._attr_device_info = DeviceInfo(
            identifiers={(DOMAIN, self._serial)},
            name=device_info["name"],
            model=device_info["productType"],
            manufacturer="Mars Hydro",
        )

    @property
    def is_on(self):
        data = self._state["live_data"].get(self._serial, {})
        devsta = data.get("getDevSta", {}).get("data", {})
        outlet = devsta.get("outlet", {})
        return bool(outlet.get("masterOn", 0))

    @property
    def available(self):
        return self._serial in self._state["live_data"]

    async def async_turn_on(self, **kwargs):
        """Réveille l'iHub (outlet 0 -> on)."""
        user_off = self._state.get("_master_off_by_user")
        if user_off:
            user_off.discard(self._serial)
        self._check_sent(await async_set_outlet(self.hass, self._state, self._serial, self._model, True))

    async def async_turn_off(self, **kwargs):
        """Coupe l'iHub globalement (outlet 0 -> off)."""
        # Remembered so that the automatic wake-up after a power outage does not
        # override a deliberate shutdown made from Home Assistant (see wake.py),
        # and exposed as an attribute so the `placard` package can tell a real
        # outage from a shutdown the user asked for.
        self._state.setdefault("_master_off_by_user", set()).add(self._serial)
        self._check_sent(await async_set_outlet(self.hass, self._state, self._serial, self._model, False))

    @property
    def extra_state_attributes(self):
        return {
            "off_by_user": self._serial in self._state.get("_master_off_by_user", set()),
        }


class MarsProPs4Switch(MarsProEntity, SwitchEntity):
    """One of the four switched outlets a CB43 may carry (`device.ps4`).

    These channels are **not** siblings of the other actuators: each one is
    written on its own keyPath (`["device", "ps4", "O1"]`). Writing the parent
    (`["device", "ps4"]`) replaces the whole block and would wipe the settings
    of the neighbouring channels, so the write always goes one level deeper.
    """

    def __init__(self, state: dict, device_info: dict, channel: str):
        self._state = state
        self._serial = device_info["serial"]
        self._model = device_info["model"]
        self._channel = channel
        self._attr_unique_id = f"marspro_{self._serial}_ps4_{channel}_switch"
        self._attr_name = f"{device_info['name']} Outlet {channel}"
        self._attr_device_info = DeviceInfo(
            identifiers={(DOMAIN, self._serial)},
            name=device_info["name"],
            model=device_info["productType"],
            manufacturer="Mars Hydro",
        )

    @property
    def is_on(self):
        data = self._state["live_data"].get(self._serial, {})
        devsta = data.get("getDevSta", {}).get("data", {})
        return bool(devsta.get("ps4", {}).get(self._channel, {}).get("on", 0))

    @property
    def available(self):
        return self._serial in self._state["live_data"]

    async def async_turn_on(self, **kwargs):
        self._check_sent(await async_set_config_field(
            self.hass, self._state, self._serial, self._model,
            ["device", "ps4", self._channel],
            {"mOnOff": 1},
        ))

    async def async_turn_off(self, **kwargs):
        # Unlike the other actuators, switching one of these off is an explicit
        # `mOnOff: 0` — not the absence of the key. Verified on real hardware.
        self._check_sent(await async_set_config_field(
            self.hass, self._state, self._serial, self._model,
            ["device", "ps4", self._channel],
            {"mOnOff": 0},
        ))


class MarsProPowerSwitch(MarsProEntity, SwitchEntity):
    """Enable/disable an actuator whatever its mode (the `mOnOff` setting).

    The fan entity's on/off follows the *live* `on` flag, which an automatic
    mode (Temp & Humidity, Cycle, Timer) flips by itself — so it cannot say, or
    set, "this blower is disabled". This switch reads and writes the setting
    instead: on = `mOnOff: 1`, off = the field dropped (the platform's "off").
    Unlike the fan entity's off, `mLevel` is left alone, so the manual speed
    and the mode survive and come back when the switch is turned on again.
    """

    def __init__(self, state: dict, device_info: dict, actuator: str, label: str):
        self._state = state
        self._serial = device_info["serial"]
        self._model = device_info["model"]
        self._actuator = actuator
        self._attr_unique_id = f"marspro_{self._serial}_{actuator}_power_switch"
        self._attr_name = f"{device_info['name']} {label} Power"
        self._attr_device_info = DeviceInfo(
            identifiers={(DOMAIN, self._serial)},
            name=device_info["name"],
            model=device_info["productType"],
            manufacturer="Mars Hydro",
        )

    def _config(self) -> dict | None:
        return cached_block(self._state, self._serial, ["device", self._actuator])

    @property
    def is_on(self) -> bool | None:
        config = self._config()
        if config is None:
            return None  # settings not read yet: unknown, not "off"
        return bool(config.get("mOnOff"))

    @property
    def icon(self) -> str:
        return "mdi:fan-off" if self.is_on is False else "mdi:fan"

    @property
    def available(self):
        return self._serial in self._state["live_data"]

    async def async_turn_on(self, **kwargs):
        self._check_sent(await async_set_config_field(
            self.hass, self._state, self._serial, self._model,
            ["device", self._actuator],
            {"mOnOff": 1},
            require_current=True,
        ))

    async def async_turn_off(self, **kwargs):
        self._check_sent(await async_set_config_field(
            self.hass, self._state, self._serial, self._model,
            ["device", self._actuator],
            drop=("mOnOff",),
            require_current=True,
        ))


class MarsProAutoSpeedSwitch(MarsProEntity, SwitchEntity):
    """Auto speed of an actuator in an automatic mode (`maxSpeed` absent).

    The app's speed setting is either a fixed value (`maxSpeed`) or "Auto",
    which removes `maxSpeed` and lets the controller pick the speed from the
    temperature/humidity demand. `minSpeed` (the Minimum Speed number) is a
    separate floor, obeyed either way, and is never touched here.
    """

    _attr_icon = "mdi:fan-auto"

    # Fixed speed restored when Auto is switched off and no better value is
    # known (the blower's lowest allowed speed).
    FALLBACK_SPEED = 25

    def __init__(self, state: dict, device_info: dict, actuator: str, label: str):
        self._state = state
        self._serial = device_info["serial"]
        self._model = device_info["model"]
        self._actuator = actuator
        self._last_fixed: int | None = None
        self._attr_unique_id = f"marspro_{self._serial}_{actuator}_auto_speed_switch"
        self._attr_name = f"{device_info['name']} {label} Auto Speed"
        self._attr_device_info = DeviceInfo(
            identifiers={(DOMAIN, self._serial)},
            name=device_info["name"],
            model=device_info["productType"],
            manufacturer="Mars Hydro",
        )

    def _config(self) -> dict | None:
        return cached_block(self._state, self._serial, ["device", self._actuator])

    @property
    def is_on(self) -> bool | None:
        config = self._config()
        if config is None:
            return None
        if "maxSpeed" in config:
            # Remember the fixed speed so switching Auto off can restore it.
            try:
                self._last_fixed = int(config["maxSpeed"])
            except (TypeError, ValueError):
                pass
            return False
        return True

    @property
    def available(self):
        # Only meaningful in an automatic mode: in Manual the controller runs
        # at the fan entity's own speed and ignores this setting.
        return (self._serial in self._state["live_data"]
                and not in_manual_mode(self._block_for_mode()))

    def _block_for_mode(self) -> dict | None:
        return cached_block(self._state, self._serial, ["device", self._actuator])

    def _fixed_speed(self) -> int:
        """Fixed speed to write when Auto is switched off."""
        if self._last_fixed:
            return self._last_fixed
        config = self._config() or {}
        for key in ("minSpeed", "mLevel"):
            try:
                value = int(config.get(key) or 0)
            except (TypeError, ValueError):
                value = 0
            if value:
                return max(self.FALLBACK_SPEED, min(100, value))
        return self.FALLBACK_SPEED

    async def async_turn_on(self, **kwargs):
        self._check_sent(await async_set_config_field(
            self.hass, self._state, self._serial, self._model,
            ["device", self._actuator],
            drop=("maxSpeed",),
            require_current=True,
        ))

    async def async_turn_off(self, **kwargs):
        self._check_sent(await async_set_config_field(
            self.hass, self._state, self._serial, self._model,
            ["device", self._actuator],
            {"maxSpeed": self._fixed_speed()},
            require_current=True,
        ))


class MarsProLightFollowSwitch(MarsProEntity, SwitchEntity, RestoreEntity):
    """The lamp's Timer schedule follows Day Start/End (default on).

    The day window chooses the day/night targets, the light timer switches
    the lamp — two settings on the controller. With this on, changing Day
    Start/End in Home Assistant writes the same times to the light timer, so
    lamp and targets cannot drift apart. Turning it on syncs them at once.
    """

    _attr_entity_category = EntityCategory.CONFIG
    _attr_icon = "mdi:link-variant"

    def __init__(self, state: dict, device_info: dict):
        self._state = state
        self._serial = device_info["serial"]
        self._model = device_info["model"]
        self._attr_unique_id = f"marspro_{self._serial}_light_follows_day_window"
        self._attr_name = f"{device_info['name']} Light Follows Day Window"
        self._attr_device_info = DeviceInfo(
            identifiers={(DOMAIN, self._serial)},
            name=device_info["name"],
            model=device_info["productType"],
            manufacturer="Mars Hydro",
        )

    def _set(self, on: bool) -> None:
        self._state.setdefault("light_follow", {})[self._serial] = on

    async def async_added_to_hass(self) -> None:
        await super().async_added_to_hass()
        last = await self.async_get_last_state()
        self._set(last.state != "off" if last is not None else True)

    @property
    def is_on(self) -> bool:
        return self._state.get("light_follow", {}).get(self._serial, True)

    @property
    def available(self):
        return True

    async def async_turn_on(self, **kwargs):
        self._set(True)
        self.async_write_ha_state()
        window = cached_block(self._state, self._serial, ["target", "dayTime"]) or {}
        from .time import async_write_light_timer
        for field in ("startTime", "endTime"):
            if window.get(field) is not None:
                self._check_sent(await async_write_light_timer(
                    self.hass, self._state, self._serial, self._model, field, int(window[field])))

    async def async_turn_off(self, **kwargs):
        self._set(False)
        self.async_write_ha_state()
