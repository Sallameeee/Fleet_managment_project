"""Automatic trip start / end and the Today screen through the REAL FastAPI app
(in-memory database from test_pipeline, qa_ fixtures only):

  * pings -> shared stop progression -> auto-end at the last stop; the app is
    told via trip_status / end_reason (pings, heartbeat, status); log points and
    decision log in plain words; later pings refused
  * automatic start validated against the assignment's own window and the org
    setting (off by default); started_at clamped; decision log line
  * "moved without starting" recorded once per assignment, own assignments only
  * GET /today groups + sentences, School / University kept apart
"""

import os
import sys
import unittest
from datetime import datetime, timedelta, timezone

HERE = os.path.dirname(os.path.abspath(__file__))
sys.path.insert(0, os.path.dirname(HERE))
sys.path.insert(0, HERE)

import test_pipeline as tp  # noqa: E402  (in-memory DB + test auth)
import gps_sim as g  # noqa: E402
from capacity_logic import LOCAL_TZ  # noqa: E402

DB, CLIENT, H = tp.DB, tp.CLIENT, tp.H
ASSIGN = "a0000000-0000-4000-8000-0000000000a1"


def add_assignment(start_local: datetime, *, aid=ASSIGN, driver=tp.DRV_U, org=tp.ORG_U):
    DB.tables.setdefault("assignments", []).append({
        "id": aid, "org_id": org, "driver_id": driver, "route_id": tp.ROUTE_U, "vehicle_id": tp.VEH_U,
        "trip_date": start_local.date().isoformat(), "start_time": start_local.strftime("%H:%M"),
        "end_time": (start_local + timedelta(hours=2)).strftime("%H:%M"), "shift_label": "Morning"})


def set_auto(org, **kw):
    for o in DB.tables["organizations"]:
        if o["id"] == org:
            o["log_settings"] = {**(o.get("log_settings") or {}), "auto_trip": kw}


class AutoEnd(unittest.TestCase):
    TRIP = "f0000000-0000-4000-8000-0000000000e1"

    @classmethod
    def setUpClass(cls):
        now = datetime.now(timezone.utc)
        cls.T0 = now - timedelta(minutes=60)
        tp.seed(cls.T0, cls.TRIP)
        s = [tuple(x) for x in tp.STOPS]
        tr = g.Track(g.offset(s[0], 0, -300), cls.T0 + timedelta(seconds=3), seed=11, sigma_m=12, clip_m=30)
        tr.drive(s[0], 30).dwell(40)
        for p in s[1:-1]:
            tr.drive(p, 70).dwell(30)
        tr.drive(s[-1], 60).dwell(7 * 60)
        cls.fixes = [f for f in tr.fixes if f["recorded_at"] <= now.isoformat()]
        cls.responses = []
        for i in range(0, len(cls.fixes), 6):
            r = CLIENT.post(f"/trips/{cls.TRIP}/pings", json=cls.fixes[i:i + 6], headers=H("drv_u"))
            cls.responses.append((r.status_code, r.json()))
            if r.status_code == 201 and r.json().get("trip_status") == "completed":
                cls.ended_at_batch = i
                break
        cls.after = CLIENT.post(f"/trips/{cls.TRIP}/pings", json=[{**cls.fixes[-1], "recorded_at": now.isoformat()}],
                                headers=H("drv_u"))
        cls.hb = CLIENT.post(f"/trips/{cls.TRIP}/heartbeat", json=[{"sent_at": now.isoformat(), "battery": 70}],
                             headers=H("drv_u")).json()
        cls.status = CLIENT.get(f"/trips/{cls.TRIP}/status", headers=H("drv_u")).json()

    def test_ended_automatically_and_app_told(self):
        last = self.responses[-1][1]
        self.assertEqual(last["trip_status"], "completed")
        self.assertEqual(last["end_reason"], "auto_completed")
        trip = DB.tables["trips"][0]
        self.assertEqual(trip["status"], "completed")
        self.assertEqual(trip["end_reason"], "auto_completed")
        self.assertEqual(trip["end_detail"]["rule"], "at_last_stop")

    def test_heartbeat_and_status_carry_the_reason(self):
        self.assertEqual((self.hb["status"], self.hb["end_reason"]), ("completed", "auto_completed"))
        self.assertEqual((self.status["status"], self.status["end_reason"]), ("completed", "auto_completed"))

    def test_later_fixes_refused(self):
        self.assertEqual(self.after.status_code, 403)

    def test_last_stop_visited_and_end_time_is_arrival_plus_wait(self):
        v = {r["stop_id"]: r for r in DB.tables["stop_visits"]}
        self.assertEqual(v["stop-5"]["status"], "visited")
        arr = datetime.fromisoformat(v["stop-5"]["arrival_time"].replace("Z", "+00:00"))
        ended = datetime.fromisoformat(DB.tables["trips"][0]["ended_at"].replace("Z", "+00:00"))
        self.assertAlmostEqual((ended - arr).total_seconds(), 300, delta=2)

    def test_logged_in_plain_words(self):
        ev = [e for e in DB.tables["trip_events"] if e["type"] == "auto_end"]
        self.assertEqual(len(ev), 1)
        self.assertIn("ended automatically", ev[0]["message"])
        self.assertTrue(any(e["type"] == "auto_end_waiting" for e in DB.tables["trip_events"]))
        ended = [a for a in DB.tables["alerts"] if a["type"] == "trip_ended"]
        self.assertEqual(len(ended), 1)
        self.assertIn("automatically", ended[0]["detail"])
        self.assertIn("تلقائيًا", ended[0]["meta"]["message_ar"])


