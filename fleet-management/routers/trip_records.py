"""TRIPS — the admin's Trips section (list, trip page, replay, logs, notes,
review, exports, comparison). Replaces History and Trip debug as the place an
admin looks at a trip; every number comes from the same tables as the rest of
the dashboard:

  events          alert_events (the Alerts page's table)          — never `alerts`
  stops           stop_visits + the trip's frozen schedule (trips.schedule)
  distance/speed  trips.summary (trip_summary.py, measured once from the fixes)
  tracking        trip_heartbeats, location_pings, trip_events (the decision log)

  GET    /trip-records                  the list (started trips + scheduled runs that
                                        never started), filters, counts, paging
  GET    /trip-records/export           the same list as CSV or Excel
  GET    /trip-records/find?q=          trip number / id -> the trip
  GET    /trip-records/compare          runs of one route side by side
  GET    /trip-records/{ref}            one trip (or plan:<assignment_id>) in full
  GET    /trip-records/{id}/track       GPS path for the replay: time, place, speed,
                                        and the speed limit in force at each fix
  GET    /trip-records/{id}/logs/{kind} gps | heartbeats | decisions (paged, admins)
  GET    /trip-records/{id}/logs/{kind}/export   CSV
  POST   /trip-records/{ref}/notes      an admin note
  DELETE /trip-records/notes/{note_id}
  POST   /trip-records/{id}/review      mark reviewed / not reviewed

Access: view_tracking to look (as History was), manage_trips to write notes and
review marks, manage_settings for the raw logs (as Trip debug was). Every read
is scoped to the caller's organisation, so a University admin can never open a
School trip (or the reverse); School-only parts (attendance) are added only for
School organisations. Feature flag: TRIP_RECORDS (on unless "0").
"""

from __future__ import annotations

import csv
import io
import json
import os
import re
from collections import Counter, defaultdict
from datetime import date, datetime, time, timedelta, timezone
from typing import Optional

import httpx
from fastapi import APIRouter, Depends, HTTPException, Query, status
from fastapi.responses import Response
from pydantic import BaseModel, Field

import app_event_text
import event_engine
import features
import gps_filter
import live_status
import trip_events
import trip_lifecycle as lc
import driver_scoring as ds
import trip_summary
from alert_text import type_label
from auth import require_permission
from capacity_logic import LOCAL_TZ, org_module
from database import supabase
from log_settings_logic import effective_log_settings

router = APIRouter(prefix="/trip-records", tags=["trip-records"])

VIEW = require_permission("view_tracking")
ACT = require_permission("manage_trips")
ADMIN = require_permission("manage_settings")

UUID_RE = re.compile(r"^[0-9a-f]{8}-[0-9a-f]{4}-[0-9a-f]{4}-[0-9a-f]{4}-[0-9a-f]{12}$", re.I)
NO_RE = re.compile(r"^\s*(?:tr|#|رقم)?\s*[-:#]?\s*(\d{1,9})\s*$", re.I)
STATUSES = ("live", "completed", "cancelled", "upcoming", "late_start", "not_started")
SORTS = ("default", "newest", "oldest", "longest", "distance", "events", "delay", "number")
ENDED_BY = {"normal": "driver", "auto_completed": "auto", "cancelled": "admin", "driver_deactivated": "admin",
            "app_closed": "system", "device_power": "system", "uncertain": "system", "network_lost_resumed": "system"}
END_TEXT = {
    "normal": ("The driver ended the trip", "أنهى السائق الرحلة"),
    "auto_completed": ("Ended automatically — the bus reached the last stop", "انتهت تلقائيًا — وصلت الحافلة إلى المحطة الأخيرة"),
    "cancelled": ("Cancelled by the administration", "ألغتها الإدارة"),
    "driver_deactivated": ("Ended because the driver's account was deactivated", "انتهت لأن حساب السائق أُوقف"),
    "app_closed": ("Closed by the system — the app was closed and no signal came back", "أغلقها النظام — أُغلق التطبيق ولم تعد الإشارة"),
    "device_power": ("Closed by the system — the phone was probably switched off or its battery ran out",
                     "أغلقها النظام — الأرجح أن الهاتف أُطفئ أو نفدت بطاريته"),
    "uncertain": ("Closed by the system — no signal from the phone (cause unknown)", "أغلقها النظام — لا إشارة من الهاتف (السبب غير معروف)"),
    "network_lost_resumed": ("Closed by the system after the connection was lost", "أغلقها النظام بعد انقطاع الاتصال"),
}
TRACKING_TYPES = ("connection_lost", "gps_lost", "offline")
STOP_TYPES = ("stop_arrival", "stop_departure", "stop_missed", "short_stop")
TRIP_TYPES = ("trip_started", "trip_ended", "trip_not_started")
EVENT_COLS = ("id, trip_id, driver_id, vehicle_id, route_id, assignment_id, type, kind, status, severity, started_at, ended_at, "
              "duration_s, lat, lng, end_lat, end_lng, peak_value, peak_at, peak_lat, peak_lng, value_unit, limit_value, "
              "limit_source, metrics, levels, escalations, message_en, message_ar, is_read, notified_at")


def enabled() -> bool:
    return os.getenv("TRIP_RECORDS", "1") != "0"


def _guard() -> None:
    if not enabled():
        raise HTTPException(status_code=status.HTTP_404_NOT_FOUND, detail="The Trips section is switched off.")


def trip_code(no) -> Optional[str]:
    return f"TR-{no}" if no is not None else None


def parse_trip_no(q: Optional[str]) -> Optional[int]:
    m = NO_RE.match(q or "")
    return int(m.group(1)) if m else None


def _rows(q) -> list:
    try:
        return q.execute().data or []
    except Exception:
        return []


def _dt(v) -> Optional[datetime]:
    if not v:
        return None
    try:
        return gps_filter.parse_dt(v)
    except Exception:
        return None


def _iso(d: Optional[datetime]) -> Optional[str]:
    return d.isoformat() if d else None


def _today() -> date:
    return datetime.now(LOCAL_TZ).date()


def _late_min(org_id: str) -> float:
    try:
        return float((effective_log_settings(org_id).get("trip_not_started") or {}).get("threshold") or 10)
    except Exception:
        return 10.0


def _period(preset: Optional[str], d_from: Optional[date], d_to: Optional[date]) -> tuple[date, date, str]:
    today = _today()
    p = (preset or "").lower()
    if p == "yesterday":
        return today - timedelta(days=1), today - timedelta(days=1), p
    if p in ("7d", "week"):
        return today - timedelta(days=6), today, "7d"
    if p in ("30d", "month30"):
        return today - timedelta(days=29), today, "30d"
    if p == "month":
        return today.replace(day=1), today, p
    if d_from or d_to:
        a, b = d_from or d_to, d_to or d_from
        if b < a:
            a, b = b, a
        if (b - a).days > 400:
            raise HTTPException(status_code=status.HTTP_400_BAD_REQUEST, detail="Choose a range of at most 400 days.")
        return a, b, "custom"
    return today, today, "today"


def _ended_by(trip: dict) -> Optional[str]:
    if trip.get("status") == "active":
        return None
    r = trip.get("end_reason")
    if r in ENDED_BY:
        return ENDED_BY[r]
    if trip.get("status") == "cancelled":
        return "admin"
    return None


def _names(driver_ids, vehicle_ids, route_ids, org_id: str) -> tuple[dict, dict, dict]:
    def ids(x):
        return sorted({i for i in x if i})
    d_ids, v_ids, r_ids = ids(driver_ids), ids(vehicle_ids), ids(route_ids)
    drivers = {r["id"]: r for r in _rows(supabase.table("profiles").select("id, name, phone").eq("org_id", org_id)
                                         .in_("id", d_ids))} if d_ids else {}
    vehicles = {r["id"]: r for r in _rows(supabase.table("vehicles").select("id, bus_number").eq("org_id", org_id)
                                          .in_("id", v_ids))} if v_ids else {}
    routes = {}
    if r_ids:
        cols = "id, name, color, total_km, est_minutes, start_time"
        routes = {r["id"]: r for r in _rows(supabase.table("routes").select(cols).eq("org_id", org_id).in_("id", r_ids))}
    return drivers, vehicles, routes


# ── stops, served and on time (one rule for the list and the trip page) ─────
def _stop_context(trips: list) -> dict:
    """Everything needed to judge the stops of many trips with a few queries."""
    tids = [t["id"] for t in trips if t.get("id")]
    rids = sorted({t.get("route_id") for t in trips if t.get("route_id")})
    visits = defaultdict(list)
    if tids:
        for v in _rows(supabase.table("stop_visits").select("trip_id, stop_id, stop_order, stop_name, status, arrival_time, "
                                                            "departure_time, planned_dwell_seconds, actual_dwell_seconds, "
                                                            "closest_m, decided_by").in_("trip_id", tids)):
            visits[v["trip_id"]].append(v)
    stops = defaultdict(list)
    if rids:
        for s in _rows(supabase.table("route_stops").select("id, route_id, stop_order, name, lat, lng, dwell_minutes, arrival_time")
                       .in_("route_id", rids).order("stop_order", desc=False)):
            stops[s["route_id"]].append(s)
    vids = sorted({v["stop_id"] for vs in visits.values() for v in vs if v.get("stop_id")})
    now_wp = set()
    if vids:
        now_wp = {r["id"] for r in _rows(supabase.table("route_waypoints").select("id").in_("id", vids))}
    judged = defaultdict(list)
    if tids:
        for e in _rows(supabase.table("alert_events").select("trip_id, type, severity, metrics, started_at")
                       .in_("trip_id", tids).in_("type", ["stop_arrival", "stop_departure"])):
            judged[e["trip_id"]].append(e)
    return {"visits": visits, "stops": stops, "now_wp": now_wp, "judged": judged}


