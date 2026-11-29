import unittest
from datetime import datetime, timedelta
from zoneinfo import ZoneInfo

from _load import load

daywindow = load("daywindow")

BERLIN = ZoneInfo("Europe/Berlin")


class NextOccurrenceTest(unittest.TestCase):
    def test_later_today(self):
        now = datetime(2026, 11, 26, 6, 0, tzinfo=BERLIN)
        self.assertEqual(daywindow.next_occurrence(25200, now),
                         datetime(2026, 11, 26, 7, 0, tzinfo=BERLIN))

    def test_already_passed_rolls_to_tomorrow(self):
        now = datetime(2026, 11, 26, 8, 0, tzinfo=BERLIN)
        self.assertEqual(daywindow.next_occurrence(25200, now),
                         datetime(2026, 11, 27, 7, 0, tzinfo=BERLIN))

    def test_grace_keeps_todays_edge_briefly(self):
        now = datetime(2026, 11, 26, 7, 0, 30, tzinfo=BERLIN)
        self.assertEqual(daywindow.next_occurrence(25200, now).day, 26)
        later = now + timedelta(minutes=1)
        self.assertEqual(daywindow.next_occurrence(25200, later).day, 27)

    def test_window_crossing_midnight(self):
        # Mabel: day 07:00 -> 01:00. At 23:00 the night starts at 01:00 tomorrow.
        now = datetime(2026, 11, 26, 23, 0, tzinfo=BERLIN)
        self.assertEqual(daywindow.next_occurrence(3600, now),
                         datetime(2026, 11, 27, 1, 0, tzinfo=BERLIN))

    def test_invalid(self):
        now = datetime(2026, 11, 26, tzinfo=BERLIN)
        self.assertIsNone(daywindow.next_occurrence(None, now))
        self.assertIsNone(daywindow.next_occurrence(86400, now))
        self.assertIsNone(daywindow.next_occurrence("x", now))


class DeviceTimezoneTest(unittest.TestCase):
    def test_from_json_string(self):
        dev = {"deviceInfo": '{"sys":{"timezone":"Europe/Berlin","ver":"4.4"}}'}
        self.assertEqual(daywindow.device_timezone(dev), "Europe/Berlin")

    def test_missing_or_garbage(self):
        self.assertIsNone(daywindow.device_timezone({}))
        self.assertIsNone(daywindow.device_timezone({"deviceInfo": "{not json"}))
        self.assertIsNone(daywindow.device_timezone({"deviceInfo": '{"sys":{}}'}))


if __name__ == "__main__":
    unittest.main()
