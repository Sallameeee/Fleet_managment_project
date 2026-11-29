"""DEV-ONLY: the real backend app on an IN-MEMORY database with a fictional
school day, for looking at / screenshotting the manager's "Today" screen.
Nothing touches production (no network at all). Never deploy this; it accepts
any token as the demo owner.

The clock of GET /today is frozen at 07:50 Cairo today so the day reads like a
real morning: late and not-started trips, a bus with no location, a bus that
moved without the trip being started, a phone that is not ready, running trips
with next stop + ETA, scheduled and completed trips.

Usage: python qa/today_demo_server.py [port] [--empty]   (default 8766)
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

import fake_supabase  # noqa: E402

DB = fake_supabase.install()

import auth  # noqa: E402
import gps_sim as g  # noqa: E402
import main  # noqa: E402
import stop_progress as sp  # noqa: E402
import uvicorn  # noqa: E402
from capacity_logic import LOCAL_TZ  # noqa: E402
from fastapi import Request  # noqa: E402
from fastapi.middleware.cors import CORSMiddleware  # noqa: E402
import routers.today as today_router  # noqa: E402

ORG = "7d000000-0000-4000-8000-0000000000a1"
OWNER = {"id": "7d000000-0000-4000-8000-00000000ad01", "org_id": ORG, "role": "owner", "permissions": {},
         "is_active": True, "name": "مدير النقل", "username": "demo_owner"}

DAY = datetime.now(LOCAL_TZ).date()
NOW = datetime(DAY.year, DAY.month, DAY.day, 7, 50, tzinfo=LOCAL_TZ).astimezone(timezone.utc)


class _Frozen(datetime):
    @classmethod
    def now(cls, tz=None):
        return NOW if tz is None or tz == timezone.utc else NOW.astimezone(tz)


today_router.datetime = _Frozen  # only the Today screen's clock


def _user(request: Request) -> dict:
    return OWNER


main.app.dependency_overrides[auth.get_current_user] = _user
auth._verify_token = lambda creds: __import__("types").SimpleNamespace(id=OWNER["id"])

DRIVERS = [("أحمد سالم", "01001234501"), ("محمود عبد الله", "01001234502"), ("كريم فؤاد", "01001234503"),
           ("يوسف حسن", "01001234504"), ("مصطفى رجب", "01001234505"), ("عمرو نبيل", "01001234506"),
           ("حسام الدين علي", "01001234507"), ("طارق منير", "01001234508"), ("وليد شاكر", "01001234509"),
           ("سامح عادل", "01001234510"), ("إبراهيم فتحي", "01001234511")]
ROUTES = ["الحي السابع", "الشيخ زايد", "حدائق أكتوبر", "الحصري", "المحور المركزي", "الحي المتميز",
          "دريم لاند", "النرجس", "الواحة", "بيفرلي هيلز", "جامعة مصر"]
BASE = (29.9600, 30.9200)


def L(h: int, m: int) -> datetime:
    return datetime(DAY.year, DAY.month, DAY.day, h, m, tzinfo=LOCAL_TZ).astimezone(timezone.utc)


def stops_for(i: int) -> list:
    pts = [g.offset(BASE, 900 * k + 300 * i, 700 * k - 200 * i) for k in range(6)]
    return [{"id": f"r{i}-s{k + 1}", "route_id": f"route-{i}", "stop_order": k + 1, "name": f"محطة {k + 1}",
             "lat": p[0], "lng": p[1], "dwell_minutes": 1} for k, p in enumerate(pts)]


def run_progress(stops: list, t0: datetime, until_stop: int, extra_s: int = 0, seed: int = 3) -> tuple:
    """Progression state after driving to stop `until_stop` (index), plus the last fix time."""
    pts = [(s["lat"], s["lng"]) for s in stops]
    tr = g.Track(g.offset(pts[0], 0, -300), t0, seed=seed, sigma_m=10, clip_m=25)
    tr.drive(pts[0], 25).dwell(45)
    for p in pts[1:until_stop + 1]:
        tr.drive(p, 35).dwell(40)
    if until_stop + 1 < len(pts) and extra_s:
        tr.drive(g.lerp(pts[until_stop], pts[until_stop + 1], 0.45), 35)
    st = sp.new_state()
    cfg = sp.config()
    for f in tr.fixes:
        st, _ = sp.step(st, stops, f, cfg)
    return st, sp._parse(tr.fixes[-1]["recorded_at"]), tr.fixes[-1]


def seed(empty: bool = False) -> None:
    t = DB.tables
    t["organizations"] = [{"id": ORG, "name": "مدارس النخبة الدولية", "slug": "demo-school", "module": "school", "status": "active",
                           "log_settings": {"auto_trip": {"auto_start": False}}, "enabled_features": None, "long_stop_minutes": 5}]
    t["profiles"] = [OWNER] + [{"id": f"drv-{i}", "org_id": ORG, "role": "driver", "permissions": {}, "is_active": True,
                                "name": n, "phone": ph} for i, (n, ph) in enumerate(DRIVERS)]
    for name in ("alerts", "trips", "assignments", "route_stops", "routes", "vehicles", "device_readiness",
                 "location_pings", "trip_events", "stop_visits", "trip_heartbeats", "notifications", "alert_rules"):
        t[name] = []
    if empty:
        return
    t["vehicles"] = [{"id": f"veh-{i}", "org_id": ORG, "bus_number": str(11 + i * 3), "share_token": f"s{i}"} for i in range(11)]
    for i, r in enumerate(ROUTES):
        t["routes"].append({"id": f"route-{i}", "org_id": ORG, "name": f"مسار {r}", "start_time": None})
        t["route_stops"] += stops_for(i)

    def assign(i, h, m, shift="الفترة الصباحية", end=None):
        t["assignments"].append({"id": f"as-{i}", "org_id": ORG, "driver_id": f"drv-{i}", "route_id": f"route-{i}",
                                 "vehicle_id": f"veh-{i}", "trip_date": DAY.isoformat(), "start_time": f"{h:02d}:{m:02d}",
                                 "end_time": end, "shift_label": shift})

    def trip(i, status, started, **kw):
        row = {"id": f"trip-{i}", "org_id": ORG, "assignment_id": f"as-{i}", "driver_id": f"drv-{i}",
               "route_id": f"route-{i}", "vehicle_id": f"veh-{i}", "status": status, "started_at": started.isoformat(),
               "ended_at": None, "start_mode": "manual", "progress_version": 1}
        row.update(kw)
        t["trips"].append(row)

    def ready(i, ok, blocking=None):
        t["device_readiness"].append({"driver_id": f"drv-{i}", "org_id": ORG, "checked_at": (NOW - timedelta(hours=1)).isoformat(),
                                      "ready": ok, "warning_count": 0, "blocking_count": 0 if ok else 1,
                                      "items": [] if ok else [{"key": blocking, "status": "fix", "blocking": True}]})

    for i in range(11):
        ready(i, True)

    # 0 late, not started (due 07:25)
    assign(0, 7, 25, end="09:00")
    # 1 running, no location for 6 min
    assign(1, 7, 15)
    st, _, f = run_progress(stops_for(1), L(7, 14), 2, extra_s=1, seed=5)
    trip(1, "active", L(7, 14), progress_state=st, last_fix_at=(NOW - timedelta(minutes=6)).isoformat(),
         last_signal_at=(NOW - timedelta(seconds=40)).isoformat(), last_heartbeat_at=(NOW - timedelta(seconds=40)).isoformat())
    # 2 moved without the trip being started (departure watch)
    assign(2, 7, 45)
    t["alerts"].append({"id": "al-2", "org_id": ORG, "trip_id": None, "driver_id": "drv-2", "type": "trip_not_started",
                        "occurred_at": L(7, 44).isoformat(), "detail": "moved", "meta": {"event": "moved_without_start", "assignment_id": "as-2"}})
    # 3 completed without stopping at 2 of 6 stops
    assign(3, 6, 30)
    st3, _, _ = run_progress(stops_for(3), L(6, 31), 5, seed=7)
    for k in (2, 3):
        st3["stops"][f"r3-s{k + 1}"]["status"] = "passed" if k == 2 else "skipped"
    trip(3, "completed", L(6, 31), ended_at=L(7, 20).isoformat(), progress_state=st3, end_reason="normal")
    # 4 phone not ready, starts in 10 min
    assign(4, 8, 0)
    ready(4, False, "location_on")
    t["device_readiness"] = [r for r in t["device_readiness"] if not (r["driver_id"] == "drv-4" and r["ready"])]
    # 5, 6 running normally (6 started automatically)
    for i, (h, m, upto) in ((5, (7, 20, 3)), (6, (7, 35, 1))):
        assign(i, h, m)
        st, last_t, _ = run_progress(stops_for(i), L(h, m - 1), upto, extra_s=1, seed=11 + i)
        trip(i, "active", L(h, m - 1), progress_state=st, last_fix_at=(NOW - timedelta(seconds=8)).isoformat(),
             last_signal_at=(NOW - timedelta(seconds=8)).isoformat(), last_heartbeat_at=(NOW - timedelta(seconds=30)).isoformat(),
             start_mode="auto" if i == 6 else "manual")
    # 7, 8 scheduled later (8: phone not ready, far ahead → quiet indicator)
    assign(7, 13, 30, shift="الفترة المسائية")
    assign(8, 14, 15, shift="الفترة المسائية")
    ready(8, False, "location_permission")
    t["device_readiness"] = [r for r in t["device_readiness"] if not (r["driver_id"] == "drv-8" and r["ready"])]
    # 9 completed on time, ended automatically; 10 completed, started late
    for i, (h, m, late, auto) in ((9, (6, 15, 2, True)), (10, (6, 40, 14, False))):
        assign(i, h, m)
        st, _, _ = run_progress(stops_for(i), L(h, m) + timedelta(minutes=late), 5, seed=21 + i)
        trip(i, "completed", L(h, m) + timedelta(minutes=late), ended_at=(L(h, m) + timedelta(minutes=late + 50)).isoformat(),
             progress_state=st, end_reason="auto_completed" if auto else "normal")


def main_() -> None:
    port = int(next((a for a in sys.argv[1:] if a.isdigit()), "8766"))
    seed(empty="--empty" in sys.argv)
    main.app.add_middleware(CORSMiddleware, allow_origins=["*"], allow_methods=["*"], allow_headers=["*"])
    print(f"today demo on http://127.0.0.1:{port} (clock {NOW.astimezone(LOCAL_TZ):%H:%M} Cairo)", flush=True)
    uvicorn.run(main.app, host="127.0.0.1", port=port, log_level="warning")


if __name__ == "__main__":
    main_()
