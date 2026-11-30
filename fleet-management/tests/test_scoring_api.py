"""Driver evaluation through the REAL FastAPI app on the in-memory database:
finished trips are measured by the runtime (as the sweeper does), the
organisation is recomputed, and the admin API (ranking, person, trip,
exclusions, settings, report, highlight) and the driver's own screen read it.
A School organisation alongside must never see the University's evaluation."""
import os
import sys
import unittest
from datetime import datetime, timedelta, timezone

HERE = os.path.dirname(os.path.abspath(__file__))
sys.path.insert(0, HERE)

import test_pipeline as P  # noqa: E402  (installs the fake database + app)

import driver_scoring as ds  # noqa: E402
import driver_scoring_runtime as rt  # noqa: E402
import gps_filter as gf  # noqa: E402
import gps_sim as g  # noqa: E402
import route_runtime  # noqa: E402

UTC = timezone.utc
DRV2 = "aaaaaaaa-0000-4000-8000-0000000000d3"


def make_trip(tid, driver, start, *, speed_kmh=55, skip=None, end_reason="normal", test=False):
    s = [tuple(x) for x in P.STOPS]
    tr = g.Track(s[0], start, seed=hash(tid) % 1000, sigma_m=8)
    tr.dwell(90)
    for i, p in enumerate(s[1:], start=1):
        if skip == i:
            tr.drive(g.offset(p, 0, 600), speed_kmh)
            continue
        tr.drive(p, speed_kmh)
        tr.dwell(45)
    acc, _ = gf.filter_fixes(tr.fixes)
    keys = {(f["recorded_at"], f["lat"]) for f in acc}
    for f in tr.fixes:
        P.DB.tables["location_pings"].append({**f, "trip_id": tid, "org_id": P.ORG_U, "is_outlier": (f["recorded_at"], f["lat"]) not in keys,
                                              "created_at": f["recorded_at"]})
    ended = ds._p(tr.fixes[-1]["recorded_at"]) + timedelta(seconds=15)
    asg = f"asg-{tid}"
    P.DB.tables["assignments"].append({"id": asg, "org_id": P.ORG_U, "driver_id": driver, "route_id": P.ROUTE_U,
                                       "vehicle_id": P.VEH_U, "trip_date": start.astimezone(ds.LOCAL_TZ).date().isoformat(),
                                       "start_time": (start + timedelta(seconds=90)).astimezone(ds.LOCAL_TZ).strftime("%H:%M:00"),
                                       "end_time": None, "created_at": (start - timedelta(days=3)).isoformat()})
    P.DB.tables["trips"].append({"id": tid, "org_id": P.ORG_U, "driver_id": driver, "route_id": P.ROUTE_U, "vehicle_id": P.VEH_U,
                                 "assignment_id": asg, "status": "completed", "started_at": start.isoformat(),
                                 "ended_at": ended.isoformat(), "end_reason": end_reason, "start_mode": "manual", "is_test": test})


