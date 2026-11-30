"""Learning ETA: data cleaning, sample extraction, robust statistics, the
layered prediction (calibration, blending by measured accuracy, delays) and
the accuracy metrics. Pure functions — no database, no network."""
import os
import random
import sys
import unittest
from datetime import datetime, timedelta, timezone

HERE = os.path.dirname(os.path.abspath(__file__))
sys.path.insert(0, os.path.dirname(HERE))
sys.path.insert(0, HERE)

import eta_learn as el  # noqa: E402
import eta_metrics as em  # noqa: E402
import eta_predict as ep  # noqa: E402
import gps_filter as gf  # noqa: E402
import gps_sim as g  # noqa: E402
import mapbox_eta  # noqa: E402
import route_match as rmatch  # noqa: E402
import stop_progress as sp  # noqa: E402

UTC = timezone.utc
A = (30.0444, 31.2357)


def line_route(n=4, step=1500):
    pts = [g.offset(A, 0, i * step) for i in range(n)]
    stops = g.stops_from(pts)
    return stops, rmatch.prepare([[p[1], p[0]] for p in pts], stops)


def drive(stops, t0, kmh=36, dwell=40, seed=1, **kw):
    tr = g.Track(g.offset(A, 0, -300), t0, seed=seed, sigma_m=kw.get("sigma", 8.0))
    for s in stops:
        tr.drive((s["lat"], s["lng"]), kmh).dwell(dwell)
    return tr.fixes


class Buckets(unittest.TestCase):
    def test_egypt_weekend_and_time_of_day(self):
        fri = datetime(2026, 11, 27, 8, 0, tzinfo=el.LOCAL_TZ)   # Friday
        sun = datetime(2026, 11, 29, 8, 0, tzinfo=el.LOCAL_TZ)   # Sunday
        self.assertEqual(el.day_type(fri), "weekend")
        self.assertEqual(el.day_type(fri + timedelta(days=1)), "weekend")  # Saturday
        self.assertEqual(el.day_type(sun), "work")
        self.assertEqual(el.tod(sun), "am_peak")
        self.assertEqual(el.tod(sun.replace(hour=15)), "pm_peak")
        self.assertEqual(el.tod(sun.replace(hour=11)), "midday")
        self.assertEqual(el.tod(sun.replace(hour=6)), "early")
        # UTC input is judged in Cairo time (05:30 UTC = 07:30 Cairo in winter)
        self.assertEqual(el.tod(datetime(2026, 11, 29, 5, 30, tzinfo=UTC)), "am_peak")


class Cleaning(unittest.TestCase):
    def setUp(self):
        self.stops, _ = line_route()
        self.fixes = drive(self.stops, datetime(2026, 11, 29, 5, 0, tzinfo=UTC))
        self.acc, _ = gf.filter_fixes(self.fixes)

    def verdict(self, trip=None, fixes=None, **kw):
        return el.assess_trip(trip or {"status": "completed"}, fixes=fixes if fixes is not None else self.fixes,
                              stops=self.stops, accepted=self.acc if fixes is None else None, **kw)

    def test_real_trip_is_eligible(self):
        v = self.verdict()
        self.assertTrue(v["eligible"], v)

    def test_admin_test_flag_and_qa_accounts(self):
        self.assertIn("marked_test", self.verdict({"status": "completed", "is_test": True})["reasons"])
        self.assertIn("qa_account", self.verdict(names=("qa_drv1_u",))["reasons"])
        self.assertIn("qa_account", self.verdict(org_slug="qa-longrun-uni")["reasons"])
        self.assertIn("not_completed", self.verdict({"status": "cancelled"})["reasons"])

    def test_simulator_signs(self):
        mock = [dict(f, mocked=True) for f in self.fixes]
        self.assertIn("mock_location", self.verdict(fixes=mock)["reasons"])
        emu = [dict(f, lat=37.4219983 + i * 1e-5, lng=-122.084) for i, f in enumerate(self.fixes)]
        self.assertIn("emulator_location", self.verdict(fixes=emu)["reasons"])
        const = [dict(f, speed=10.0 if f["speed"] > 2 else 0.0, accuracy=5.0) for f in self.fixes]
        r = self.verdict(fixes=const)["reasons"]
        self.assertIn("constant_speed", r)
        self.assertIn("constant_accuracy", r)

    def test_poor_gps(self):
        few = self.fixes[:10]
        self.assertIn("poor_gps", self.verdict(fixes=few)["reasons"])
        bad = [dict(f, accuracy=80.0 + (i % 7)) for i, f in enumerate(self.fixes)]
        self.assertIn("poor_gps", self.verdict(fixes=bad)["reasons"])
        self.assertIn("poor_gps", self.verdict(fixes=[])["reasons"])


