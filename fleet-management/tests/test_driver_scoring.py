"""Driver evaluation rules (driver_scoring.py, driver_scoring_text.py):
configuration bounds, confirmed speeding, shrinkage and minimum data, stars and
the severe cap, School owners, missed trips, exclusions, explainability text,
and the full backtest's fairness checks."""
import os
import sys
import unittest
from datetime import datetime, timedelta, timezone

HERE = os.path.dirname(os.path.abspath(__file__))
sys.path.insert(0, os.path.dirname(HERE))
sys.path.insert(0, HERE)

import driver_scoring as ds  # noqa: E402
import driver_scoring_text as tx  # noqa: E402

UTC = timezone.utc
T0 = datetime(2026, 11, 2, 5, 0, tzinfo=UTC)   # a Monday, 07:00 Cairo


def rec(i, crit, facts=None, days=0, missed=False):
    t = T0 + timedelta(days=days, hours=i % 3)
    return {"trip_id": f"t{i}", "started_at": t.isoformat(), "date": t.date().isoformat(),
            "criteria": {c: {"score": s, "conf": 1.0} for c, s in crit.items()}, "facts": facts or [], "missed": missed}


class Config(unittest.TestCase):
    def test_defaults_and_presets(self):
        c = ds.config()
        self.assertEqual(c["preset"], "balanced")
        self.assertEqual(c["weights"], ds.PRESETS["balanced"])
        self.assertEqual(c["speed_limit_kmh"], 80.0)
        self.assertEqual(c["pass_weight"], 0.5)
        self.assertEqual(ds.config(module="school")["pass_weight"], 1.0)
        self.assertEqual(ds.config({"preset": "safety_first"})["weights"]["speeding"], 35)
        for p in ds.PRESETS.values():
            self.assertEqual(sum(p.values()), 100)

    def test_bounds_clamp(self):
        c = ds.config({"speed_limit_kmh": 400, "min_trips": 1, "window_weeks": 99, "half_life_weeks": -3, "prior": 10,
                       "weights": {"speeding": 999, "stops": -5}, "start_grace_min": "x", "severe_cap": "yes"})
        self.assertEqual(c["speed_limit_kmh"], 140.0)
        self.assertEqual(c["min_trips"], 3)
        self.assertEqual(c["window_weeks"], 12)
        self.assertEqual(c["half_life_weeks"], 1.0)
        self.assertEqual(c["prior"], 60.0)
        self.assertEqual(c["weights"]["speeding"], 50.0)
        self.assertEqual(c["weights"]["stops"], 0.0)
        self.assertEqual(c["preset"], "custom")
        self.assertEqual(c["start_grace_min"], 5.0)   # bad value -> default
        self.assertTrue(c["severe_cap"])              # non-bool ignored
        self.assertEqual(ds.config({"start_grace_min": 20, "start_zero_min": 10})["start_zero_min"], 30.0)

    def test_edit_logs_speed_used_and_fingerprint(self):
        self.assertEqual(ds.config(edit_logs_speed=60)["speed_limit_kmh"], 60.0)
        self.assertEqual(ds.config({"speed_limit_kmh": 90}, edit_logs_speed=60)["speed_limit_kmh"], 90.0)
        self.assertNotEqual(ds.fingerprint(ds.config()), ds.fingerprint(ds.config({"preset": "safety_first"})))
        self.assertEqual(ds.fingerprint(ds.config()), ds.fingerprint(ds.config({"driver_sees_rank": True})))