def _stop_rows(trip: dict, ctx: dict) -> list:
    """The trip's stops in order: the route's stops plus any stop the trip
    visited that was later removed (a stop later turned into a pass-through
    point is left out, as everywhere since alerts Task 3)."""
    cur = ctx["stops"].get(trip.get("route_id"), [])
    vis = {v["stop_id"]: v for v in ctx["visits"].get(trip["id"], []) if v.get("stop_id") not in ctx["now_wp"]}
    sched = (trip.get("schedule") or {}).get("stops") if isinstance(trip.get("schedule"), dict) else None
    rows = []
    seen = set()
    for s in cur:
        seen.add(s["id"])
        rows.append({"stop_id": s["id"], "order": s.get("stop_order"), "name": s.get("name"), "lat": s.get("lat"),
                     "lng": s.get("lng"), "dwell_min": s.get("dwell_minutes"), "removed": False, "visit": vis.get(s["id"])})
    for sid, v in vis.items():
        if sid in seen:
            continue
        rows.append({"stop_id": sid, "order": v.get("stop_order"), "name": v.get("stop_name"), "lat": None, "lng": None,
                     "dwell_min": None, "removed": True, "visit": v})
    rows.sort(key=lambda r: (r["order"] if r["order"] is not None else 9999))
    for i, r in enumerate(rows):
        r["last"] = i == len(rows) - 1
        r["first"] = i == 0
        e = (sched or {}).get(r["stop_id"]) or {}
        r["planned_at"] = e.get("at")
        r["planned_dwell_s"] = e.get("dwell_s") if e.get("dwell_s") is not None else (
            (r["dwell_min"] * 60) if r.get("dwell_min") is not None else None)
    return rows


def _served(r: dict) -> bool:
    v = r.get("visit") or {}
    st = v.get("status")
    # the bus "passing" its terminal means it reached the end of the route
    return st == "visited" or (st == "passed" and r.get("last"))


def stops_summary(trip: dict, ctx: dict) -> dict:
    rows = _stop_rows(trip, ctx)
    served = sum(1 for r in rows if _served(r))
    passed = sum(1 for r in rows if (r.get("visit") or {}).get("status") == "passed" and not r.get("last"))
    j = ctx["judged"].get(trip["id"], [])
    n_judged = n_ok = 0
    for e in j:
        st = (e.get("metrics") or {}).get("status")
        if st is None:
            continue
        n_judged += 1
        if e["type"] == "stop_arrival" and st in ("on_time", "early"):
            n_ok += 1
        elif e["type"] == "stop_departure" and st == "on_time":
            n_ok += 1
    return {"total": len(rows), "served": served, "passed": passed, "judged": n_judged,
            "on_time": n_ok, "on_time_pct": round(100.0 * n_ok / n_judged) if n_judged else None}


# ── the list ────────────────────────────────────────────────────────────────
def _rpc_params(org_id: str, *, d_from: date, d_to: date, status_: Optional[str], driver_id, vehicle_id, route_id,
                problems: bool, q: Optional[str], reviewed: Optional[str], tests: str, sort: str, limit: int,
                offset: int) -> dict:
    sts = [s for s in (status_ or "").split(",") if s.strip() in STATUSES]
    p = {"org": org_id, "from": d_from.isoformat(), "to": d_to.isoformat(), "driver": driver_id, "vehicle": vehicle_id,
         "route": route_id, "problems": bool(problems), "sort": sort if sort in SORTS else "default", "limit": limit,
         "offset": offset, "late_min": int(round(_late_min(org_id))), "tests": tests if tests in ("include", "exclude", "only") else "include"}
    if sts:
        p["status"] = sts
    if reviewed in ("yes", "no"):
        p["reviewed"] = reviewed
    no = parse_trip_no(q)
    if no is not None:
        p["trip_no"] = no
    return {k: v for k, v in p.items() if v is not None}


def _page(org_id: str, params: dict) -> dict:
    # Read-only, so one quiet retry when the shared HTTP/2 connection to the
    # database was dropped under us (ConnectionTerminated / socket read error).
    try:
        res = supabase.rpc("trip_records_page", {"p": params}).execute().data
    except httpx.TransportError:
        res = supabase.rpc("trip_records_page", {"p": params}).execute().data
    if isinstance(res, list):  # some client versions wrap a scalar result
        res = res[0] if res else {}
    return res or {"rows": [], "total": 0, "counts": {}}


def _refresh_summaries(rows: list, budget: int = 6) -> None:
    """Live rows (stale after 90 s) and finished trips never measured yet get
    measured now, a few per request; the background job does the rest."""
    need = [r for r in rows if r["kind"] == "trip" and (r["status"] == "live" or not isinstance(r.get("summary"), dict))]
    need.sort(key=lambda r: 0 if r["status"] == "live" else 1)
    need = need[:budget]
    if not need or not trip_summary.enabled():
        return
    full = {t["id"]: t for t in _rows(supabase.table("trips").select(trip_summary.SUMMARY_TRIP_COLS)
                                      .in_("id", [r["id"] for r in need]))}
    for r in need:
        t = full.get(r["id"])
        if t:
            r["summary"] = trip_summary.ensure(t)


def _list_rows(org_id: str, page: dict, *, refresh: bool = True) -> list:
    rows = page.get("rows") or []
    if refresh:
        _refresh_summaries(rows)
    drivers, vehicles, routes = _names([r.get("driver_id") for r in rows], [r.get("vehicle_id") for r in rows],
                                       [r.get("route_id") for r in rows], org_id)
    trips = [r for r in rows if r["kind"] == "trip"]
    sched = {}
    if trips:
        sched = {t["id"]: t.get("schedule") for t in _rows(supabase.table("trips").select("id, schedule")
                                                          .in_("id", [t["id"] for t in trips]))}
    ctx = _stop_context([{"id": t["id"], "route_id": t.get("route_id")} for t in trips])
    out = []
    for r in rows:
        s = r.get("summary") if isinstance(r.get("summary"), dict) else {}
        route = routes.get(r.get("route_id")) or {}
        item = {
            "kind": r["kind"], "id": r.get("id"), "trip_no": r.get("trip_no"), "code": trip_code(r.get("trip_no")),
            "ref": r.get("id") or f"plan:{r.get('assignment_id')}",
            "assignment_id": r.get("assignment_id"), "plan_date": r.get("plan_date"), "status": r["status"],
            "driver_id": r.get("driver_id"), "driver_name": (drivers.get(r.get("driver_id")) or {}).get("name"),
            "vehicle_id": r.get("vehicle_id"), "vehicle_bus_number": (vehicles.get(r.get("vehicle_id")) or {}).get("bus_number"),
            "route_id": r.get("route_id"), "route_name": route.get("name"), "route_color": route.get("color"),
            "shift_label": r.get("shift_label"),
            "sched_start": r.get("sched_start"), "sched_end": r.get("sched_end"), "started_at": r.get("started_at"),
            "ended_at": r.get("ended_at"), "start_delay_s": r.get("start_delay_s"), "duration_s": r.get("duration_s"),
            "distance_km": s.get("distance_km"), "top_speed_kmh": s.get("top_speed_kmh"),
            "end_reason": r.get("end_reason"), "ended_by": _ended_by({"status": "active" if r["status"] == "live" else r["status"],
                                                                      "end_reason": r.get("end_reason")}) if r["kind"] == "trip" else None,
            "is_test": r.get("is_test"), "reviewed_at": r.get("reviewed_at"), "live_state": r.get("live_state") if r["status"] == "live" else None,
            "events": {"red": r.get("red", 0), "yellow": r.get("yellow", 0), "green": r.get("green", 0)},
            "problem": bool(r.get("problem")), "start_mode": r.get("start_mode"),
        }
        if r["kind"] == "trip":
            item["stops"] = stops_summary({"id": r["id"], "route_id": r.get("route_id"), "schedule": sched.get(r["id"])}, ctx)
        else:
            item["stops"] = None
        out.append(item)
    return out


@router.get("")
def list_trips(
    current_user: dict = Depends(VIEW),
    preset: Optional[str] = Query(None, description="today | yesterday | 7d | 30d | month (default today)"),
    date_from: Optional[date] = None,
    date_to: Optional[date] = None,
    status_: Optional[str] = Query(None, alias="status", description="live,completed,cancelled,upcoming,late_start,not_started"),
    driver_id: Optional[str] = None,
    vehicle_id: Optional[str] = None,
    route_id: Optional[str] = None,
    problems: bool = False,
    q: Optional[str] = Query(None, description="trip number (TR-1042, 1042)"),
    reviewed: Optional[str] = Query(None, description="yes | no"),
    tests: str = Query("include", description="include | exclude | only"),
    sort: str = "default",
    page: int = Query(1, ge=1),
    page_size: int = Query(50, ge=1, le=200),
):
    _guard()
    org_id = current_user["org_id"]
    d_from, d_to, label = _period(preset, date_from, date_to)
    params = _rpc_params(org_id, d_from=d_from, d_to=d_to, status_=status_, driver_id=driver_id, vehicle_id=vehicle_id,
                         route_id=route_id, problems=problems, q=q, reviewed=reviewed, tests=tests, sort=sort,
                         limit=page_size, offset=(page - 1) * page_size)
    res = _page(org_id, params)
    return {"period": {"from": d_from.isoformat(), "to": d_to.isoformat(), "preset": label},
            "searched_no": params.get("trip_no"), "counts": res.get("counts") or {}, "total": res.get("total") or 0,
            "page": page, "page_size": page_size, "module": org_module(org_id),
            "rows": _list_rows(org_id, res)}


