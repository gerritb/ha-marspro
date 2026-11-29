"""How the controller's settings map onto one Home Assistant climate entity.

The climate entity drives the inline blower — the actuator the controller uses
to regulate temperature and humidity — and the day/night targets. This module
holds the mapping both ways, with no Home Assistant import, so it is covered by
tests/test_climate_logic.py. HVAC modes are plain strings here ("auto",
"fan_only", "off"); they are the values of HA's HVACMode enum.

Encoding on the device (all presence-encoded, measured on a CB43, fw 4.4):
* blower `mOnOff` absent            -> blower off
* blower `modeType` absent          -> Manual: runs at `mLevel`
* blower `modeType` present         -> automatic (Timer, Cycle or one of the
                                       environmental modes)
* blower `maxSpeed` absent          -> Auto speed (+1 %/30 s ramp from minSpeed)
* blower `maxSpeed` present         -> fixed high speed; `minSpeed` is the low one
"""
from .const import FAN_MODE_TO_VALUE, FAN_VALUE_TO_MODE

HVAC_AUTO = "auto"
HVAC_FAN_ONLY = "fan_only"
HVAC_OFF = "off"
HVAC_MODES = (HVAC_AUTO, HVAC_FAN_ONLY, HVAC_OFF)

# Every automatic blower mode is a preset of the "auto" HVAC mode.
PRESETS = tuple(FAN_MODE_TO_VALUE)              # Timer, Cycle, Temp only, ...
DEFAULT_PRESET = "Temp & Humidity"              # modeType 13
FAN_MODE_TO_VALUE_DEFAULT = FAN_MODE_TO_VALUE[DEFAULT_PRESET]

# Fan modes. "auto" = the controller's Auto speed; the others are fixed speeds:
# in "auto" HVAC mode they set the high speed (`maxSpeed`), in "fan_only"
# (Manual) the manual speed (`mLevel`). Exact values stay available through
# the Run Speed number and the fan entity.
FAN_AUTO = "auto"
FAN_SPEEDS = {"low": 40, "medium": 60, "high": 80, "full": 100}
FAN_MODES = (FAN_AUTO, *FAN_SPEEDS)

BLOWER_MIN = 25


def hvac_mode(block: dict | None) -> str | None:
    if not isinstance(block, dict):
        return None
    if not block.get("mOnOff"):
        return HVAC_OFF
    return HVAC_AUTO if "modeType" in block else HVAC_FAN_ONLY


def preset(block: dict | None) -> str | None:
    if not isinstance(block, dict) or "modeType" not in block:
        return None
    return FAN_VALUE_TO_MODE.get(block.get("modeType"))


def _nearest_speed_name(value) -> str | None:
    try:
        value = int(value)
    except (TypeError, ValueError):
        return None
    return min(FAN_SPEEDS, key=lambda name: abs(FAN_SPEEDS[name] - value))


def fan_mode(block: dict | None) -> str | None:
    mode = hvac_mode(block)
    if mode == HVAC_AUTO:
        if "maxSpeed" not in block:
            return FAN_AUTO
        return _nearest_speed_name(block["maxSpeed"])
    if mode == HVAC_FAN_ONLY:
        return _nearest_speed_name(block.get("mLevel"))
    return None


def change_for_hvac_mode(mode: str, last_preset: str | None = None):
    """(changes, drop) for the blower block. One write, whole block."""
    if mode == HVAC_OFF:
        return {}, ("mOnOff",)
    if mode == HVAC_FAN_ONLY:
        return {"mOnOff": 1}, ("modeType",)
    if mode == HVAC_AUTO:
        name = last_preset if last_preset in FAN_MODE_TO_VALUE else DEFAULT_PRESET
        return {"mOnOff": 1, "modeType": FAN_MODE_TO_VALUE[name]}, ()
    raise ValueError(f"unsupported HVAC mode {mode!r}")


def change_for_preset(name: str):
    if name not in FAN_MODE_TO_VALUE:
        raise ValueError(f"unknown preset {name!r}")
    return {"mOnOff": 1, "modeType": FAN_MODE_TO_VALUE[name]}, ()


def change_for_fan_mode(block: dict, name: str):
    """(changes, drop) for a fan mode, depending on the current HVAC mode."""
    mode = hvac_mode(block)
    if name == FAN_AUTO:
        if mode != HVAC_AUTO:
            raise ValueError("Auto speed only exists in an automatic mode")
        return {}, ("maxSpeed",)
    if name not in FAN_SPEEDS:
        raise ValueError(f"unknown fan mode {name!r}")
    speed = max(BLOWER_MIN, FAN_SPEEDS[name])
    if mode == HVAC_FAN_ONLY:
        return {"mLevel": speed}, ()
    if mode == HVAC_AUTO:
        return {"maxSpeed": speed}, ()
    raise ValueError("the blower is off")


def active_period(devsta_sensor: dict | None) -> str:
    """'day' or 'night': which targets the controller applies right now."""
    flag = (devsta_sensor or {}).get("isDayEnvTarget")
    return "night" if flag == 0 else "day"


def target_field(period: str) -> str:
    return "targetNight" if period == "night" else "targetDay"


def active_target(target_block: dict | None, period: str):
    """The target value in force for `period`, or None."""
    if not isinstance(target_block, dict):
        return None
    value = target_block.get(target_field(period))
    try:
        return float(value) if value is not None else None
    except (TypeError, ValueError):
        return None


def hvac_action(block: dict | None, live: dict | None) -> str | None:
    """'off', 'fan' or 'idle' from the setting and the live blower frame.

    In an automatic mode the blower never stops — it drops to its minimum —
    so "idle" means "at or below the minimum speed", "fan" means "pushing".
    """
    mode = hvac_mode(block)
    if mode is None:
        return None
    if mode == HVAC_OFF or not (live or {}).get("on"):
        return "off"
    if mode == HVAC_FAN_ONLY:
        return "fan"
    try:
        level = int((live or {}).get("level") or 0)
        floor = int(block.get("minSpeed") or BLOWER_MIN)
    except (TypeError, ValueError):
        return "fan"
    return "fan" if level > floor else "idle"


def heater_setpoint(target, step=0.5, minimum=None, maximum=None):
    """External heater setpoint = the controller's temperature target, rounded
    to the heater's step and clamped to its range. None if unknown.

    The target is what the tent should be: the heater holds it, the blower
    only cools above target + the controller's temperature deadband."""
    try:
        value = float(target)
        step = float(step) if step else 0.5
    except (TypeError, ValueError):
        return None
    value = step * round(value / step)
    if minimum is not None:
        value = max(float(minimum), value)
    if maximum is not None:
        value = min(float(maximum), value)
    return round(value, 2)


def cooling_threshold(target, deadband):
    """Where the blower starts cooling: target + the controller's deadband
    (as the controller's own environmental modes do). Deadband unknown -> 1."""
    try:
        band = float(deadband) if deadband is not None else 1.0
        return float(target) + band
    except (TypeError, ValueError):
        return None
