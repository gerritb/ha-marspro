"""Climate platform for Mars Pro: one card for the tent's climate control.

Current temperature/humidity from the controller's sensor, the day/night
targets it regulates to, and the inline blower — the actuator it regulates
with — as HVAC mode (auto / fan only / off), preset (which environmental
mode) and fan mode (Auto speed or a fixed speed). The mapping lives in
climate_logic.py.
"""
import asyncio
import logging
import time
from datetime import timedelta

from homeassistant.components.climate import (
    ClimateEntity,
    ClimateEntityFeature,
    HVACAction,
    HVACMode,
)
from homeassistant.config_entries import ConfigEntry
from homeassistant.const import (
    ATTR_TEMPERATURE,
    EVENT_HOMEASSISTANT_STOP,
    UnitOfTemperature,
)
from homeassistant.core import HomeAssistant, callback
from homeassistant.exceptions import HomeAssistantError
from homeassistant.helpers.entity import DeviceInfo
from homeassistant.helpers.entity_platform import AddEntitiesCallback
from homeassistant.helpers.event import async_track_time_interval
from homeassistant.helpers.restore_state import RestoreEntity

from . import climate_logic as logic
from .actuators import async_set_config_field, cached_block
from .const import (
    ACTUATORS_CB43,
    ACTUATORS_IHUB10,
    CONF_HEATER,
    DEVICE_CB43,
    DEVICE_IHUB10,
    DOMAIN,
)
from .entity import MarsProEntity
from .smart import STEP_INTERVAL

PRESET_SMART = "Smart (HA PID)"
# Fields that define how the blower runs; saved when Smart takes over and put
# back exactly (present -> set, absent -> dropped) when it hands control back.
MODE_FIELDS = ("modeType", "maxSpeed", "minSpeed", "mLevel", "mOnOff")
FALLBACK_HIGH_SPEED = 70
# How often the external heater's setpoint is checked against the target.
HEATER_SYNC_INTERVAL = 60

_LOGGER = logging.getLogger(__name__)

BLOWER = "blower"
BLOWER_PATH = ["device", BLOWER]

_ACTIONS = {"off": HVACAction.OFF, "fan": HVACAction.FAN, "idle": HVACAction.IDLE}


async def async_setup_entry(
    hass: HomeAssistant, entry: ConfigEntry, async_add_entities: AddEntitiesCallback
) -> None:
    state = hass.data[DOMAIN][entry.entry_id]
    entities = []
    for dev in state["devices"]:
        ptype = dev["productType"]
        if ptype not in (DEVICE_IHUB10, DEVICE_CB43):
            continue
        actuators = ACTUATORS_IHUB10 if ptype == DEVICE_IHUB10 else ACTUATORS_CB43
        if BLOWER in actuators:
            entities.append(MarsProClimate(state, dev))
    async_add_entities(entities)