class Learning(unittest.TestCase):
    def test_samples_from_a_replayed_trip(self):
        stops, route = line_route(4)
        fixes = drive(stops, datetime(2026, 11, 29, 5, 0, tzinfo=UTC), kmh=36, dwell=40)
        acc, _ = gf.filter_fixes(fixes)
        st = el.replay(stops, acc, sp.config(), route)
        samples = el.extract_samples(stops, el.stop_times(st, stops), route)
        travel = [s for s in samples if s["kind"] == "travel"]
        dwell = [s for s in samples if s["kind"] == "dwell"]
        self.assertEqual(len(travel), 3)
        self.assertEqual(len(dwell), 2)              # not the first or last stop
        for s in travel:                              # 1500 m at ~36 km/h = ~150 s
            self.assertAlmostEqual(s["distance_m"], 1500, delta=5)
            self.assertTrue(100 < s["duration_s"] < 220, s["duration_s"])
        for s in dwell:
            self.assertTrue(20 < s["duration_s"] < 70, s["duration_s"])

    def _samples(self, n, base, when, rng, kind="travel", a="s1", b="s2", spread=0.08):
        return [{"kind": kind, "from_stop_id": a, "to_stop_id": b, "trip_id": f"t{i}",
                 "started_at": when - timedelta(days=i), "day_type": el.day_type(when - timedelta(days=i)),
                 "tod": el.tod(when - timedelta(days=i)), "distance_m": 1500.0 if kind == "travel" else None,
                 "duration_s": base * (1 + rng.gauss(0, spread))} for i in range(n)]

    def test_trust_threshold_and_fallback(self):
        rng = random.Random(1)
        when = datetime(2026, 11, 29, 7, 30, tzinfo=el.LOCAL_TZ)
        model = el.build_model(el.mark_outliers(self._samples(4, 300, when, rng)), now=when)
        self.assertIsNone(el.lookup(model, "travel", "s1", "s2", when))   # 4 < MIN_SAMPLES
        model = el.build_model(el.mark_outliers(self._samples(12, 300, when, rng)), now=when)
        st = el.lookup(model, "travel", "s1", "s2", when)
        self.assertIsNotNone(st)
        self.assertAlmostEqual(st["median"], 300, delta=25)

    def test_outliers_do_not_move_the_median(self):
        rng = random.Random(2)
        when = datetime(2026, 11, 29, 7, 30, tzinfo=el.LOCAL_TZ)
        s = self._samples(20, 300, when, rng)
        s[3]["duration_s"] = 2400.0     # a breakdown
        s[7]["duration_s"] = 30.0       # implausible: 180 km/h
        el.mark_outliers(s)
        self.assertTrue(s[3]["outlier"])
        self.assertTrue(s[7]["outlier"])
        self.assertEqual(sum(1 for x in s if x["outlier"]), 2)
        model = el.build_model(s, now=when)
        self.assertAlmostEqual(el.lookup(model, "travel", "s1", "s2", when)["median"], 300, delta=25)

    def test_recent_trips_weigh_more(self):
        when = datetime(2026, 11, 29, 7, 30, tzinfo=el.LOCAL_TZ)
        old = [{"kind": "travel", "from_stop_id": "a", "to_stop_id": "b", "trip_id": f"o{i}", "distance_m": None,
                "started_at": when - timedelta(days=120 + i), "day_type": "work", "tod": "am_peak", "duration_s": 600.0}
               for i in range(10)]
        new = [dict(o, trip_id=f"n{i}", started_at=when - timedelta(days=i), duration_s=300.0) for i, o in enumerate(old[:6])]
        model = el.build_model(old + new, now=when)
        st = model["groups"]["travel|a|b|work|*"]
        self.assertEqual(st["median"], 300.0)   # 6 recent beat 10 four-month-old ones

    def test_weighted_quantiles(self):
        self.assertEqual(el.weighted_quantiles([1, 2, 3, 4, 5], [1] * 5, (0.5,)), [3])
        self.assertEqual(el.weighted_quantiles([1, 100], [9, 1], (0.5,)), [1])


