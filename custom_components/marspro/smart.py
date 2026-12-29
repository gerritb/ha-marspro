"""The "Smart" climate preset: Home Assistant regulates the inline blower.

The controller's own regulation is either on/off (a fixed high speed above
target + deadband) or a +1 %/30 s ramp ("Auto speed"). Smart runs a PID per
controlled variable instead and sets the blower's manual speed (`mLevel`) — the
device itself sits in Manual mode, doing exactly what it is told.

* Two loops, humidity and temperature, both **reverse acting**: the further the
  tent is ABOVE its target, the more air. The blower follows whichever loop
  asks for more (like the controller's "Temp & Humidity", but proportional).
* Output is a blower speed in % between `floor` (the blower's minimum, 25) and
  100: u = floor + P + I + D, clamped.
* Anti-windup: the integrator STATE is clamped to [0, ceiling - floor] — it can
  never go negative (a dry tent must not bank "negative air" for later), and
  it integrates negative errors too, down to 0. Integration is only frozen at
  the top (u at the ceiling while still too humid). An earlier version froze
  it whenever P alone pushed u below the floor, so it integrated positive
  errors only and ratcheted upward (measured live, 2026-11-27).
  With a max selector the losing loop's u is ≤ the applied one by definition,
  so upward selector windup cannot occur; the [0, …] clamp covers downward.
* Measurements pass a first-order prefilter (time constant `filter_tau`): the
  RH sensor jumps 2-4 points between samples, which Kp turned into actuator
  chatter.
* Writes are throttled: at most every `write_interval` seconds, and only when
  the speed moved by at least `min_delta` points — the vendor cloud carries
  every write, and each one is a config write on the device. After
  `max_hold` seconds without a write, a change of at least 1 point is written
  too, so the output cannot park just inside the dead band (a quantiser in the
  loop with an integrator otherwise invites a limit cycle).
* Stale data locks writing out: no fresh frame for `stale_after` seconds and
  Smart holds still rather than steering blind.

No Home Assistant import: exercised by tests/test_smart.py.
"""
from dataclasses import dataclass, field

FLOOR = 25.0
CEILING = 100.0

# Starting gains. Units: Kp = % speed per unit of error (%RH or °C);
# Ki = % speed per unit of error per second; Kd = % speed per (unit/s).
DEFAULT_GAINS = {
    "humi": {"kp": 10.0, "ki": 0.02, "kd": 0.0},
    "temp": {"kp": 10.0, "ki": 0.01, "kd": 0.0},
}

WRITE_INTERVAL = 30.0   # s between writes, at most one write per interval
MIN_DELTA = 3.0         # % — smaller changes are not written
STALE_AFTER = 120.0     # s without a device frame -> hold, do not write
MAX_HOLD = 120.0        # s: after this long, changes of >= 1 point are written
FILTER_TAU = 30.0       # s: first-order prefilter on RH and temperature
STEP_INTERVAL = 10.0    # s between controller steps (the climate entity's timer)

# Temperature used to convert RH to RH* (RH at the target temperature). The
# probe's thermistor sees much more of a fast temperature swing than its RH
# element: a 60 s heater pulse lifts the reading 1.6 °C while RH dips only as
# if ~0.6 °C had been added (night 2026-12-01/02). Using the raw temperature
# turned every pulse into a +3.5 %RH* spike and a blower burst — worse than no
# compensation. So: slow part (low-pass, COMP_TAU) in full, fast part weighted
# by COMP_GAIN. Replayed on that night: RH* ripple 1.14 -> 0.51 (light) and
# 0.93 -> 0.29 (dark) rms. Cost: the light-off drop (4 °C in ~6 min) is "fast"
# too and is under-corrected for ~10 min — extra error +26 %·min at tau 180 s
# (+41 at 300 s, +18 at 120 s for 0.56/0.33 ripple). 180 s is the knee.
COMP_TAU = 180.0        # s
COMP_GAIN = 0.4         # weight of the fast temperature part (1 = raw)

