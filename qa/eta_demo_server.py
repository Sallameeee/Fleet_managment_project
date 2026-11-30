"""DEV-ONLY: the real backend app on an IN-MEMORY database with fictional
organizations, for looking at / screenshotting the ETA pages (super-admin ETA
accuracy, the Reports line, Trip debug "predicted vs actual", route line
quality). Nothing touches production (no network at all). Never deploy this:
it accepts any token as the demo owner / demo platform admin.

The accuracy numbers are the BACKTEST's real output (tests/eta_backtest.py
--records qa/out/eta_backtest_records.json), moved in time so they end
yesterday and spread over two fictional university routes and one school route.

Usage: python qa/eta_demo_server.py [port]   (default 8767)
"""
from __future__ import annotations

import json
import os
import random
import sys
from datetime import datetime, timedelta, timezone
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT / "fleet-management"))
sys.path.insert(0, str(ROOT / "fleet-management" / "tests"))
os.environ["LIFECYCLE_SWEEP"] = "0"
os.environ["ETA_MAPBOX"] = "0"

import fake_supabase  # noqa: E402

DB = fake_supabase.install()

import auth  # noqa: E402
import eta_learn as el  # noqa: E402
import gps_sim as g  # noqa: E402
import main  # noqa: E402
import uvicorn  # noqa: E402
from fastapi import Request  # noqa: E402
from fastapi.middleware.cors import CORSMiddleware  # noqa: E402

ORG_U = "e7a00000-0000-4000-8000-0000000000a1"
ORG_S = "e7a00000-0000-4000-8000-0000000000a2"
OWNER = {"id": "e7a00000-0000-4000-8000-00000000ad01", "org_id": ORG_U, "role": "owner", "permissions": {},
         "is_active": True, "name": "مدير النقل", "username": "demo_owner"}
SUPER = {"id": "e7a00000-0000-4000-8000-00000000sa01", "name": "فريق المنصة", "email": "demo@example.invalid",
         "permissions": {"view_all": True}, "is_active": True}

def _user(request: Request) -> dict:
    return OWNER


main.app.dependency_overrides[auth.get_current_user] = _user
main.app.dependency_overrides[auth.require_super_admin] = lambda: SUPER
auth._verify_token = lambda creds: __import__("types").SimpleNamespace(id=OWNER["id"])

R1, R2, R3 = ("e7a00000-0000-4000-8000-0000000000r1", "e7a00000-0000-4000-8000-0000000000r2",
              "e7a00000-0000-4000-8000-0000000000r3")
NAMES1 = ["بوابة المجمع السكني", "شارع النيل", "الميدان الرئيسي", "العيادة", "السوق", "البوابة الجامعية", "كلية الهندسة", "نهاية الحرم"]
NAMES2 = ["محطة الحي الأول", "الجسر", "مدخل المدينة", "المستشفى", "الحديقة", "البوابة الجامعية", "كلية العلوم", "نهاية الحرم"]
NAMES3 = ["الحي الثامن", "المسجد الكبير", "الصيدلية", "المدرسة"]


def _route(rid, org, name, base, names, far_index=None):
    pts = [base]
    for d, hd in zip([1200, 900, 2100, 1500, 1800, 800, 1600][: len(names) - 1], [90, 60, 100, 45, 120, 90, 30]):
        import math
        a = math.radians(hd)
        pts.append(g.offset(pts[-1], d * math.cos(a), d * math.sin(a)))
    DB.tables.setdefault("routes", []).append({"id": rid, "org_id": org, "name": name, "color": "#3AA76D", "is_active": True,
                                               "geometry": {"type": "LineString", "coordinates": [[p[1], p[0]] for p in pts]},
                                               "updated_at": datetime.now(timezone.utc).isoformat(), "total_km": 10, "est_minutes": 40,
                                               "start_time": "07:00:00", "created_at": "2026-09-01T00:00:00Z"})
    for i, (p, n) in enumerate(zip(pts, names)):
        if i == far_index:
            p = g.offset(p, 174, 0)
        DB.tables.setdefault("route_stops", []).append({"id": f"{rid}-s{i + 1}", "route_id": rid, "stop_order": i + 1, "name": n,
                                                        "lat": p[0], "lng": p[1], "dwell_minutes": 1, "arrival_time": None})


