"""Automatic trip end / start rules (auto_trip.py), driven through the REAL
shared stop progression with noisy simulated traces (gps_sim), plus the start
window and settings validation. Pure: no database."""

import os
import sys
import unittest
from datetime import datetime, timedelta, timezone

HERE = os.path.dirname(os.path.abspath(__file__))
sys.path.insert(0, os.path.dirname(HERE))
sys.path.insert(0, HERE)

import auto_trip as at  # noqa: E402
import gps_sim as g  # noqa: E402
import stop_progress as sp  # noqa: E402

CAIRO = timezone(timedelta(hours=2))
T0 = datetime(2026, 11, 30, 5, 0, tzinfo=timezone.utc)
LINE = [(29.9780, 30.9280), (29.9860, 30.9450), (29.9950, 30.9600), (30.0040, 30.9750)]


def stops_of(points):
    return [{"id": f"s{i + 1}", "stop_order": i + 1, "name": f"Stop {i + 1}", "lat": la, "lng": ln, "dwell_minutes": 0}
            for i, (la, ln) in enumerate(points)]


def run(track_fixes, stops, cfg=None):
    """Feed fixes one by one (like ping batches of 1) and ask for the verdict
    after each, exactly as post_pings does. Returns (first ending verdict or
    None, final state, fixes used)."""
    cfg = cfg or at.config()
    scfg = sp.config()
    state = sp.new_state()
    seen = []
    for f in track_fixes:
        state, _ = sp.step(state, stops, f, scfg)
        seen.append(f)
        recent = [x for x in seen if sp._parse(x["recorded_at"]) >= sp._parse(f["recorded_at"]) - timedelta(minutes=10)]
        d = at.end_decision(state, stops, recent, cfg, scfg)
        if d and d["rule"] in ("at_last_stop", "parked_after_route"):
            return d, state, seen
    return None, state, seen


def drive_line(stops_pts, *, last_wait_s, seed=7, start_offset=(0, -400), dwell=45):
    tr = g.Track(g.offset(stops_pts[0], *start_offset), T0, seed=seed, sigma_m=12, clip_m=30)
    tr.drive(stops_pts[0], 25).dwell(dwell)
    for p in stops_pts[1:-1]:
        tr.drive(p, 40).dwell(dwell)
    tr.drive(stops_pts[-1], 40).dwell(last_wait_s)
    return tr


class EndAtLastStop(unittest.TestCase):
    def test_stays_five_minutes_ends(self):
        stops = stops_of(LINE)
        tr = drive_line(LINE, last_wait_s=7 * 60)
        d, state, seen = run(tr.fixes, stops)
        self.assertIsNotNone(d)
        self.assertEqual(d["rule"], "at_last_stop")
        entered = sp._parse(state["stops"]["s4"]["entered_at"])
        self.assertAlmostEqual((sp._parse(d["ended_at"]) - entered).total_seconds(), 300, delta=1)
        self.assertGreaterEqual(d["stayed_s"], 300)

    def test_short_stay_does_not_end(self):
        stops = stops_of(LINE)
        tr = drive_line(LINE, last_wait_s=3 * 60)
        d, _, _ = run(tr.fixes, stops)
        self.assertIsNone(d)

    def test_configurable_wait(self):
        stops = stops_of(LINE)
        tr = drive_line(LINE, last_wait_s=3 * 60)
        d, _, _ = run(tr.fixes, stops, at.config({"end_wait_min": 2}))
        self.assertIsNotNone(d)
        self.assertEqual(d["rule"], "at_last_stop")

    def test_switched_off(self):
        stops = stops_of(LINE)
        tr = drive_line(LINE, last_wait_s=8 * 60)
        d, _, _ = run(tr.fixes, stops, at.config({"auto_end": False}))
        self.assertIsNone(d)

    def test_waiting_verdict_before_due(self):
        stops = stops_of(LINE)
        tr = drive_line(LINE, last_wait_s=90)
        cfg, scfg = at.config(), sp.config()
        state = sp.new_state()
        for f in tr.fixes:
            state, _ = sp.step(state, stops, f, scfg)
        d = at.end_decision(state, stops, None, cfg, scfg)
        self.assertEqual(d["rule"], "waiting")

    def test_sweeper_measures_at_most_two_minutes_past_last_fix(self):
        stops = stops_of(LINE)
        tr = drive_line(LINE, last_wait_s=60)
        cfg, scfg = at.config(), sp.config()
        state = sp.new_state()
        for f in tr.fixes:
            state, _ = sp.step(state, stops, f, scfg)
        last_t = sp._parse(tr.fixes[-1]["recorded_at"])
        # Phone went quiet: an hour later the stay is NOT assumed to be an hour.
        self.assertEqual(at.end_decision(state, stops, None, cfg, scfg, now=last_t + timedelta(hours=1))["rule"], "waiting")
        # Phone still sending (last fix fresh) after 5 min inside -> end.
        tr2 = drive_line(LINE, last_wait_s=4 * 60 + 30)
        st2 = sp.new_state()
        for f in tr2.fixes:
            st2, _ = sp.step(st2, stops, f, scfg)
        t2 = sp._parse(tr2.fixes[-1]["recorded_at"])
        d = at.end_decision(st2, stops, None, cfg, scfg, now=t2 + timedelta(seconds=60))
        self.assertEqual(d["rule"], "at_last_stop")
        self.assertLessEqual(sp._parse(d["ended_at"]), t2 + timedelta(seconds=60))

    def test_never_ends_before_reaching_last_stop(self):
        stops = stops_of(LINE)
        tr = g.Track(g.offset(LINE[0], 0, -400), T0, seed=3, sigma_m=12, clip_m=30)
        tr.drive(LINE[0], 25).dwell(30).drive(LINE[1], 40).dwell(15 * 60)  # long wait at a MIDDLE stop
        d, _, _ = run(tr.fixes, stops)
        self.assertIsNone(d)