class Speeding(unittest.TestCase):
    def test_single_glitch_is_not_an_episode(self):
        self.assertEqual(ds.speeding_episodes([[0, 150.0]], 80), [])
        self.assertEqual(ds.speeding_episodes([[0, 90.0], [30, 91.0]], 80), [])   # 30 s apart: two separate one-fix readings

    def test_confirmed_episode_and_severity(self):
        eps = ds.speeding_episodes([[0, 85], [5, 88], [10, 70]], 80)
        self.assertEqual(len(eps), 1)
        self.assertEqual(eps[0]["severity"], "minor")
        eps = ds.speeding_episodes([[0, 100], [5, 101]], 80)
        self.assertEqual(eps[0]["severity"], "serious")
        eps = ds.speeding_episodes([[0, 120], [5, 118], [70, 119], [75, 60]], 80)
        self.assertEqual([e["severity"] for e in eps], ["severe"])        # the lone reading at 70 s is not confirmed
        eps = ds.speeding_episodes([[0, 120], [5, 118], [70, 119], [74, 121]], 80)
        self.assertEqual([e["severity"] for e in eps], ["severe", "severe"])

    def test_profile_takes_the_lower_reading(self):
        fixes = [{"lat": 30.0, "lng": 31.0, "speed": 40.0, "recorded_at": "2026-11-02T05:00:00Z"},
                 {"lat": 30.0004, "lng": 31.0, "speed": 40.0, "recorded_at": "2026-11-02T05:00:05Z"}]
        prof = ds._speed_profile(fixes)       # phone says 144 km/h, positions say ~32 km/h
        self.assertEqual(prof, [])


class Aggregate(unittest.TestCase):
    CFG = ds.config()

    def test_minimum_data_pending(self):
        recs = [rec(i, {"speeding": 100}, days=i) for i in range(4)]
        a = ds.aggregate(recs, kind="driver", module="university", cfg=self.CFG, end=T0 + timedelta(days=7))
        self.assertEqual(a["status"], "pending")
        self.assertIsNone(a["stars"])
        recs = [rec(i, {"speeding": 100}) for i in range(6)]          # 6 trips, ONE day
        a = ds.aggregate(recs, kind="driver", module="university", cfg=self.CFG, end=T0 + timedelta(days=7))
        self.assertEqual(a["status"], "pending")

    def test_shrinkage_toward_neutral(self):
        perfect5 = [rec(i, {"speeding": 100}, days=i) for i in range(5)]
        perfect30 = [rec(i, {"speeding": 100}, days=i % 20) for i in range(30)]
        end = T0 + timedelta(days=21)
        a5 = ds.aggregate(perfect5, kind="driver", module="university", cfg=self.CFG, end=end)
        a30 = ds.aggregate(perfect30, kind="driver", module="university", cfg=self.CFG, end=end)
        self.assertLess(a5["criteria"]["speeding"]["score"], a30["criteria"]["speeding"]["score"])
        self.assertGreater(a5["criteria"]["speeding"]["score"], 85)

    def test_one_bad_trip_vs_consistent_problem(self):
        end = T0 + timedelta(days=30)
        one = [rec(i, {"stops": 0 if i == 3 else 100}, days=i) for i in range(20)]
        many = [rec(i, {"stops": 0 if i % 3 == 0 else 100}, days=i) for i in range(20)]
        a1 = ds.aggregate(one, kind="driver", module="university", cfg=self.CFG, end=end)
        a2 = ds.aggregate(many, kind="driver", module="university", cfg=self.CFG, end=end)
        self.assertGreaterEqual(a1["stars"], 4.5)
        self.assertLessEqual(a2["stars"], 2.0)

    def test_severe_cap_needs_two_trips(self):
        end = T0 + timedelta(days=10)
        sev = {"code": "speeding", "crit": "speeding", "severity": "severe", "impact": -72}
        one_trip = [rec(i, {"speeding": 0 if i == 0 else 100}, facts=[sev, sev] if i == 0 else [], days=i % 8) for i in range(12)]
        a = ds.aggregate(one_trip, kind="driver", module="university", cfg=self.CFG, end=end)
        self.assertIsNone(a["cap"])
        two = [rec(i, {"speeding": 0 if i < 2 else 100}, facts=[sev] if i < 2 else [], days=i % 8) for i in range(12)]
        a = ds.aggregate(two, kind="driver", module="university", cfg=self.CFG, end=end)
        self.assertIsNotNone(a["cap"])
        self.assertLessEqual(a["score"], self.CFG["severe_cap_score"])
        off = ds.aggregate(two, kind="driver", module="university", cfg=ds.config({"severe_cap": False}), end=end)
        self.assertIsNone(off["cap"])

    def test_stars_bands(self):
        self.assertEqual(ds.stars_for(95), 5.0)
        self.assertEqual(ds.stars_for(86), 4.5)
        self.assertEqual(ds.stars_for(66.9), 2.5)
        self.assertEqual(ds.stars_for(10), 1.0)

    def test_rank_and_trend(self):
        rows = [{"status": "rated", "score": 80, "trips": 9, "name": "b"}, {"status": "rated", "score": 90, "trips": 5, "name": "a"},
                {"status": "pending", "score": None, "trips": 2, "name": "c"}, {"status": "rated", "score": 80, "trips": 12, "name": "d"}]
        ds.rank(rows)
        self.assertEqual([r["rank"] for r in rows], [3, 1, None, 2])
        self.assertEqual(ds.trend(85, 80), ("up", 5))
        self.assertEqual(ds.trend(79, 80), ("steady", -1))
        self.assertEqual(ds.trend(70, 80)[0], "down")
        self.assertEqual(ds.trend(70, None), (None, None))