class AutoStart(unittest.TestCase):
    TRIP = "f0000000-0000-4000-8000-0000000000e2"

    def setUp(self):
        tp.seed(datetime.now(timezone.utc), self.TRIP)
        DB.tables["trips"] = []  # no trip yet
        self.start_local = (datetime.now(LOCAL_TZ) + timedelta(minutes=3)).replace(second=0, microsecond=0)
        add_assignment(self.start_local)

    def _start(self, **body):
        return CLIENT.post("/trips/start", json={"assignment_id": ASSIGN, "start_mode": "auto", **body}, headers=H("drv_u"))

    def test_off_by_default(self):
        r = self._start()
        self.assertEqual(r.status_code, 409)
        self.assertEqual(r.json()["detail"]["code"], "auto_start_refused")
        self.assertEqual(DB.tables["trips"], [])

    def test_started_inside_window_with_clamped_time(self):
        set_auto(tp.ORG_U, auto_start=True)
        asked = datetime.now(timezone.utc) - timedelta(hours=1)
        r = self._start(started_at=asked.isoformat(),
                        evidence={"stop_name": "qa_ Stop 1", "distance_m": 310, "speed_mps": 7.5,
                                  "left_at": datetime.now(timezone.utc).isoformat(), "lat": 29.9})
        self.assertEqual(r.status_code, 201, r.text)
        trip = DB.tables["trips"][0]
        self.assertEqual(trip["start_mode"], "auto")
        started = datetime.fromisoformat(trip["started_at"])
        self.assertGreaterEqual(started, self.start_local - timedelta(minutes=10, seconds=1))
        ev = [e for e in DB.tables["trip_events"] if e["type"] == "auto_start"]
        self.assertEqual(len(ev), 1)
        self.assertIn("started automatically", ev[0]["message"])
        self.assertNotIn("lat", ev[0]["payload"])  # only known, non-location fields are kept
        lp = [a for a in DB.tables["alerts"] if a["type"] == "trip_started"]
        self.assertIn("automatically", lp[0]["detail"])
        # A second automatic start (the watch fired twice) never creates another trip.
        self.assertEqual(self._start().status_code, 409)
        self.assertEqual(len(DB.tables["trips"]), 1)

    def test_outside_window_refused(self):
        set_auto(tp.ORG_U, auto_start=True)
        DB.tables["assignments"][0]["start_time"] = (datetime.now(LOCAL_TZ) + timedelta(hours=3)).strftime("%H:%M")
        self.assertEqual(self._start().status_code, 409)

    def test_my_assignments_carries_what_the_phone_needs(self):
        d = CLIENT.get("/trips/my-assignments", headers=H("drv_u")).json()
        a = d["assignments"][0]
        self.assertEqual(a["trip_status"], "none")
        self.assertTrue(a["scheduled_start_at"])
        self.assertEqual(len(a["stops"]), len(tp.STOPS))
        self.assertFalse(d["auto_trip"]["auto_start"])
        self.assertTrue(d["auto_trip"]["reminders"])


class DepartureNoticeAndToday(unittest.TestCase):
    TRIP = "f0000000-0000-4000-8000-0000000000e3"

    @classmethod
    def setUpClass(cls):
        tp.seed(datetime.now(timezone.utc), cls.TRIP)
        DB.tables["trips"] = []
        start = (datetime.now(LOCAL_TZ) - timedelta(minutes=2)).replace(second=0, microsecond=0)
        add_assignment(start)
        body = {"assignment_id": ASSIGN, "stop_name": "qa_ Stop 1", "distance_m": 300}
        cls.first = CLIENT.post("/trips/departure-notice", json=body, headers=H("drv_u")).json()
        cls.second = CLIENT.post("/trips/departure-notice", json=body, headers=H("drv_u")).json()
        cls.other = CLIENT.post("/trips/departure-notice", json=body, headers=H("drv_s"))
        cls.today_u = CLIENT.get("/today", headers=H("adm_u"))
        cls.today_s = CLIENT.get("/today", headers=H("adm_s")).json()
        cls.today_staff = CLIENT.get("/today", headers=H("staff_u"))
        cls.today_drv = CLIENT.get("/today", headers=H("drv_u"))

    def test_recorded_once(self):
        self.assertTrue(self.first["recorded"])
        self.assertFalse(self.second["recorded"])
        rows = [a for a in DB.tables["alerts"] if a["type"] == "trip_not_started"]
        self.assertEqual(len(rows), 1)
        self.assertEqual(rows[0]["meta"]["event"], "moved_without_start")
        self.assertIn("دون بدء", rows[0]["meta"]["message_ar"])

    def test_only_own_assignment(self):
        self.assertEqual(self.other.status_code, 404)

    def test_today_screen(self):
        self.assertEqual(self.today_u.status_code, 200)
        d = self.today_u.json()
        self.assertEqual(d["counts"]["attention"], 1)
        row = d["rows"][0]
        self.assertEqual((row["group"], row["problem"], row["tone"]), ("attention", "moved_without_start", "red"))
        self.assertEqual(row["bus_number"], "QA-1")
        self.assertIn("دون بدء الرحلة", row["sentence_ar"])
        for k in ("lat", "lng", "accuracy", "progress_state", "last_heartbeat_at"):
            self.assertNotIn(k, row)

    def test_module_separation_and_permission(self):
        self.assertEqual(self.today_s["rows"], [])
        self.assertEqual(self.today_staff.status_code, 200)  # view_tracking
        self.assertEqual(self.today_drv.status_code, 403)


if __name__ == "__main__":
    unittest.main()