class ScoringAPI(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        now = datetime.now(UTC)
        P.seed(now - timedelta(days=30), "f0000000-0000-4000-8000-0000000000x0")
        P.DB.tables["trips"] = []
        # qa_ names are excluded as test data by the cleaning rule: this in-memory
        # organisation plays a real one (nothing here touches a real database).
        P.DB.tables["organizations"][0]["slug"] = "pipe-uni"
        for p in P.DB.tables["profiles"]:
            p["name"] = p["name"].replace("qa_ ", "")
        P.DB.tables["routes"][0]["name"] = "Oct to Mahalla"
        P.DB.tables["vehicles"][0]["bus_number"] = "B-1"
        P.DB.tables["profiles"].append({"id": DRV2, "org_id": P.ORG_U, "role": "driver", "permissions": {}, "is_active": True,
                                        "name": "driver U2"})
        P.PROFILES["drv_u2"] = P.DB.tables["profiles"][-1]
        P.DB.tables["bus_drivers"] = []
        route_runtime.clear()
        rt._avail = None
        rt._outage_cache.update(at=0.0, val=[])
        rt.recompute_async = lambda org_id, history_weeks=0: rt.recompute_org(org_id, history_weeks=history_weeks)
        base = (now - timedelta(days=12)).replace(hour=5, minute=0, second=0, microsecond=0)
        cls.trips = []
        for d in range(7):
            day = base + timedelta(days=d)
            tid = f"f0000000-0000-4000-8000-{d:012d}"
            make_trip(tid, P.DRV_U, day, skip=2 if d == 3 else None)
            cls.trips.append(tid)
            tid2 = f"f0000000-0000-4000-8000-1{d:011d}"
            make_trip(tid2, DRV2, day + timedelta(hours=1), speed_kmh=95 if d % 2 == 0 else 60)
        make_trip("f0000000-0000-4000-8000-9999999999ff", P.DRV_U, base + timedelta(days=7, hours=3), test=True)
        for t in list(P.DB.tables["trips"]):
            rt.measure_trip(t["id"])
        cls.result = rt.recompute_org(P.ORG_U, history_weeks=2)

    def test_measured_and_recomputed(self):
        self.assertTrue(self.result["ok"])
        self.assertEqual(len(P.DB.tables["driver_trip_scores"]), 15)
        test_row = next(r for r in P.DB.tables["driver_trip_scores"] if r["trip_id"].endswith("9999999999ff"))
        self.assertEqual(test_row["status"], "excluded")
        self.assertIn("marked_test", test_row["excluded_reasons"])
        # peers: the two drivers share the route, so running time is measured
        r = next(r for r in P.DB.tables["driver_trip_scores"] if r["trip_id"] == self.trips[5])
        self.assertIn("running", r["criteria"])

    def test_overview_ranking(self):
        r = P.CLIENT.get("/scoring/overview", headers=P.H("adm_u"))
        self.assertEqual(r.status_code, 200, r.text)
        d = r.json()
        self.assertEqual(d["kinds"], ["driver"])
        rated = [x for x in d["rows"] if x["status"] == "rated"]
        self.assertEqual(len(rated), 2)
        top, second = rated
        self.assertEqual(top["id"], P.DRV_U)          # the speeding driver ranks below
        self.assertEqual(second["id"], DRV2)
        self.assertIn("Exceeded the speed limit", second["headline"]["en"])
        self.assertTrue(second["headline"]["ar"].startswith("تجاوز السرعة"))

    def test_subject_detail_and_trip(self):
        r = P.CLIENT.get(f"/scoring/subjects/driver/{P.DRV_U}", headers=P.H("adm_u"))
        self.assertEqual(r.status_code, 200, r.text)
        d = r.json()
        self.assertEqual(d["current"]["status"], "rated")
        keys = {c["key"] for c in d["criteria"]}
        self.assertTrue({"speeding", "stops", "discipline", "start"} <= keys)
        self.assertGreaterEqual(len(d["series"]), 2)
        skip_trip = next(t for t in d["trips"] if t["trip_id"] == self.trips[3])
        self.assertTrue(any(f["code"] == "stop_skipped" for f in skip_trip["facts"]))
        r = P.CLIENT.get(f"/scoring/trips/{self.trips[3]}", headers=P.H("adm_u"))
        self.assertEqual(r.status_code, 200)
        self.assertTrue(r.json()["measured"])
        self.assertTrue(any(c["key"] == "stops" and c["score"] < 100 for c in r.json()["criteria"]))

    def test_school_never_sees_university(self):
        r = P.CLIENT.get("/scoring/overview", headers=P.H("adm_s"))
        self.assertEqual(r.status_code, 200)
        self.assertEqual(r.json()["kinds"], ["bus_driver", "supervisor"])
        self.assertFalse(any(x["id"] in (P.DRV_U, DRV2) for x in r.json()["rows"]))
        self.assertEqual(P.CLIENT.get(f"/scoring/subjects/driver/{P.DRV_U}", headers=P.H("adm_s")).status_code, 404)
        self.assertEqual(P.CLIENT.get(f"/scoring/subjects/supervisor/{P.DRV_U}", headers=P.H("adm_s")).status_code, 404)
        self.assertFalse(P.CLIENT.get(f"/scoring/trips/{self.trips[0]}", headers=P.H("adm_s")).json()["measured"])

    def test_exclusion_audited(self):
        tid = self.trips[3]
        self.assertEqual(P.CLIENT.post("/scoring/exclusions", json={"trip_id": tid, "reason": "x"}, headers=P.H("adm_u")).status_code, 422)
        self.assertEqual(P.CLIENT.post("/scoring/exclusions", json={"trip_id": tid, "reason": "Road closed by police"},
                                       headers=P.H("staff_u")).status_code, 403)
        r = P.CLIENT.post("/scoring/exclusions", json={"trip_id": tid, "reason": "Road closed by police"}, headers=P.H("adm_u"))
        self.assertEqual(r.status_code, 200, r.text)
        ex = r.json()["exclusion"]
        self.assertEqual(ex["created_by"], P.ADM_U)
        self.assertEqual(P.CLIENT.post("/scoring/exclusions", json={"trip_id": tid, "reason": "again please"},
                                       headers=P.H("adm_u")).status_code, 409)
        t = P.CLIENT.get(f"/scoring/trips/{tid}", headers=P.H("adm_u")).json()
        self.assertEqual(t["status"], "excluded")
        self.assertTrue(any(d["code"] == "excluded_by_admin" for d in t["decisions"]))
        self.assertEqual(P.CLIENT.post(f"/scoring/exclusions/{ex['id']}/restore", json={"note": "mistake"},
                                       headers=P.H("adm_s")).status_code, 404)
        self.assertEqual(P.CLIENT.post(f"/scoring/exclusions/{ex['id']}/restore", json={"note": "mistake"},
                                       headers=P.H("adm_u")).status_code, 200)
        row = next(x for x in P.DB.tables["driver_score_exclusions"] if x["id"] == ex["id"])
        self.assertIsNotNone(row["restored_at"])          # kept, not deleted
        self.assertEqual(P.CLIENT.get(f"/scoring/trips/{tid}", headers=P.H("adm_u")).json()["status"], "scored")

    def test_settings_bounds_and_permissions(self):
        self.assertEqual(P.CLIENT.put("/scoring/settings", json={"preset": "safety_first"}, headers=P.H("staff_u")).status_code, 403)
        self.assertEqual(P.CLIENT.put("/scoring/settings", json={"preset": "nope"}, headers=P.H("adm_u")).status_code, 422)
        r = P.CLIENT.put("/scoring/settings", json={"speed_limit_kmh": 500, "min_trips": 1, "weights": {"speeding": 80}},
                         headers=P.H("adm_u"))
        self.assertEqual(r.status_code, 200, r.text)
        eff = r.json()["effective"]
        self.assertEqual(eff["speed_limit_kmh"], 140.0)
        self.assertEqual(eff["min_trips"], 3)
        self.assertEqual(eff["weights"]["speeding"], 50.0)
        g_ = P.CLIENT.get("/scoring/settings", headers=P.H("adm_u")).json()
        self.assertEqual(g_["effective"]["preset"], "custom")
        r = P.CLIENT.put("/scoring/settings", json={"preset": "balanced", "speed_limit_kmh": 80, "min_trips": 5}, headers=P.H("adm_u"))
        self.assertEqual(r.json()["effective"]["weights"], ds.PRESETS["balanced"])

    def test_driver_sees_own_only(self):
        d = P.CLIENT.get("/scoring/me", headers=P.H("drv_u")).json()
        self.assertTrue(d["enabled"])
        self.assertEqual(d["status"], "rated")
        self.assertIsNone(d["rank"])                      # rank hidden by default
        self.assertIsNone(d["leaderboard"])
        self.assertTrue(d["recent"])
        self.assertEqual(P.CLIENT.get("/scoring/me", headers=P.H("adm_u")).status_code, 403)
        P.CLIENT.put("/scoring/settings", json={"driver_sees_rank": True, "leaderboard_top3": True}, headers=P.H("adm_u"))
        d = P.CLIENT.get("/scoring/me", headers=P.H("drv_u2")).json()
        self.assertIsNotNone(d["rank"])
        self.assertEqual(len(d["leaderboard"]), 2)
        P.CLIENT.put("/scoring/settings", json={"driver_sees_score": False, "driver_sees_rank": False, "leaderboard_top3": False},
                     headers=P.H("adm_u"))
        self.assertFalse(P.CLIENT.get("/scoring/me", headers=P.H("drv_u")).json()["enabled"])
        P.CLIENT.put("/scoring/settings", json={"driver_sees_score": True}, headers=P.H("adm_u"))

    def test_report_and_highlight(self):
        ws = ds.week_start(datetime.now(ds.LOCAL_TZ).date())
        r = P.CLIENT.get(f"/scoring/report?week={ws.isoformat()}", headers=P.H("adm_u"))
        self.assertEqual(r.status_code, 200, r.text)
        d = r.json()
        self.assertFalse(d["email"])
        self.assertIn("summary", d)
        self.assertEqual(P.CLIENT.get("/scoring/report", headers=P.H("staff_u")).status_code, 403)
        h = P.CLIENT.get("/scoring/highlight", headers=P.H("staff_u")).json()
        self.assertTrue(h["ready"])
        self.assertEqual(h["best"]["id"], P.DRV_U)


if __name__ == "__main__":
    unittest.main()
