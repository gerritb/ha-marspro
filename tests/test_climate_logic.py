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


if __name__ == "__main__":
    unittest.main()