class MarsProClimate(MarsProEntity, ClimateEntity, RestoreEntity):
    """The controller's climate regulation, driven through the inline blower.

    Preset "Smart (HA PID)": Home Assistant regulates instead of the controller
    (smart.py). The blower is put in Manual and given the PID's speed; the
    blower settings it had before are saved and written back when Smart is
    left — by choosing another mode/preset, on a reload, or when Home
    Assistant stops. If the mode is changed elsewhere (app), Smart stands down.
    A crash of Home Assistant leaves the blower at its last Smart speed.
    """

    _attr_temperature_unit = UnitOfTemperature.CELSIUS
    _attr_hvac_modes = [HVACMode.AUTO, HVACMode.FAN_ONLY, HVACMode.OFF]
    _attr_preset_modes = [*logic.PRESETS, PRESET_SMART]
    _attr_fan_modes = list(logic.FAN_MODES)
    _attr_min_temp = 0
    _attr_max_temp = 50
    _attr_target_temperature_step = 1
    _attr_min_humidity = 0
    _attr_max_humidity = 100
    _attr_supported_features = (
        ClimateEntityFeature.TARGET_TEMPERATURE
        | ClimateEntityFeature.TARGET_HUMIDITY
        | ClimateEntityFeature.PRESET_MODE
        | ClimateEntityFeature.FAN_MODE
        | ClimateEntityFeature.TURN_ON
        | ClimateEntityFeature.TURN_OFF
    )
    _attr_icon = "mdi:home-thermometer"

    def __init__(self, state: dict, device_info: dict):
        self._state = state
        self._serial = device_info["serial"]
        self._model = device_info["model"]
        self._last_preset: str | None = None
        self._controller = state["smart"].get(self._serial)
        self._smart_active = False          # what the user chose (persisted)
        self._smart_running = False         # whether the loop runs right now
        self._smart_snapshot: dict | None = None
        self._smart_unsub = None
        self._smart_status: dict = {}
        options = state.get("options", {})
        self._heater = options.get(CONF_HEATER)
        self._heater_status: dict = {}
        self._attr_unique_id = f"marspro_{self._serial}_climate"
        self._attr_name = f"{device_info['name']} Climate"
        self._attr_device_info = DeviceInfo(
            identifiers={(DOMAIN, self._serial)},
            name=device_info["name"],
            model=device_info["productType"],
            manufacturer="Mars Hydro",
        )

    # --- data ----------------------------------------------------------------

    def _devsta(self) -> dict:
        data = self._state["live_data"].get(self._serial, {})
        return (data.get("getDevSta", {}) or {}).get("data") or {}

    def _blower(self) -> dict | None:
        block = cached_block(self._state, self._serial, BLOWER_PATH)
        if block is not None and (name := logic.preset(block)):
            self._last_preset = name  # restored when switching back to auto
        return block

    def _period(self) -> str:
        return logic.active_period(self._devsta().get("sensor"))

    def _target(self, kind: str):
        block = cached_block(self._state, self._serial, ["target", kind])
        return logic.active_target(block, self._period())

    # --- state ---------------------------------------------------------------

    @property
    def available(self) -> bool:
        return self._serial in self._state["live_data"]

    @property
    def current_temperature(self):
        return (self._devsta().get("sensor") or {}).get("temp")

    @property
    def current_humidity(self):
        return (self._devsta().get("sensor") or {}).get("humi")

    @property
    def target_temperature(self):
        return self._target("temp")

    @property
    def target_humidity(self):
        return self._target("humi")

    @property
    def hvac_mode(self):
        if self._smart_running:
            return HVACMode.AUTO
        mode = logic.hvac_mode(self._blower())
        return HVACMode(mode) if mode else None

    @property
    def hvac_action(self):
        if self._smart_running:
            speed = (self._devsta().get(BLOWER) or {}).get("level") or 0
            return HVACAction.FAN if speed > logic.BLOWER_MIN else HVACAction.IDLE
        action = logic.hvac_action(self._blower(), self._devsta().get(BLOWER))
        return _ACTIONS.get(action) if action else None

    @property
    def preset_mode(self):
        if self._smart_running:
            return PRESET_SMART
        return logic.preset(self._blower())

    @property
    def fan_mode(self):
        if self._smart_running:
            return None  # the PID sets the speed
        return logic.fan_mode(self._blower())

    @property
    def extra_state_attributes(self) -> dict:
        period = self._period()
        attributes = {"active_period": period}
        for kind in ("temp", "humi"):
            block = cached_block(self._state, self._serial, ["target", kind]) or {}
            attributes[f"{kind}_day"] = block.get("targetDay")
            attributes[f"{kind}_night"] = block.get("targetNight")
            attributes[f"{kind}_deadband"] = block.get("deadband")
        blower = self._blower() or {}
        live = self._devsta().get(BLOWER) or {}
        attributes["blower_speed"] = live.get("level")
        attributes["blower_high_speed"] = blower.get("maxSpeed")
        attributes["blower_min_speed"] = blower.get("minSpeed")
        if self._heater:
            attributes["heater"] = self._heater
            attributes.update(self._heater_status)
        attributes["smart_active"] = self._smart_active
        if self._smart_active:
            attributes["smart"] = self._smart_status
        return attributes

    # --- commands --------------------------------------------------------------

    async def _write_blower(self, changes: dict, drop: tuple = ()) -> None:
        self._check_sent(await async_set_config_field(
            self.hass, self._state, self._serial, self._model,
            BLOWER_PATH, changes, drop=drop, require_current=True,
        ))

    async def _write_target(self, kind: str, value: float) -> None:
        """Write the target of the period in force now (day or night)."""
        field = logic.target_field(self._period())
        self._check_sent(await async_set_config_field(
            self.hass, self._state, self._serial, self._model,
            ["target", kind], {field: int(round(value))}, require_current=True,
        ))
        if kind == "temp":
            await self._async_sync_heater()

    # --- external heater ---------------------------------------------------------

    def _temp_deadband(self):
        block = cached_block(self._state, self._serial, ["target", "temp"]) or {}
        return block.get("deadband")

    def _cooling_threshold(self):
        """Temperature above which the blower cools (target + deadband)."""
        target = self.target_temperature
        return None if target is None else logic.cooling_threshold(target, self._temp_deadband())

    async def _async_sync_heater(self, _now=None) -> None:
        """Keep the heater thermostat at the controller's temperature target.

        The target you set is what the tent should be: the heater holds it
        with its own two-point control, the blower only cools above
        target + the controller's temperature deadband, so the two never
        fight. Only the setpoint is written — never the heater's mode — and
        only when it differs.
        """
        if not self._heater or self._heater == self.entity_id:
            return
        heater = self.hass.states.get(self._heater)
        target = self.target_temperature
        if heater is None or heater.state in ("unavailable", "unknown") or target is None:
            self._heater_status = {"heater_sync": "waiting (heater or target unknown)"}
            return
        attrs = heater.attributes
        desired = logic.heater_setpoint(
            target, attrs.get("target_temp_step") or 0.5,
            attrs.get("min_temp"), attrs.get("max_temp"))
        current = attrs.get("temperature")
        self._heater_status = {
            "heater_setpoint": desired,
            "cooling_from": self._cooling_threshold(),
            "heater_sync": "in sync",
        }
        if desired is None or current is None:
            return
        if abs(desired - float(target)) > 0.5:
            self._heater_status["heater_sync"] = "target outside the heater's range"
            if not getattr(self, "_warned_range", False):
                _LOGGER.warning("Mars Pro: heater %s cannot be set to %s (range %s-%s)",
                                self._heater, target, attrs.get("min_temp"), attrs.get("max_temp"))
                self._warned_range = True
        else:
            self._warned_range = False
        if abs(float(current) - desired) < 0.01:
            return
        try:
            await self.hass.services.async_call(
                "climate", "set_temperature",
                {"entity_id": self._heater, "temperature": desired}, blocking=True)
            _LOGGER.info("Mars Pro: heater %s setpoint %s -> %s", self._heater, current, desired)
            self._heater_status["heater_sync"] = f"set {current} -> {desired}"
        except Exception as err:  # noqa: BLE001 — never break the climate entity
            self._heater_status["heater_sync"] = f"failed: {err}"
            _LOGGER.warning("Mars Pro: could not set heater %s: %s", self._heater, err)

    async def async_set_temperature(self, **kwargs) -> None:
        if (mode := kwargs.get("hvac_mode")) is not None:
            await self.async_set_hvac_mode(mode)
        if (value := kwargs.get(ATTR_TEMPERATURE)) is not None:
            await self._write_target("temp", value)

    async def async_set_humidity(self, humidity: int) -> None:
        await self._write_target("humi", humidity)

    async def async_set_hvac_mode(self, hvac_mode) -> None:
        await self._async_smart_stop(restore=False)
        try:
            changes, drop = logic.change_for_hvac_mode(str(hvac_mode), self._last_preset)
        except ValueError as err:
            raise HomeAssistantError(str(err)) from err
        await self._write_blower(changes, drop)

    async def async_set_preset_mode(self, preset_mode: str) -> None:
        if preset_mode == PRESET_SMART:
            await self._async_smart_start()
            return
        await self._async_smart_stop(restore=False)
        try:
            changes, drop = logic.change_for_preset(preset_mode)
        except ValueError as err:
            raise HomeAssistantError(str(err)) from err
        await self._write_blower(changes, drop)

    async def async_set_fan_mode(self, fan_mode: str) -> None:
        if self._smart_running:
            raise HomeAssistantError(
                "Mars Pro: the speed is set by Smart (HA PID) — choose another preset first")
        block = self._blower()
        if block is None:
            raise HomeAssistantError("Mars Pro: the blower settings are not known yet")
        try:
            changes, drop = logic.change_for_fan_mode(block, fan_mode)
        except ValueError as err:
            raise HomeAssistantError(f"Mars Pro: {err}") from err
        await self._write_blower(changes, drop)

    async def async_turn_on(self) -> None:
        await self.async_set_hvac_mode(HVACMode.AUTO)

    async def async_turn_off(self) -> None:
        await self.async_set_hvac_mode(HVACMode.OFF)

    # --- Smart (HA PID) ------------------------------------------------------

    async def async_added_to_hass(self) -> None:
        await super().async_added_to_hass()
        self.async_on_remove(self.hass.bus.async_listen_once(
            EVENT_HOMEASSISTANT_STOP, self._async_on_stop))
        if self._heater:
            self.async_on_remove(async_track_time_interval(
                self.hass, self._async_sync_heater, timedelta(seconds=HEATER_SYNC_INTERVAL)))
            self.hass.async_create_task(self._async_sync_heater())
        last = await self.async_get_last_state()
        if last is not None and last.attributes.get("smart_active") and self._controller:
            # Resume once the device has reported and its settings are known.
            self._smart_active = True
            self.hass.async_create_task(self._async_resume_smart())

    async def _async_resume_smart(self) -> None:
        for _ in range(30):  # up to ~5 min
            if self._blower() is not None and self.available:
                await self._async_smart_start()
                return
            await asyncio.sleep(10)
        _LOGGER.warning("Mars Pro: could not resume Smart on %s — no settings read", self._serial)

    async def async_will_remove_from_hass(self) -> None:
        # Reload/unload: hand control back to the controller, keep the choice.
        await self._async_smart_stop(restore=True, keep_choice=True)
        await super().async_will_remove_from_hass()

    async def _async_on_stop(self, _event) -> None:
        await self._async_smart_stop(restore=True, keep_choice=True)

    async def _async_smart_start(self) -> None:
        if self._controller is None:
            raise HomeAssistantError("Mars Pro: Smart is not available for this device")
        block = self._blower()
        if block is None:
            raise HomeAssistantError("Mars Pro: the blower settings are not known yet")
        if not self._smart_running:
            snapshot = {k: block[k] for k in MODE_FIELDS if k in block}
            if "modeType" not in snapshot:
                # Was Manual: hand back to the controller's two-point control
                # with a fixed high speed — not to the slow Auto ramp.
                snapshot["modeType"] = logic.FAN_MODE_TO_VALUE_DEFAULT
                snapshot["mOnOff"] = 1
                snapshot.setdefault("maxSpeed", FALLBACK_HIGH_SPEED)
            self._smart_snapshot = snapshot
        self._controller.reset()
        # Manual, on; start where the blower is now so nothing jumps.
        level = (self._devsta().get(BLOWER) or {}).get("level") or logic.BLOWER_MIN
        await self._write_blower({"mOnOff": 1, "mLevel": max(logic.BLOWER_MIN, int(level))},
                                 ("modeType",))
        self._smart_active = True
        self._smart_running = True
        if self._smart_unsub is None:
            self._smart_unsub = async_track_time_interval(
                self.hass, self._async_smart_step, timedelta(seconds=STEP_INTERVAL))
        self._smart_status = {"reason": "started"}
        self.async_write_ha_state()

    async def _async_smart_stop(self, restore: bool, keep_choice: bool = False) -> None:
        if self._smart_unsub is not None:
            self._smart_unsub()
            self._smart_unsub = None
        was_running = self._smart_running
        self._smart_running = False
        self._state.setdefault("smart_status", {}).pop(self._serial, None)
        if not keep_choice:
            self._smart_active = False
        if was_running and restore and self._smart_snapshot:
            snapshot = self._smart_snapshot
            changes = {k: snapshot[k] for k in MODE_FIELDS if k in snapshot}
            drop = tuple(k for k in MODE_FIELDS if k not in snapshot)
            try:
                await async_set_config_field(
                    self.hass, self._state, self._serial, self._model, BLOWER_PATH,
                    changes, drop=drop, refresh=False, require_current=True)
                _LOGGER.info("Mars Pro: Smart stopped on %s — blower settings restored",
                             self._serial)
            except Exception:  # noqa: BLE001 — shutting down: never block
                _LOGGER.warning("Mars Pro: could not restore the blower settings on %s",
                                self._serial, exc_info=True)
        if was_running and self.hass is not None and not keep_choice:
            self.async_write_ha_state()

    @callback
    def _async_smart_step(self, _now=None) -> None:
        self.hass.async_create_task(self._async_smart_step_async())

    async def _async_smart_step_async(self) -> None:
        if not self._smart_running:
            return
        block = self._blower()
        if block is not None and "modeType" in block:
            # Someone (the app) switched the blower to an automatic mode:
            # that manual override wins, Smart stands down.
            _LOGGER.info("Mars Pro: blower mode changed elsewhere — Smart stands down")
            self._smart_snapshot = None
            await self._async_smart_stop(restore=False)
            return
        now = time.monotonic()
        sensor = self._devsta().get("sensor") or {}
        decision = self._controller.step(
            now, self._state["last_frame"].get(self._serial),
            {"humi": sensor.get("humi"), "temp": sensor.get("temp")},
            # Temperature: cool only above target + deadband — below that the
            # tent is either right or the heater's job.
            {"humi": self.target_humidity, "temp": self._cooling_threshold()},
        )
        if decision.write and decision.speed is not None:
            try:
                await self._write_blower({"mOnOff": 1, "mLevel": int(decision.speed)},
                                         ("modeType",))
                self._controller.mark_sent(now, decision.speed)
            except HomeAssistantError as err:
                decision.reason = f"write failed: {err}"
        loops = self._controller.loops
        self._smart_status = {
            "demand": decision.speed,
            "sent": self._controller.last_sent,
            "leader": self._controller.leader,
            "reason": decision.reason,
            "humi": loops["humi"].terms,
            "temp": loops["temp"].terms,
        }
        self._state.setdefault("smart_status", {})[self._serial] = self._smart_status
        self._state["_notify"](self._serial)

