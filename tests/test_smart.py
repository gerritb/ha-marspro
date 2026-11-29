import unittest

from _load import load

smart = load("smart")


class PidTest(unittest.TestCase):
    def test_at_target_sits_at_floor(self):
        pid = smart.Pid(kp=15, ki=0.02, kd=0)
        self.assertEqual(pid.step(0, 53.0, 53.0), smart.FLOOR)

    def test_below_target_stays_at_floor_without_winding_down(self):
        pid = smart.Pid(kp=15, ki=0.02, kd=0)
        for t in range(0, 3600, 10):
            out = pid.step(t, 48.0, 53.0)   # dry tent for an hour
        self.assertEqual(out, smart.FLOOR)
        self.assertEqual(pid.integral, 0.0)  # no negative wind-up
        # ...so a step above target reacts immediately.
        self.assertGreater(pid.step(3600, 55.0, 53.0), smart.FLOOR)

    def test_proportional_response(self):
        pid = smart.Pid(kp=15, ki=0.0, kd=0)
        self.assertAlmostEqual(pid.step(0, 55.0, 53.0), smart.FLOOR + 30)

    def test_clamped_and_integral_stops_at_ceiling(self):
        # Cap disabled: this test is about the integrator at the ceiling.
        pid = smart.Pid(kp=15, ki=0.02, kd=0, unreachable_cap=100)
        for t in range(0, 7200, 10):
            out = pid.step(t, 70.0, 53.0)    # very humid for two hours
        self.assertEqual(out, smart.CEILING)
        integral = pid.integral
        pid.step(7210, 70.0, 53.0)
        self.assertEqual(pid.integral, integral)  # no further wind-up
        # Recovers quickly once back at target.
        self.assertLess(pid.step(7220, 53.0, 53.0), smart.CEILING)

    def test_integral_builds_on_persistent_small_error(self):
        pid = smart.Pid(kp=5, ki=0.02, kd=0)
        first = pid.step(0, 54.0, 53.0)
        for t in range(10, 610, 10):
            out = pid.step(t, 54.0, 53.0)
        self.assertGreater(out, first + 10)   # 0.02 * 1 * 600 s = +12

    def test_no_ratchet_on_symmetric_error(self):
        # Live 2026-11-27: noise of +-1 %RH around target made the integrator
        # climb steadily (it only integrated the positive half). It must not.
        pid = smart.Pid(kp=15, ki=0.02, kd=0)
        for k, t in enumerate(range(0, 3600, 10)):
            pid.step(t, 54.0 + (1.0 if k % 2 else -1.0), 54.0)
        self.assertLess(pid.integral, 0.5)

    def test_integral_can_come_back_down(self):
        pid = smart.Pid(kp=15, ki=0.02, kd=0)
        for t in range(0, 600, 10):
            pid.step(t, 55.0, 54.0)          # builds up to ~12
        high = pid.integral
        for t in range(600, 900, 10):
            pid.step(t, 53.0, 54.0)          # below target: must unwind
        self.assertLess(pid.integral, high - 5)

    def test_derivative_on_measurement(self):
        pid = smart.Pid(kp=0, ki=0, kd=100)
        pid.step(0, 55.0, 53.0)
        rising = pid.step(10, 56.0, 53.0)      # +0.1 %/s * 100 = +10
        self.assertAlmostEqual(rising, smart.FLOOR + 10)
        # Changing the target alone does not kick the derivative.
        self.assertAlmostEqual(pid.step(20, 56.0, 40.0), smart.FLOOR)