# Saturation handling (night of 2026-11-28: target step 54 -> 47 %RH and an
# unreachable 20 °C night target held the blower at 100 % for four hours).
SAT_MARGIN = 2.0           # % below the ceiling that already counts as saturated
UNREACHABLE_AFTER = 600.0  # s saturated with e > 0 -> the target is unreachable
UNREACHABLE_LEAK = 600.0   # s: integrator decay time constant while unreachable
# Which loops leak while unreachable. Temperature: yes — a target the heater
# holds the tent above is not helped by more air (11-28). Humidity: no — the
# room-air floor already raises a physically unreachable target, and what is
# left is a capacity limit where more air still helps: night 2026-12-07/08,
# 99 % blower held 52 % against 51 %, the leak dropped it to P only (50 %)
# and RH* sat at 57 % for ten hours, the latch never clearing. Without a leak
# the integrator just stops (anti-windup) and the cap decides the speed.
UNREACHABLE_LEAKS = {"humi": False, "temp": True}
# Setpoint ramp: target changes (day/night switch) reach the PID rate-limited —
# but only in the LOADING direction (target down = more air needed). A target
# going up relieves the loop and applies at once: ramping it made the cooling
# threshold crawl 21 -> 25 °C while the heater jumped 20 -> 24 °C, and the
# temperature loop cooled against the heater for 18 min (morning 2026-11-29).
RAMP_RATE = {"humi": 0.2 / 60, "temp": 0.1 / 60}   # units per second
# A relieving step at least this large resets the loop's integrator (and its
# unreachable flag): what it had integrated belongs to the old target.
RESET_STEP = {"humi": 1.0, "temp": 1.0}
# While a target is unreachable the output is capped: more air past this
# point only cools the tent and costs heater energy (night 2026-11-29: the
# blower ran 60-100 % on P alone for a 47 % target the room air cannot give).
UNREACHABLE_CAP = 100.0   # 100 = no cap (50 throttled a target that 100 % still helped)
# Day/night switch: hold the humidity integrator for a while instead of
# resetting it. The light-off cool-down (4 °C in ~6 min) is a transient of the
# measurement (RH* overshoots to ~66 %), not a change of the moisture load:
# integrating it wound I up to 54 and held the blower at ~80 % for 45 min
# (night 2026-12-02/03). Holding the pre-switch I is a bumpless first guess for
# the new period; P still answers the spike. 0 = old behaviour (relieving step
# resets I). The temperature loop keeps the reset (its I belongs to the old
# cooling threshold, morning 2026-11-29).
PERIOD_HOLD = {"humi": 900.0, "temp": 0.0}   # s