class School(unittest.TestCase):
    def test_owners_split(self):
        m = {"module": "school", "driver_id": "sup", "bus_driver_id": "bd", "trip_id": "t"}
        self.assertEqual(ds.subjects_of(m), [("bus_driver", "bd"), ("supervisor", "sup")])
        self.assertEqual(ds.subjects_of({**m, "bus_driver_id": None}), [("supervisor", "sup")])
        crit = {"speeding": {"score": 0}, "discipline": {"score": 100}, "stops": {"score": 100}}
        w = ds.config()["weights"]
        self.assertEqual(ds.trip_total(crit, "supervisor", "school", w), 100.0)      # speed is the bus driver's
        self.assertLess(ds.trip_total(crit, "bus_driver", "school", w), 100.0)


class Missed(unittest.TestCase):
    def test_missed_rules(self):
        cfg = ds.config()
        now = datetime(2026, 11, 10, 12, 0, tzinfo=UTC)
        base = {"driver_id": "d", "route_id": "r", "start_time": "07:00:00", "end_time": "09:00:00",
                "created_at": "2026-11-01T00:00:00Z"}
        asg = [{**base, "id": "a1", "trip_date": "2026-11-08"},                  # missed
               {**base, "id": "a2", "trip_date": "2026-11-09"},                  # ran
               {**base, "id": "a3", "trip_date": "2026-11-10", "start_time": "13:00:00", "end_time": "15:00:00"},  # future
               {**base, "id": "a4", "trip_date": "2026-11-07", "created_at": "2026-11-07T10:00:00Z"},  # entered afterwards
               {**base, "id": "a5", "trip_date": "2026-11-06"}]                  # excluded by an admin
        trips = [{"assignment_id": "a2", "driver_id": "d", "route_id": "r", "started_at": "2026-11-09T05:00:00Z"}]
        out = ds.missed_assignments(asg, trips, {"a5": {"reason": "holiday"}}, now, cfg)
        self.assertEqual([x["assignment_id"] for x in out], ["a1"])
        self.assertEqual(ds.missed_assignments(asg, trips, {}, now, ds.config({"count_missed": False})), [])