def _fmt_local(v, with_date=True) -> str:
    d = _dt(v)
    if not d:
        return ""
    d = d.astimezone(LOCAL_TZ)
    return d.strftime("%Y-%m-%d %H:%M") if with_date else d.strftime("%H:%M")


STATUS_TEXT = {"live": ("Live", "جارية الآن"), "completed": ("Completed", "اكتملت"), "cancelled": ("Cancelled", "أُلغيت"),
               "upcoming": ("Upcoming", "لم يحن موعدها"), "late_start": ("Late to start", "متأخرة عن البدء"),
               "not_started": ("Did not start", "لم تبدأ")}
ENDED_BY_TEXT = {"driver": ("Driver", "السائق"), "auto": ("Automatic", "تلقائيًا"), "system": ("System", "النظام"),
                 "admin": ("Administration", "الإدارة")}


@router.get("/export")
def export_trips(
    current_user: dict = Depends(VIEW),
    format: str = Query("xlsx", pattern="^(csv|xlsx)$"),
    lang: str = Query("en", pattern="^(en|ar)$"),
    preset: Optional[str] = None,
    date_from: Optional[date] = None,
    date_to: Optional[date] = None,
    status_: Optional[str] = Query(None, alias="status"),
    driver_id: Optional[str] = None,
    vehicle_id: Optional[str] = None,
    route_id: Optional[str] = None,
    problems: bool = False,
    q: Optional[str] = None,
    reviewed: Optional[str] = None,
    tests: str = "include",
    sort: str = "default",
):
    _guard()
    org_id = current_user["org_id"]
    d_from, d_to, _ = _period(preset, date_from, date_to)
    rows: list = []
    off = 0
    while off < 5000:
        params = _rpc_params(org_id, d_from=d_from, d_to=d_to, status_=status_, driver_id=driver_id, vehicle_id=vehicle_id,
                             route_id=route_id, problems=problems, q=q, reviewed=reviewed, tests=tests, sort=sort,
                             limit=500, offset=off)
        chunk = _list_rows(org_id, _page(org_id, params), refresh=False)
        rows += chunk
        if len(chunk) < 500:
            break
        off += 500
    ar = lang == "ar"
    head = (["رقم الرحلة", "التاريخ", "الحالة", "المسار", "السائق", "الحافلة", "البدء المجدول", "البدء الفعلي", "النهاية",
             "المدة (دقيقة)", "المسافة (كم)", "أعلى سرعة (كم/س)", "المحطات المخدومة", "الالتزام بالمواعيد %", "تأخر البدء (دقيقة)",
             "أحداث عاجلة", "تحتاج انتباهًا", "عادية", "انتهت بواسطة", "تمت المراجعة", "رحلة تجريبية", "المعرّف الداخلي"]
            if ar else
            ["Trip no.", "Date", "Status", "Route", "Driver", "Bus", "Scheduled start", "Actual start", "End", "Duration (min)",
             "Distance (km)", "Top speed (km/h)", "Stops served", "On-time %", "Start delay (min)", "Red events",
             "Yellow events", "Green events", "Ended by", "Reviewed", "Test trip", "Internal id"])
    table = []
    for r in rows:
        st = STATUS_TEXT.get(r["status"], (r["status"], r["status"]))
        eb = ENDED_BY_TEXT.get(r.get("ended_by") or "", ("", ""))
        stops = r.get("stops") or {}
        day = _fmt_local(r.get("started_at") or r.get("sched_start"))[:10] or (r.get("plan_date") or "")
        table.append([
            r.get("code") or "", day, st[1] if ar else st[0], r.get("route_name") or "", r.get("driver_name") or "",
            r.get("vehicle_bus_number") or "", _fmt_local(r.get("sched_start"), False), _fmt_local(r.get("started_at"), False),
            _fmt_local(r.get("ended_at"), False),
            round(r["duration_s"] / 60) if r.get("duration_s") is not None else "",
            r.get("distance_km") if r.get("distance_km") is not None else "",
            round(r["top_speed_kmh"]) if r.get("top_speed_kmh") is not None else "",
            f"{stops.get('served')}/{stops.get('total')}" if stops else "",
            stops.get("on_time_pct") if stops and stops.get("on_time_pct") is not None else "",
            round(r["start_delay_s"] / 60) if r.get("start_delay_s") is not None else "",
            r["events"]["red"], r["events"]["yellow"], r["events"]["green"], eb[1] if ar else eb[0],
            ("نعم" if ar else "Yes") if r.get("reviewed_at") else "", ("نعم" if ar else "Yes") if r.get("is_test") else "",
            r.get("id") or "",
        ])
    name = f"trips-{d_from.isoformat()}-{d_to.isoformat()}"
    if format == "csv":
        buf = io.StringIO()
        w = csv.writer(buf)
        w.writerow(head)
        w.writerows(table)
        return Response("﻿" + buf.getvalue(), media_type="text/csv; charset=utf-8",
                        headers={"Content-Disposition": f'attachment; filename="{name}.csv"'})
    from openpyxl import Workbook
    from openpyxl.styles import Alignment, Font, PatternFill
    from openpyxl.utils import get_column_letter
    wb = Workbook()
    ws = wb.active
    ws.title = "الرحلات" if ar else "Trips"
    if ar:
        ws.sheet_view.rightToLeft = True
    ws.append(head)
    for c in ws[1]:
        c.font = Font(bold=True, color="FFFFFF")
        c.fill = PatternFill("solid", fgColor="2C8255")
        c.alignment = Alignment(vertical="center")
    for row in table:
        ws.append(row)
    for i, h in enumerate(head, 1):
        longest = max([len(str(h))] + [len(str(r[i - 1])) for r in table]) if table else len(str(h))
        ws.column_dimensions[get_column_letter(i)].width = min(42, max(10, longest + 2))
    ws.freeze_panes = "B2"
    out = io.BytesIO()
    wb.save(out)
    return Response(out.getvalue(), media_type="application/vnd.openxmlformats-officedocument.spreadsheetml.sheet",
                    headers={"Content-Disposition": f'attachment; filename="{name}.xlsx"'})


@router.get("/find")
def find_trip(q: str, current_user: dict = Depends(VIEW)):
    """A trip number (TR-1042, 1042) or an internal id (whole, or its first 8+
    characters) -> the trip. Used by the header search."""
    _guard()
    org_id = current_user["org_id"]
    q = (q or "").strip()
    no = parse_trip_no(q)
    rows = []
    if no is not None:
        rows = _rows(supabase.table("trips").select("id, trip_no").eq("org_id", org_id).eq("trip_no", no).limit(1))
    elif UUID_RE.match(q):
        rows = _rows(supabase.table("trips").select("id, trip_no").eq("org_id", org_id).eq("id", q).limit(1))
    elif re.match(r"^[0-9a-f-]{8,36}$", q, re.I) and len(q.replace("-", "")) >= 8:
        # an id prefix from a log or an older screen (ids are random: 8+ hex is unique in practice)
        hexp = q.lower().replace("-", "")[:32]

        def _uuid(h: str) -> str:
            return f"{h[:8]}-{h[8:12]}-{h[12:16]}-{h[16:20]}-{h[20:32]}"
        lo, hi = _uuid(hexp.ljust(32, "0")), _uuid(hexp.ljust(32, "f"))
        rows = _rows(supabase.table("trips").select("id, trip_no").eq("org_id", org_id).gte("id", lo).lte("id", hi)
                     .order("id").limit(2))
        rows = rows if len(rows) == 1 else []
    if not rows:
        raise HTTPException(status_code=status.HTTP_404_NOT_FOUND, detail="No trip with that number in your organization.")
    return {"id": rows[0]["id"], "trip_no": rows[0].get("trip_no"), "code": trip_code(rows[0].get("trip_no"))}


