"""Event engine (event_engine.py) — the pure severity rules: magnitude OR
duration, a value must be held 10 s, speeding judged in km/h over the limit
in force (rules v2), duration lifts one level at most, red never easier than
yellow. No database involved."""
import os
import sys
import unittest
from datetime import datetime, timedelta, timezone

HERE = os.path.dirname(os.path.abspath(__file__))
sys.path.insert(0, os.path.dirname(HERE))
sys.path.insert(0, HERE)
os.environ["LIFECYCLE_SWEEP"] = "0"

import fake_supabase  # noqa: E402

fake_supabase.install()

import event_engine as ee  # noqa: E402

T0 = datetime(2026, 12, 1, 7, 15, tzinfo=timezone.utc)
RULES = ee.merge_rules(None)


def speed_samples(kmh: list, limit: float = 80.0, every_s: int = 5) -> list:
    return [(T0 + timedelta(seconds=i * every_s), v, limit, 30.0, 31.0) for i, v in enumerate(kmh)]


class Speeding(unittest.TestCase):
    def test_far_over_the_limit_is_red(self):
        s = speed_samples([110, 110, 110])  # 37.5 % over 80 for 10 s
        r = ee.evaluate("speeding", RULES, start=T0, end=s[-1][0], samples=s)
        self.assertEqual(r["severity"], "red")
        self.assertEqual(r["levels"]["red"]["by"], "value")

    def test_one_fast_fix_is_not_a_level(self):
        s = speed_samples([85, 125, 85])  # a single spike: held value is 85
        self.assertEqual(ee.evaluate("speeding", RULES, start=T0, end=s[-1][0], samples=s)["severity"], "green")

    def test_slightly_over_for_long_stays_green(self):
        s = speed_samples([82] * 12 * 11)  # +2 km/h for 11 min: not a meaningful excess
        self.assertEqual(ee.evaluate("speeding", RULES, start=T0, end=s[-1][0], samples=s)["severity"], "green")

    def test_yellow_excess_for_long_becomes_red_one_level_only(self):
        s = speed_samples([92] * 12 * 11)  # +12 km/h (yellow) for 11 min
        r = ee.evaluate("speeding", RULES, start=T0, end=s[-1][0], samples=s)
        self.assertEqual(r["severity"], "red")
        self.assertEqual(r["levels"]["yellow"]["by"], "value")
        self.assertEqual(r["levels"]["red"]["by"], "minutes")
        s = speed_samples([86] * 12 * 11)  # +6 km/h for 11 min: below yellow, and time alone never makes it red
        self.assertNotEqual(ee.evaluate("speeding", RULES, start=T0, end=s[-1][0], samples=s)["severity"], "red")

    def test_low_limit_roads_are_tighter_and_the_bus_cap_is_red(self):
        s = speed_samples([52, 52, 52], limit=40.0)  # +12 on a 40 road
        self.assertEqual(ee.evaluate("speeding", RULES, start=T0, end=s[-1][0], samples=s)["severity"], "red")
        s = speed_samples([112, 112, 112], limit=120.0)  # under the road limit, over the bus cap
        r = ee.evaluate("speeding", RULES, start=T0, end=s[-1][0], samples=s)
        self.assertEqual(r["severity"], "red")
        self.assertEqual(r["levels"]["red"]["by"], "cap")

    def test_excess_works_for_any_limit(self):
        s = speed_samples([70, 70, 70], limit=50.0)  # +20 km/h over a 50 km/h limit
        self.assertEqual(ee.evaluate("speeding", RULES, start=T0, end=s[-1][0], samples=s)["severity"], "red")


class Durations(unittest.TestCase):
    def test_connection_lost_levels_by_time(self):
        self.assertEqual(ee.evaluate("connection_lost", RULES, start=T0, end=T0 + timedelta(minutes=2))["severity"], "green")
        r = ee.evaluate("connection_lost", RULES, start=T0, end=T0 + timedelta(minutes=25))
        self.assertEqual(r["severity"], "red")
        self.assertEqual(ee._dt(r["levels"]["yellow"]["at"]), T0 + timedelta(minutes=5))
        self.assertEqual(ee._dt(r["levels"]["red"]["at"]), T0 + timedelta(minutes=20))

    def test_offline_uses_the_connection_rules(self):
        self.assertEqual(ee.evaluate("offline", RULES, start=T0, end=T0 + timedelta(minutes=7))["severity"], "yellow")

    def test_trip_started_is_green_and_moved_without_trip_is_red(self):
        self.assertEqual(ee.evaluate("trip_started", RULES, start=T0)["severity"], "green")
        forced = {"red": {"at": T0, "by": "moved", "lat": None, "lng": None}}
        self.assertEqual(ee.evaluate("trip_not_started", RULES, start=T0, end=T0 + timedelta(minutes=1), forced=forced)["severity"], "red")


class Settings(unittest.TestCase):
    def test_saved_values_override_defaults(self):
        r = ee.merge_rules({"speeding": {"v": 2, "yellow": {"value": 12}}})
        self.assertEqual(r["speeding"]["yellow"]["value"], 12.0)
        self.assertEqual(r["speeding"]["red"]["value"], ee.DEFAULT_RULES["speeding"]["red"]["value"])

    def test_saved_percent_rules_are_not_read_as_km_h(self):
        r = ee.merge_rules({"speeding": {"yellow": {"value": 25}}})  # rules v1 (percent): defaults instead
        self.assertEqual(r["speeding"]["yellow"]["value"], ee.DEFAULT_RULES["speeding"]["yellow"]["value"])

    def test_off_route_tens_of_km_is_not_an_event(self):
        far = [(T0 + timedelta(seconds=i * 5), 14_000_000.0, None, 30.0, 31.0) for i in range(100)]
        self.assertTrue(ee.implausible(far))

    def test_red_never_easier_than_yellow(self):
        with self.assertRaises(ValueError):
            ee.validate_rules({"speeding": {"red": {"value": 5}}})
        with self.assertRaises(ValueError):
            ee.validate_rules({"trip_started": {"red": {"minutes": 5}}})

    def test_empty_switches_a_measure_off(self):
        merged = ee.validate_rules({"long_stop": {"red": {"minutes": None}}})
        self.assertIsNone(ee.merge_rules(merged)["long_stop"]["red"]["minutes"])


if __name__ == "__main__":
    unittest.main()
