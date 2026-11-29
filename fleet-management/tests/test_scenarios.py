"""Every scenario of the catalog (tests/scenarios.py) through the real server
pipeline (gps_filter -> stop_progress) must decide as expected, and stay
robust over other noise seeds."""
import os
import sys
import unittest

sys.path.insert(0, os.path.dirname(os.path.abspath(__file__)))
import scenarios as S  # noqa: E402


class ScenarioCatalog(unittest.TestCase):
    def test_every_scenario_decides_as_expected(self):
        for sc in S.SCENARIOS:
            with self.subTest(sc["id"], title=sc["title"]):
                self.assertEqual(S.check(sc, S.run(sc)), [])

    def test_robust_over_noise_seeds(self):
        # 10 more noise seeds per scenario; allow at most 1 miss in 10 for the
        # few physically ambiguous ones (a 10 s pickup at a 5 s fix cadence,
        # a 5 km/h crawl or stop-and-go jam with noisy device speed), none elsewhere.
        ambiguous = {"A7", "B3", "B4", "C4"}
        for sid, ok, tot, fails in S.robustness(10):
            with self.subTest(sid):
                self.assertGreaterEqual(ok, tot - (1 if sid in ambiguous else 0), fails)

    def test_ids_unique(self):
        ids = [s["id"] for s in S.SCENARIOS]
        self.assertEqual(len(ids), len(set(ids)))


if __name__ == "__main__":
    unittest.main()
