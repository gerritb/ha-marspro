import asyncio
import unittest

from _load import load

alarms = load("alarms")


class SnapshotTest(unittest.TestCase):
    def test_reads_alarm_fields_and_keeps_zero(self):
        frame = {"dehumidifier": {"alarm": 5}, "fan": {"alarm": 0},
                 "light": {"on": 1}, "sensor": 3}
        snap = alarms.alarm_snapshot(frame)
        self.assertEqual(snap, {"dehumidifier": 5, "fan": 0})
        self.assertEqual(alarms.active_alarms(snap), {"dehumidifier": 5})

    def test_garbage_is_empty(self):
        self.assertEqual(alarms.alarm_snapshot(None), {})

    def test_alarm_text(self):
        self.assertEqual(alarms.alarm_text("dehumidifier", 5), "Water bucket full")
        self.assertEqual(alarms.alarm_text("blower", 3), "Device disconnected")
        self.assertEqual(alarms.alarm_text("blower", 99), "Unknown fault code 99")


class TrackerTest(unittest.TestCase):
    def test_first_frame_is_baseline_then_one_event_per_new_id(self):
        t = alarms.AlarmTracker()
        frame = {"alarmLast": {"id": 1, "epoch": 10, "devType": 26}}
        self.assertIsNone(t.observe("S", frame))
        self.assertIsNone(t.observe("S", frame))
        event = t.observe("S", {"alarmLast": {"id": 2, "epoch": 20, "devType": 26}})
        self.assertEqual(event["alarm_id"], 2)
        self.assertEqual(event["device"], "dehumidifier")
        self.assertIsNone(t.observe("S", {"alarmLast": {"id": 2}}))

    def test_ignores_frames_without_marker(self):
        self.assertIsNone(alarms.AlarmTracker().observe("S", {"light": {}}))


class AlarmLogTest(unittest.TestCase):
    REPLY = {"code": 200, "data": {"count": 2, "list": [
        {"alarmType": 3, "devType": 19, "epoch": 1, "id": 47},
        {"alarmType": 5, "devType": 26, "epoch": 2, "id": 48},
    ]}}

    def test_prefers_matching_id(self):
        detail = alarms.parse_alarm_log(self.REPLY, 48)
        self.assertEqual(detail["cause"], "Water bucket full")

    def test_falls_back_to_first_record(self):
        self.assertEqual(alarms.parse_alarm_log(self.REPLY, 999)["alarm_id"], 47)

    def test_refused_or_empty(self):
        self.assertIsNone(alarms.parse_alarm_log({"code": 500}))
        self.assertIsNone(alarms.parse_alarm_log({"code": 200, "data": {"list": []}}))

    def test_resolve_cause_enriches_or_passes_through(self):
        class Mqtt:
            def __init__(self, reply):
                self.reply = reply

            async def request(self, *args, **kwargs):
                return self.reply

        payload = {"alarm_id": 48}
        out = asyncio.run(alarms.resolve_alarm_cause(Mqtt(self.REPLY), "S", "IHUB10", payload))
        self.assertEqual(out["cause"], "Water bucket full")
        self.assertNotIn("cause", payload)  # original left untouched
        out = asyncio.run(alarms.resolve_alarm_cause(Mqtt(None), "S", "IHUB10", payload))
        self.assertIs(out, payload)


if __name__ == "__main__":
    unittest.main()
