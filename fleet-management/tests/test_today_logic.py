"""Today screen rules (today_logic.classify): group, tone and the one plain
sentence per trip. Pure: no database."""

import os
import re
import sys
import unittest
from datetime import datetime, timedelta, timezone

HERE = os.path.dirname(os.path.abspath(__file__))
sys.path.insert(0, os.path.dirname(HERE))

import today_logic as tl  # noqa: E402

CAIRO = timezone(timedelta(hours=2))
START = datetime(2026, 11, 30, 7, 30, tzinfo=CAIRO)
END = datetime(2026, 11, 30, 9, 0, tzinfo=CAIRO)
TECH = re.compile(r"\d+\.\d{3,}|[0-9a-f]{8}-[0-9a-f]{4}|UTC|heartbeat|accuracy|GPS fix|\bid\b", re.I)


def C(now, **kw):
    r = tl.classify(now=now, start=kw.pop("start", START), end=kw.pop("end", END), **kw)
    for k in ("sentence_en", "sentence_ar"):
        assert r[k] and not TECH.search(r[k]), r[k]
        assert "  " not in r[k]
    return r


def trip(status="active", started=START, **kw):
    return {"status": status, "started_at": started.isoformat(), **kw}


def prog(statuses, next_stop=None):
    stops = [{"status": s} for s in statuses]
    done = sum(1 for s in statuses if s in ("visited", "passed"))
    skipped = sum(1 for s in statuses if s == "skipped")
    return {"total": len(statuses), "done": done, "skipped": skipped, "stops": stops, "next_stop": next_stop}


class NotStarted(unittest.TestCase):
    def test_scheduled_before_start(self):
        r = C(START - timedelta(minutes=40), trip=None)
        self.assertEqual(r["group"], "scheduled")
        self.assertIn("تبدأ الساعة", r["sentence_ar"])
        self.assertFalse(r["phone_not_ready"])

    def test_just_after_start_is_not_late_yet(self):
        self.assertEqual(C(START + timedelta(minutes=5), trip=None)["group"], "scheduled")

    def test_late(self):
        r = C(START + timedelta(minutes=12), trip=None)
        self.assertEqual((r["group"], r["problem"], r["tone"]), ("attention", "late", "red"))
        self.assertIn("12 min late", r["sentence_en"])
        self.assertIn("متأخرة ١٢ دقيقة", r["sentence_ar"])

    def test_late_threshold_from_settings(self):
        self.assertEqual(C(START + timedelta(minutes=12), trip=None, late_min=20)["group"], "scheduled")

    def test_not_run_after_end_time(self):
        r = C(END + timedelta(minutes=1), trip=None)
        self.assertEqual(r["problem"], "not_run")
        self.assertIn("لم تُنفَّذ الرحلة", r["sentence_ar"])

    def test_moved_without_start(self):
        r = C(START + timedelta(minutes=2), trip=None, moved_at=START + timedelta(minutes=1))
        self.assertEqual((r["group"], r["problem"], r["tone"]), ("attention", "moved_without_start", "red"))
        self.assertIn("دون بدء الرحلة", r["sentence_ar"])

    def test_phone_not_ready_soon(self):
        rd = {"state": "not_ready", "blocking_keys": ["location_on"]}
        r = C(START - timedelta(minutes=10), trip=None, readiness=rd)
        self.assertEqual((r["group"], r["problem"], r["tone"]), ("attention", "phone_not_ready", "amber"))
        self.assertIn("خدمة الموقع مغلقة", r["sentence_ar"])

    def test_phone_not_ready_far_ahead_is_a_quiet_indicator(self):
        rd = {"state": "not_ready", "blocking_keys": ["location_permission"]}
        r = C(START - timedelta(hours=2), trip=None, readiness=rd)
        self.assertEqual(r["group"], "scheduled")
        self.assertTrue(r["phone_not_ready"])

    def test_unknown_phone_is_not_flagged(self):
        for st in ("never", "stale", "warnings", "ready"):
            r = C(START - timedelta(minutes=5), trip=None, readiness={"state": st})
            self.assertEqual(r["group"], "scheduled", st)
            self.assertFalse(r["phone_not_ready"], st)

    def test_no_start_time(self):
        r = C(START, trip=None, start=None, end=None)
        self.assertEqual(r["group"], "scheduled")