# ── compare runs of one route ───────────────────────────────────────────────
@router.get("/compare")
def compare_runs(
    route_id: str,
    current_user: dict = Depends(VIEW),
    days: int = Query(30, ge=1, le=180),
    limit: int = Query(30, ge=2, le=60),
):
    """The route's recent trips side by side: start punctuality, duration,
    distance, events, and the arrival at every stop measured from the trip's
    own start — so a slow stretch or a habitually late stop stands out."""
    _guard()
    org_id = current_user["org_id"]
    route = _rows(supabase.table("routes").select("id, name, color, total_km, est_minutes").eq("org_id", org_id).eq("id", route_id).limit(1))
    if not route:
        raise HTTPException(status_code=status.HTTP_404_NOT_FOUND, detail="No such route in your organization.")
    today = _today()
    res = _page(org_id, {"org": org_id, "from": (today - timedelta(days=days - 1)).isoformat(), "to": today.isoformat(),
                         "route": route_id, "sort": "newest", "limit": limit, "offset": 0,
                         "late_min": int(round(_late_min(org_id)))})
    rows = _list_rows(org_id, res, refresh=False)
    trips = [r for r in rows if r["kind"] == "trip" and r["status"] in ("completed", "live")]
    ctx = _stop_context([{"id": t["id"], "route_id": route_id} for t in trips])
    sched = {t["id"]: t.get("schedule") for t in _rows(supabase.table("trips").select("id, schedule")
                                                      .in_("id", [t["id"] for t in trips]))} if trips else {}
    stop_cols = []
    seen = set()
    for s in ctx["stops"].get(route_id, []):
        stop_cols.append({"stop_id": s["id"], "order": s.get("stop_order"), "name": s.get("name")})
        seen.add(s["id"])
    runs = []
    for t in trips:
        st = _dt(t.get("started_at"))
        cells = {}
        for r in _stop_rows({"id": t["id"], "route_id": route_id, "schedule": sched.get(t["id"])}, ctx):
            v = r.get("visit") or {}
            arr = _dt(v.get("arrival_time"))
            planned = _dt(r.get("planned_at"))
            cells[r["stop_id"]] = {
                "status": v.get("status") or ("upcoming" if t["status"] == "live" else "not_reached"),
                "min_from_start": round((arr - st).total_seconds() / 60.0, 1) if arr and st else None,
                "vs_schedule_min": round((arr - planned).total_seconds() / 60.0, 1) if arr and planned else None,
                "dwell_s": v.get("actual_dwell_seconds"),
            }
            if r["stop_id"] not in seen and r["removed"]:
                stop_cols.append({"stop_id": r["stop_id"], "order": r.get("order"), "name": r.get("name"), "removed": True})
                seen.add(r["stop_id"])
        runs.append({**{k: t.get(k) for k in ("id", "code", "trip_no", "status", "driver_name", "vehicle_bus_number",
                                               "started_at", "ended_at", "sched_start", "start_delay_s", "duration_s",
                                               "distance_km", "top_speed_kmh", "events", "stops", "is_test")}, "cells": cells})
    stop_cols.sort(key=lambda c: c.get("order") if c.get("order") is not None else 9999)
    durs = sorted(r["duration_s"] for r in runs if r.get("duration_s") and r["status"] == "completed")
    median = durs[len(durs) // 2] if durs else None
    return {"route": route[0], "days": days, "stops": stop_cols, "runs": runs, "median_duration_s": median,
            "not_started": [r for r in rows if r["status"] in ("not_started", "late_start")]}


# ── one trip ────────────────────────────────────────────────────────────────
TRIP_COLS = ("id, org_id, trip_no, assignment_id, driver_id, route_id, vehicle_id, status, started_at, ended_at, created_at, "
             "end_reason, end_detail, last_signal_at, last_heartbeat_at, last_fix_at, last_battery, last_net_state, "
             "app_closed_at, conn_lost_at, live_state, live_state_at, start_mode, is_test, is_test_set_by, is_test_set_at, "
             "schedule, last_phone, last_phone_at, summary, summary_at, reviewed_at, reviewed_by, reviewed_by_name")
TRIP_COLS_TEST = TRIP_COLS + ", is_test_source, is_test_reasons"  # migration 064


def _load_trip(org_id: str, ref: str) -> dict:
    ref = (ref or "").strip()
    no = None if UUID_RE.match(ref) else parse_trip_no(ref)
    if not UUID_RE.match(ref) and no is None:
        rows = []
    else:
        rows = None
        for cols in (TRIP_COLS_TEST, TRIP_COLS):  # tolerant until migration 064 is everywhere
            q = supabase.table("trips").select(cols).eq("org_id", org_id)
            try:
                rows = _rows((q.eq("id", ref) if no is None else q.eq("trip_no", no)).limit(1))
                break
            except Exception:
                if cols == TRIP_COLS:
                    raise
    if not rows:
        raise HTTPException(status_code=status.HTTP_404_NOT_FOUND, detail="No such trip in your organization.")
    return rows[0]


def _test_reasons(trip: dict) -> list:
    """Why the trip is a test trip: [{code, en, ar}] (automatic check) — empty when an admin marked it."""
    import trip_quality
    return [{"code": c, "en": trip_quality.REASONS.get(c, (c, c))[0], "ar": trip_quality.REASONS.get(c, (c, c))[1]}
            for c in (trip.get("is_test_reasons") or []) if isinstance(c, str)]


def _events_for(trip_id: Optional[str], *, assignment_id: Optional[str] = None, plan_date: Optional[str] = None) -> list:
    if trip_id:
        rows = _rows(supabase.table("alert_events").select(EVENT_COLS).eq("trip_id", trip_id).order("started_at", desc=False))
    elif assignment_id:
        rows = [r for r in _rows(supabase.table("alert_events").select(EVENT_COLS).eq("assignment_id", assignment_id)
                                 .eq("type", "trip_not_started").order("started_at", desc=False))
                if not plan_date or ((_dt((r.get("metrics") or {}).get("due_at")) or _dt(r["started_at"])).astimezone(LOCAL_TZ)
                                     .date().isoformat() == plan_date)]
    else:
        rows = []
    # A reading that does not count is not shown: a speeding "event" shorter than
    # SPEED_EVENT_MIN_S is a brief reading, not an episode.
    rows = [r for r in rows if not (r["type"] == "speeding" and r.get("status") != "ongoing"
                                    and float(r.get("duration_s") or 0) < ds.SPEED_EVENT_MIN_S)]
    for r in rows:
        r["type_label"], r["type_label_ar"] = type_label(r["type"], "en"), type_label(r["type"], "ar")
    return rows


def _notes(trip_id: Optional[str] = None, assignment_id: Optional[str] = None, plan_date: Optional[str] = None) -> list:
    q = supabase.table("trip_notes").select("id, trip_id, assignment_id, plan_date, author_id, author_name, kind, body, created_at")
    if trip_id:
        q = q.eq("trip_id", trip_id)
    else:
        q = q.eq("assignment_id", assignment_id)
        if plan_date:
            q = q.eq("plan_date", plan_date)
    return _rows(q.order("created_at", desc=False))


def _assignment(aid: Optional[str], org_id: str) -> Optional[dict]:
    if not aid:
        return None
    rows = _rows(supabase.table("assignments").select("id, trip_date, start_time, end_time, shift_label, bus_driver_id, driver_id, "
                                                      "vehicle_id, route_id").eq("org_id", org_id).eq("id", aid).limit(1))
    return rows[0] if rows else None


def _local_at(day, hhmm) -> Optional[datetime]:
    if not day or not hhmm:
        return None
    try:
        d = day if isinstance(day, date) else date.fromisoformat(str(day)[:10])
        parts = [int(x) for x in str(hhmm).split(":")[:2]]
        return datetime.combine(d, time(parts[0], parts[1]), tzinfo=LOCAL_TZ)
    except Exception:
        return None


def _phone(trip: dict, org_id: str) -> dict:
    """The driver's phone and app during this trip: what it is, how it was set
    up before the start, and every report it made (from the app's own log, the
    heartbeats and the last readiness check)."""
    out = {"app_version": None, "app_build": None, "os": None, "os_version": None, "manufacturer": None, "model": None,
           "permission": None, "location_on": None, "pre_trip_check": None, "restarts": 0, "gps_errors": [],
           "last_phone": trip.get("last_phone"), "last_phone_at": trip.get("last_phone_at"),
           "battery_start": None, "battery_end": None, "battery_min": None, "net_states": {}, "readiness": None}
    started = _dt(trip.get("started_at"))
    if trip.get("driver_id"):
        r = _rows(supabase.table("device_readiness").select("checked_at, ready, blocking_count, warning_count, items, manufacturer, "
                                                             "phone_model, android_version, sdk_int, app_version, app_build")
                  .eq("org_id", org_id).eq("driver_id", trip["driver_id"]).limit(1))
        if r:
            out.update({"manufacturer": r[0].get("manufacturer"), "model": r[0].get("phone_model"),
                        "os_version": r[0].get("android_version"), "readiness": r[0]})
            out["app_version"] = r[0].get("app_version")
            out["app_build"] = r[0].get("app_build")
    try:
        evs = _rows(supabase.table("trip_events").select("occurred_at, type, message, payload").eq("trip_id", trip["id"])
                    .eq("source", "app").in_("type", ["app.start", "perm.location", "ready.check", "svc.started", "gps.error",
                                                       "ready.skip", "ready.override"]).order("occurred_at", desc=False).limit(400))
    except Exception:
        evs = []
    for e in evs:
        p = e.get("payload") or {}
        app = p.get("_app") or {}
        if app.get("app_version"):
            out["app_version"], out["app_build"], out["os"] = app.get("app_version"), app.get("build"), app.get("platform")
        if e["type"] == "app.start":
            out["os_version"] = p.get("os_version") or out["os_version"]
        elif e["type"] == "perm.location":
            out["permission"], out["location_on"] = p.get("permission"), p.get("location_service_on")
        elif e["type"] == "ready.check":
            at = _dt(e["occurred_at"])
            if started is None or (at and at <= started + timedelta(minutes=1)):
                out["pre_trip_check"] = {"at": e["occurred_at"], "message": e.get("message"), "items": p.get("items"),
                                         "context": p.get("context")}
        elif e["type"] == "svc.started" and p.get("resumed"):
            out["restarts"] += 1
        elif e["type"] == "gps.error":
            out["gps_errors"].append({"at": e["occurred_at"], "message": p.get("_app_message") or e.get("message")})
        elif e["type"] in ("ready.skip", "ready.override"):
            out.setdefault("check_skipped", True)
    hbs = _rows(supabase.table("trip_heartbeats").select("sent_at, battery, net_state").eq("trip_id", trip["id"])
                .order("sent_at", desc=False).limit(5000))
    bats = [h["battery"] for h in hbs if h.get("battery") is not None]
    if bats:
        out.update({"battery_start": bats[0], "battery_end": bats[-1], "battery_min": min(bats)})
    out["net_states"] = dict(Counter(h.get("net_state") or "unknown" for h in hbs))
    out["heartbeats"] = len(hbs)
    out["battery_series"] = [[h["sent_at"], h["battery"]] for h in hbs[:: max(1, len(hbs) // 120)] if h.get("battery") is not None]
    return out


def _hb_gaps(trip_id: str, threshold_s: float) -> list:
    hbs = _rows(supabase.table("trip_heartbeats").select("sent_at").eq("trip_id", trip_id).order("sent_at", desc=False).limit(20000))
    ts = [_dt(h["sent_at"]) for h in hbs if h.get("sent_at")]
    return [{"from": a, "to": b, "s": (b - a).total_seconds()} for a, b in zip(ts, ts[1:]) if (b - a).total_seconds() > threshold_s]


def _overlaps(a0: datetime, a1: datetime, spans: list, pad_s: float = 90) -> bool:
    for b0, b1 in spans:
        if a0 <= b1 + timedelta(seconds=pad_s) and b0 <= a1 + timedelta(seconds=pad_s):
            return True
    return False


def _mins_txt(s: float) -> tuple[str, str]:
    n = max(1, int(round(s / 60.0)))
    return lc.en_minutes(n), lc.ar_minutes(n)


def _timeline(trip: dict, events: list, stop_rows: list, notes: list, summary: dict, assignment: Optional[dict],
              names: dict) -> list:
    """Everything that happened, in order. Each item: at, end_at, cat, sev, type,
    title/text (en, ar), place, and what it points to (an event or a stop)."""
    items = []

    def add(at, cat, sev, type_, title, text=("", ""), **kw):
        if at is None:
            return
        items.append({"at": at if isinstance(at, str) else at.isoformat(), "cat": cat, "sev": sev, "type": type_,
                      "title_en": title[0], "title_ar": title[1], "text_en": text[0], "text_ar": text[1], **kw})

    by_stop = defaultdict(list)
    consumed = set()
    for e in events:
        sid = (e.get("metrics") or {}).get("stop_id")
        if e["type"] in ("stop_arrival", "stop_departure") and sid:
            by_stop[sid].append(e)
    # schedule (planned start) — always shown when known, so a late start reads at once
    if assignment:
        due = _local_at(assignment.get("trip_date"), assignment.get("start_time") or (names.get("route") or {}).get("start_time"))
        if due:
            add(due, "trip", "info", "scheduled", ("Scheduled start", "موعد البدء المجدول"),
                (f"Run {assignment.get('shift_label')}" if assignment.get("shift_label") else "", f"الرحلة {assignment.get('shift_label')}" if assignment.get("shift_label") else ""))
    # stops
    for r in stop_rows:
        v = r.get("visit") or {}
        name = r.get("name") or f"#{r.get('order')}"
        st = v.get("status")
        arr, dep = v.get("arrival_time"), v.get("departure_time")
        evs = by_stop.get(r["stop_id"], [])
        for e in evs:
            consumed.add(e["id"])
        arr_ev = next((e for e in evs if e["type"] == "stop_arrival"), None)
        dep_ev = next((e for e in evs if e["type"] == "stop_departure"), None)
        if st == "visited" and arr:
            add(arr, "stop", (arr_ev or {}).get("severity") or "info", "stop_arrival", (f"Arrived at {name}", f"الوصول إلى {name}"),
                ((arr_ev or {}).get("message_en") or "", (arr_ev or {}).get("message_ar") or ""),
                lat=r.get("lat"), lng=r.get("lng"), stop_id=r["stop_id"], event_id=(arr_ev or {}).get("id"))
            if dep:
                dw = v.get("actual_dwell_seconds")
                txt = _mins_txt(dw) if dw else ("", "")
                add(dep, "stop", (dep_ev or {}).get("severity") or "info", "stop_departure",
                    (f"Left {name}", f"مغادرة {name}"),
                    ((dep_ev or {}).get("message_en") or (f"Waited {txt[0]}" if dw else ""),
                     (dep_ev or {}).get("message_ar") or (f"انتظرت {txt[1]}" if dw else "")),
                    lat=r.get("lat"), lng=r.get("lng"), stop_id=r["stop_id"], event_id=(dep_ev or {}).get("id"))
        elif st == "passed" and arr:
            if r.get("last"):
                add(arr, "stop", "info", "stop_arrival", (f"Reached {name} (last stop)", f"الوصول إلى {name} (المحطة الأخيرة)"),
                    lat=r.get("lat"), lng=r.get("lng"), stop_id=r["stop_id"])
            else:
                add(arr, "stop", (dep_ev or {}).get("severity") or "info", "stop_passed",
                    (f"Passed {name} without stopping", f"مرّت بـ{name} دون توقف"),
                    ((dep_ev or {}).get("message_en") or "", (dep_ev or {}).get("message_ar") or ""),
                    lat=r.get("lat"), lng=r.get("lng"), stop_id=r["stop_id"], event_id=(dep_ev or {}).get("id"))
        elif st == "skipped":
            add(arr or v.get("departure_time"), "stop", "yellow", "stop_skipped", (f"Skipped {name}", f"تخطّت {name}"),
                lat=r.get("lat"), lng=r.get("lng"), stop_id=r["stop_id"])
    # events
    track_spans = []
    for e in events:
        if e["id"] in consumed:
            continue
        ty = e["type"]
        cat = "trip" if ty in TRIP_TYPES else "stop" if ty in STOP_TYPES else "tracking" if ty in TRACKING_TYPES else "driving"
        s0, s1 = _dt(e["started_at"]), _dt(e.get("ended_at"))
        if ty in TRACKING_TYPES and s0:
            track_spans.append((s0, s1 or s0))
        add(e["started_at"], cat, e.get("severity") or "green", ty, (e.get("type_label") or ty, e.get("type_label_ar") or ty),
            (e.get("message_en") or "", e.get("message_ar") or ""), end_at=e.get("ended_at") if e.get("kind") == "episode" else None,
            lat=e.get("peak_lat") or e.get("lat"), lng=e.get("peak_lng") or e.get("lng"), event_id=e["id"],
            ongoing=e.get("status") == "ongoing", cause=(e.get("metrics") or {}).get("cause"))
    # trip start / end when the event log has no row for them (older trips)
    types = {e["type"] for e in events}
    if trip.get("started_at") and "trip_started" not in types:
        add(trip["started_at"], "trip", "green", "trip_started", ("Trip started", "بدء الرحلة"))
    # tracking gaps not already explained by a connection event — each with the
    # ONE shared silence verdict (silence.py), the same the events carry
    sil = None
    if trip.get("id"):
        try:
            import silence
            sil = silence.load(trip["id"], fixes=False) if silence.enabled() else None
        except Exception:
            sil = None

    def why(a, b) -> tuple:
        if sil is None:
            return "", "", None
        import silence
        v = silence.for_window(sil, a, b)
        return ((f" — {v['en']}", f" — {v['ar']}", v["code"]) if v.get("code") else ("", "", None))
    for g in (summary or {}).get("gaps") or []:
        a, b = _dt(g["from"]), _dt(g["to"])
        if a and b and not _overlaps(a, b, track_spans):
            m = _mins_txt(g["s"])
            w_en, w_ar, code = why(a, b)
            add(a, "tracking", "yellow" if g["s"] >= 300 else "green", "gps_gap", ("No GPS points", "لا توجد نقاط موقع"),
                (f"No location points for {m[0]}{w_en}", f"لم تصل نقاط موقع لمدة {m[1]}{w_ar}"), end_at=g["to"],
                lat=g.get("from_lat"), lng=g.get("from_lng"), cause=code)
            track_spans.append((a, b))
    if trip.get("id"):
        for g in _hb_gaps(trip["id"], 180):
            if not _overlaps(g["from"], g["to"], track_spans):
                m = _mins_txt(g["s"])
                w_en, w_ar, code = why(g["from"], g["to"])
                add(g["from"], "tracking", "yellow" if g["s"] >= 300 else "green", "hb_gap", ("No contact from the phone", "لا تواصل من الهاتف"),
                    (f"The phone sent nothing for {m[0]}{w_en}", f"لم يرسل الهاتف شيئًا لمدة {m[1]}{w_ar}"), end_at=g["to"].isoformat(),
                    cause=code)
    # system close / reopen (kept in end_detail by the lifecycle sweeper)
    det = trip.get("end_detail") if isinstance(trip.get("end_detail"), dict) else {}
    if det.get("auto_closed_at"):
        add(det["auto_closed_at"], "tracking", "yellow", "system_closed",
            ("The system closed the trip", "أغلق النظام الرحلة"),
            ("No signal from the phone for too long" + (f" (since {lc.fmt_time_en(_dt(det.get('last_signal_at')))})" if det.get("last_signal_at") else ""),
             "لم تصل إشارة من الهاتف مدةً طويلة" + (f" (منذ {lc.fmt_time_ar(_dt(det.get('last_signal_at')))})" if det.get("last_signal_at") else "")))
    if det.get("reopened_at"):
        add(det["reopened_at"], "tracking", "info", "reopened", ("Trip reopened", "أُعيد فتح الرحلة"),
            ("The phone came back with new positions, so the trip continued and nothing was lost",
             "عاد الهاتف بمواقع جديدة فاستمرت الرحلة ولم يضِع شيء"))
    # admin actions
    if trip.get("is_test_set_at"):
        if trip.get("is_test_source") == "auto" and trip.get("is_test"):
            add(trip["is_test_set_at"], "admin", "info", "test_flag",
                ("Found to be a test trip by the automatic check", "اكتشف الفحص التلقائي أنها رحلة تجريبية"))
        else:
            add(trip["is_test_set_at"], "admin", "info", "test_flag",
                ("Marked as a test trip" if trip.get("is_test") else "Test-trip mark removed",
                 "وُضعت علامة رحلة تجريبية" if trip.get("is_test") else "أُزيلت علامة الرحلة التجريبية"))
    for n in notes:
        if n["kind"] == "note":
            add(n["created_at"], "admin", "info", "note", (f"Note by {n.get('author_name') or 'admin'}", f"ملاحظة من {n.get('author_name') or 'الإدارة'}"),
                (n.get("body") or "", n.get("body") or ""), note_id=n["id"])
        else:
            rv = n["kind"] == "reviewed"
            add(n["created_at"], "admin", "info", n["kind"],
                ((f"Reviewed by {n.get('author_name') or 'admin'}") if rv else (f"Review mark removed by {n.get('author_name') or 'admin'}"),
                 (f"راجعها {n.get('author_name') or 'الإدارة'}") if rv else (f"أزال {n.get('author_name') or 'الإدارة'} علامة المراجعة")),
                (n.get("body") or "", n.get("body") or ""))
    if trip.get("status") != "active" and trip.get("ended_at") and "trip_ended" not in types:
        en, ar = END_TEXT.get(trip.get("end_reason") or "", ("Trip ended", "انتهت الرحلة"))
        add(trip["ended_at"], "trip", "green", "trip_ended", ("Trip ended", "انتهاء الرحلة"), (en, ar))
    items.sort(key=lambda i: (_dt(i["at"]) or datetime.min.replace(tzinfo=timezone.utc)))
    return items


def _attendance(trip: dict, org_id: str) -> Optional[dict]:
    """School only: who boarded this trip (the supervisor's marks)."""
    if not features.has_feature(org_id, "attendance"):
        return None
    rows = _rows(supabase.table("attendance").select("student_id, boarded, recorded_at, session, drop_off_stop")
                 .eq("org_id", org_id).eq("trip_id", trip["id"]))
    sids = sorted({r["student_id"] for r in rows if r.get("student_id")})
    names = {p["id"]: p for p in _rows(supabase.table("passengers").select("id, name, grade, class_name").eq("org_id", org_id)
                                       .in_("id", sids))} if sids else {}
    students = [{"student_id": r["student_id"], "name": (names.get(r["student_id"]) or {}).get("name"),
                 "grade": (names.get(r["student_id"]) or {}).get("grade"), "boarded": bool(r.get("boarded")),
                 "at": r.get("recorded_at"), "stop": r.get("drop_off_stop"), "session": r.get("session")} for r in rows]
    students.sort(key=lambda s: (not s["boarded"], s.get("stop") or "", s.get("name") or ""))
    return {"marked": len(students), "boarded": sum(1 for s in students if s["boarded"]),
            "absent": sum(1 for s in students if not s["boarded"]), "students": students}


def _plan_detail(org_id: str, aid: str, plan_date: Optional[str]) -> dict:
    a = _assignment(aid, org_id)
    if not a:
        raise HTTPException(status_code=status.HTTP_404_NOT_FOUND, detail="No such scheduled run in your organization.")
    drivers, vehicles, routes = _names([a.get("driver_id")], [a.get("vehicle_id")], [a.get("route_id")], org_id)
    route = routes.get(a.get("route_id")) or {}
    due = _local_at(a.get("trip_date"), a.get("start_time") or route.get("start_time"))
    end = _local_at(a.get("trip_date"), a.get("end_time"))
    now = datetime.now(timezone.utc)
    late = timedelta(minutes=_late_min(org_id))
    if due is None:
        st = "not_started" if str(a.get("trip_date")) < _today().isoformat() else "upcoming"
    elif now < due + late:
        st = "upcoming"
    elif now < (end or due + timedelta(hours=3)):
        st = "late_start"
    else:
        st = "not_started"
    started = _rows(supabase.table("trips").select("id, trip_no").eq("org_id", org_id).eq("assignment_id", aid)
                    .order("started_at", desc=True).limit(1))
    events = _events_for(None, assignment_id=aid, plan_date=str(a.get("trip_date")))
    ready = None
    if a.get("driver_id"):
        r = _rows(supabase.table("device_readiness").select("checked_at, ready, blocking_count, warning_count, items, phone_model, "
                                                             "manufacturer, app_version").eq("org_id", org_id)
                  .eq("driver_id", a["driver_id"]).limit(1))
        ready = r[0] if r else None
    stops = [{"stop_id": s["id"], "order": s.get("stop_order"), "name": s.get("name"), "lat": s.get("lat"), "lng": s.get("lng")}
             for s in _rows(supabase.table("route_stops").select("id, stop_order, name, lat, lng").eq("route_id", a.get("route_id"))
                            .order("stop_order", desc=False))] if a.get("route_id") else []
    geo = _rows(supabase.table("routes").select("geometry").eq("id", a.get("route_id")).limit(1)) if a.get("route_id") else []
    return {
        "kind": "plan", "ref": f"plan:{aid}", "status": st, "module": org_module(org_id),
        "assignment": a, "sched_start": _iso(due), "sched_end": _iso(end),
        "driver": {"id": a.get("driver_id"), **(drivers.get(a.get("driver_id")) or {})} if a.get("driver_id") else None,
        "vehicle": {"id": a.get("vehicle_id"), **(vehicles.get(a.get("vehicle_id")) or {})} if a.get("vehicle_id") else None,
        "route": {**route, "geometry": (geo[0].get("geometry") if geo else None)} if route else None,
        "stops": stops, "events": events, "readiness": ready, "started_trip": started[0] if started else None,
        "notes": _notes(assignment_id=aid, plan_date=str(a.get("trip_date"))),
        "events_enabled": features.has_feature(org_id, "alerts"),
    }


def _school_log(trip: dict, stops_out: list) -> Optional[dict]:
    from routers.history import _derive_school_log
    visits = [{"arrival_time": r.get("arrival"), "status": "skipped" if r.get("status") == "skipped" else "visited"}
              for r in stops_out if r.get("arrival")]
    try:
        return _derive_school_log(trip, visits)
    except Exception:
        return None


@router.get("/{ref}")
def trip_detail(ref: str, current_user: dict = Depends(VIEW)):
    _guard()
    org_id = current_user["org_id"]
    if ref.startswith("plan:"):
        return _plan_detail(org_id, ref.split(":", 1)[1], None)
    trip = _load_trip(org_id, ref)
    module = org_module(org_id)
    summary = trip_summary.ensure(trip) or {}
    a = _assignment(trip.get("assignment_id"), org_id)
    drivers, vehicles, routes = _names([trip.get("driver_id")], [trip.get("vehicle_id")], [trip.get("route_id")], org_id)
    route = routes.get(trip.get("route_id")) or {}
    if route:
        geo = _rows(supabase.table("routes").select("geometry, speed_limit_kmh").eq("id", route["id"]).limit(1))
        route["geometry"] = geo[0].get("geometry") if geo else None
        route["speed_limit_kmh"] = geo[0].get("speed_limit_kmh") if geo else None
    show_events = features.has_feature(org_id, "alerts")
    events = _events_for(trip["id"]) if show_events else []
    ctx = _stop_context([trip])
    srows = _stop_rows(trip, ctx)
    ssum = stops_summary(trip, ctx)
    notes = _notes(trip_id=trip["id"])
    due = _local_at(a.get("trip_date"), a.get("start_time") or route.get("start_time")) if a else None
    due_end = _local_at(a.get("trip_date"), a.get("end_time")) if a else None
    started = _dt(trip.get("started_at"))
    # speeding totals from the same events the Alerts page lists
    sp = [e for e in events if e["type"] == "speeding"]
    sp_real = [e for e in sp if (e.get("duration_s") or 0) >= ds.SPEED_EVENT_MIN_S]
    over_s = sum(e.get("duration_s") or 0 for e in sp_real)
    worst = max(sp, key=lambda e: ((e.get("peak_value") or 0) - (e.get("limit_value") or 0)), default=None)
    sev = Counter(e.get("severity") for e in events)
    bus_driver = None
    if module == "school" and a and a.get("bus_driver_id"):
        bd = _rows(supabase.table("bus_drivers").select("id, name, phone").eq("org_id", org_id).eq("id", a["bus_driver_id"]).limit(1))
        bus_driver = bd[0] if bd else None
    stops_out = []
    for r in srows:
        v = r.get("visit") or {}
        planned = _dt(r.get("planned_at"))
        arr, dep = _dt(v.get("arrival_time")), _dt(v.get("departure_time"))
        ev = next((e for e in events if (e.get("metrics") or {}).get("stop_id") == r["stop_id"] and e["type"] == "stop_arrival"), None)
        dev = next((e for e in events if (e.get("metrics") or {}).get("stop_id") == r["stop_id"] and e["type"] == "stop_departure"), None)
        stat = v.get("status") or ("upcoming" if trip["status"] == "active" else "not_reached")
        if stat == "passed" and r.get("last"):
            stat = "reached_end"
        stops_out.append({
            "stop_id": r["stop_id"], "order": r.get("order"), "name": r.get("name"), "lat": r.get("lat"), "lng": r.get("lng"),
            "removed": r["removed"], "first": r["first"], "last": r["last"], "status": stat,
            "planned_at": r.get("planned_at"), "planned_dwell_s": r.get("planned_dwell_s"),
            "arrival": v.get("arrival_time"), "departure": v.get("departure_time"),
            "dwell_s": v.get("actual_dwell_seconds"), "closest_m": v.get("closest_m"),
            "arrival_delta_s": round((arr - planned).total_seconds()) if arr and planned else None,
            "departure_delta_s": round((dep - planned).total_seconds()) if dep and planned and r["first"] else None,
            "label": ((ev or dev or {}).get("metrics") or {}).get("status"),
            "severity": (ev or dev or {}).get("severity"),
            "event_id": (ev or dev or {}).get("id"),
        })
    live = None
    if trip["status"] == "active":
        try:
            live = live_status.for_trip(trip)
        except Exception:
            live = None
    out = {
        "kind": "trip", "ref": trip["id"], "id": trip["id"], "trip_no": trip.get("trip_no"), "code": trip_code(trip.get("trip_no")),
        "module": module,
        "status": "live" if trip["status"] == "active" else ("cancelled" if trip["status"] == "cancelled" or trip.get("end_reason") == "cancelled" else "completed"),
        "raw_status": trip["status"], "live": live,
        "started_at": trip.get("started_at"), "ended_at": trip.get("ended_at"), "start_mode": trip.get("start_mode"),
        "end_reason": trip.get("end_reason"), "ended_by": _ended_by(trip),
        "end_text": list(END_TEXT.get(trip.get("end_reason") or "", ("", ""))) if trip.get("status") != "active" else None,
        "is_test": bool(trip.get("is_test")), "reviewed_at": trip.get("reviewed_at"), "reviewed_by_name": trip.get("reviewed_by_name"),
        "test_source": trip.get("is_test_source") if trip.get("is_test") else None,
        "test_reasons": _test_reasons(trip) if trip.get("is_test") else [],
        "assignment": a, "sched_start": _iso(due), "sched_end": _iso(due_end),
        "start_delay_s": round((started - due).total_seconds()) if started and due else None,
        "driver": {"id": trip.get("driver_id"), **(drivers.get(trip.get("driver_id")) or {})} if trip.get("driver_id") else None,
        "bus_driver": bus_driver,
        "vehicle": {"id": trip.get("vehicle_id"), **(vehicles.get(trip.get("vehicle_id")) or {})} if trip.get("vehicle_id") else None,
        "route": route or None,
        "summary": {
            **{k: summary.get(k) for k in ("distance_km", "gap_km", "moving_s", "tracked_s", "untracked_s", "top_speed_kmh",
                                            "top_speed_at", "top_speed_lat", "top_speed_lng", "avg_moving_kmh", "points",
                                            "first_fix_at", "last_fix_at", "bbox")},
            "duration_s": round(((_dt(trip.get("ended_at")) or datetime.now(timezone.utc)) - started).total_seconds()) if started else None,
            "events": {"red": sev.get("red", 0), "yellow": sev.get("yellow", 0), "green": sev.get("green", 0)},
            "stops": ssum,
            "over_limit_s": round(over_s), "speeding_count": len(sp_real),
            "worst_speeding": ({"id": worst["id"], "peak": worst.get("peak_value"), "limit": worst.get("limit_value"),
                                "at": worst.get("peak_at"), "duration_s": worst.get("duration_s")} if worst else None),
            "gaps": summary.get("gaps") or [],
            "coverage": summary.get("coverage"),
        },
        "stops": stops_out,
        "events": events, "events_enabled": show_events,
        "notes": notes,
        "timeline": _timeline(trip, events, srows, notes, summary, a, {"route": route}),
        "phone": _phone(trip, org_id),
        "attendance": _attendance(trip, org_id) if module == "school" else None,
        # School trip log (as History showed it): pickup / school arrival (morning)
        # or home arrival (afternoon), from the same stop visits as the Stops tab.
        "school_log": _school_log(trip, stops_out) if module == "school" else None,
        "schedule_basis": (trip.get("schedule") or {}).get("basis") if isinstance(trip.get("schedule"), dict) else None,
        "log_retention_days": trip_events.RETENTION_DAYS,
    }
    return out


# ── the replay track ───────────────────────────────────────────────────────
def _limiter(trip: dict):
    """The speed limit in force at each fix — what the event engine applied.
    Road limits count only from the day the route's road profile existed; an
    older trip is shown against the caps it was judged by (fleet maximum, route,
    bus or driver limit)."""
    import speed_limits as SL
    import speed_profile
    from routers.trips import _load_active_rules
    org_id = trip["org_id"]
    settings = effective_log_settings(org_id)
    rules = _load_active_rules(org_id)
    rr = _rows(supabase.table("routes").select("geometry, speed_limit_kmh").eq("id", trip.get("route_id")).limit(1)) if trip.get("route_id") else []
    geometry = gps_filter.route_line_coords(rr[0].get("geometry")) if rr else None
    route_cap = rr[0].get("speed_limit_kmh") if rr else None
    prof = None
    try:
        prof = speed_profile.get_profile(trip["route_id"]) if trip.get("route_id") else None
    except Exception:
        prof = None
    built = _dt((prof or {}).get("built_at"))
    end = _dt(trip.get("ended_at"))
    if prof is None or built is None or (end is not None and built > end):
        cap = SL.caps_for(trip, rules, settings, route_cap)
        return (SL.TripLimiter(cap) if cap else None), "caps", cap
    return speed_profile.for_trip(trip, rules, settings, geometry, route_cap), "road", SL.caps_for(trip, rules, settings, route_cap)


@router.get("/{trip_id}/track")
def trip_track(trip_id: str, current_user: dict = Depends(VIEW), max_points: int = Query(9000, ge=500, le=30000)):
    _guard()
    org_id = current_user["org_id"]
    trip = _load_trip(org_id, trip_id)
    fixes = trip_summary.load_fixes(trip["id"])
    lim, basis, cap = (None, "none", None)
    try:
        lim, basis, cap = _limiter(trip)
    except Exception:
        lim = None
    t, la, ln, v, li, hd, tr = [], [], [], [], [], [], []
    prev = None
    for p in fixes:
        if lim is not None and prev is not None and (p["recorded_dt"] - prev).total_seconds() > 180:
            lim.reset()
        prev = p["recorded_dt"]
        try:
            limit = lim(p) if lim is not None else None
        except Exception:
            limit = None
        t.append(int(p["recorded_dt"].timestamp() * 1000))
        la.append(round(p["lat"], 6))
        ln.append(round(p["lng"], 6))
        k = trip_summary.kmh(p)
        v.append(round(k, 1) if k is not None else None)
        li.append(round(float(limit)) if limit is not None else None)
        hd.append(round(p["heading"]) if p.get("heading") is not None else None)
        tr.append({"good": 0, "medium": 1, "poor": 2, "stale": 3}.get(gps_filter.trust_of(p), 0))
    n = len(t)
    if n > max_points:
        # keep every k-th fix, plus the fastest fix of each skipped run and both
        # sides of every tracking gap (the replay never bridges a real gap)
        k = -(-n // max_points)
        keep = set(range(0, n, k)) | {n - 1}
        for i in range(0, n, k):
            j = max(range(i, min(n, i + k)), key=lambda x: v[x] or 0)
            keep.add(j)
        for i in range(1, n):
            if t[i] - t[i - 1] > trip_summary.GAP_S * 1000:
                keep |= {i - 1, i}
        idx = sorted(keep)
        t, la, ln, v, li, hd, tr = ([arr[i] for i in idx] for arr in (t, la, ln, v, li, hd, tr))
    # trust per fix (0 good, 1 medium, 2 poor, 3 stale): the map draws 2/3 faintly; they never drive a decision
    return {"trip_id": trip["id"], "count": len(t), "total_fixes": n, "t": t, "lat": la, "lng": ln, "kmh": v, "limit": li,
            "heading": hd, "trust": tr if any(tr) else None, "gap_ms": int(trip_summary.GAP_S * 1000), "limit_basis": basis,
            "cap_kmh": (cap or {}).get("kmh") if isinstance(cap, dict) else None,
            "cap_source": (cap or {}).get("src") if isinstance(cap, dict) else None}


# ── raw logs (admins) ──────────────────────────────────────────────────────
LOG_KINDS = ("gps", "heartbeats", "decisions")


def _log_query(kind: str, trip_id: str, org_id: str, *, verdict: Optional[str] = None, source: Optional[str] = None,
               type_q: Optional[str] = None):
    if kind == "gps":
        cols = "id, recorded_at, created_at, lat, lng, speed, heading, accuracy, battery, net_state, is_outlier, reject_reason, implied_kmh"
        q = supabase.table("location_pings").select(cols, count="exact").eq("trip_id", trip_id)
        if verdict == "rejected":
            q = q.eq("is_outlier", True)
        elif verdict == "accepted":
            q = q.eq("is_outlier", False)
        return q.order("recorded_at", desc=False).order("id", desc=False)
    if kind == "heartbeats":
        return (supabase.table("trip_heartbeats").select("id, sent_at, created_at, battery, net_state, phone", count="exact")
                .eq("trip_id", trip_id).order("sent_at", desc=False))
    q = supabase.table("trip_events").select("id, occurred_at, created_at, source, type, message, payload", count="exact") \
        .eq("trip_id", trip_id).eq("org_id", org_id)
    if source in ("app", "server"):
        q = q.eq("source", source)
    if type_q:
        q = q.ilike("type", f"%{type_q.strip()}%")
    return q.order("occurred_at", desc=False).order("id", desc=False)


def _log_row(kind: str, r: dict) -> dict:
    if kind == "gps":
        lag = None
        if r.get("created_at") and r.get("recorded_at"):
            lag = round((_dt(r["created_at"]) - _dt(r["recorded_at"])).total_seconds(), 1)
        k = trip_summary.kmh(r)
        return {**{k2: r.get(k2) for k2 in ("id", "recorded_at", "lat", "lng", "heading", "accuracy", "battery", "net_state",
                                             "reject_reason", "implied_kmh")},
                "kmh": round(k, 1) if k is not None else None, "accepted": not r.get("is_outlier"), "lag_s": lag}
    if kind == "heartbeats":
        lag = round((_dt(r["created_at"]) - _dt(r["sent_at"])).total_seconds(), 1) if r.get("created_at") and r.get("sent_at") else None
        return {**r, "lag_s": lag}
    msg = r.get("message")
    if r.get("source") == "app":
        try:
            msg = app_event_text.describe(r["type"], r.get("payload") or {}, r.get("message"))
        except Exception:
            pass
    return {**r, "text": msg}


@router.get("/{trip_id}/logs/{kind}")
def trip_logs(trip_id: str, kind: str, current_user: dict = Depends(ADMIN), page: int = Query(1, ge=1),
              page_size: int = Query(100, ge=10, le=500), verdict: Optional[str] = None, source: Optional[str] = None,
              q: Optional[str] = None):
    _guard()
    if kind not in LOG_KINDS:
        raise HTTPException(status_code=status.HTTP_404_NOT_FOUND, detail="Unknown log.")
    org_id = current_user["org_id"]
    trip = _load_trip(org_id, trip_id)
    off = (page - 1) * page_size
    try:
        res = _log_query(kind, trip["id"], org_id, verdict=verdict, source=source, type_q=q).range(off, off + page_size - 1).execute()
    except Exception as exc:
        raise HTTPException(status_code=status.HTTP_400_BAD_REQUEST, detail=f"Could not read the log: {str(exc)[:120]}")
    rows = [_log_row(kind, r) for r in res.data or []]
    out = {"kind": kind, "page": page, "page_size": page_size, "total": res.count if res.count is not None else len(rows),
           "rows": rows, "retention_days": trip_events.RETENTION_DAYS if kind == "decisions" else None}
    if kind == "decisions" and page == 1:
        try:
            types = _rows(supabase.table("trip_events").select("type, source").eq("trip_id", trip["id"]).limit(20000))
            out["types"] = sorted(Counter(f"{t['source']}:{t['type']}" for t in types).items(), key=lambda x: -x[1])[:60]
        except Exception:
            pass
    return out


@router.get("/{trip_id}/logs/{kind}/export")
def trip_logs_export(trip_id: str, kind: str, current_user: dict = Depends(ADMIN)):
    _guard()
    if kind not in LOG_KINDS:
        raise HTTPException(status_code=status.HTTP_404_NOT_FOUND, detail="Unknown log.")
    org_id = current_user["org_id"]
    trip = _load_trip(org_id, trip_id)
    rows, off = [], 0
    while off < 60000:
        chunk = _log_query(kind, trip["id"], org_id).range(off, off + 999).execute().data or []
        rows += [_log_row(kind, r) for r in chunk]
        if len(chunk) < 1000:
            break
        off += 1000
    if kind == "gps":
        cols = ["recorded_at", "time_cairo", "lat", "lng", "kmh", "heading", "accuracy", "battery", "net_state", "accepted",
                "reject_reason", "implied_kmh", "lag_s"]
        tkey = "recorded_at"
    elif kind == "heartbeats":
        cols = ["sent_at", "time_cairo", "battery", "net_state", "lag_s", "phone"]
        tkey = "sent_at"
    else:
        cols = ["occurred_at", "time_cairo", "source", "type", "text", "payload"]
        tkey = "occurred_at"
    buf = io.StringIO()
    w = csv.DictWriter(buf, cols, extrasaction="ignore")
    w.writeheader()
    for r in rows:
        r = dict(r)
        d = _dt(r.get(tkey))
        r["time_cairo"] = d.astimezone(LOCAL_TZ).strftime("%Y-%m-%d %H:%M:%S") if d else ""
        for k in ("payload", "phone"):
            if isinstance(r.get(k), (dict, list)):
                r[k] = json.dumps(r[k], ensure_ascii=False)
        w.writerow(r)
    name = f"{trip_code(trip.get('trip_no')) or trip['id'][:8]}-{kind}"
    return Response("﻿" + buf.getvalue(), media_type="text/csv; charset=utf-8",
                    headers={"Content-Disposition": f'attachment; filename="{name}.csv"'})


# ── notes and review ───────────────────────────────────────────────────────
class NoteIn(BaseModel):
    body: str = Field(..., min_length=1, max_length=4000)


class ReviewIn(BaseModel):
    reviewed: bool
    note: Optional[str] = Field(None, max_length=4000)


def _author(current_user: dict) -> dict:
    return {"author_id": current_user.get("id"), "author_name": current_user.get("name") or current_user.get("username")}


@router.post("/{ref}/notes", status_code=status.HTTP_201_CREATED)
def add_note(ref: str, body: NoteIn, current_user: dict = Depends(ACT)):
    _guard()
    org_id = current_user["org_id"]
    row = {"org_id": org_id, "kind": "note", "body": body.body.strip(), **_author(current_user)}
    if ref.startswith("plan:"):
        a = _assignment(ref.split(":", 1)[1], org_id)
        if not a:
            raise HTTPException(status_code=status.HTTP_404_NOT_FOUND, detail="No such scheduled run in your organization.")
        row.update({"assignment_id": a["id"], "plan_date": str(a.get("trip_date"))})
    else:
        trip = _load_trip(org_id, ref)
        row["trip_id"] = trip["id"]
    res = supabase.table("trip_notes").insert(row).execute().data
    return res[0] if res else row


@router.delete("/notes/{note_id}")
def delete_note(note_id: str, current_user: dict = Depends(ACT)):
    _guard()
    org_id = current_user["org_id"]
    rows = _rows(supabase.table("trip_notes").select("id, author_id, kind").eq("org_id", org_id).eq("id", note_id).limit(1))
    if not rows or rows[0]["kind"] != "note":
        raise HTTPException(status_code=status.HTTP_404_NOT_FOUND, detail="No such note.")
    is_admin = current_user.get("role") == "owner" or (current_user.get("permissions") or {}).get("manage_settings") is True
    if rows[0].get("author_id") != current_user.get("id") and not is_admin:
        raise HTTPException(status_code=status.HTTP_403_FORBIDDEN, detail="Only the author or an administrator can delete a note.")
    supabase.table("trip_notes").delete().eq("id", note_id).eq("org_id", org_id).execute()
    return {"deleted": note_id}


@router.post("/{trip_id}/review")
def review_trip(trip_id: str, body: ReviewIn, current_user: dict = Depends(ACT)):
    _guard()
    org_id = current_user["org_id"]
    trip = _load_trip(org_id, trip_id)
    a = _author(current_user)
    now = datetime.now(timezone.utc).isoformat()
    fields = ({"reviewed_at": now, "reviewed_by": a["author_id"], "reviewed_by_name": a["author_name"]} if body.reviewed
              else {"reviewed_at": None, "reviewed_by": None, "reviewed_by_name": None})
    supabase.table("trips").update(fields).eq("id", trip["id"]).eq("org_id", org_id).execute()
    supabase.table("trip_notes").insert({"org_id": org_id, "trip_id": trip["id"], "kind": "reviewed" if body.reviewed else "unreviewed",
                                         "body": (body.note or "").strip() or None, **a}).execute()
    return {"id": trip["id"], **fields}