class NightOf20261128Test(unittest.TestCase):
    """Replays the failure: blower pinned at 100 % for hours, RH overshoot."""

    def test_integrator_does_not_refill_while_saturated(self):
        # Target step 54 -> 47, plant cannot get below ~48 even at 100 %.
        pid = smart.Pid(kp=10, ki=0.02, kd=0)
        rh = 54.0
        for t in range(0, 3 * 3600, 10):
            rh = max(48.0, rh - 0.01)            # slow drift down to the plant limit
            pid.step(t, rh, 47.0)
        # Old code: I crept up to ~68 (I = span - P). Now it stays bounded by
        # what it had when saturation began, then leaks while unreachable.
        self.assertLess(pid.integral, 10)

    def test_unreachable_flag_and_fallback_to_p(self):
        # Temperature held at 21 by a heater, target 20: e = +1 forever.
        pid = smart.Pid(kp=10, ki=0.01, kd=0)
        pid.integral = 70.0                      # already wound up
        outputs = []
        for t in range(0, 4 * 3600, 10):
            outputs.append(pid.step(t, 21.0, 20.0))
        self.assertTrue(pid.unreachable)
        self.assertLess(outputs[-1], 40)         # ~ floor + P = 35, not 100
        self.assertEqual(outputs[0], smart.CEILING)

    def test_unreachable_clears_when_error_goes(self):
        pid = smart.Pid(kp=10, ki=0.01, kd=0)
        pid.integral = 70.0
        for t in range(0, 1200, 10):
            pid.step(t, 21.0, 20.0)
        self.assertTrue(pid.unreachable)
        pid.step(1210, 19.5, 20.0)
        self.assertFalse(pid.unreachable)

    def test_setpoint_ramp(self):
        ramp = smart.SetpointRamp(0.2 / 60)
        self.assertEqual(ramp.update(0, 54.0), 54.0)
        self.assertAlmostEqual(ramp.update(600, 47.0), 52.0)   # 10 min -> 2 %RH
        self.assertAlmostEqual(ramp.update(2400, 47.0), 47.0)  # arrived, no overshoot
        # Rising target = relieving for these loops: applied at once.
        self.assertAlmostEqual(ramp.update(2410, 54.0), 54.0)

    def test_controller_ramps_night_switch(self):
        c = smart.SmartController({"humi": {"kp": 10, "ki": 0, "kd": 0},
                                   "temp": {"kp": 10, "ki": 0, "kd": 0}},
                                  filter_tau=0)
        c.step(0, 0, {"humi": 54.0}, {"humi": 54})
        d = c.step(10, 10, {"humi": 54.0}, {"humi": 47})       # night starts
        self.assertLess(d.speed, 30)                           # no 25 + 70 jump
        self.assertAlmostEqual(c.loops["humi"].terms["target"], 54 - 0.2 / 6, places=2)


class NightOf20261129Test(unittest.TestCase):
    """Second night: anti-windup held, but P alone ran the blower 60-100 %
    for an unreachable 47 %, and the morning cooled against the heater."""

    def test_unreachable_output_is_capped(self):
        pid = smart.Pid(kp=10, ki=0.02, kd=0, unreachable_cap=50)
        outputs = [pid.step(t, 52.0, 47.0) for t in range(0, 3 * 3600, 10)]
        self.assertTrue(pid.unreachable)
        self.assertEqual(outputs[0], 75.0)          # 25 + 10*5 before detection
        self.assertEqual(outputs[-1], 50.0)         # capped once unreachable

    def test_cap_lifts_when_target_reached(self):
        pid = smart.Pid(kp=10, ki=0.02, kd=0, unreachable_cap=50)
        for t in range(0, 3600, 10):
            pid.step(t, 52.0, 47.0)
        self.assertTrue(pid.unreachable)
        pid.step(3610, 46.5, 47.0)
        self.assertFalse(pid.unreachable)
        self.assertEqual(pid.step(3620, 60.0, 47.0), smart.CEILING)  # full authority again

    def test_morning_cooling_threshold_jumps_with_the_heater(self):
        # Night: cooling above 21; 07:00 the target becomes 25 while the
        # heater lifts the tent to 24.3 within minutes.
        c = smart.SmartController({"humi": {"kp": 10, "ki": 0.02, "kd": 0},
                                   "temp": {"kp": 10, "ki": 0.01, "kd": 0}}, filter_tau=0)
        for t in range(0, 600, 10):
            c.step(t, t, {"temp": 20.5}, {"temp": 21.0})
        d = c.step(610, 610, {"temp": 24.3}, {"temp": 25.0})
        self.assertEqual(c.loops["temp"].terms["target"], 25.0)   # no ramp upward
        self.assertEqual(d.speed, 25)                              # nothing to cool

    def test_relieving_step_resets_integral(self):
        c = smart.SmartController({"humi": {"kp": 10, "ki": 0.02, "kd": 0},
                                   "temp": {"kp": 10, "ki": 0.01, "kd": 0}}, filter_tau=0)
        for t in range(0, 1800, 10):
            c.step(t, t, {"humi": 49.0}, {"humi": 47.0})       # night, wound up a bit
        self.assertGreater(c.loops["humi"].integral, 5)
        c.step(1810, 1810, {"humi": 49.0}, {"humi": 54.0})     # morning: target up 7
        self.assertEqual(c.loops["humi"].integral, 0.0)

    def test_loading_step_keeps_integral_and_ramps(self):
        c = smart.SmartController({"humi": {"kp": 10, "ki": 0.02, "kd": 0},
                                   "temp": {"kp": 10, "ki": 0.01, "kd": 0}}, filter_tau=0)
        for t in range(0, 600, 10):
            c.step(t, t, {"humi": 55.0}, {"humi": 54.0})
        before = c.loops["humi"].integral
        c.step(610, 610, {"humi": 55.0}, {"humi": 47.0})       # night: target down 7
        self.assertGreaterEqual(c.loops["humi"].integral, before)
        self.assertGreater(c.loops["humi"].terms["target"], 53.9)  # ramping, not jumped