class Running(unittest.TestCase):
    def test_running_with_next_stop_and_eta(self):
        p = prog(["visited", None, None], next_stop={"name": "North Gate", "eta_s": 240})
        r = C(START + timedelta(minutes=10), trip=trip(), live={"state": "online"}, progress=p)
        self.assertEqual(r["group"], "running")
        self.assertIn("North Gate", r["sentence_en"])
        self.assertIn("4 min", r["sentence_en"])
        self.assertEqual(r["progress_pct"], 33)

    def test_no_location_for_minutes(self):
        now = START + timedelta(minutes=20)
        r = C(now, trip=trip(), live={"state": "online_no_gps", "last_fix_at": (now - timedelta(minutes=4)).isoformat()})
        self.assertEqual((r["group"], r["problem"], r["tone"]), ("attention", "no_location", "red"))
        self.assertEqual(r["sentence_ar"], "لم يتم استلام موقع الحافلة منذ ٤ دقائق.")

    def test_offline_never_had_a_fix(self):
        r = C(START + timedelta(minutes=6), trip=trip(), live={"state": "offline", "last_fix_at": None})
        self.assertEqual(r["problem"], "no_location")
        self.assertIn("منذ بدء الرحلة", r["sentence_ar"])

    def test_brief_gap_is_not_flagged(self):
        now = START + timedelta(minutes=20)
        r = C(now, trip=trip(), live={"state": "online_no_gps", "last_fix_at": (now - timedelta(minutes=2)).isoformat()})
        self.assertEqual(r["group"], "running")

    def test_off_route_recent(self):
        now = START + timedelta(minutes=20)
        r = C(now, trip=trip(), live={"state": "online"}, off_route_at=now - timedelta(minutes=3))
        self.assertEqual((r["problem"], r["tone"]), ("off_route", "amber"))
        r2 = C(now, trip=trip(), live={"state": "online"}, off_route_at=now - timedelta(minutes=30))
        self.assertEqual(r2["group"], "running")


class Completed(unittest.TestCase):
    def test_on_time_all_served(self):
        t = trip("completed", started=START + timedelta(minutes=2), end_reason="normal")
        r = C(END, trip=t, progress=prog(["visited"] * 4))
        self.assertEqual(r["group"], "completed")
        self.assertEqual(r["punctuality"], "on_time")
        self.assertIn("في الموعد", r["sentence_ar"])

    def test_late_start(self):
        t = trip("completed", started=START + timedelta(minutes=15))
        r = C(END, trip=t, progress=prog(["visited"] * 3))
        self.assertEqual(r["punctuality"], "late")
        self.assertIn("15 min late", r["sentence_en"])

    def test_auto_ended_noted(self):
        t = trip("completed", end_reason="auto_completed")
        r = C(END, trip=t, progress=prog(["visited"] * 3))
        self.assertIn("تلقائيًا", r["sentence_ar"])
        self.assertTrue(r["auto_ended"])

    def test_ended_without_completing_stops(self):
        t = trip("completed")
        r = C(END, trip=t, progress=prog(["visited", "passed", "skipped", "visited"]))
        self.assertEqual((r["group"], r["problem"], r["tone"]), ("attention", "incomplete", "amber"))
        self.assertIn("2 of 4", r["sentence_en"])

    def test_cancelled(self):
        r = C(END, trip=trip("cancelled"))
        self.assertEqual((r["group"], r["problem"]), ("completed", "cancelled"))


class Order(unittest.TestCase):
    def test_red_before_amber_then_start(self):
        rows = [{"group": "attention", "tone": "amber", "start_at": "07:00"},
                {"group": "running", "tone": None, "start_at": "06:00"},
                {"group": "attention", "tone": "red", "start_at": "08:00"},
                {"group": "scheduled", "tone": None, "start_at": None}]
        rows.sort(key=tl.sort_key)
        self.assertEqual([(r["group"], r["tone"]) for r in rows],
                         [("attention", "red"), ("attention", "amber"), ("running", None), ("scheduled", None)])


if __name__ == "__main__":
    unittest.main()
