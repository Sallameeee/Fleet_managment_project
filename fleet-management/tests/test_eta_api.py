"""Learning ETA through the REAL FastAPI app on the in-memory database:
one prediction in the driver's ping response and GET progress (with the route
line for the phone), the admin test-trip flag, the Reports line, the
super-admin overview (orgs kept apart) and the route quality report."""
import os
import sys
import unittest
from datetime import datetime, timedelta, timezone

HERE = os.path.dirname(os.path.abspath(__file__))
sys.path.insert(0, HERE)

import test_pipeline as P  # noqa: E402  (installs the fake database + app)

import auth  # noqa: E402
import eta_learning  # noqa: E402
import eta_runtime  # noqa: E402
import gps_sim as g  # noqa: E402
import route_runtime  # noqa: E402

UTC = timezone.utc
TRIP = "f0000000-0000-4000-8000-0000000000e1"


def seed_route(geometry=True, far_pin=False):
    stops = [tuple(x) for x in P.STOPS]
    P.seed(datetime.now(UTC) - timedelta(minutes=20), TRIP)
    if geometry:
        P.DB.tables["routes"][0]["geometry"] = {"type": "LineString", "coordinates": [[s[1], s[0]] for s in stops]}
    P.DB.tables["routes"][0]["updated_at"] = datetime.now(UTC).isoformat()
    if far_pin:
        lat, lng = g.offset(stops[2], 174, 0)
        P.DB.tables["route_stops"][2].update(lat=lat, lng=lng)
    for t in ("eta_live", "eta_snapshots", "eta_accuracy", "eta_models", "eta_samples", "eta_trip_log"):
        P.DB.tables[t] = []
    route_runtime.clear()
    eta_runtime._model.clear()
    eta_runtime._acc.clear()
    eta_runtime._avail = None
    eta_learning._avail = None
    return stops


class LiveEta(unittest.TestCase):
    def test_one_prediction_for_the_driver_app(self):
        stops = seed_route()
        now = datetime.now(UTC)
        tr = g.Track(g.offset(stops[0], 0, -300), now - timedelta(minutes=6), seed=5, sigma_m=6)
        tr.drive(stops[0], 30).dwell(40).drive(g.lerp(stops[0], stops[1], 0.5), 50)
        shift = now - timedelta(seconds=10) - datetime.fromisoformat(tr.fixes[-1]["recorded_at"].replace("Z", "+00:00"))
        fixes = [dict(f, recorded_at=(datetime.fromisoformat(f["recorded_at"].replace("Z", "+00:00")) + shift).isoformat())
                 for f in tr.fixes]
        body = P.post_fixes(TRIP, fixes)
        prog = body.get("progress") or {}
        self.assertIn("eta", prog, prog.keys())
        eta = prog["eta"]
        self.assertEqual(eta["next_index"], 1)
        self.assertEqual(eta["stops"][0]["stop_id"], "stop-2")
        self.assertGreater(eta["stops"][0]["eta_s"], 0)
        self.assertEqual(prog["route"]["quality"], "good")
        self.assertTrue(prog["route"]["on_route"])
        self.assertEqual(len(P.DB.tables["eta_live"]), 1)
        self.assertTrue(P.DB.tables["eta_snapshots"])
        r = P.CLIENT.get(f"/trips/{TRIP}/progress", headers=P.H("drv_u"))
        self.assertEqual(r.status_code, 200, r.text)
        pr = r.json()["progress"]
        self.assertEqual(pr["eta"]["stops"][0]["stop_id"], "stop-2")
        self.assertGreaterEqual(len(pr["route_line"]), 2)       # the phone prepares the same line

    def test_no_route_line_falls_back(self):
        stops = seed_route(geometry=False)
        now = datetime.now(UTC)
        tr = g.Track(g.offset(stops[0], 0, -300), now - timedelta(minutes=3), seed=6, sigma_m=6)
        tr.drive(stops[0], 30).dwell(30)
        body = P.post_fixes(TRIP, tr.fixes)
        prog = body["progress"]
        self.assertNotIn("route_line", prog)
        self.assertIn("eta", prog)

    def test_accuracy_recorded_at_arrival(self):
        seed_route()
        actual = datetime.now(UTC)
        P.DB.tables["eta_snapshots"] = [
            {"trip_id": TRIP, "org_id": P.ORG_U, "route_id": P.ROUTE_U, "stop_id": "stop-3",
             "made_at": (actual - timedelta(minutes=m)).isoformat(), "mapbox_s": m * 60 - 60, "history_s": None,
             "live_s": m * 60 + 200, "blended_s": m * 60 + 20} for m in range(1, 32)]
        eta_runtime._record_accuracy({"id": TRIP, "org_id": P.ORG_U, "route_id": P.ROUTE_U}, "stop-3", actual.isoformat())
        rows = P.DB.tables["eta_accuracy"]
        self.assertEqual({r["horizon_min"] for r in rows}, {5, 10, 15, 30})
        self.assertEqual({r["source"] for r in rows}, {"mapbox", "live", "blended"})
        self.assertTrue(all(r["counted"] for r in rows))
        eta_runtime._record_accuracy({"id": TRIP, "org_id": P.ORG_U, "route_id": P.ROUTE_U}, "stop-3", actual.isoformat())
        self.assertEqual(len(P.DB.tables["eta_accuracy"]), len(rows))   # once per stop


