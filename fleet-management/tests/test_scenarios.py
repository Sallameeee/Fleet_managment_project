"""Every scenario of the catalog (tests/scenarios.py) through the real server
pipeline (gps_filter -> stop_progress) must decide as expected, and stay
robust over other noise seeds — in the 2D rule (no route line) AND in route
mode (the route line given), where the route-aware scenarios G1-G6 also run."""
import os
import sys
import unittest

sys.path.insert(0, os.path.dirname(os.path.abspath(__file__)))
import scenarios as S  # noqa: E402

# Physically ambiguous at a 5 s fix cadence with noisy device speed: a 10 s
# pickup, a 5 km/h crawl, a stop-and-go jam, stops 45 m apart. At most 1 miss in 10.
AMBIGUOUS = {"A7", "B3", "B4", "C4"}


class ScenarioCatalog(unittest.TestCase):
    def test_every_scenario_decides_as_expected(self):
        for sc in S.legacy_scenarios():
            with self.subTest(sc["id"], title=sc["title"]):
                self.assertEqual(S.check(sc, S.run(sc)), [])

    def test_robust_over_noise_seeds(self):
        for sid, ok, tot, fails in S.robustness(10):
            with self.subTest(sid):
                self.assertGreaterEqual(ok, tot - (1 if sid in AMBIGUOUS else 0), fails)

    def test_ids_unique(self):
        ids = [s["id"] for s in S.SCENARIOS]
        self.assertEqual(len(ids), len(set(ids)))


class RouteModeCatalog(unittest.TestCase):
    def test_every_scenario_decides_as_expected_with_the_route(self):
        for sc in S.SCENARIOS:
            with self.subTest(sc["id"], title=sc["title"]):
                self.assertEqual(S.check(sc, S.run(sc, route_mode=True)), [])

    def test_route_mode_robust_over_noise_seeds(self):
        for sid, ok, tot, fails in S.robustness(10, route_mode=True):
            with self.subTest(sid):
                self.assertGreaterEqual(ok, tot - (1 if sid in AMBIGUOUS else 0), fails)

    def test_route_scenarios_need_the_route(self):
        # Without the route line the same traces are decided wrongly — this is
        # what the route awareness adds. Guards (G7, G8) are the opposite: the
        # plain rule already gets them right, and the route rule must too.
        for sc in S.SCENARIOS:
            if not sc.get("route_only") or sc.get("guard"):
                continue
            with self.subTest(sc["id"]):
                self.assertNotEqual(S.check(dict(sc, require=None), S.run(sc)), [])


if __name__ == "__main__":
    unittest.main()
