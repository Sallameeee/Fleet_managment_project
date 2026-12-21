"""Riders app — trip history (both modules).

For one rider (a child, or the student), the last N days, newest first:
which trip (morning / afternoon), which bus and route, the time at their
stop — planned and actual —, boarded / not on the bus (School), a "won't
ride" notice, and what was unusual (late, cancelled, another bus, no signal).

University students are not marked on board, so their history is their
line's trips at their stop: a punctuality record, plus their own notices.
"""
from __future__ import annotations

from datetime import date, datetime, timedelta, timezone
from typing import Optional

import rider_logic as rl
import rider_runtime as rt
from capacity_logic import LOCAL_TZ
from database import supabase

MAX_DAYS = 60


def _local_day(v) -> Optional[date]:
    dt = rl.parse_dt(v)
    return dt.astimezone(LOCAL_TZ).date() if dt else None


def _session(t: dict, assigns: dict) -> Optional[str]:
    a = assigns.get(t.get("assignment_id"))
    if a and a.get("start_time"):
        return rl.session_of(a["start_time"])
    dt = rl.parse_dt(t.get("started_at"))
    return rl.session_of(dt.astimezone(LOCAL_TZ)) if dt else None


def history(org_id: str, module: str, rider: dict, days: int = 30) -> dict:
    days = max(1, min(int(days or 30), MAX_DAYS))
    today = datetime.now(LOCAL_TZ).date()
    start = today - timedelta(days=days - 1)
    start_utc = datetime(start.year, start.month, start.day, tzinfo=LOCAL_TZ).astimezone(timezone.utc).isoformat()
    sid = rider["id"]
    school = module == rl.SCHOOL

    changes: dict = {}
    if school:
        try:
            for c in (supabase.table("change_requests").select("request_date, current_route_id, requested_route_id, requested_stop")
                      .eq("org_id", org_id).eq("student_id", sid).eq("status", "approved")
                      .gte("request_date", start.isoformat()).lte("request_date", today.isoformat()).execute().data) or []:
                changes[str(c["request_date"])[:10]] = c
        except Exception:
            changes = {}
    main, ret = rider.get("route_id"), rider.get("return_route_id") if school else None
    route_ids = sorted({r for r in [main, ret, *[c.get("requested_route_id") for c in changes.values()]] if r})

    trips = []
    if route_ids:
        trips = (supabase.table("trips").select("id, route_id, status, started_at, ended_at, end_reason, vehicle_id, trip_no, "
                                                 "assignment_id, schedule, is_test")
                 .eq("org_id", org_id).in_("route_id", route_ids).gte("started_at", start_utc)
                 .order("started_at", desc=True).limit(400).execute().data) or []
        trips = [t for t in trips if not t.get("is_test")]
    aids = list({t["assignment_id"] for t in trips if t.get("assignment_id")})
    assigns = {a["id"]: a for a in (supabase.table("assignments").select("id, start_time").in_("id", aids).execute().data or [])} if aids else {}
    routes = {r["id"]: r for r in (supabase.table("routes").select("id, name, color").in_("id", route_ids).execute().data or [])} if route_ids else {}

    # which trip of each day was this rider's
    picked: list = []
    by_day: dict = {}
    for t in trips:
        d = _local_day(t.get("started_at"))
        if d:
            by_day.setdefault(d, []).append(t)
    for d, ts in by_day.items():
        if not school:
            picked += [(d, t, rider.get("drop_off_stop"), False) for t in ts if t["route_id"] == main]
            continue
        ch = changes.get(d.isoformat())
        sess_routes: dict = {}
        for t in ts:
            s = _session(t, assigns)
            sess_routes.setdefault(s, set()).add(t["route_id"])
        for s, rs in sess_routes.items():
            if ch and ch.get("requested_route_id") in rs:
                rid, stop, changed = ch["requested_route_id"], ch.get("requested_stop") or rider.get("drop_off_stop"), True
            elif ret and ret in rs:
                rid, stop, changed = ret, rider.get("return_stop") or rider.get("drop_off_stop"), False
            elif main in rs:
                rid, stop, changed = main, rider.get("drop_off_stop"), False
            else:
                continue
            mine = [t for t in ts if t["route_id"] == rid and _session(t, assigns) == s]
            if mine:  # the last run of that trip that day (a restarted trip counts once)
                picked.append((d, sorted(mine, key=lambda x: x.get("started_at") or "")[-1], stop, changed))

    tids = [t["id"] for _, t, _, _ in picked]
    stops_by_route: dict = {}
    for rid in {t["route_id"] for _, t, _, _ in picked}:
        st = rt.route_static(org_id, rid)
        stops_by_route[rid] = (st or {}).get("stops") or []
    visits: dict = {}
    att: dict = {}
    if tids:
        for i in range(0, len(tids), 150):
            chunk = tids[i:i + 150]
            try:
                for v in (supabase.table("stop_visits").select("trip_id, stop_id, status, arrival_time, departure_time")
                          .in_("trip_id", chunk).execute().data) or []:
                    visits[(v["trip_id"], v["stop_id"])] = v
            except Exception:
                pass
            if school:
                try:
                    for a in (supabase.table("attendance").select("trip_id, boarded, recorded_at, session, drop_off_stop")
                              .eq("student_id", sid).in_("trip_id", chunk).execute().data) or []:
                        att[a["trip_id"]] = a
                except Exception:
                    pass
    notices: dict = {}
    try:
        import rider_absence as ra
        if ra.available():
            for a in (supabase.table("rider_absences").select(ra.COLS).eq("org_id", org_id).eq("student_id", sid)
                      .eq("status", "active").gte("trip_date", start.isoformat()).lte("trip_date", today.isoformat())
                      .execute().data) or []:
                notices.setdefault(str(a["trip_date"])[:10], []).append(ra.public(a))
    except Exception:
        notices = {}

    window = rt.late_window_min(org_id)
    out_days: dict = {}
    summary = {"trips": 0, "on_time": 0, "late": 0, "rode": 0, "not_on_bus": 0, "notices": 0}
    for d, t, stop_name, changed in picked:
        my = rt.find_stop(stops_by_route.get(t["route_id"], []), stop_name)
        v = visits.get((t["id"], my["id"])) if my else None
        sched = ((t.get("schedule") or {}).get("stops") or {}).get(my["id"], {}) if (my and isinstance(t.get("schedule"), dict)) else {}
        planned = sched.get("at") if isinstance(sched, dict) else None
        arrived = (v or {}).get("arrival_time")
        late = None
        if planned and arrived:
            pa, aa = rl.parse_dt(planned), rl.parse_dt(arrived)
            if pa and aa:
                late = round((aa - pa).total_seconds() / 60.0)
        session = _session(t, assigns)
        a = att.get(t["id"])
        notice = next((n for n in notices.get(d.isoformat(), []) if rl.covers(n.get("session"), session or "all")), None)
        notes = []
        if t.get("end_reason") in ("cancelled", "driver_deactivated"):
            notes.append("cancelled")
        if changed:
            notes.append("other_bus")
        if late is not None and late > window:
            notes.append("late")
        if t.get("status") == "completed" and my and not v:
            notes.append("stop_not_seen")
        ro = routes.get(t["route_id"]) or {}
        entry = {"trip_id": t["id"], "code": f"TR-{t['trip_no']}" if t.get("trip_no") else None, "session": session,
                 "route": {"id": t["route_id"], "name": ro.get("name"), "color": ro.get("color")},
                 "bus": rt._bus_number(t.get("vehicle_id")), "status": t.get("status"), "end_reason": t.get("end_reason"),
                 "started_at": t.get("started_at"), "ended_at": t.get("ended_at"), "stop": stop_name,
                 "planned_at": planned, "arrived_at": arrived, "departed_at": (v or {}).get("departure_time"), "late_min": late,
                 "boarded": (bool(a.get("boarded")) if a else None), "marked_at": (a or {}).get("recorded_at"),
                 "absence": notice, "changed": changed, "notes": notes}
        out_days.setdefault(d.isoformat(), []).append(entry)
        if "cancelled" not in notes:
            summary["trips"] += 1
            if late is not None:
                summary["on_time" if late <= window else "late"] += 1
        if a:
            summary["rode" if a.get("boarded") else "not_on_bus"] += 1
    for day, ns in notices.items():  # a notice for a day with no trip to show (e.g. none ran)
        summary["notices"] += len(ns)
        if day not in out_days:
            out_days[day] = [{"trip_id": None, "session": n.get("session"), "absence": n, "notes": ["notice_only"], "route": None}
                             for n in ns]
    order = {"morning": 0, "afternoon": 1}
    result = [{"date": k, "trips": sorted(v, key=lambda e: order.get(e.get("session") or "", 2))}
              for k, v in sorted(out_days.items(), reverse=True)]
    return {"days": result, "summary": summary, "from": start.isoformat(), "to": today.isoformat(), "late_window_min": window}