@dataclass
class Pid:
    """Reverse-acting PID with output clamping and conditional integration."""

    kp: float
    ki: float
    kd: float
    floor: float = FLOOR
    ceiling: float = CEILING
    integral: float = 0.0
    sat_margin: float = SAT_MARGIN
    unreachable_after: float = UNREACHABLE_AFTER
    unreachable_leak: float = UNREACHABLE_LEAK
    unreachable: bool = False
    unreachable_cap: float = UNREACHABLE_CAP
    leak: bool = True
    hold_until: float | None = None
    _saturated_since: float | None = None
    _last_measurement: float | None = None
    _last_time: float | None = None
    terms: dict = field(default_factory=dict)

    def reset(self) -> None:
        self.integral = 0.0
        self.unreachable = False
        self.hold_until = None
        self._saturated_since = None
        self._last_measurement = None
        self._last_time = None
        self.terms = {}

    def reset_integral(self) -> None:
        """Forget what was integrated (a relieving target step): I and the
        unreachable state go, the derivative history stays."""
        self.integral = 0.0
        self.unreachable = False
        self._saturated_since = None

    def step(self, now: float, measurement: float, target: float) -> float:
        error = measurement - target          # reverse acting: above target -> more air
        dt = 0.0 if self._last_time is None else max(0.0, now - self._last_time)

        p = self.kp * error
        # Derivative on the measurement (no kick when the target changes).
        d = 0.0
        if dt > 0 and self._last_measurement is not None:
            d = self.kd * (measurement - self._last_measurement) / dt

        span = self.ceiling - self.floor
        holding = self.hold_until is not None and now < self.hold_until
        saturated_top = self.floor + p + self.integral + d >= self.ceiling - self.sat_margin

        # Unreachable target: pinned at the top with the error still positive
        # for `unreachable_after` seconds. Then the integrator leaks away, so
        # the loop falls back to floor + P instead of holding the ceiling for
        # hours — and lets the other loop decide.
        # Latched until the error changes sign (the target is actually reached):
        # clearing it as soon as the leak pulls the output out of saturation
        # would refill the integrator and saw-tooth with the detection period.
        if holding:
            self._saturated_since = None      # a held transient is no evidence
        elif self.unreachable:
            if error <= 0:
                self.unreachable = False
                self._saturated_since = None
        elif saturated_top and error > 0:
            if self._saturated_since is None:
                self._saturated_since = now
            self.unreachable = now - self._saturated_since >= self.unreachable_after
        else:
            self._saturated_since = None

        if holding:
            candidate = self.integral
        elif self.unreachable:
            if self.leak:
                leak = dt / (self.unreachable_leak + dt) if dt > 0 else 0.0
                candidate = self.integral * (1.0 - leak)
            else:
                candidate = self.integral       # frozen: no wind-up, no decay
        else:
            candidate = self.integral + self.ki * error * dt
            # Saturation-aware integration at the top: no growth while the
            # output is (practically) at the ceiling and it is still too
            # humid/warm. Judged on the output BEFORE this step's increment, so
            # the integrator cannot keep refilling the room a shrinking P
            # leaves (I ≈ span - P, the night's failure). No freeze at the
            # floor: there the [0, span] state clamp is the anti-windup — a
            # floor freeze is what made it ratchet.
            if error > 0 and saturated_top:
                candidate = self.integral
        self.integral = max(0.0, min(span, candidate))

        output = self.floor + p + self.integral + d
        ceiling = min(self.ceiling, self.unreachable_cap) if self.unreachable else self.ceiling
        output = max(self.floor, min(ceiling, output))
        self._last_measurement = measurement
        self._last_time = now
        self.terms = {"error": round(error, 2), "p": round(p, 2),
                      "i": round(self.integral, 2), "d": round(d, 2),
                      "output": round(output, 1), "unreachable": self.unreachable,
                      "hold": holding}
        return output


class SetpointRamp:
    """Rate-limits a falling target (the loading direction for these
    reverse-acting loops); a rising target is followed at once."""

    def __init__(self, rate: float):
        self.rate = rate
        self.value: float | None = None
        self._last_time: float | None = None

    def reset(self) -> None:
        self.value = None
        self._last_time = None

    def update(self, now: float, target: float) -> float:
        if self.value is None or self._last_time is None or self.rate <= 0:
            self.value = target
        else:
            if target >= self.value:
                self.value = target            # relieving: no ramp
            else:
                limit = self.rate * max(0.0, now - self._last_time)
                self.value -= min(limit, self.value - target)
        self._last_time = now
        return self.value


class LowPass:
    """First-order filter, dt-aware: y += (x - y) * dt / (tau + dt)."""

    def __init__(self, tau: float):
        self.tau = tau
        self.value: float | None = None
        self._last_time: float | None = None

    def reset(self) -> None:
        self.value = None
        self._last_time = None

    def update(self, now: float, x: float) -> float:
        if self.value is None or self.tau <= 0 or self._last_time is None:
            self.value = x
        else:
            dt = max(0.0, now - self._last_time)
            self.value += (x - self.value) * dt / (self.tau + dt)
        self._last_time = now
        return self.value


class TempSplit:
    """Temperature for the RH* conversion: slow part + gain x fast part."""

    def __init__(self, tau: float = COMP_TAU, gain: float = COMP_GAIN):
        self.slow = LowPass(tau)
        self.gain = gain

    def reset(self) -> None:
        self.slow.reset()

    def update(self, now: float, temp: float) -> float:
        slow = self.slow.update(now, temp)
        return slow + self.gain * (temp - slow)


@dataclass
class Decision:
    speed: float | None          # what the loops ask for (None = no data)
    write: bool                  # whether to send it now
    reason: str