class Text(unittest.TestCase):
    def test_arabic_agreement(self):
        self.assertEqual(tx.ar_count(1, "time"), "مرة واحدة")
        self.assertEqual(tx.ar_count(2, "time"), "مرتين")
        self.assertEqual(tx.ar_count(3, "time"), "٣ مرات")
        self.assertEqual(tx.ar_count(11, "trip"), "١١ رحلة")
        self.assertEqual(tx.ar_count(1, "week"), "أسبوع واحد")
        self.assertEqual(tx.en_count(1, "stop"), "1 stop")

    def test_sentences_formal_no_emoji(self):
        s = tx.summarize([rec(0, {"speeding": 50}, facts=[{"code": "speeding", "crit": "speeding", "max_kmh": 98, "limit": 80,
                                                            "severity": "serious", "impact": -36}])], T0 + timedelta(days=1))
        neg = tx.negative("speeding", s, 8)
        self.assertEqual(neg["ar"], "تجاوز السرعة المسموح بها مرة واحدة خلال آخر ٧ أيام (أعلى سرعة ٩٨ كم/س)")
        self.assertEqual(neg["en"], "Exceeded the speed limit 1 time in the last 7 days (top speed 98 km/h)")
        for c in ds.CRITERIA:
            for t in (tx.positive(c, {**s, "speeding": 0, "jam_ok": 1, "on_time": 2, "late": 0, "all_served": 3,
                                      "off_route": 0, "wrong_way": 0, "left_early": 0, "slow": 0, "limit": 80}),):
                if t:
                    for txt in t.values():
                        self.assertFalse(any(ord(ch) > 0x2700 and ord(ch) < 0x1FAFF and ch not in "٠١٢٣٤٥٦٧٨٩٪٫" for ch in txt), txt)
        h = tx.headline("pending", None, {}, 3, 5, None)
        self.assertEqual(h["ar"], "قيد التقييم: ٣ من ٥ رحلات")

    def test_every_fact_and_decision_has_text(self):
        codes = ["speeding", "no_speeding", "late_start", "early_start", "on_time_start", "slow_running", "on_time_despite_traffic",
                 "left_stop_early", "stop_skipped", "stop_passed", "all_stops_served", "off_route", "wrong_way", "ended_early",
                 "not_ended", "phone_died", "auto_ended", "started_not_ready", "started_with_warnings", "moved_without_start",
                 "proper_trip", "tracking_off", "power_saving", "tracking_unstable", "tracking_stable", "mock_location", "missed_trip"]
        f = {"max_kmh": 90, "s": 10, "limit": 80, "minutes": 3, "stop": "X", "stops": 2, "pct": 20, "typical": 2, "at": "2026-11-02T05:00:00Z"}
        for c in codes:
            t = tx.fact_text({"code": c, **f})
            self.assertNotEqual(t["en"], c, c)
            self.assertTrue(t["ar"] and t["en"])
        for c in ["excluded_by_admin", "excluded_trip", "gps_criteria_not_used", "start_far_from_schedule", "start_delay_inherited",
                  "start_not_measured", "traffic_conditions", "running_not_measured", "timetable_not_applicable", "stop_unverifiable",
                  "route_not_measured", "detour_excused", "loss_excused", "loss_unexplained"]:
            t = tx.decision_text({"code": c, "reasons": ["qa_account"], "why": "dead_zone", "minutes": 3, "factor": 1.3,
                                  "stop": "X", "at": "2026-11-02T05:00:00Z", "kind": "late"})
            self.assertNotEqual(t["en"], c, c)


