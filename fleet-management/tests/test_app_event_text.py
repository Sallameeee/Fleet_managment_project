"""Trip debug shows the driver app's events as plain sentences."""
import os
import sys
import unittest

sys.path.insert(0, os.path.dirname(os.path.dirname(os.path.abspath(__file__))))
import app_event_text as T  # noqa: E402


class Describe(unittest.TestCase):
    def test_known_types_are_sentences(self):
        self.assertIn("would need 420 km/h", T.describe("gate.impossible_speed", {"implied_kmh": 420, "dist_m": 600, "elapsed_s": 5}))
        self.assertIn("OFF", T.describe("perm.location", {"permission": "always", "location_service_on": False}))
        self.assertIn("Battery optimisation is ON", T.describe("perm.battery_opt", {"exempt": False}))
        self.assertIn("background", T.describe("lifecycle.paused"))
        self.assertIn("Uploaded 6 buffered fixes", T.describe("queue.sent", {"count": 6, "ms": 230, "sent_total": 40}))

    def test_app_message_kept_and_unknown_falls_back(self):
        s = T.describe("stop.arrived", {"stop_id": "x"}, "arrived at qa_ Stop 2: stood still 12 s (medium confidence)")
        self.assertTrue(s.startswith("Phone: arrived at the stop — arrived at qa_ Stop 2"))
        self.assertEqual(T.describe("something.new", {}, "raw msg"), "raw msg")
        self.assertEqual(T.describe("something.new"), "something.new")
        self.assertEqual(T.describe("gate.zzz"), "GPS fix rejected (zzz).")


    def test_readiness_and_update_events(self):
        s = T.describe("ready.check", {"context": "pre_trip", "ready_count": 10, "total": 12, "blocking": ["location_on"],
                                       "warnings": ["battery_saver"]}, "10/12 ready (pre trip, open)")
        self.assertEqual(s, "Phone readiness check before starting the trip: 10 of 12 ready. Must fix: location services. "
                            "Warnings: power saving mode off.")
        self.assertIn("'Start anyway'", T.describe("ready.override", {"keys": ["location_permission"], "warnings": []}))
        self.assertIn("location access for the app", T.describe("ready.override", {"keys": ["location_permission"]}))
        self.assertIn("location services were turned OFF", T.describe("ready.trip_broken", {"key": "location_on"}))
        self.assertIn("is fine again", T.describe("ready.trip_restored", {"key": "battery_saver"}))
        self.assertIn("auto-start", T.describe("ready.confirmed", {"key": "autostart"}))
        self.assertIn("warnings not fixed: battery level", T.describe("ready.skip", {"keys": ["battery_level"]}))
        self.assertEqual(T.describe("update.downloaded", {"version": "1.3.1"}), "New version downloaded and its SHA-256 checked (1.3.1).")
        self.assertEqual(T.describe("update.failed", {"version": "1.3.1"}, "cancelled by driver"), "Update failed (1.3.1). — cancelled by driver")


if __name__ == "__main__":
    unittest.main()