class Prediction(unittest.TestCase):
    def ctx(self, **kw):
        stops = [{"id": f"s{i}", "name": f"S{i}", "stop_order": i, "dwell_s": 60} for i in range(1, 5)]
        base = {"now": datetime(2026, 11, 29, 5, 30, tzinfo=UTC), "stops": stops, "k": 1, "at_stop": False,
                "arrived_at": None, "dep_prev_at": datetime(2026, 11, 29, 5, 29, tzinfo=UTC), "rem_m": 750.0,
                "first_m": 1500.0, "stretch_m": [1500.0, 1500.0, 1500.0, None], "speed": 10.0}
        base.update(kw)
        return base

    def test_live_only_is_approximate(self):
        p = ep.predict(self.ctx(), None, None, None)
        self.assertEqual([r["stop_id"] for r in p["stops"]], ["s2", "s3", "s4"])
        self.assertAlmostEqual(p["stops"][0]["eta_s"], 75, delta=1)
        self.assertTrue(all(r["approx"] for r in p["stops"]))
        self.assertEqual(set(p["stops"][0]["sources"]), {"live"})

    def test_at_stop_is_zero(self):
        p = ep.predict(self.ctx(at_stop=True, arrived_at=datetime(2026, 11, 29, 5, 29, 30, tzinfo=UTC), rem_m=5.0), None, None, None)
        self.assertEqual(p["stops"][0]["eta_s"], 0)
        self.assertTrue(p["stops"][0]["at_stop"])
        self.assertFalse(p["stops"][0]["approx"])

    def _model(self, med=240.0):
        when = datetime(2026, 11, 29, 5, 30, tzinfo=UTC)
        s = []
        for a, b in (("s1", "s2"), ("s2", "s3"), ("s3", "s4")):
            for i in range(10):
                s.append({"kind": "travel", "from_stop_id": a, "to_stop_id": b, "trip_id": f"t{i}", "distance_m": 1500.0,
                          "started_at": when - timedelta(days=i), "day_type": el.day_type(when), "tod": el.tod(when),
                          "duration_s": med})
        return el.build_model(s, now=when)

    def test_history_used_and_weights_follow_measured_accuracy(self):
        model = self._model()
        mb = {"cur": {"s": 60.0, "rem_m": 750.0}, "legs": {"s2>s3": 120.0, "s3>s4": 120.0}}
        p0 = ep.predict(self.ctx(), model, mb, None)
        self.assertEqual(set(p0["stops"][2]["sources"]), {"live", "mapbox", "history"})
        # Measured: history 5 % off, Mapbox 30 % off and biased early -> history dominates.
        acc = {"route": {"history": {"n": 200, "rel": 0.05, "bias": 0.0, "rel_db": 0.05},
                         "mapbox": {"n": 200, "rel": 0.30, "bias": -0.30, "rel_db": 0.08},
                         "live": {"n": 200, "rel": 0.40, "bias": 0.0, "rel_db": 0.40}}}
        p1 = ep.predict(self.ctx(), model, mb, acc)
        w = p1["stops"][2]["weights"]
        self.assertGreater(w["history"], w.get("mapbox", 0))
        self.assertNotIn("live", w)                     # 8x worse than the best: left out of the blend ...
        self.assertIn("live", p1["stops"][2]["sources"])  # ... but still recorded and measured
        # Mapbox calibrated: its -30 % bias is removed (sources keep raw values below the blend).
        self.assertGreater(p1["stops"][2]["sources"]["mapbox"], 400)

    def test_calibration_levels(self):
        acc = {"route": {"mapbox": {"n": 100, "rel": 0.2, "bias": 0.0, "rel_db": 0.2}},
               "stop": {"s3": {"mapbox": {"n": 100, "rel": 0.2, "bias": -0.2, "rel_db": 0.05}}}}
        rel, b = ep.calibration(acc, "mapbox", "s3")
        self.assertLess(rel, 0.1)
        self.assertLess(b, -0.15)
        rel2, b2 = ep.calibration(acc, "mapbox", "s4")
        self.assertAlmostEqual(b2, 0.0, delta=1e-9)

    def test_unusual_delay_moves_the_eta_at_once(self):
        model = self._model(150.0)
        now = datetime(2026, 11, 29, 5, 30, tzinfo=UTC)
        normal = ep.predict(self.ctx(dep_prev_at=now - timedelta(seconds=75), speed=10.0), model, None, None)
        self.assertIsNone(normal["delay"])
        stuck = ep.predict(self.ctx(dep_prev_at=now - timedelta(seconds=375), speed=0.3), model, None, None)
        self.assertIsNotNone(stuck["delay"])
        self.assertGreaterEqual(stuck["delay"]["late_s"], 290)
        self.assertGreater(stuck["stops"][0]["eta_s"], normal["stops"][0]["eta_s"] + 200)

    def test_context_from_the_stop_rule(self):
        stops, route = line_route(4)
        fixes = drive(stops[:2], datetime(2026, 11, 29, 5, 0, tzinfo=UTC))
        tr = g.Track((stops[1]["lat"], stops[1]["lng"]), el._parse(fixes[-1]["recorded_at"]), seed=3, sigma_m=5)
        tr.drive(g.offset(A, 0, 2250), 36)
        acc, _ = gf.filter_fixes(fixes + tr.fixes)
        st = sp.new_state()
        for f in acc:
            st, _ = sp.step(st, stops, f, sp.config(), route)
        ctx = ep.context_from_state(st, stops, route, el._parse(acc[-1]["recorded_at"]))
        self.assertEqual(ctx["k"], 2)
        self.assertAlmostEqual(ctx["rem_m"], 750, delta=40)
        self.assertIsNotNone(ctx["dep_prev_at"])
        self.assertAlmostEqual(ctx["first_m"], 1500, delta=5)


