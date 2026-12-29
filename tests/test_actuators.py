import asyncio
import unittest

from _load import load

actuators = load("actuators")


class FakeHass:
    async def async_add_executor_job(self, func, *args):
        return func(*args)


class FakeMqtt:
    def __init__(self, config_reply=None):
        self.config_reply = config_reply
        self.published = []

    async def request(self, serial, model, method, params=None, timeout=3.0):
        return self.config_reply

    def publish(self, serial, model, method, params=None):
        self.published.append((method, params))


def config_reply(device):
    return {"method": "getConfigFile", "data": {"configFile": {"device": device}}}


class SetConfigFieldTest(unittest.TestCase):
    def run_set(self, state, **kwargs):
        return asyncio.run(actuators.async_set_config_field(
            FakeHass(), state, "S", "IHUB10", ["device", "fan"], **kwargs))

    def test_whole_block_is_written_back(self):
        mqtt = FakeMqtt(config_reply({"fan": {"mOnOff": 1, "mLevel": 3, "modeType": 3}}))
        notified = []
        state = {"mqtt": mqtt, "live_data": {}, "_notify": notified.append}
        self.assertTrue(self.run_set(state, changes={"shakeLevel": 10}, drop=("modeType",)))
        method, params = mqtt.published[-1]
        self.assertEqual(method, "setConfigField")
        self.assertEqual(params["keyPath"], ["device", "fan"])
        self.assertEqual(params["fan"], {"mOnOff": 1, "mLevel": 3, "shakeLevel": 10})
        self.assertEqual(notified, ["S"])

    def test_cache_is_used_and_updated_when_device_is_silent(self):
        cached = config_reply({"fan": {"mLevel": 2}})
        state = {"mqtt": FakeMqtt(None), "live_data": {"S": {"getConfigFile": cached}}}
        self.assertTrue(self.run_set(state, changes={"natural": 1}))
        self.assertEqual(actuators.cached_block(state, "S", ["device", "fan"]),
                         {"mLevel": 2, "natural": 1})

    def test_require_current_refuses_a_blind_write(self):
        mqtt = FakeMqtt(None)
        state = {"mqtt": mqtt, "live_data": {}}
        self.assertFalse(self.run_set(state, changes={"natural": 1}, require_current=True))
        self.assertEqual(mqtt.published, [])

    def test_partial_write_without_require_current(self):
        mqtt = FakeMqtt(None)
        self.assertTrue(self.run_set({"mqtt": mqtt, "live_data": {}}, changes={"mOnOff": 1}))
        self.assertEqual(mqtt.published[-1][1]["fan"], {"mOnOff": 1})

    def test_sub_key_edits_nested_block_and_keeps_the_rest(self):
        block = {"mOnOff": 1, "modeType": 2,
                 "cycleTime": {"openDur": 1800, "closeDur": 1800, "times": 24,
                               "weekmask": 127}}
        mqtt = FakeMqtt(config_reply({"fan": block}))
        state = {"mqtt": mqtt, "live_data": {}}
        self.assertTrue(self.run_set(state, changes={"openDur": 600},
                                     sub_key="cycleTime", require_current=True))
        params = mqtt.published[-1][1]
        self.assertEqual(params["keyPath"], ["device", "fan"])
        self.assertEqual(params["fan"]["modeType"], 2)
        self.assertEqual(params["fan"]["cycleTime"],
                         {"openDur": 600, "closeDur": 1800, "times": 24, "weekmask": 127})
        self.assertEqual(block["cycleTime"]["openDur"], 1800)  # reply not mutated

    def test_back_to_back_writes_do_not_undo_each_other(self):
        # The device keeps answering with the OLD block (not applied yet).
        stale = {"mOnOff": 1, "mLevel": 25, "minSpeed": 25, "modeType": 13}
        mqtt = FakeMqtt(config_reply({"fan": dict(stale)}))
        state = {"mqtt": mqtt, "live_data": {}}
        self.run_set(state, changes={"maxSpeed": 25}, require_current=True)  # auto off
        self.run_set(state, drop=("modeType",), require_current=True)       # manual
        self.run_set(state, changes={"mLevel": 100}, require_current=True)  # speed
        sent = mqtt.published[-1][1]["fan"]
        self.assertEqual(sent, {"mOnOff": 1, "mLevel": 100, "minSpeed": 25, "maxSpeed": 25})

    def test_pending_write_expires(self):
        clock = [1000.0]
        original = actuators._monotonic
        actuators._monotonic = lambda: clock[0]
        try:
            mqtt = FakeMqtt(config_reply({"fan": {"modeType": 13}}))
            state = {"mqtt": mqtt, "live_data": {}}
            self.run_set(state, drop=("modeType",), require_current=True)
            clock[0] += actuators.PENDING_WRITE_WINDOW + 1
            self.run_set(state, changes={"mLevel": 50}, require_current=True)
            # The device never applied the first write: after the window its
            # own block is believed again.
            self.assertEqual(mqtt.published[-1][1]["fan"], {"modeType": 13, "mLevel": 50})
        finally:
            actuators._monotonic = original

    def test_stale_config_reply_is_corrected_until_applied(self):
        mqtt = FakeMqtt(config_reply({"fan": {"modeType": 13}}))
        state = {"mqtt": mqtt, "live_data": {}}
        self.run_set(state, drop=("modeType",), require_current=True)
        stale = config_reply({"fan": {"modeType": 13}, "light": {"mLevel": 5}})
        actuators.apply_pending_writes(state, "S", stale)
        self.assertEqual(stale["data"]["configFile"]["device"]["fan"], {})
        self.assertEqual(stale["data"]["configFile"]["device"]["light"], {"mLevel": 5})
        applied = config_reply({"fan": {}})
        actuators.apply_pending_writes(state, "S", applied)
        self.assertEqual(state["_pending_writes"], {})  # device agrees: forgotten

    def test_manual_mode_is_modetype_absent(self):
        self.assertTrue(actuators.in_manual_mode({"mLevel": 100}))
        self.assertFalse(actuators.in_manual_mode({"modeType": 13}))
        self.assertFalse(actuators.in_manual_mode(None))  # unknown, not manual

    def test_light_timer_edit_keeps_everything_else(self):
        # Mabel's light block, as captured 2026-11-25.
        light = {"mLevel": 55, "mOnOff": 1, "modeType": 1,
                 "ppfdMaxBrightness": 100, "ppfdMinBrightness": 10,
                 "ppfdPeriod": [{"brightness": 20, "enabled": 1, "endTime": 72000,
                                 "startTime": 28800, "weekmask": 127}],
                 "timePeriod": [{"brightness": 51, "enabled": 1, "endTime": 3600,
                                 "startTime": 25200, "weekmask": 127}]}
        mqtt = FakeMqtt({"method": "getConfigFile", "data": {"configFile": {"device": {"light": light}}}})
        state = {"mqtt": mqtt, "live_data": {}}
        ok = asyncio.run(actuators.async_set_config_field(
            FakeHass(), state, "S", "CB43", ["device", "light"], require_current=True,
            transform=lambda b: actuators.with_time_period(b, 0, startTime=57600, endTime=14400)))
        self.assertTrue(ok)
        sent = mqtt.published[-1][1]["light"]
        self.assertEqual(sent["timePeriod"], [{"brightness": 51, "enabled": 1, "endTime": 14400,
                                               "startTime": 57600, "weekmask": 127}])
        self.assertEqual(sent["ppfdPeriod"], light["ppfdPeriod"])
        self.assertEqual(sent["modeType"], 1)
        self.assertEqual(light["timePeriod"][0]["startTime"], 25200)   # source not mutated

    def test_with_time_period_creates_missing_entry(self):
        block = actuators.with_time_period({"mLevel": 50}, 0, brightness=60)
        self.assertEqual(block["timePeriod"], [{"enabled": 1, "weekmask": 127, "brightness": 60}])
        self.assertIsNone(actuators.time_period({"timePeriod": []}))

    def test_no_connection(self):
        self.assertFalse(self.run_set({"mqtt": None}, changes={"mOnOff": 1}))


if __name__ == "__main__":
    unittest.main()
