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


if __name__ == "__main__":
    unittest.main()