class ControllerTest(unittest.TestCase):
    def make(self):
        # Pure P loops keep the arithmetic in these tests obvious.
        gains = {"humi": {"kp": 15, "ki": 0, "kd": 0}, "temp": {"kp": 10, "ki": 0, "kd": 0}}
        return smart.SmartController(gains, write_interval=30, min_delta=3,
                                     stale_after=120, max_hold=120, filter_tau=0)

    def test_larger_demand_wins(self):
        c = self.make()
        d = c.step(0, 0, {"humi": 55.0, "temp": 24.0}, {"humi": 53, "temp": 24})
        self.assertEqual(c.leader, "humi")
        self.assertEqual(d.speed, 55)          # 25 + 15*2
        self.assertTrue(d.write)
        c.mark_sent(0, d.speed)
        d = c.step(40, 40, {"humi": 53.0, "temp": 28.0}, {"humi": 53, "temp": 24})
        self.assertEqual(c.leader, "temp")

    def test_throttle_and_min_delta(self):
        c = self.make()
        d = c.step(0, 0, {"humi": 55.0}, {"humi": 53})
        c.mark_sent(0, d.speed)
        self.assertEqual(c.step(10, 10, {"humi": 57.0}, {"humi": 53}).reason, "throttled")
        self.assertEqual(c.step(40, 40, {"humi": 55.1}, {"humi": 53}).reason, "change too small")
        d = c.step(80, 80, {"humi": 57.0}, {"humi": 53})
        self.assertTrue(d.write)

    def test_stale_data_holds(self):
        c = self.make()
        d = c.step(500, 300, {"humi": 60.0}, {"humi": 53})
        self.assertFalse(d.write)
        self.assertIsNone(d.speed)
        self.assertIn("stale", d.reason)

    def test_missing_target(self):
        c = self.make()
        self.assertFalse(c.step(0, 0, {"humi": 60.0}, {}).write)

    def test_small_change_written_after_hold(self):
        c = self.make()
        d = c.step(0, 0, {"humi": 55.0}, {"humi": 53})      # 55
        c.mark_sent(0, d.speed)
        self.assertEqual(c.step(60, 60, {"humi": 55.1}, {"humi": 53}).reason, "change too small")
        d = c.step(130, 130, {"humi": 55.1}, {"humi": 53})  # 56.5 -> 56 or 57, held >120 s
        self.assertTrue(d.write)
        self.assertEqual(d.reason, "small change after hold")

    def test_prefilter_smooths_jumps(self):
        c = smart.SmartController({"humi": {"kp": 10, "ki": 0, "kd": 0},
                                   "temp": {"kp": 10, "ki": 0, "kd": 0}},
                                  filter_tau=30)
        c.step(0, 0, {"humi": 54.0}, {"humi": 54})
        d = c.step(10, 10, {"humi": 58.0}, {"humi": 54})    # +4 jump, filtered to +1
        self.assertEqual(c.loops["humi"].terms["filtered"], 55.0)
        self.assertEqual(d.speed, 35)

    def test_gain_change_applies(self):
        c = self.make()
        c.set_gain("humi", "kp", 5)
        self.assertEqual(c.step(0, 0, {"humi": 55.0}, {"humi": 53}).speed, 35)


if __name__ == "__main__":
    unittest.main()