class AdminApi(unittest.TestCase):
    def test_test_flag_excludes_the_trip(self):
        seed_route()
        P.DB.tables["trips"][0].update(status="completed", ended_at=datetime.now(UTC).isoformat())
        r = P.CLIENT.patch(f"/eta/trips/{TRIP}/test", json={"is_test": True}, headers=P.H("adm_u"))
        self.assertEqual(r.status_code, 200, r.text)
        self.assertTrue(r.json()["is_test"])
        self.assertFalse(r.json()["learns"])
        self.assertIn("marked_test", [x["code"] for x in r.json()["reasons"]])
        self.assertTrue(P.DB.tables["trips"][0]["is_test"])
        log = P.DB.tables["eta_trip_log"][0]
        self.assertFalse(log["eligible"])
        # another org's admin cannot touch it
        r = P.CLIENT.patch(f"/eta/trips/{TRIP}/test", json={"is_test": False}, headers=P.H("adm_s"))
        self.assertEqual(r.status_code, 404)

    def test_reports_line_hidden_until_enough_data(self):
        seed_route()
        r = P.CLIENT.get("/eta/accuracy/org", headers=P.H("adm_u"))
        self.assertEqual(r.status_code, 200, r.text)
        self.assertEqual(r.json()["status"], "collecting")
        now = datetime.now(UTC)
        P.DB.tables["eta_accuracy"] = [
            {"trip_id": TRIP, "org_id": P.ORG_U, "route_id": P.ROUTE_U, "stop_id": "stop-2", "horizon_min": 10,
             "source": "blended", "made_at": (now - timedelta(days=1, minutes=10)).isoformat(),
             "actual_at": (now - timedelta(days=1)).isoformat(), "error_s": 30 if i % 5 else 300, "counted": True,
             "tod": "am_peak", "day_type": "work"} for i in range(40)]
        line = P.CLIENT.get("/eta/accuracy/org", headers=P.H("adm_u")).json()
        self.assertEqual(line["status"], "ready")
        self.assertEqual(line["pct"], 80)
        # the School org sees none of the University org's arrivals
        self.assertEqual(P.CLIENT.get("/eta/accuracy/org", headers=P.H("adm_s")).json()["status"], "collecting")

    def test_super_admin_overview(self):
        seed_route()
        now = datetime.now(UTC)
        P.DB.tables["eta_accuracy"] = [
            {"trip_id": TRIP, "org_id": P.ORG_U, "route_id": P.ROUTE_U, "stop_id": "stop-2", "horizon_min": h,
             "source": s, "made_at": (now - timedelta(minutes=h)).isoformat(), "actual_at": now.isoformat(),
             "error_s": e, "counted": True, "tod": "am_peak", "day_type": "work"}
            for h in (30, 15, 10, 5) for s, e in (("blended", 40), ("mapbox", -200), ("history", 20))]
        P.main.app.dependency_overrides[auth.require_super_admin] = lambda: {"id": "sa", "permissions": {"view_all": True}}
        try:
            r = P.CLIENT.get("/eta/accuracy", headers=P.H("adm_u"))
        finally:
            P.main.app.dependency_overrides.pop(auth.require_super_admin, None)
        self.assertEqual(r.status_code, 200, r.text)
        d = r.json()
        self.assertEqual(d["h10"]["blended"]["within_2min_pct"], 100.0)
        self.assertEqual(d["h10"]["mapbox"]["within_2min_pct"], 0.0)
        route = d["routes"][0]
        self.assertEqual(route["org_id"], P.ORG_U)
        self.assertEqual(route["module"], "university")
        self.assertEqual(route["stops"][0]["stop_id"], "stop-2")

    def test_route_quality_flags_a_far_pin(self):
        seed_route(far_pin=True)
        r = P.CLIENT.get(f"/eta/routes/{P.ROUTE_U}/quality", headers=P.H("adm_u"))
        self.assertEqual(r.status_code, 200, r.text)
        q = r.json()
        self.assertEqual(q["quality"], "fair")
        self.assertTrue(q["usable"])
        far = [i for i in q["issues"] if i["code"] == "stop_far"]
        self.assertEqual(len(far), 1)
        self.assertIn("موقع المحطة بعيد عن المسار بمقدار", far[0]["text_ar"])
        r = P.CLIENT.get(f"/eta/routes/{P.ROUTE_U}/quality", headers=P.H("adm_s"))
        self.assertEqual(r.status_code, 404)


if __name__ == "__main__":
    unittest.main()
