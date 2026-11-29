import unittest

from _load import load

wake = load("wake")


class WakeTrackerTest(unittest.TestCase):
    def setUp(self):
        self.t = wake.WakeTracker(silence_gap=45, startup_grace=600,
                                  retry_delays=(20, 45))

    def test_first_frame_asleep_within_grace_starts_a_wake(self):
        self.assertTrue(self.t.observe("A", 0.0, False))
        self.assertTrue(self.t.tracking("A"))

    def test_awake_device_is_never_woken(self):
        self.assertFalse(self.t.observe("A", 0.0, True))

    def test_first_frame_after_grace_is_not_a_return(self):
        self.t.observe("B", 0.0, True)  # starts the clock
        self.assertFalse(self.t.observe("A", 700.0, False))

    def test_return_after_silence_starts_a_wake(self):
        self.t.observe("A", 0.0, True)
        self.assertFalse(self.t.observe("A", 10.0, False))  # no gap: deliberate off
        self.assertTrue(self.t.observe("A", 60.0, False))

    def test_no_second_sequence_while_one_runs(self):
        self.assertTrue(self.t.observe("A", 0.0, False))
        self.assertFalse(self.t.observe("A", 100.0, False))

    def test_retry_schedule_then_give_up(self):
        self.t.observe("A", 0.0, False)
        self.assertEqual(self.t.next_delay("A", False), 20)
        self.assertEqual(self.t.next_delay("A", False), 45)
        self.assertIsNone(self.t.next_delay("A", False))
        self.assertFalse(self.t.tracking("A"))

    def test_waking_up_ends_the_sequence(self):
        self.t.observe("A", 0.0, False)
        self.assertIsNone(self.t.next_delay("A", True))
        self.assertFalse(self.t.tracking("A"))

    def test_devices_are_independent(self):
        self.assertTrue(self.t.observe("A", 0.0, False))
        self.assertTrue(self.t.observe("B", 1.0, False))
        self.assertEqual(self.t.next_delay("A", False), 20)
        self.assertEqual(self.t.attempt_count("B"), 1)


if __name__ == "__main__":
    unittest.main()
