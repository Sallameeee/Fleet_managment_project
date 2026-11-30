"""DEV-ONLY: the real backend app on an IN-MEMORY database with a fictional
University and a fictional School, for looking at / screenshotting the driver
evaluation (ranking, person page, weekly report, settings, Today / Overview
highlight, Trip debug section, the driver's own screen). Nothing touches
production (no network). Never deploy this: it accepts any token as the demo
owner, and ?as=driver on /scoring/me answers as a demo driver.

The trips are the BACKTEST's simulated weeks (tests/scoring_backtest.py), moved
in time so the last simulated week ends today, measured and judged by the real
runtime (driver_scoring_runtime) exactly as production does.

Usage: python qa/scoring_demo_server.py [port]   (default 8768)
"""
from __future__ import annotations

import os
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
import driver_scoring as ds  # noqa: E402
import driver_scoring_runtime as rt  # noqa: E402
import eta_learn as el  # noqa: E402
import main  # noqa: E402
import scoring_backtest as bt  # noqa: E402
import uvicorn  # noqa: E402
from fastapi import Request  # noqa: E402
from fastapi.middleware.cors import CORSMiddleware  # noqa: E402

ORG_U = "e7b00000-0000-4000-8000-0000000000a1"
ORG_S = "e7b00000-0000-4000-8000-0000000000a2"
OWNER_U = {"id": "e7b00000-0000-4000-8000-00000000ad01", "org_id": ORG_U, "role": "owner", "permissions": {},
           "is_active": True, "name": "مدير النقل", "username": "demo_owner"}
OWNER_S = {**OWNER_U, "id": "e7b00000-0000-4000-8000-00000000ad02", "org_id": ORG_S, "name": "مديرة النقل المدرسي"}
NAMES = {"excellent": "أحمد سمير", "good": "محمود عادل", "good_one_bad": "خالد فتحي", "average": "ياسر حمدي",
         "careless": "هشام رضا", "dangerous": "طارق منصور", "new": "عمر نبيل"}
STOP_NAMES = {
    "A": ["بوابة المجمع السكني", "شارع النيل", "الميدان الرئيسي", "العيادة", "السوق", "مدخل المدينة", "البوابة الجامعية", "كلية الهندسة"],
    "B": ["محطة الحي الأول", "الجسر", "المستشفى", "الحديقة", "المحور", "مدخل الجامعة", "كلية العلوم", "نهاية الحرم"],
    "C": ["محطة المترو", "شارع المصانع", "الكورنيش", "دار السلام", "المعادي", "الطريق الدائري", "البوابة الجنوبية", "كلية الطب"],
}
ROUTE_NAMES = {"A": "الشيخ زايد إلى الحرم الجامعي", "B": "السادس من أكتوبر إلى الحرم الجامعي", "C": "حلوان إلى الحرم الجامعي"}


def uid(key: str) -> str:
    n = abs(hash(key)) % 10 ** 12
    return f"e7b00000-0000-4000-8000-{n:012d}"


DRIVERS = {k: uid("drv-" + k) for k in NAMES}
STATE = {"as": "owner_u"}


def _user(request: Request) -> dict:
    who = request.query_params.get("as") or request.headers.get("x-demo-as") or STATE["as"]
    if who == "driver":
        return {"id": DRIVERS["good"], "org_id": ORG_U, "role": "driver", "permissions": {}, "is_active": True,
                "name": NAMES["good"], "username": "drv"}
    if who == "owner_s":
        return OWNER_S
    return OWNER_U


main.app.dependency_overrides[auth.get_current_user] = _user
auth._verify_token = lambda creds: __import__("types").SimpleNamespace(id=OWNER_U["id"])


