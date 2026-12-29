import unittest

from _load import load

logic = load("climate_logic")

# Blocks as captured from Mabel (CB43, fw 4.4).
FIXED = {"modeType": 8, "minSpeed": 25, "maxSpeed": 99, "mOnOff": 1, "mLevel": 25}
AUTO = {"modeType": 13, "minSpeed": 25, "mOnOff": 1, "mLevel": 25}
MANUAL = {"minSpeed": 25, "mOnOff": 1, "mLevel": 74}
OFF = {"minSpeed": 25, "mLevel": 25}


class ReadTest(unittest.TestCase):
    def test_hvac_mode(self):
        self.assertEqual(logic.hvac_mode(FIXED), "auto")
        self.assertEqual(logic.hvac_mode(MANUAL), "fan_only")
        self.assertEqual(logic.hvac_mode(OFF), "off")
        self.assertIsNone(logic.hvac_mode(None))

    def test_preset(self):
        self.assertEqual(logic.preset(FIXED), "Humidity priority")
        self.assertEqual(logic.preset(AUTO), "Temp & Humidity")
        self.assertIsNone(logic.preset(MANUAL))

    def test_fan_mode(self):
        self.assertEqual(logic.fan_mode(AUTO), "auto")
        self.assertEqual(logic.fan_mode(FIXED), "full")      # 99 -> nearest 100
        self.assertEqual(logic.fan_mode(MANUAL), "high")     # 74 is nearest 80
        self.assertIsNone(logic.fan_mode(OFF))

    def test_action(self):
        self.assertEqual(logic.hvac_action(FIXED, {"on": 1, "level": 99}), "fan")
        self.assertEqual(logic.hvac_action(FIXED, {"on": 1, "level": 25}), "idle")
        self.assertEqual(logic.hvac_action(AUTO, {"on": 1, "level": 29}), "fan")
        self.assertEqual(logic.hvac_action(MANUAL, {"on": 1, "level": 74}), "fan")
        self.assertEqual(logic.hvac_action(OFF, {"level": 0}), "off")

    def test_active_targets(self):
        humi = {"targetDay": 53, "targetNight": 47, "deadband": 2}
        self.assertEqual(logic.active_period({"isDayEnvTarget": 1}), "day")
        self.assertEqual(logic.active_period({"isDayEnvTarget": 0}), "night")
        self.assertEqual(logic.active_period({}), "day")
        self.assertEqual(logic.active_target(humi, "day"), 53.0)
        self.assertEqual(logic.active_target(humi, "night"), 47.0)
        self.assertEqual(logic.target_field("night"), "targetNight")


class WriteTest(unittest.TestCase):
    def test_hvac_mode_changes(self):
        self.assertEqual(logic.change_for_hvac_mode("off"), ({}, ("mOnOff",)))
        self.assertEqual(logic.change_for_hvac_mode("fan_only"), ({"mOnOff": 1}, ("modeType",)))
        self.assertEqual(logic.change_for_hvac_mode("auto"), ({"mOnOff": 1, "modeType": 13}, ()))
        self.assertEqual(logic.change_for_hvac_mode("auto", "Humidity priority"),
                         ({"mOnOff": 1, "modeType": 8}, ()))
        with self.assertRaises(ValueError):
            logic.change_for_hvac_mode("heat")

    def test_preset_change(self):
        self.assertEqual(logic.change_for_preset("Cycle"), ({"mOnOff": 1, "modeType": 2}, ()))
        with self.assertRaises(ValueError):
            logic.change_for_preset("Turbo")

    def test_fan_mode_changes(self):
        self.assertEqual(logic.change_for_fan_mode(FIXED, "auto"), ({}, ("maxSpeed",)))
        self.assertEqual(logic.change_for_fan_mode(AUTO, "high"), ({"maxSpeed": 80}, ()))
        self.assertEqual(logic.change_for_fan_mode(MANUAL, "low"), ({"mLevel": 40}, ()))
        with self.assertRaises(ValueError):
            logic.change_for_fan_mode(MANUAL, "auto")   # no Auto speed in Manual
        with self.assertRaises(ValueError):
            logic.change_for_fan_mode(OFF, "high")


class HeaterSetpointTest(unittest.TestCase):
    def test_heater_gets_the_target(self):
        self.assertEqual(logic.heater_setpoint(24, 0.5, 15, 30), 24.0)
        self.assertEqual(logic.heater_setpoint(20, 0.5, 15, 30), 20.0)   # night
        self.assertEqual(logic.heater_setpoint(24.2, 0.5), 24.0)          # nearest step

    def test_clamped_to_heater_range(self):
        self.assertEqual(logic.heater_setpoint(12, 0.5, 15, 30), 15.0)
        self.assertEqual(logic.heater_setpoint(35, 0.5, 15, 30), 30.0)

    def test_unknown(self):
        self.assertIsNone(logic.heater_setpoint(None))

    def test_cooling_threshold(self):
        self.assertEqual(logic.cooling_threshold(24, 1), 25.0)
        self.assertEqual(logic.cooling_threshold(24, None), 25.0)
        self.assertIsNone(logic.cooling_threshold(None, 1))


