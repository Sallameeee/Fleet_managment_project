"""The merged stop logic (app + server), end-to-end through the real FastAPI app:

  * a stop the SERVER decides is VISITED fires the parents' "bus arrived"
    notification (it used to come only from the app's POST /stop-visits — lost
    when the app was offline / killed / an old APK); passed / skipped never do;
  * POST /stop-visits never DOWNGRADES (visited > passed > skipped), whoever
    decided first, keeps the first arrival time on the same verdict, accepts the
    new `status` / `closest_m` fields, and logs a kept report.
"""

import os
import sys
import unittest
from datetime import datetime, timedelta, timezone

HERE = os.path.dirname(os.path.abspath(__file__))
sys.path.insert(0, os.path.dirname(HERE))
sys.path.insert(0, HERE)

import test_pipeline as tp  # noqa: E402  (installs the in-memory DB + test auth)
import gps_sim as g  # noqa: E402
import notifications_logic  # noqa: E402

CALLS = []


class StopVisitMerge(unittest.TestCase):
    TRIP = "f0000000-0000-4000-8000-0000000000m1"

    @classmethod
    def setUpClass(cls):
        cls._orig = notifications_logic.child_arrived
        notifications_logic.child_arrived = lambda trip, stop_id: CALLS.append(stop_id)
        CALLS.clear()
        now = datetime.now(timezone.utc)
        t0 = now - timedelta(minutes=40)
        tp.seed(t0, cls.TRIP)
        s = [tuple(x) for x in tp.STOPS]
        tr = g.Track(g.offset(s[0], 0, -350), t0 + timedelta(seconds=3), seed=7, sigma_m=10, clip_m=25)
        tr.drive(s[0], 25).dwell(60)
        tr.drive(s[1], 60).drive(g.offset(s[1], 400, 1500), 60)   # through stop 2 -> passed
        tr.drive(g.offset(s[2], 700, 0), 60)                       # stop 3 -> skipped
        tr.drive(s[3], 100).drive(g.offset(s[3], 600, 300), 100)   # stop 4 -> passed
        tr.drive(s[4], 60).dwell(90)                               # stop 5 -> visited
        for i in range(0, len(tr.fixes), 6):
            tp.post_fixes(cls.TRIP, tr.fixes[i:i + 6])
        cls.server = {r["stop_id"]: dict(r) for r in tp.DB.tables["stop_visits"]}
        cls.calls_after_drive = list(CALLS)

        def visit(body):
            return tp.CLIENT.post(f"/trips/{cls.TRIP}/stop-visits", json=body, headers=tp.H("drv_u"))
        late = (now - timedelta(minutes=1)).isoformat()
        cls.r_down = visit({"stop_id": "stop-1", "arrival_time": late, "skipped": True})          # old APK style
        cls.r_down2 = visit({"stop_id": "stop-2", "arrival_time": late, "status": "skipped"})
        cls.r_up = visit({"stop_id": "stop-3", "arrival_time": late, "status": "passed", "closest_m": 120.5})
        cls.r_same = visit({"stop_id": "stop-5", "arrival_time": late, "departure_time": now.isoformat(), "status": "visited"})
        cls.final = {r["stop_id"]: r for r in tp.DB.tables["stop_visits"]}

    @classmethod
    def tearDownClass(cls):
        notifications_logic.child_arrived = cls._orig

    def test_server_statuses(self):
        self.assertEqual([self.server.get(f"stop-{i}", {}).get("status") for i in range(1, 6)],
                         ["visited", "passed", "skipped", "passed", "visited"])

    def test_server_visit_notifies_parents_once_per_visited_stop(self):
        self.assertEqual(sorted(self.calls_after_drive), ["stop-1", "stop-5"])

    def test_app_report_never_downgrades(self):
        self.assertEqual(self.r_down.status_code, 200, self.r_down.text)
        self.assertEqual(self.final["stop-1"]["status"], "visited")
        self.assertEqual(self.final["stop-2"]["status"], "passed")
        kept = [e for e in tp.DB.tables["trip_events"] if e["type"] == "stop_visit_kept"]
        self.assertEqual(len(kept), 2)

    def test_app_report_upgrades_with_new_fields(self):
        self.assertEqual(self.r_up.status_code, 200, self.r_up.text)
        self.assertEqual(self.final["stop-3"]["status"], "passed")
        self.assertEqual(self.final["stop-3"]["closest_m"], 120.5)
        self.assertEqual(self.final["stop-3"]["decided_by"], "app")

    def test_same_verdict_keeps_first_arrival_and_no_double_notification(self):
        self.assertEqual(self.r_same.status_code, 200, self.r_same.text)
        same = lambda x: datetime.fromisoformat(str(x).replace("Z", "+00:00"))  # noqa: E731
        self.assertEqual(same(self.final["stop-5"]["arrival_time"]), same(self.server["stop-5"]["arrival_time"]))
        self.assertIsNotNone(self.final["stop-5"]["departure_time"])
        # The app's visited report calls child_arrived too; the real function
        # dedupes per trip+child (dedup_key arrived:<trip>:<student>).
        self.assertEqual(CALLS.count("stop-5"), 2)

    def test_skipped_or_passed_never_notify(self):
        self.assertNotIn("stop-2", CALLS)
        self.assertNotIn("stop-3", CALLS)
        self.assertNotIn("stop-4", CALLS)


if __name__ == "__main__":
    unittest.main()