def seed() -> None:
    t = DB.tables
    t["organizations"] = [
        {"id": ORG_U, "name": "جامعة المستقبل (عرض)", "slug": "demo-uni", "module": "university", "status": "active",
         "log_settings": {}, "enabled_features": None, "long_stop_minutes": 5, "logo_url": None},
        {"id": ORG_S, "name": "مدارس الأمل (عرض)", "slug": "demo-school", "module": "school", "status": "active",
         "log_settings": {}, "enabled_features": None, "long_stop_minutes": 5, "logo_url": None},
    ]
    t["profiles"] = [OWNER_U, OWNER_S] + [{"id": DRIVERS[k], "org_id": ORG_U, "role": "driver", "permissions": {}, "is_active": True,
                                         "name": NAMES[k], "username": k} for k in NAMES]
    for tb in ("trips", "location_pings", "trip_events", "alerts", "stop_visits", "assignments", "vehicles", "routes", "route_stops",
               "driver_trip_scores", "driver_scores", "driver_score_exclusions", "eta_accuracy", "bus_drivers"):
        t[tb] = []
    measures, assignments, trips_min, truth = bt.simulate(8, 11)
    routes = bt.build_routes()
    # shift: the last simulated week ends today (Cairo)
    ws_now = ds.week_start(datetime.now(ds.LOCAL_TZ).date())
    shift = timedelta(days=(ws_now - (bt.WEEK0 + timedelta(days=7 * 8))).days)   # the last simulated week = last week
    rid = {k: uid("route-" + k) for k in routes}
    for k, r in routes.items():
        t["routes"].append({"id": rid[k], "org_id": ORG_U, "name": ROUTE_NAMES[k], "geometry": None, "start_time": "07:00:00"})
    test_names = {"qa_emulator", "trainee"}

    def sh(x):
        # keep the Cairo wall-clock time (the simulated weeks cross the end of daylight saving)
        if x is None:
            return None
        loc = el._parse(x).astimezone(ds.LOCAL_TZ)
        moved = datetime.combine(loc.date() + shift, loc.timetz().replace(tzinfo=None), tzinfo=ds.LOCAL_TZ)
        return moved.astimezone(timezone.utc).isoformat().replace("+00:00", "Z")

    def shd(x):
        return None if x is None else (datetime.fromisoformat(x[:10]) + shift).date().isoformat()

    for m in measures:
        drv = m["driver_id"]
        m2 = dict(m)
        m2["org_id"] = ORG_U
        m2["trip_id"] = uid("trip-" + m["trip_id"])
        m2["driver_id"] = DRIVERS.get(drv, uid("test-" + drv)) if drv not in test_names else uid("test-" + drv)
        m2["route_id"] = rid.get(m.get("route_id"), m.get("route_id"))
        if m2["route_id"] is None:
            m2["route_id"] = rid["A"]
        for key in ("started_at", "ended_at", "scheduled_start", "first_departure", "speed_t0"):
            m2[key] = sh(m.get(key))
        m2["date"] = shd(m.get("date"))
        m2["stops"] = [{**s, "name": STOP_NAMES[s["id"][0]][int(s["order"]) - 1],
                        "arrival": sh(s.get("arrival")), "departure": sh(s.get("departure"))} for s in m.get("stops") or []]
        m2["stretches"] = [{**s, "start": sh(s["start"])} for s in m.get("stretches") or []]
        m2["episodes"] = [{**e, "start": sh(e["start"]), "end": sh(e["end"])} for e in m.get("episodes") or []]
        m2["off_route"] = [{**e, "at": sh(e["at"])} for e in m.get("off_route") or []]
        m2["wrong_way"] = [{**e, "at": sh(e["at"])} for e in m.get("wrong_way") or []]
        t["trips"].append({"id": m2["trip_id"], "org_id": ORG_U, "driver_id": m2["driver_id"], "route_id": m2["route_id"],
                           "assignment_id": None, "status": "completed", "started_at": m2["started_at"], "ended_at": m2["ended_at"],
                           "end_reason": m.get("end_reason"), "is_test": False})
        t["driver_trip_scores"].append({"trip_id": m2["trip_id"], "org_id": ORG_U, "driver_id": m2["driver_id"], "bus_driver_id": None,
                                        "route_id": m2["route_id"], "trip_date": m2["date"], "started_at": m2["started_at"],
                                        "rules_version": ds.RULES_VERSION, "measures": m2, "status": "measured"})
    for a in assignments:
        t["assignments"].append({**a, "id": uid(a["id"]), "org_id": ORG_U, "driver_id": DRIVERS.get(a["driver_id"]),
                                 "route_id": rid[a["route_id"]], "trip_date": shd(a["trip_date"]), "bus_driver_id": None,
                                 "created_at": sh(a["created_at"])})
    # assignments that ran are linked by driver/route/day in missed_assignments(); trips carry no assignment id here
    now = datetime.now(timezone.utc)
    print("recompute:", rt.recompute_org(ORG_U, now=now, history_weeks=8))
    print("recompute school:", rt.recompute_org(ORG_S, now=now))


def main_() -> None:
    port = int(sys.argv[1]) if len(sys.argv) > 1 and sys.argv[1].isdigit() else 8768
    seed()
    main.app.add_middleware(CORSMiddleware, allow_origins=["*"], allow_methods=["*"], allow_headers=["*"])
    print(f"Driver evaluation demo backend on http://127.0.0.1:{port} (in-memory, fictional data)")
    uvicorn.run(main.app, host="127.0.0.1", port=port, log_level="warning")


if __name__ == "__main__":
    main_()