class Metrics(unittest.TestCase):
    def test_records_at_horizons(self):
        actual = datetime(2026, 11, 29, 6, 0, tzinfo=UTC)
        snaps = [{"made_at": actual - timedelta(minutes=m), "blended_s": m * 60 + 30, "mapbox_s": m * 60 - 90,
                  "history_s": None, "live_s": m * 60} for m in range(1, 35)]
        recs = em.accuracy_records(snaps, actual)
        self.assertEqual(sorted({r["horizon_min"] for r in recs}), [5, 10, 15, 30])
        b10 = next(r for r in recs if r["horizon_min"] == 10 and r["source"] == "blended")
        self.assertEqual(b10["error_s"], 30.0)
        self.assertFalse(any(r["source"] == "history" for r in recs))
        s = em.summarize([r for r in recs if r["source"] == "mapbox"])
        self.assertEqual(s["within_2min_pct"], 100.0)
        self.assertEqual(s["bias_s"], -90.0)

    def test_route_accuracy_levels(self):
        now = datetime(2026, 11, 29, 6, 0, tzinfo=UTC)
        recs = [{"source": "mapbox", "stop_id": "s2", "tod": "am_peak", "made_at": (now - timedelta(minutes=10)).isoformat(),
                 "actual_at": now.isoformat(), "error_s": -120.0} for _ in range(5)]
        acc = em.route_accuracy(recs, now=now)
        self.assertEqual(acc["route"]["mapbox"]["n"], 5)
        self.assertAlmostEqual(acc["stop"]["s2"]["mapbox"]["bias"], -0.2)
        self.assertIn("s2|am_peak", acc["stop_tod"])

    def test_org_line_hidden_until_meaningful(self):
        now = datetime(2026, 11, 29, 6, 0, tzinfo=UTC)
        rec = lambda d, e: {"source": "blended", "horizon_min": 10, "actual_at": (now - timedelta(days=d)).isoformat(), "error_s": e}
        self.assertEqual(em.org_line([rec(1, 30)] * 10, now=now)["status"], "collecting")
        cur = [rec(1, 30)] * 40 + [rec(2, 400)] * 10        # 80 %
        prev = [rec(30, 30)] * 30 + [rec(31, 400)] * 20     # 60 %
        line = em.org_line(cur + prev, now=now)
        self.assertEqual(line["status"], "ready")
        self.assertEqual(line["pct"], 80)
        self.assertEqual(line["trend"], "up")

    def test_week_starts_on_saturday(self):
        self.assertEqual(em.week_start(datetime(2026, 11, 29, 6, tzinfo=UTC)), "2026-11-28")  # Sunday -> Saturday
        self.assertEqual(em.week_start(datetime(2026, 11, 28, 6, tzinfo=UTC)), "2026-11-28")


class MapboxBudget(unittest.TestCase):
    def setUp(self):
        self.calls = []
        self._dir = mapbox_eta.directions
        self._en = mapbox_eta.enabled
        mapbox_eta.directions = lambda pts: self.calls.append(pts) or [100.0] * (len(pts) - 1)
        mapbox_eta.enabled = lambda: True

    def tearDown(self):
        mapbox_eta.directions = self._dir
        mapbox_eta.enabled = self._en

    def test_refresh_is_cached_and_capped(self):
        stops = [{"id": f"s{i}", "lat": 30.0 + i * 0.01, "lng": 31.0} for i in range(6)]
        cache = {}
        t = 1_000_000.0
        mapbox_eta.refresh(cache, (30.0, 31.0), stops, 1, 800.0, False, now=t)
        first = len(self.calls)
        self.assertGreaterEqual(first, 1)
        mapbox_eta.refresh(cache, (30.0, 31.0), stops, 1, 700.0, False, now=t + 30)
        self.assertLessEqual(len(self.calls), first + 1)        # current leg cached for 3 min
        view = mapbox_eta.for_predict(cache, 1)
        self.assertEqual(view["cur"]["s"], 100.0)
        for i in range(200):                                       # a whole hour of refreshes
            mapbox_eta.refresh(cache, (30.0, 31.0), stops, 1, 700.0, False, now=t + 60 + i * 15)
        self.assertLessEqual(len(self.calls), mapbox_eta.MAX_PER_TRIP_HOUR + 1)

    def test_no_token_no_calls(self):
        mapbox_eta.enabled = self._en
        os.environ.pop("MAPBOX_TOKEN", None)
        os.environ.pop("MAPBOX_ACCESS_TOKEN", None)
        self.assertIsNone(self._dir([(30.0, 31.0), (30.1, 31.0)]))


if __name__ == "__main__":
    unittest.main()