class EndParkedAfterRoute(unittest.TestCase):
    def test_parks_after_last_stop(self):
        stops = stops_of(LINE)
        tr = drive_line(LINE, last_wait_s=40)
        tr.drive(g.offset(LINE[-1], 900, 300), 40).dwell(7 * 60)  # depot 900 m further on
        d, state, _ = run(tr.fixes, stops)
        self.assertEqual(state["k"], len(stops))
        self.assertIsNotNone(d)
        self.assertEqual(d["rule"], "parked_after_route")

    def test_red_light_after_route_does_not_end(self):
        stops = stops_of(LINE)
        tr = drive_line(LINE, last_wait_s=40)
        tr.drive(g.offset(LINE[-1], 600, 0), 40).dwell(90).drive(g.offset(LINE[-1], 2000, 0), 40)
        d, _, _ = run(tr.fixes, stops)
        self.assertIsNone(d)


class LoopRoute(unittest.TestCase):
    LOOP = [(29.9780, 30.9280), (29.9860, 30.9450), (29.9950, 30.9600), (29.97805, 30.92805)]

    def test_detected_as_loop(self):
        self.assertTrue(at.is_loop(stops_of(self.LOOP)))
        self.assertFalse(at.is_loop(stops_of(LINE)))

    def test_standing_at_depot_at_start_never_ends(self):
        stops = stops_of(self.LOOP)
        tr = g.Track(self.LOOP[0], T0, seed=5, sigma_m=12, clip_m=30)
        tr.dwell(20 * 60)  # waits at stop 1 (= last stop) for 20 minutes
        d, state, _ = run(tr.fixes, stops)
        self.assertIsNone(d)
        self.assertLess(state["k"], len(stops) - 1)

    def test_full_loop_ends_at_the_end(self):
        stops = stops_of(self.LOOP)
        tr = g.Track(g.offset(self.LOOP[0], 0, -300), T0, seed=9, sigma_m=12, clip_m=30)
        tr.drive(self.LOOP[0], 25).dwell(60)
        tr.drive(self.LOOP[1], 40).dwell(40).drive(self.LOOP[2], 40).dwell(40)
        tr.drive(self.LOOP[3], 40).dwell(6 * 60)
        d, _, seen = run(tr.fixes, stops)
        self.assertIsNotNone(d)
        self.assertEqual(d["rule"], "at_last_stop")
        # It ended at the END of the loop, not at the start.
        self.assertGreater(sp._parse(d["ended_at"]), T0 + timedelta(minutes=5))

    def test_loop_without_any_middle_stop_served_is_held(self):
        stops = stops_of(self.LOOP)
        state = sp.new_state()
        state["k"] = 3
        state["inside"] = "s4"
        state["stops"] = {"s1": {"status": "visited"}, "s2": {"status": "skipped"}, "s3": {"status": "skipped"},
                          "s4": {"arrived": True, "entered_at": "2026-11-30T05:00:00Z", "status": "visited"}}
        state["last_fix"] = {"lat": self.LOOP[3][0], "lng": self.LOOP[3][1], "t": "2026-11-30T05:30:00Z"}
        d = at.end_decision(state, stops, None, at.config(), sp.config())
        self.assertEqual(d["rule"], "held_loop")