class SmartController:
    """Two PIDs, the larger demand wins, throttled writes, stale lockout."""

    def __init__(self, gains: dict | None = None, write_interval: float = WRITE_INTERVAL,
                 min_delta: float = MIN_DELTA, stale_after: float = STALE_AFTER,
                 max_hold: float = MAX_HOLD, filter_tau: float = FILTER_TAU,
                 ramp_rate: dict | None = None, reset_step: dict | None = None,
                 period_hold: dict | None = None):
        gains = gains or DEFAULT_GAINS
        rates = RAMP_RATE if ramp_rate is None else ramp_rate
        self.loops = {kind: Pid(**gains[kind], leak=UNREACHABLE_LEAKS[kind])
                      for kind in ("humi", "temp")}
        self.filters = {kind: LowPass(filter_tau) for kind in ("humi", "temp")}
        self.ramps = {kind: SetpointRamp(rates.get(kind, 0)) for kind in ("humi", "temp")}
        self.compensation = TempSplit()
        self.reset_step = RESET_STEP if reset_step is None else reset_step
        self.period_hold = PERIOD_HOLD if period_hold is None else period_hold
        self.period: str | None = None
        self.write_interval = write_interval
        self.min_delta = min_delta
        self.stale_after = stale_after
        self.max_hold = max_hold
        self.last_sent: float | None = None
        self.last_sent_at: float | None = None
        self.leader: str | None = None

    def set_gain(self, kind: str, name: str, value: float) -> None:
        setattr(self.loops[kind], name, float(value))

    def set_unreachable_cap(self, value: float) -> None:
        for loop in self.loops.values():
            loop.unreachable_cap = float(value)

    def set_compensation(self, gain: float | None = None, tau: float | None = None) -> None:
        if gain is not None:
            self.compensation.gain = float(gain)
        if tau is not None:
            self.compensation.slow.tau = float(tau)

    def reset(self) -> None:
        self.compensation.reset()
        for loop in self.loops.values():
            loop.reset()
        for lowpass in self.filters.values():
            lowpass.reset()
        for ramp in self.ramps.values():
            ramp.reset()
        self.last_sent = None
        self.last_sent_at = None
        self.leader = None
        self.period = None

    def step(self, now: float, last_frame_at: float | None,
             measurements: dict, targets: dict, period: str | None = None) -> Decision:
        """One control step. `measurements`/`targets`: {"humi": x, "temp": y};
        `period`: "day"/"night" — a change starts the PERIOD_HOLD."""
        if last_frame_at is None or now - last_frame_at > self.stale_after:
            return Decision(None, False, "stale data: holding")
        switched = period is not None and self.period is not None and period != self.period
        if period is not None:
            self.period = period
        demands = {}
        for kind, loop in self.loops.items():
            value, target = measurements.get(kind), targets.get(kind)
            if value is None or target is None:
                continue
            filtered = self.filters[kind].update(now, float(value))
            previous = self.ramps[kind].value
            effective = self.ramps[kind].update(now, float(target))
            hold = self.period_hold.get(kind, 0.0)
            if switched and hold > 0:
                loop.hold_until = now + hold
            elif (previous is not None and effective - previous >= self.reset_step.get(kind, 1e9)
                  and not (loop.hold_until is not None and now < loop.hold_until)):
                loop.reset_integral()
            demands[kind] = loop.step(now, filtered, effective)
            loop.terms["filtered"] = round(filtered, 2)
            loop.terms["target"] = round(effective, 2)
        if not demands:
            return Decision(None, False, "no measurement/target")
        self.leader = max(demands, key=demands.get)
        speed = round(demands[self.leader])

        if self.last_sent is None:
            return Decision(speed, True, "first write")
        if self.last_sent_at is not None and now - self.last_sent_at < self.write_interval:
            return Decision(speed, False, "throttled")
        change = abs(speed - self.last_sent)
        if change >= self.min_delta:
            return Decision(speed, True, "changed")
        held = self.last_sent_at is not None and now - self.last_sent_at >= self.max_hold
        if held and change >= 1:
            return Decision(speed, True, "small change after hold")
        return Decision(speed, False, "change too small")

    def mark_sent(self, now: float, speed: float) -> None:
        self.last_sent = speed
        self.last_sent_at = now
