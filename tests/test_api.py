import unittest

from _load import load

api = load("api")


def record(serial, ptype="MH-IHUB10"):
    return {"deviceSerialnum": serial, "productType": ptype, "deviceName": serial}


class FetchDevicesTest(unittest.TestCase):
    def make(self, pages_by_group, fail_on=None):
        client = api.MarsProAPI("e", "p")
        calls = []

        def post(path, body):
            calls.append((body["deviceProductGroup"], body["currentPage"]))
            if fail_on and (body["deviceProductGroup"], body["currentPage"]) == fail_on:
                raise OSError("boom")
            pages = pages_by_group.get(body["deviceProductGroup"], [])
            index = body["currentPage"] - 1
            items = pages[index] if index < len(pages) else []
            return {"code": "000", "data": {"list": items}}

        client._post = post
        return client, calls

    def test_reads_every_page(self):
        client, _ = self.make({0: [[record("A"), record("B")], [record("C")]]})
        self.assertEqual([d["serial"] for d in client.fetch_devices()], ["A", "B", "C"])

    def test_server_ignoring_paging_does_not_loop_or_duplicate(self):
        client, calls = self.make({0: [[record("A")]] * 50})
        self.assertEqual([d["serial"] for d in client.fetch_devices()], ["A"])
        self.assertEqual(sum(1 for g, _ in calls if g == 0), 2)

    def test_same_device_in_two_groups_is_listed_once(self):
        client, _ = self.make({0: [[record("A")]], 3: [[record("A"), record("Z")]]})
        self.assertEqual([d["serial"] for d in client.fetch_devices()], ["A", "Z"])

    def test_failure_past_page_one_keeps_what_was_read(self):
        client, _ = self.make({0: [[record("A")], [record("B")]]}, fail_on=(0, 2))
        self.assertEqual([d["serial"] for d in client.fetch_devices()], ["A"])

    def test_failure_on_page_one_still_raises(self):
        client, _ = self.make({}, fail_on=(0, 1))
        with self.assertRaises(OSError):
            client.fetch_devices()

    def test_model_is_derived_from_product_type(self):
        client, _ = self.make({0: [[record("A", "MH-CB43")]]})
        self.assertEqual(client.fetch_devices()[0]["model"], "CB43")


class AlarmFeedTest(unittest.TestCase):
    def test_shapes(self):
        self.assertTrue(api.parse_alarm_feed({"code": "000", "data": {"list": [1]}})["ok"])
        self.assertEqual(api.parse_alarm_feed({"code": "000", "data": [1, 2]})["count"], 2)
        self.assertFalse(api.parse_alarm_feed("nope")["ok"])


if __name__ == "__main__":
    unittest.main()