class StartWindow(unittest.TestCase):
    START = datetime(2026, 11, 30, 7, 30, tzinfo=CAIRO)

    def test_off_by_default(self):
        ok, why, _ = at.check_auto_start(self.START.astimezone(timezone.utc), self.START, at.config(), None)
        self.assertFalse(ok)
        self.assertIn("switched off", why)

    def test_inside_window_and_clamped(self):
        cfg = at.config({"auto_start": True})
        now = self.START + timedelta(minutes=3)
        ok, _, st = at.check_auto_start(now, self.START, cfg, now - timedelta(hours=2))
        self.assertTrue(ok)
        self.assertEqual(st, self.START - timedelta(minutes=10))  # never before the window
        ok, _, st = at.check_auto_start(now, self.START, cfg, now + timedelta(minutes=5))
        self.assertEqual(st, now)  # never in the future

    def test_outside_window_refused(self):
        cfg = at.config({"auto_start": True})
        for now in (self.START - timedelta(minutes=11), self.START + timedelta(minutes=31)):
            ok, why, _ = at.check_auto_start(now, self.START, cfg, None)
            self.assertFalse(ok, now)
            self.assertIn("window", why)

    def test_no_schedule_refused(self):
        ok, _, _ = at.check_auto_start(self.START, None, at.config({"auto_start": True}), None)
        self.assertFalse(ok)

    def test_two_assignments_each_own_window(self):
        cfg = at.config({"auto_start": True})
        morning, afternoon = self.START, self.START.replace(hour=14)
        now = morning + timedelta(minutes=5)
        self.assertTrue(at.in_watch_window(now, morning, cfg))
        self.assertFalse(at.in_watch_window(now, afternoon, cfg))
        self.assertFalse(at.check_auto_start(now, afternoon, cfg, None)[0])


class Settings(unittest.TestCase):
    def test_defaults(self):
        c = at.config()
        self.assertFalse(c["auto_start"])
        self.assertTrue(c["auto_end"])
        self.assertEqual(c["end_wait_min"], 5.0)

    def test_clamped(self):
        c = at.config({"end_wait_min": 999, "leave_m": 1, "auto_start": "yes"})
        self.assertEqual(c["end_wait_min"], 30.0)
        self.assertEqual(c["leave_m"], 120.0)
        self.assertFalse(c["auto_start"])  # not a bool -> default

    def test_patch_validation(self):
        self.assertEqual(at.validate_patch({}, {"auto_start": True, "end_wait_min": 7}), {"auto_start": True, "end_wait_min": 7.0})
        for bad in ({"nope": 1}, {"auto_start": 1}, {"end_wait_min": 0.5}, {"end_wait_min": "5"}):
            with self.assertRaises(ValueError):
                at.validate_patch({}, bad)


class Messages(unittest.TestCase):
    def test_plain_formal_text(self):
        en, ar = at.end_messages({"rule": "at_last_stop", "stop_name": "Main Gate", "stayed_s": 300},
                                 time_en="8:05 AM", time_ar="٨:٠٥ ص")
        self.assertIn("ended automatically", en)
        self.assertIn("تلقائيًا", ar)
        self.assertIn("٥ دقائق", ar)
        en2, ar2 = at.end_messages({"rule": "parked_after_route", "stayed_s": 360}, time_en="8:05 AM", time_ar="٨:٠٥ ص")
        self.assertIn("all stops were completed", en2)
        self.assertIn("اكتملت جميع المحطات", ar2)


if __name__ == "__main__":
    unittest.main()