class PsychrometricsTest(unittest.TestCase):
    def test_absolute_humidity(self):
        self.assertAlmostEqual(logic.absolute_humidity(20, 47), 8.1, places=1)
        self.assertAlmostEqual(logic.absolute_humidity(24, 54), 11.7, places=1)

    def test_rh_at_same_temperature_is_identity(self):
        self.assertAlmostEqual(logic.rh_at(24, 54, 24), 54.0, places=6)

    def test_heater_pulse_is_mostly_removed(self):
        # Live 2026-11-28: raw RH 54.5 % @ 23.4 °C -> 51.2 % @ 24.8 °C (-3.3)
        before = logic.rh_at(23.4, 54.5, 24)
        after = logic.rh_at(24.8, 51.2, 24)
        self.assertLess(abs(after - before), 1.0)

    def test_reachable_floor_from_room_air(self):
        # Night 2026-11-30: room 47 % @ 19.5 °C, tent target 20 °C, margin 3
        self.assertAlmostEqual(logic.reachable_floor(19.5, 47, 20, 3), 48.6, places=1)
        self.assertIsNone(logic.reachable_floor(None, 47, 20, 3))


if __name__ == "__main__":
    unittest.main()


class DayCycleTest(unittest.TestCase):
    def test_first_ten_minutes_of_each_hour(self):
        for minute, expected in ((16 * 60, True), (16 * 60 + 9.9, True), (16 * 60 + 10, False),
                                 (16 * 60 + 59, False), (17 * 60 + 3, True)):
            self.assertEqual(logic.day_cycle_on(minute, 10, 50, True), expected, minute)

    def test_off_at_night(self):
        self.assertFalse(logic.day_cycle_on(17 * 60, 10, 50, False))

    def test_zero_off_means_always_on_by_day(self):
        self.assertTrue(logic.day_cycle_on(17 * 60 + 30, 10, 0, True))

    def test_zero_or_bad_on_means_off(self):
        self.assertFalse(logic.day_cycle_on(17 * 60, 0, 50, True))
        self.assertFalse(logic.day_cycle_on(17 * 60, None, 50, True))


class DehumidifierStepTest(unittest.TestCase):
    # target 52, on above +1 (53), off below -2 (50), min on 15 min, min off 10 min
    def step(self, is_on, held_min, measured):
        return logic.dehumidifier_step(is_on, held_min * 60, measured, 52, 1, 2, 900, 600)[0]

    def test_switches_on_above_band_after_min_off(self):
        self.assertTrue(self.step(False, 20, 53.5))

    def test_stays_off_inside_band(self):
        self.assertFalse(self.step(False, 20, 53.0))
        self.assertFalse(self.step(False, 20, 51.0))

    def test_min_off_time_delays_switch_on(self):
        on, reason = logic.dehumidifier_step(False, 300, 56, 52, 1, 2, 900, 600)
        self.assertFalse(on)
        self.assertIn("minimum off", reason)

    def test_switches_off_below_band_after_min_on(self):
        self.assertFalse(self.step(True, 20, 49.5))

    def test_stays_on_inside_band(self):
        self.assertTrue(self.step(True, 20, 50.0))
        self.assertTrue(self.step(True, 20, 54.0))

    def test_min_on_time_delays_switch_off(self):
        on, reason = logic.dehumidifier_step(True, 120, 45, 52, 1, 2, 900, 600)
        self.assertTrue(on)
        self.assertIn("minimum on", reason)

    def test_no_reading_keeps_state(self):
        for state in (True, False):
            self.assertEqual(logic.dehumidifier_step(state, 9999, None, 52, 1, 2, 900, 600)[0], state)
            self.assertEqual(logic.dehumidifier_step(state, 9999, 50, None, 1, 2, 900, 600)[0], state)

    def test_last_night_cycles(self):
        """Replay shape of 2026-12-09: continuous drying pulls RH* ~1 %/10 min
        below target, the tent regains it ~0.5 %/10 min when off. The stage
        must cycle, never faster than the minimum times."""
        rh, on, held, switches, t = 55.0, False, 9999.0, [], 0
        for _ in range(6 * 60):            # 6 h in 1-min steps
            want = logic.dehumidifier_step(on, held, rh, 52, 1, 2, 900, 600)[0]
            if want != on:
                switches.append((t, held)); on, held = want, 0.0
            rh += -0.1 if on else 0.05
            held += 60; t += 1
        self.assertGreater(len(switches), 4)
        for _, h in switches[1:]:
            self.assertGreaterEqual(h, 600)
        self.assertTrue(49 < rh < 54)


class SmartOnHvacModeTest(unittest.TestCase):
    def test_auto_while_smart_runs_keeps_it(self):
        self.assertEqual(logic.smart_on_hvac_mode("auto", True, False), "keep")

    def test_auto_after_interruption_resumes(self):
        self.assertEqual(logic.smart_on_hvac_mode("auto", False, True), "resume")

    def test_auto_without_smart_history_is_controller(self):
        self.assertEqual(logic.smart_on_hvac_mode("auto", False, False), "controller")

    def test_off_and_fan_only_always_controller(self):
        for mode in ("off", "fan_only"):
            for running in (True, False):
                self.assertEqual(logic.smart_on_hvac_mode(mode, running, True), "controller")