class Measures(unittest.TestCase):
    """extract_measures on a short simulated trip: stop rule verdicts, the
    trip-level exclusions and the evidence-based attribution."""

    def trip(self, **kw):
        import gps_sim as g
        import gps_filter as gf
        import route_match as rmatch
        import stop_progress as sp
        pts = [(30.0, 31.0)]
        for _ in range(4):
            pts.append(g.offset(pts[-1], 900, 300))
        stops = [{"id": f"s{i}", "stop_order": i + 1, "name": f"Stop {i + 1}", "lat": p[0], "lng": p[1]} for i, p in enumerate(pts)]
        route = rmatch.prepare([[p[1], p[0]] for p in pts], stops, far_m=60.0)
        tr = g.Track(pts[0], T0, seed=3, sigma_m=8)
        tr.dwell(60)
        for i, p in enumerate(pts[1:]):
            if kw.get("gap") == i:
                tr.drive(g.lerp(pts[i], p, 0.3), 30)
                tr.gap(300, to=g.lerp(pts[i], p, 0.9))
            tr.drive(p, kw.get("kmh", 35))
            tr.dwell(40)
        acc, _ = gf.filter_fixes(tr.fixes)
        keys = {(f["recorded_at"], f["lat"]) for f in acc}
        fixes = [{**f, "is_outlier": (f["recorded_at"], f["lat"]) not in keys, "created_at": f["recorded_at"]} for f in tr.fixes]
        trip = {"id": "T", "org_id": "o", "driver_id": "d", "route_id": "r", "status": "completed",
                "started_at": T0.isoformat(), "ended_at": (el_parse(tr.fixes[-1]["recorded_at"]) + timedelta(seconds=10)).isoformat(),
                "end_reason": "normal", "is_test": kw.get("is_test", False)}
        events = [{"type": "app.start", "occurred_at": T0.isoformat(), "payload": {"build": 8}}] + kw.get("events", [])
        return ds.extract_measures(trip, module="university", fixes=fixes, stops=stops, route=route, stop_cfg=sp.config(),
                                   assignment={"start_time": "07:01:00", "trip_date": "2026-11-02"}, events=events,
                                   names=kw.get("names", ("Driver",)))

    def test_clean_trip(self):
        m = self.trip()
        self.assertTrue(m["gps_ok"])
        self.assertEqual([s["status"] for s in m["stops"]], ["visited"] * 5)
        self.assertEqual(len(m["stretches"]), 4)
        self.assertFalse(m["ended_early"])
        ev = ds.evaluate([m], module="university", cfg=ds.config(), as_of=T0 + timedelta(days=1))
        r = ev["trips"]["T"]
        self.assertEqual(r["criteria"]["stops"]["score"], 100.0)
        self.assertEqual(r["criteria"]["start"]["score"], 100.0)
        self.assertNotIn("running", r["criteria"])        # nobody else drove this route: never compared with himself
        self.assertTrue(any(d["code"] == "running_not_measured" for d in r["decisions"]))

    def test_test_trip_excluded(self):
        m = self.trip(is_test=True)
        ev = ds.evaluate([m], module="university", cfg=ds.config(), as_of=T0 + timedelta(days=1))
        self.assertEqual(ev["trips"]["T"]["status"], "excluded")
        self.assertEqual(ev["subjects"], [])
        m = self.trip(names=("qa_driver",))
        self.assertTrue(m["simulated"])

    def test_location_off_is_deliberate_gap_with_restart_is_not(self):
        off = self.trip(gap=1, events=[{"type": "ready.trip_broken", "occurred_at": (T0 + timedelta(minutes=4)).isoformat(),
                                        "payload": {"key": "location_on"}}])
        ev = ds.evaluate([off], module="university", cfg=ds.config(), as_of=T0 + timedelta(days=1))
        self.assertTrue(any(f["code"] == "tracking_off" for f in ev["trips"]["T"]["facts"]))
        self.assertTrue(any(d.get("code") == "stop_unverifiable" for d in ev["trips"]["T"]["decisions"]) or
                        all(s["status"] != "skipped" for s in off["stops"]))
        gap = off["episodes"][0]
        fault = self.trip(gap=1, events=[{"type": "svc.restarted", "occurred_at": gap["end"], "payload": {}}])
        ev = ds.evaluate([fault], module="university", cfg=ds.config(), as_of=T0 + timedelta(days=1))
        self.assertEqual(ev["trips"]["T"]["criteria"]["tracking"]["score"], 100.0)
        self.assertTrue(any(d["code"] == "loss_excused" for d in ev["trips"]["T"]["decisions"]))


def el_parse(t):
    import eta_learn
    return eta_learn._parse(t)


class Backtest(unittest.TestCase):
    def test_all_fairness_checks_pass(self):
        import scoring_backtest as b
        measures, asg, trips, truth = b.simulate(8, 11)
        weekly, _ = b.run(8, 11, measures=measures, assignments=asg, trips_min=trips)
        naive, _ = b.run(8, 11, measures=measures, assignments=asg, trips_min=trips, no_conditions=True)
        for name, ok, detail in b.checks(weekly, naive, truth, weekly[-1]["eval"]):
            self.assertTrue(ok, f"{name}: {detail}")


if __name__ == "__main__":
    unittest.main()
