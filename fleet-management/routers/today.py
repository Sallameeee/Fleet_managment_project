"""GET /today — the manager's "Today" screen (both modules, org-scoped).

Every assignment scheduled today in the caller's organization, grouped and
explained in one plain sentence each by today_logic.classify. Gated on
view_tracking (the same as Full View / History). Read-only.
"""
from __future__ import annotations

from datetime import date, datetime, time, timedelta, timezone
from typing import Optional

from fastapi import APIRouter, Depends

import live_status
import readiness_logic
import stop_progress as sp
import today_logic
import trip_lifecycle as lc
from auth import require_permission
from capacity_logic import LOCAL_TZ
from database import supabase
from log_settings_logic import effective_log_settings

router = APIRouter(prefix="/today", tags=["today"])


def _hm(v) -> Optional[time]:
    if not v:
        return None
    for fmt in ("%H:%M:%S", "%H:%M"):
        try:
            return datetime.strptime(str(v), fmt).time()
        except ValueError:
            continue
    return None


def _rows(q) -> list:
    try:
        return q.execute().data or []
    except Exception:
        return []


@router.get("")
def today(current_user: dict = Depends(require_permission("view_tracking"))):
    org_id = current_user["org_id"]
    now = datetime.now(timezone.utc)
    day: date = now.astimezone(LOCAL_TZ).date()
    day_start = datetime.combine(day, time(0, 0), tzinfo=LOCAL_TZ).astimezone(timezone.utc)

    assignments = _rows(supabase.table("assignments")
                        .select("id, route_id, vehicle_id, driver_id, trip_date, start_time, end_time, shift_label")
                        .eq("org_id", org_id).eq("trip_date", day.isoformat()))
    route_ids = sorted({a["route_id"] for a in assignments if a.get("route_id")})
    vehicle_ids = sorted({a["vehicle_id"] for a in assignments if a.get("vehicle_id")})
    driver_ids = sorted({a["driver_id"] for a in assignments if a.get("driver_id")})

    routes = {r["id"]: r for r in _rows(supabase.table("routes").select("id, name, start_time")
                                        .eq("org_id", org_id).in_("id", route_ids))} if route_ids else {}
    vehicles = {v["id"]: v for v in _rows(supabase.table("vehicles").select("id, bus_number")
                                          .eq("org_id", org_id).in_("id", vehicle_ids))} if vehicle_ids else {}
    drivers = {d["id"]: d for d in _rows(supabase.table("profiles").select("id, name, phone")
                                         .eq("org_id", org_id).in_("id", driver_ids))} if driver_ids else {}
    stops_by_route: dict = {}
    if route_ids:
        for s in _rows(supabase.table("route_stops").select("id, route_id, stop_order, name, lat, lng, dwell_minutes")
                       .in_("route_id", route_ids).order("stop_order", desc=False)):
            if s.get("lat") is not None and s.get("lng") is not None:
                stops_by_route.setdefault(s["route_id"], []).append(s)

    # Today's trips, newest per assignment.
    cols = "id, assignment_id, driver_id, route_id, status, started_at, ended_at"
    for c in ("last_signal_at", "last_heartbeat_at", "last_fix_at", "end_reason", "start_mode", "progress_state"):
        if lc.has_col("trips", c):
            cols += f", {c}"
    trips_by_a: dict = {}
    if assignments:
        for t in _rows(supabase.table("trips").select(cols).eq("org_id", org_id)
                       .in_("assignment_id", [a["id"] for a in assignments])
                       .gte("started_at", day_start.isoformat()).order("started_at", desc=True)):
            trips_by_a.setdefault(t["assignment_id"], t)
    trips = list(trips_by_a.values())

    # Live state of running trips (one rule for every reader).
    active = [t for t in trips if t.get("status") == "active"]
    live = live_status.states_for_trips(supabase, active, now=now) if active else {}

    # Newest off_route event per running trip; "moved without starting" per
    # assignment — read from alert_events, the same events the Alerts page and
    # the trip page show.
    import event_engine
    off_route: dict = {}
    off_route_now: dict = {}
    if active:
        for ev in _rows(supabase.table(event_engine.TABLE).select("trip_id, started_at, ended_at, status")
                        .eq("org_id", org_id).eq("type", "off_route").in_("trip_id", [t["id"] for t in active])
                        .gte("started_at", day_start.isoformat())):
            dt = lc.parse_dt(ev.get("started_at"))
            if dt and (ev["trip_id"] not in off_route or dt > off_route[ev["trip_id"]]):
                off_route[ev["trip_id"]] = dt
                end = lc.parse_dt(ev.get("ended_at"))
                off_route_now[ev["trip_id"]] = ev.get("status") == "ongoing" or (
                    end is not None and now - end <= timedelta(minutes=today_logic.OFF_ROUTE_RECENT_MIN))
    moved: dict = {}
    if assignments:
        for ev in _rows(supabase.table(event_engine.TABLE).select("assignment_id, metrics")
                        .eq("org_id", org_id).eq("type", "trip_not_started")
                        .in_("assignment_id", [a["id"] for a in assignments])):
            m = ev.get("metrics") if isinstance(ev.get("metrics"), dict) else {}
            if m.get("moved_at") and ev.get("assignment_id"):
                moved[ev["assignment_id"]] = lc.parse_dt(m["moved_at"])

    # Phone readiness (latest check per driver).
    ready: dict = {}
    if driver_ids and lc.has_table("device_readiness"):
        for r in _rows(supabase.table("device_readiness").select("driver_id, checked_at, ready, warning_count, items")
                       .eq("org_id", org_id).in_("driver_id", driver_ids)):
            st = readiness_logic.state(r, now)
            keys = [i.get("key") for i in (r.get("items") or []) if isinstance(i, dict)
                    and i.get("blocking") and i.get("status") not in readiness_logic.GOOD]
            ready[r["driver_id"]] = {"state": st, "blocking_keys": keys}

    try:
        late_min = float((effective_log_settings(org_id).get("trip_not_started") or {}).get("threshold")
                         or today_logic.DEFAULT_LATE_MIN)
    except Exception:
        late_min = today_logic.DEFAULT_LATE_MIN
    cfg = sp.config()
    try:
        import progress_runtime
        cfg = progress_runtime.org_config(org_id)
    except Exception:
        pass

    # ONE ETA everywhere: the server's live prediction (eta_runtime) replaces
    # the progression's rough distance / speed guess for the next stop.
    etas = {}
    active_ids = [t["id"] for t in trips_by_a.values() if t and t.get("status") == "active"]
    if active_ids:
        try:
            import eta_runtime
            if eta_runtime.available():
                for r in _rows(supabase.table("eta_live").select("trip_id, computed_at, payload").in_("trip_id", active_ids)):
                    if r.get("computed_at") and (now - datetime.fromisoformat(str(r["computed_at"]).replace("Z", "+00:00")))                             .total_seconds() <= eta_runtime.CURRENT_MAX_AGE_S:
                        etas[r["trip_id"]] = r.get("payload") or {}
        except Exception:
            etas = {}

    out = []
    for a in assignments:
        route = routes.get(a.get("route_id")) or {}
        t_start = _hm(a.get("start_time") or route.get("start_time"))
        t_end = _hm(a.get("end_time"))
        start = datetime.combine(day, t_start, tzinfo=LOCAL_TZ) if t_start else None
        end = datetime.combine(day, t_end, tzinfo=LOCAL_TZ) if t_end else None
        if start and end and end <= start:
            end += timedelta(days=1)
        trip = trips_by_a.get(a["id"])
        progress = None
        stops = stops_by_route.get(a.get("route_id"), [])
        if trip and stops:
            state = trip.get("progress_state")
            if not isinstance(state, dict) or state.get("v") != sp.VERSION:
                state = sp.new_state()
            progress = sp.summary(state, stops, cfg)
            ep_rows = (etas.get(trip["id"]) or {}).get("stops") or []
            nx = (progress or {}).get("next_stop")
            if nx and ep_rows and ep_rows[0].get("stop_id") == nx.get("stop_id"):
                nx["eta_s"] = ep_rows[0].get("eta_s")
                nx["approx"] = bool(ep_rows[0].get("approx"))
        lv = {**(live.get(trip["id"]) or {}), "last_fix_at": trip.get("last_fix_at")} if trip else None
        res = today_logic.classify(
            now=now, start=start, end=end, trip=trip, live=lv, progress=progress,
            readiness=ready.get(a.get("driver_id")), off_route_at=off_route.get(trip["id"]) if trip else None,
            moved_at=moved.get(a["id"]), late_min=late_min,
            off_route_now=bool(off_route_now.get(trip["id"])) if trip else False)
        drv = drivers.get(a.get("driver_id")) or {}
        nxt = (progress or {}).get("next_stop") if trip and trip.get("status") == "active" else None
        out.append({
            **res,
            "assignment_id": a["id"],
            "trip_id": trip["id"] if trip else None,
            "route_name": route.get("name"),
            "shift_label": a.get("shift_label"),
            "bus_number": (vehicles.get(a.get("vehicle_id")) or {}).get("bus_number"),
            "driver_name": drv.get("name"),
            "driver_phone": drv.get("phone"),
            "start_at": start.isoformat() if start else None,
            "started_at": trip.get("started_at") if trip else None,
            "ended_at": trip.get("ended_at") if trip else None,
            "start_mode": trip.get("start_mode") if trip else None,
            "next_stop": ({"name": nxt.get("name"), "eta_s": nxt.get("eta_s"), "at_stop": nxt.get("at_stop"),
                           "approx": nxt.get("approx", True)} if nxt else None),
        })
    out.sort(key=today_logic.sort_key)
    counts = {g: sum(1 for r in out if r["group"] == g) for g in today_logic.GROUPS}
    return {"date": day.isoformat(), "now": now.isoformat(), "counts": counts, "rows": out}