def seed() -> None:
    t = DB.tables
    t["organizations"] = [
        {"id": ORG_U, "name": "جامعة المستقبل (عرض)", "slug": "demo-uni", "module": "university", "status": "active",
         "log_settings": {}, "enabled_features": None, "long_stop_minutes": 5},
        {"id": ORG_S, "name": "مدارس الأمل (عرض)", "slug": "demo-school", "module": "school", "status": "active",
         "log_settings": {}, "enabled_features": None, "long_stop_minutes": 5},
    ]
    t["profiles"] = [OWNER]
    t["super_admins"] = [SUPER]
    for tb in ("trips", "location_pings", "trip_heartbeats", "trip_events", "alerts", "stop_visits", "eta_live",
               "eta_snapshots", "eta_samples", "assignments", "vehicles", "stop_events"):
        t[tb] = []
    _route(R1, ORG_U, "الشيخ زايد إلى الحرم الجامعي", (30.0444, 31.2357), NAMES1, far_index=2)
    _route(R2, ORG_U, "السادس من أكتوبر إلى الحرم الجامعي", (29.97, 30.93), NAMES2)
    _route(R3, ORG_S, "مسار الصباح – الحي الثامن", (30.06, 31.33), NAMES3)

    data = json.loads((ROOT / "qa" / "out" / "eta_backtest_records.json").read_text(encoding="utf-8"))
    recs = data["records"]
    last = max(el._parse(r["actual_at"]) for r in recs)
    shift = (datetime.now(timezone.utc) - timedelta(days=1)) - last
    rng = random.Random(5)
    acc = []
    trips = {}
    for r in recs:
        for rid, org, keep in ((R1, ORG_U, 1.0), (R2, ORG_U, 0.55)):
            if rng.random() > keep:
                continue
            tid = f"{rid[-2:]}-{r['trip']}"
            stop = f"{rid}-{r['stop_id']}"
            sh = lambda x: (el._parse(x) + shift).isoformat()
            acc.append({"trip_id": tid, "org_id": org, "route_id": rid, "stop_id": stop, "horizon_min": r["horizon_min"],
                        "source": r["source"], "made_at": sh(r["made_at"]), "predicted_at": sh(r["predicted_at"]),
                        "actual_at": sh(r["actual_at"]), "error_s": r["error_s"], "tod": r.get("tod"),
                        "day_type": el.day_type(sh(r["actual_at"])), "counted": True})
            trips.setdefault(tid, (rid, org))
    # The school route has only just started: a handful of arrivals (still "collecting").
    for r in recs[:40]:
        acc.append({"trip_id": "s3-x", "org_id": ORG_S, "route_id": R3, "stop_id": f"{R3}-s2", "horizon_min": r["horizon_min"],
                    "source": r["source"], "made_at": r["made_at"], "predicted_at": r["predicted_at"],
                    "actual_at": (datetime.now(timezone.utc) - timedelta(days=2)).isoformat(), "error_s": r["error_s"],
                    "tod": r.get("tod"), "day_type": "work", "counted": True})
    t["eta_accuracy"] = acc
    logs = []
    for tid, (rid, org) in trips.items():
        logs.append({"trip_id": tid, "org_id": org, "route_id": rid, "eligible": True, "reasons": [], "samples": 13,
                     "details": {}, "learned_at": datetime.now(timezone.utc).isoformat()})
    for key, n in data["excluded"].items():
        reason = key.split(":")[1]
        for i in range(n // 3 if reason != "marked_test" else n):
            logs.append({"trip_id": f"x-{reason}-{i}", "org_id": ORG_U, "route_id": R1, "eligible": False, "reasons": [reason],
                         "samples": 0, "details": {}, "learned_at": datetime.now(timezone.utc).isoformat()})
    logs.append({"trip_id": "x-poor", "org_id": ORG_U, "route_id": R2, "eligible": False, "reasons": ["poor_gps"], "samples": 0,
                 "details": {}, "learned_at": datetime.now(timezone.utc).isoformat()})
    t["eta_trip_log"] = logs
    t["eta_models"] = [
        {"route_id": R1, "org_id": ORG_U, "model": {}, "trips_learned": sum(1 for x in trips.values() if x[0] == R1), "samples": 1240,
         "computed_at": datetime.now(timezone.utc).isoformat()},
        {"route_id": R2, "org_id": ORG_U, "model": {}, "trips_learned": sum(1 for x in trips.values() if x[0] == R2), "samples": 690,
         "computed_at": datetime.now(timezone.utc).isoformat()},
        {"route_id": R3, "org_id": ORG_S, "model": {}, "trips_learned": 4, "samples": 12,
         "computed_at": datetime.now(timezone.utc).isoformat()},
    ]
    # One finished trip for Trip debug: its own arrivals (predicted vs actual).
    demo_tid = next(tid for tid, (rid, _o) in trips.items() if rid == R1)
    rows = [a for a in acc if a["trip_id"] == demo_tid]
    first = min(el._parse(a["actual_at"]) for a in rows)
    t["trips"] = [{"id": demo_tid, "org_id": ORG_U, "driver_id": OWNER["id"], "route_id": R1, "vehicle_id": None,
                   "assignment_id": None, "status": "completed", "started_at": (first - timedelta(minutes=8)).isoformat(),
                   "ended_at": (first + timedelta(minutes=40)).isoformat(), "progress_version": 0, "is_test": False,
                   "end_reason": "normal"}]
    print("demo trip for Trip debug:", demo_tid)


def main_() -> None:
    port = int(sys.argv[1]) if len(sys.argv) > 1 and sys.argv[1].isdigit() else 8767
    seed()
    main.app.add_middleware(CORSMiddleware, allow_origins=["*"], allow_methods=["*"], allow_headers=["*"])
    print(f"ETA demo backend on http://127.0.0.1:{port} (in-memory, fictional data)")
    uvicorn.run(main.app, host="127.0.0.1", port=port, log_level="warning")


if __name__ == "__main__":
    main_()
