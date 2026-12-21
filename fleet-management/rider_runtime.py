"""Riders app — reading and writing (database side of rider_logic).

Everything a rider is shown is built here and nowhere else, so the rules of
rider_logic (visibility, privacy, honest ETA, one state) are enforced on the
server for every client, old or new.

Riders never pass an organisation, a route or a driver id: each caller's
scope is derived from the signed-in identity by the router.

Speed: a rider's phone asks every few seconds while a bus is running, and many
riders share one bus, so the live part of a route is read once and shared for
a few seconds (`route_live`), and the heavy static part (the road line) is
sent only when the phone does not already hold that version.
"""
from __future__ import annotations

import hashlib
import logging
import os
import re
import threading
import time as _time
from datetime import datetime, time, timedelta, timezone
from typing import Optional

import rider_logic as rl
from capacity_logic import LOCAL_TZ
from database import supabase

log = logging.getLogger("rider")

LIVE_TTL_S = 3.0
POLL_ACTIVE_S = 5
POLL_IDLE_S = 30
STALE_ASSIGNMENT_H = 3.0   # an assignment that never ran stops being "due" after this long (no end time given)


def _flag(name: str) -> bool:
    return os.getenv(name, "1").strip().lower() not in ("0", "false", "off", "no")


def enabled() -> bool:
    return _flag("RIDER_APP")


def privacy_on() -> bool:
    return _flag("RIDER_PRIVACY")


# ── small cache ─────────────────────────────────────────────────────────────
_cache: dict = {}
_lock = threading.Lock()


def _cached(key: str, ttl: float, fn):
    hit = _cache.get(key)
    now = _time.monotonic()
    if hit and now - hit[0] < ttl:
        return hit[1]
    val = fn()
    with _lock:
        if len(_cache) > 5000:
            _cache.clear()
        _cache[key] = (now, val)
    return val


def forget(prefix: str) -> None:
    with _lock:
        for k in [k for k in _cache if k.startswith(prefix)]:
            _cache.pop(k, None)


_available: Optional[bool] = None


def available() -> bool:
    """Migration 066 applied?"""
    global _available
    if _available:
        return True
    try:
        supabase.table("rider_org_settings").select("org_id").limit(1).execute()
        _available = True
    except Exception:
        _available = False
    return bool(_available)


def _now() -> datetime:
    return datetime.now(timezone.utc)


# ── organisation, settings, preferences ─────────────────────────────────────
def org(org_id: str) -> dict:
    def f():
        try:
            rows = supabase.table("organizations").select("id, name, module, phone").eq("id", org_id).limit(1).execute().data
        except Exception:
            rows = None
        return rows[0] if rows else {"id": org_id, "module": rl.UNIVERSITY}
    return _cached(f"org:{org_id}", 300, f)


def module(org_id: str) -> str:
    return rl.module_of(org(org_id).get("module"))


def saved_settings(org_id: str) -> dict:
    def f():
        if not available():
            return {}
        try:
            rows = supabase.table("rider_org_settings").select("settings").eq("org_id", org_id).limit(1).execute().data
        except Exception:
            rows = None
        return (rows[0].get("settings") if rows else None) or {}
    return _cached(f"set:{org_id}", 60, f)


def settings(org_id: str) -> dict:
    return rl.settings_for(saved_settings(org_id), module(org_id))


def save_settings(org_id: str, patch: dict, user: dict) -> dict:
    cur = dict(saved_settings(org_id))
    notify = {**(cur.get("notify") or {}), **(patch.get("notify") or {})}
    cur.update({k: v for k, v in patch.items() if k != "notify"})
    if notify:
        cur["notify"] = notify
    supabase.table("rider_org_settings").upsert(
        {"org_id": org_id, "settings": cur, "updated_at": _now().isoformat(), "updated_by": user.get("id"),
         "updated_by_name": user.get("name")}, on_conflict="org_id").execute()
    forget(f"set:{org_id}")
    return settings(org_id)


def prefs_row(user_id: str) -> dict:
    def f():
        if not available():
            return {}
        try:
            rows = supabase.table("rider_prefs").select("lang, prefs").eq("user_id", user_id).limit(1).execute().data
        except Exception:
            rows = None
        return rows[0] if rows else {}
    return _cached(f"prefs:{user_id}", 30, f)


def prefs(user_id: str) -> dict:
    return rl.prefs_for(prefs_row(user_id).get("prefs"))


def save_prefs(user_id: str, org_id: str, patch: dict, lang: Optional[str]) -> dict:
    row = prefs_row(user_id)
    cur = {**(row.get("prefs") or {}), **patch}
    new_lang = lang if lang in ("ar", "en") else row.get("lang")
    supabase.table("rider_prefs").upsert({"user_id": user_id, "org_id": org_id, "prefs": cur, "lang": new_lang,
                                          "updated_at": _now().isoformat()}, on_conflict="user_id").execute()
    if lang in ("ar", "en"):  # pushes follow the rider's language on every phone they use
        try:
            supabase.table("mobile_devices").update({"lang": lang}).eq("user_id", user_id).execute()
        except Exception:
            pass
    forget(f"prefs:{user_id}")
    return {"lang": new_lang, **rl.prefs_for(cur)}


# ── a route: the static part ────────────────────────────────────────────────
def route_static(org_id: str, route_id: str) -> Optional[dict]:
    """Route row + ordered stops + a version (changes when the line or the
    stops change), pinned to the organisation."""
    def f():
        r = (supabase.table("routes").select("id, name, color, geometry, start_time, updated_at, is_active")
             .eq("id", route_id).eq("org_id", org_id).limit(1).execute().data)
        if not r:
            return None
        stops = (supabase.table("route_stops").select("id, name, lat, lng, stop_order, arrival_time, dwell_minutes")
                 .eq("route_id", route_id).order("stop_order", desc=False).execute().data) or []
        sig = "|".join(f"{s['id']}:{s.get('lat')}:{s.get('lng')}:{s.get('name')}" for s in stops)
        coords = ((r[0].get("geometry") or {}).get("coordinates") or []) if isinstance(r[0].get("geometry"), dict) else []
        version = hashlib.sha1(f"{r[0].get('updated_at')}|{len(coords)}|{sig}".encode()).hexdigest()[:12]
        return {"route": r[0], "stops": stops, "version": version}
    return _cached(f"rs:{org_id}:{route_id}", 60, f)


def _person(table: str, pid: Optional[str], org_id: str) -> Optional[dict]:
    if not pid:
        return None

    def f():
        try:
            q = supabase.table(table).select("name, phone").eq("id", pid)
            rows = q.eq("org_id", org_id).limit(1).execute().data
        except Exception:
            rows = None
        return rows[0] if rows else None
    return _cached(f"person:{table}:{pid}", 300, f)


def _bus_number(vehicle_id: Optional[str]) -> Optional[str]:
    if not vehicle_id:
        return None

    def f():
        try:
            rows = supabase.table("vehicles").select("bus_number").eq("id", vehicle_id).limit(1).execute().data
        except Exception:
            rows = None
        return (rows[0].get("bus_number") if rows else None)
    return _cached(f"bus:{vehicle_id}", 300, f)


def _hm(v) -> Optional[time]:
    try:
        parts = str(v).split(":")
        return time(int(parts[0]), int(parts[1]))
    except Exception:
        return None


def _local(day, t: time) -> datetime:
    return datetime(day.year, day.month, day.day, t.hour, t.minute, tzinfo=LOCAL_TZ)


# ── a route: the live part (shared by every rider of the route) ─────────────
def route_live(org_id: str, route_id: str, session: Optional[str] = None) -> dict:
    """session: 'morning' / 'afternoon' to look only at that trip of the day
    (School's two trips on one route); None: whichever trip is current."""
    return _cached(f"rl:{org_id}:{route_id}:{session or '*'}", LIVE_TTL_S, lambda: _route_live(org_id, route_id, session))


def _trip_session(t: dict, assigns_by_id: dict) -> Optional[str]:
    a = assigns_by_id.get(t.get("assignment_id"))
    if a and a.get("start_time"):
        return rl.session_of(a.get("start_time"))
    dt = rl.parse_dt(t.get("started_at"))
    return rl.session_of(dt.astimezone(LOCAL_TZ)) if dt else None


def _route_live(org_id: str, route_id: str, session: Optional[str] = None) -> dict:
    now = _now()
    today = now.astimezone(LOCAL_TZ).date()
    day_start = datetime(today.year, today.month, today.day, tzinfo=LOCAL_TZ).astimezone(timezone.utc)
    static = route_static(org_id, route_id) or {"route": {}, "stops": []}
    out: dict = {"trip": None, "pending": None, "assignment": None, "position": None, "live_state": None, "fix_age_s": None,
                 "eta": None, "visits": {}, "schedule": {}, "sched_start": None, "next_trip": None, "bus_number": None,
                 "supervisor": None, "bus_driver": None, "staff_id": None}

    assigns = (supabase.table("assignments").select("id, driver_id, vehicle_id, bus_driver_id, start_time, end_time, trip_date")
               .eq("org_id", org_id).eq("route_id", route_id).eq("trip_date", today.isoformat()).execute().data) or []
    trips = (supabase.table("trips")
             .select("id, status, started_at, ended_at, end_reason, vehicle_id, driver_id, assignment_id, is_test, trip_no, "
                     "last_signal_at, last_heartbeat_at, schedule")
             .eq("org_id", org_id).eq("route_id", route_id).gte("started_at", day_start.isoformat())
             .order("started_at", desc=True).limit(8).execute().data) or []
    trips = [t for t in trips if not t.get("is_test")]
    if session:
        by_id = {a["id"]: a for a in assigns}
        trips = [t for t in trips if _trip_session(t, by_id) in (session, None)]
        assigns = [a for a in assigns if rl.session_of(a.get("start_time")) in (session, None)]
    active = next((t for t in trips if t.get("status") == "active"), None)

    ran = {t.get("assignment_id") for t in trips if t.get("assignment_id")}
    now_local = now.astimezone(LOCAL_TZ)
    pending = []
    for a in assigns:
        st = _hm(a.get("start_time"))
        if a["id"] in ran or st is None:
            continue
        start = _local(today, st)
        en = _hm(a.get("end_time"))
        end = _local(today, en) if en else start + timedelta(hours=STALE_ASSIGNMENT_H)
        if end <= start:
            end = start + timedelta(hours=STALE_ASSIGNMENT_H)
        if now_local <= end:
            pending.append((start, a))
    pending.sort(key=lambda x: x[0])

    trip = active
    assignment = None
    if trip is None and pending:
        out["pending"] = True
        out["sched_start"] = pending[0][0].astimezone(timezone.utc).isoformat()
        assignment = pending[0][1]
    elif trip is None and trips:
        trip = trips[0]
    if trip is not None:
        assignment = next((a for a in assigns if a["id"] == trip.get("assignment_id")), None)
    out["assignment"] = assignment

    # who and which bus (the trip's own values win over the plan)
    driver_id = (trip or {}).get("driver_id") or (assignment or {}).get("driver_id")
    vehicle_id = (trip or {}).get("vehicle_id") or (assignment or {}).get("vehicle_id")
    out["staff_id"] = driver_id
    out["supervisor"] = _person("profiles", driver_id, org_id)
    out["bus_driver"] = _person("bus_drivers", (assignment or {}).get("bus_driver_id"), org_id)
    out["bus_number"] = _bus_number(vehicle_id)

    stops = static["stops"]
    if trip is not None:
        out["trip"] = {k: trip.get(k) for k in ("id", "status", "started_at", "ended_at", "end_reason", "trip_no")}
        sched = trip.get("schedule") if isinstance(trip.get("schedule"), dict) else None
        if sched is None and trip.get("status") == "active":
            try:
                import schedule as schedule_mod
                sched = schedule_mod.for_trip({"id": trip["id"], "route_id": route_id, "started_at": trip.get("started_at"),
                                               "assignment_id": trip.get("assignment_id")})
            except Exception:
                sched = None
        out["schedule"] = {sid: e.get("at") for sid, e in ((sched or {}).get("stops") or {}).items() if e.get("at")}
        try:
            vs = (supabase.table("stop_visits").select("stop_id, status, arrival_time, departure_time")
                  .eq("trip_id", trip["id"]).execute().data) or []
            out["visits"] = {v["stop_id"]: v for v in vs}
        except Exception:
            out["visits"] = {}
    elif assignment is not None:
        try:
            import schedule as schedule_mod
            out["schedule"] = schedule_mod.preview(static["route"], stops, assignment)
        except Exception:
            out["schedule"] = {}

    if trip is not None and trip.get("status") == "active":
        import gps_filter
        import live_status
        try:
            pos = gps_filter.latest_position(supabase, trip["id"])
        except Exception:
            pos = None
        st = live_status.compute(now=now, last_signal_at=trip.get("last_signal_at"), last_heartbeat_at=trip.get("last_heartbeat_at"),
                                 last_fix_at=(pos or {}).get("recorded_at"))
        out["live_state"] = st["state"]
        if pos:
            out["position"] = pos
            at = rl.parse_dt(pos.get("recorded_at"))
            out["fix_age_s"] = (now - at).total_seconds() if at else None
        try:
            import eta_runtime
            out["eta"] = eta_runtime.current({"id": trip["id"], "status": "active"})
        except Exception:
            out["eta"] = None

    if trip is None and not pending:
        out["next_trip"] = _cached(f"next:{org_id}:{route_id}:{today}:{session or '*'}", 300,
                                   lambda: _next_trip(org_id, route_id, today, session))
    return out


def _next_trip(org_id: str, route_id: str, today, session: Optional[str] = None) -> Optional[dict]:
    try:
        rows = (supabase.table("assignments").select("trip_date, start_time").eq("org_id", org_id).eq("route_id", route_id)
                .gt("trip_date", today.isoformat()).order("trip_date", desc=False).order("start_time", desc=False)
                .limit(12).execute().data)
    except Exception:
        rows = None
    rows = [r for r in (rows or []) if not session or rl.session_of(r.get("start_time")) in (session, None)]
    if not rows:
        return None
    return {"date": rows[0].get("trip_date"), "start_time": (str(rows[0].get("start_time") or "")[:5] or None)}


# ── School: the child's trips of a day ──────────────────────────────────────
def route_sessions(org_id: str, route_id: Optional[str], day) -> set:
    """The sessions a route runs on a day: from that day's assignments, else
    from the route's own start time."""
    if not route_id:
        return set()

    def f():
        try:
            rows = (supabase.table("assignments").select("start_time").eq("org_id", org_id).eq("route_id", route_id)
                    .eq("trip_date", day.isoformat()).execute().data) or []
        except Exception:
            rows = []
        ss = {rl.session_of(a.get("start_time")) for a in rows} - {None}
        if not ss:
            static = route_static(org_id, route_id)
            v = rl.session_of(((static or {}).get("route") or {}).get("start_time"))
            ss = {v} if v else set()
        return ss
    return set(_cached(f"rsess:{org_id}:{route_id}:{day}", 60, f))


def change_for(org_id: str, student_id: str, date_iso: str) -> Optional[dict]:
    """The approved one-day bus change for a child on a day, if any."""
    def f():
        try:
            rows = (supabase.table("change_requests").select("student_id, current_route_id, requested_route_id, requested_stop")
                    .eq("org_id", org_id).eq("request_date", date_iso).eq("status", "approved").eq("student_id", student_id)
                    .limit(1).execute().data)
        except Exception:
            rows = None
        return rows[0] if rows else None
    return _cached(f"chg:{org_id}:{student_id}:{date_iso}", 20, f)


def school_legs(org_id: str, child: dict, day, change: Optional[dict] = None) -> list:
    """The child's trips that day, in order: [{"session", "route_id", "stop", "changed"}].
      * route_id rides in its route's session(s) — both, when one route runs both ways;
      * return_route_id (migration 068) takes the session it runs in;
      * an approved one-day change replaces the trip of the session its bus runs in."""
    legs: dict = {}
    main, ret = child.get("route_id"), child.get("return_route_id")
    if main:
        for s in (route_sessions(org_id, main, day) or {None}):
            legs[s] = {"session": s, "route_id": main, "stop": child.get("drop_off_stop"), "changed": False}
    if ret and ret != main:
        for s in route_sessions(org_id, ret, day):
            legs[s] = {"session": s, "route_id": ret, "stop": child.get("return_stop") or child.get("drop_off_stop"), "changed": False}
    if change and change.get("requested_route_id"):
        q = change["requested_route_id"]
        cur = change.get("current_route_id")
        for s in (route_sessions(org_id, q, day) or {None}):
            if s is None:  # the bus's session is unknown: it replaces the trip it was asked against
                s = next((k for k, v in legs.items() if v["route_id"] == cur), None) if legs else None
            old = legs.get(s) or {}
            legs[s] = {"session": s, "route_id": q, "stop": change.get("requested_stop") or old.get("stop") or child.get("drop_off_stop"),
                       "changed": True}
    order = {"morning": 0, "afternoon": 1, None: 2}
    return sorted(legs.values(), key=lambda x: order.get(x["session"], 3))


def late_window_min(org_id: str) -> float:
    try:
        import schedule as schedule_mod
        return float(schedule_mod.window(org_id).get("late_min") or 5.0)
    except Exception:
        return 5.0


# ── one rider's ride ────────────────────────────────────────────────────────
def find_stop(stops: list, name: Optional[str]) -> Optional[dict]:
    key = (name or "").strip().lower()
    if not key:
        return None
    return next((s for s in stops if (s.get("name") or "").strip().lower() == key), None)


def ride(org_id: str, subject: dict, route_id: Optional[str], stop_name: Optional[str], *, changed_today: bool = False,
         user_prefs: Optional[dict] = None, have: Optional[set] = None, student_id: Optional[str] = None,
         session: Optional[str] = None, absent_id: Optional[str] = None) -> dict:
    """Everything one rider (a student, or one child of a parent) is shown
    about their bus today. `have`: route versions the phone already holds.
    `session`: one trip of the day (School's two trips); `absent_id`: whose
    "won't ride" notice to look for (the child, or the student)."""
    now = _now()
    mod = module(org_id)
    st = settings(org_id)
    pf = user_prefs or dict(rl.PREF_DEFAULTS)
    o = org(org_id)
    out: dict = {
        "subject": subject, "module": mod, "changed_today": changed_today, "route": None, "my_stop": None,
        "stop_name": stop_name or None, "bus": None, "contacts": {"supervisor": None, "driver": None,
                                                                 "office": {"name": o.get("name"), "phone": o.get("phone")}},
        "trip": None, "state": "no_route", "stale": False, "live": None, "eta": None,
        "scheduled": {"start_at": None, "stop_at": None}, "late_min": None, "stops_before": None, "visit": None,
        "attendance": None, "next_trip": None, "server_now": now.isoformat(), "poll_s": POLL_IDLE_S,
        "session": session, "absence": None,
    }
    if absent_id:
        try:
            import rider_absence as ra
            day = now.astimezone(LOCAL_TZ).date().isoformat()
            a = ra.active_map(org_id, day, [absent_id], session).get(absent_id)
            out["absence"] = ra.public(a) if a else None
        except Exception:
            out["absence"] = None
    static = route_static(org_id, route_id) if route_id else None
    if not static:
        return out
    route, stops = static["route"], static["stops"]
    live = route_live(org_id, route_id, session)
    my = find_stop(stops, stop_name)
    shown, hidden = rl.stops_view(stops, (my or {}).get("id"), bool(st.get("show_other_stops")))
    # The phone keeps a shape by version. What a rider may see depends on their
    # own stop and on the organisation's setting, so both are part of the
    # version: change either and the phone is sent the new, filtered list.
    view = "%s|%d" % ((my or {}).get("id"), 1 if st.get("show_other_stops") else 0)
    version = static["version"] + "-" + hashlib.sha1(view.encode()).hexdigest()[:6]
    out["route"] = {"id": route.get("id"), "name": route.get("name"), "color": route.get("color"), "version": version,
                    "stops_hidden": hidden, "stops_total": len(stops)}
    if not have or version not in have:
        out["route"]["geometry"] = route.get("geometry")
        out["route"]["stops"] = shown
    if my:
        out["my_stop"] = {"id": my["id"], "name": my.get("name"), "lat": my.get("lat"), "lng": my.get("lng"),
                          "stop_order": my.get("stop_order")}
    out["contacts"].update(rl.contacts_view(st, mod, live.get("supervisor"), live.get("bus_driver")))
    if live.get("bus_number"):
        out["bus"] = {"number": live["bus_number"]}

    trip = live.get("trip")
    active = bool(trip and trip.get("status") == "active")
    eta_payload = live.get("eta") if active else None
    eta_row = None
    if eta_payload and my:
        eta_row = next((r for r in eta_payload.get("stops") or [] if r.get("stop_id") == my["id"]), None)
    visit = (live.get("visits") or {}).get(my["id"]) if my else None
    state = rl.ride_state(now, has_route=True, trip=trip, sched_start=live.get("sched_start"), eta_row=eta_row,
                          eta_known=bool(eta_payload), visit=visit, fix_age_s=live.get("fix_age_s"),
                          live_state=live.get("live_state"), lead_min=int(pf.get("approach_minutes") or 10), has_stop=bool(my))
    out["state"], out["stale"] = state["state"], state["stale"]

    sched_stop = (live.get("schedule") or {}).get(my["id"]) if my else None
    start_at = live.get("sched_start")
    if start_at is None and stops:
        start_at = (live.get("schedule") or {}).get(stops[0]["id"])
    out["scheduled"] = {"start_at": start_at, "stop_at": sched_stop}
    if trip:
        code = f"TR-{trip['trip_no']}" if trip.get("trip_no") else None
        out["trip"] = {"id": trip.get("id"), "code": code, "status": trip.get("status"), "started_at": trip.get("started_at"),
                       "ended_at": trip.get("ended_at"), "end_reason": trip.get("end_reason")}
    if visit and (visit.get("arrival_time") or visit.get("departure_time")):
        out["visit"] = {"arrived_at": visit.get("arrival_time"), "departed_at": visit.get("departure_time"),
                        "status": visit.get("status")}

    if active:
        out["poll_s"] = POLL_ACTIVE_S
        # the bus is on the map only while its trip is running
        if live.get("position"):
            p = live["position"]
            out["live"] = {"position": {"lat": p["lat"], "lng": p["lng"], "recorded_at": p.get("recorded_at")},
                           "age_s": round(live["fix_age_s"]) if live.get("fix_age_s") is not None else None,
                           "state": live.get("live_state")}
        else:
            out["live"] = {"position": None, "age_s": None, "state": live.get("live_state")}
        if out["state"] in ("on_the_way", "approaching", "arriving") and eta_row:
            out["eta"] = rl.eta_view(eta_row, now)
            out["late_min"] = rl.late_minutes(eta_row, sched_stop, now, late_window_min(org_id))
        if my and eta_payload and eta_row is not None:
            order = {s["id"]: i for i, s in enumerate(stops)}
            k = eta_payload.get("next_index")
            if isinstance(k, int) and my["id"] in order:
                out["stops_before"] = max(0, order[my["id"]] - k)
    elif trip is None:
        out["next_trip"] = live.get("next_trip")

    if mod == rl.SCHOOL and student_id and trip:
        out["attendance"] = _attendance(trip["id"], student_id)
    return out


def _attendance(trip_id: str, student_id: str) -> Optional[dict]:
    def f():
        try:
            rows = (supabase.table("attendance").select("boarded, recorded_at, session, drop_off_stop")
                    .eq("trip_id", trip_id).eq("student_id", student_id).limit(1).execute().data)
        except Exception:
            rows = None
        if not rows:
            return None
        r = rows[0]
        return {"boarded": bool(r.get("boarded")), "at": r.get("recorded_at"), "session": r.get("session"),
                "stop": r.get("drop_off_stop")}
    return _cached(f"att:{trip_id}:{student_id}", 5, f)


# ── other buses (visibility) ────────────────────────────────────────────────
def org_buses(org_id: str) -> list:
    """Every bus of the organisation with a running, non-test trip — anonymous:
    number, route name, position. Never a driver, a rider or a stop."""
    def f():
        import gps_filter
        import live_status
        now = _now()
        trips = (supabase.table("trips").select("id, route_id, vehicle_id, is_test, last_signal_at, last_heartbeat_at")
                 .eq("org_id", org_id).eq("status", "active").execute().data) or []
        trips = [t for t in trips if not t.get("is_test") and t.get("route_id")]
        if not trips:
            return []
        rids = list({t["route_id"] for t in trips})
        names = {r["id"]: r for r in (supabase.table("routes").select("id, name, color").in_("id", rids).execute().data or [])}
        out = []
        for t in trips:
            try:
                pos = gps_filter.latest_position(supabase, t["id"])
            except Exception:
                pos = None
            if not pos:
                continue
            st = live_status.compute(now=now, last_signal_at=t.get("last_signal_at"), last_heartbeat_at=t.get("last_heartbeat_at"),
                                     last_fix_at=pos.get("recorded_at"))
            r = names.get(t["route_id"]) or {}
            out.append({"id": hashlib.sha1(t["id"].encode()).hexdigest()[:10], "route_id": t["route_id"],
                        "route_name": r.get("name"), "color": r.get("color"), "bus_number": _bus_number(t.get("vehicle_id")),
                        "lat": pos["lat"], "lng": pos["lng"], "recorded_at": pos.get("recorded_at"), "live_state": st["state"]})
        return out
    return _cached(f"buses:{org_id}", 5, f)


def other_buses(org_id: str, own_route_ids: set, my_stops: list) -> list:
    st = settings(org_id)
    seen = rl.visible_buses(st["visibility"], org_buses(org_id), own_route_ids, my_stops)
    hide_route = module(org_id) == rl.SCHOOL  # in a school another bus is a number and a dot, nothing more
    return [{"id": b["id"], "bus_number": b.get("bus_number"), "route_name": b.get("route_name"), "color": b.get("color"),
             "route_id": None if hide_route else b.get("route_id"),
             "lat": b["lat"], "lng": b["lng"], "recorded_at": b.get("recorded_at"), "live_state": b.get("live_state")}
            for b in seen]


# ── inbox ───────────────────────────────────────────────────────────────────
_OLD_TRIP_TYPES = ("trip_started", "child_arrived", "bus_delay")  # replaced by rider_messages in the new app
_CR = re.compile(r"^(?P<who>.+?)'s bus change(?: to (?P<route>.+?))? was (?P<res>approved|rejected)\.$")


def _request_ar(n: dict) -> tuple:
    """Arabic for the School request-result notes (the stored text is English)."""
    t, res, body = n.get("type"), n.get("result"), n.get("body") or ""
    if t == "change_request_result":
        m = _CR.match(body.strip())
        who = m.group("who") if m else None
        route = m.group("route") if m else None
        ok = (res or (m.group("res") if m else "")) == "approved"
        title = "تمت الموافقة على تغيير الحافلة" if ok else "لم تتم الموافقة على تغيير الحافلة"
        if who and ok:
            b = f"تمت الموافقة على طلب تغيير حافلة {who}" + (f" إلى مسار {route}." if route else ".")
        elif who:
            b = f"لم تتم الموافقة على طلب تغيير حافلة {who}."
        else:
            b = "تمت مراجعة طلب تغيير الحافلة."
        return title, b
    if t == "profile_request_result":
        ok = res == "approved" or "approved" in body
        return ("تم تحديث بياناتك" if ok else "لم تتم الموافقة على تعديل البيانات",
                "تمت الموافقة على تعديل بياناتك الشخصية وتطبيقه." if ok else "لم تتم الموافقة على تعديل بياناتك الشخصية، ولم يتغير شيء.")
    return n.get("title") or "", body


def inbox(user: dict, limit: int = 60) -> dict:
    """The rider's messages, newest first, in both languages, with the unread
    count. School also carries the answers to the parent's requests."""
    uid, org_id = user["id"], user["org_id"]
    items: list = []
    if available():
        try:
            rows = (supabase.table("rider_messages")
                    .select("id, kind, title_en, title_ar, body_en, body_ar, data, student_id, trip_id, created_at, read_at")
                    .eq("user_id", uid).eq("org_id", org_id).order("created_at", desc=True).limit(limit).execute().data) or []
        except Exception:
            rows = []
        for r in rows:
            items.append({"id": f"m:{r['id']}", "kind": r["kind"], "title_en": r["title_en"], "title_ar": r["title_ar"],
                          "body_en": r.get("body_en"), "body_ar": r.get("body_ar"), "data": r.get("data") or {},
                          "student_id": r.get("student_id"), "created_at": r["created_at"], "read": bool(r.get("read_at"))})
    if module(org_id) == rl.SCHOOL:
        try:
            ns = (supabase.table("notifications").select("id, type, title, body, result, is_read, created_at")
                  .eq("org_id", org_id).eq("audience", "parent").eq("recipient_id", uid)
                  .order("created_at", desc=True).limit(limit).execute().data) or []
        except Exception:
            ns = []
        for n in ns:
            if n.get("type") in _OLD_TRIP_TYPES:
                continue
            t_ar, b_ar = _request_ar(n)
            items.append({"id": f"n:{n['id']}", "kind": "request", "title_en": n.get("title") or "", "title_ar": t_ar,
                          "body_en": n.get("body"), "body_ar": b_ar, "data": {"result": n.get("result"), "type": n.get("type")},
                          "student_id": None, "created_at": n["created_at"], "read": bool(n.get("is_read"))})
    items.sort(key=lambda x: x["created_at"], reverse=True)
    items = items[:limit]
    return {"items": items, "unread": sum(1 for i in items if not i["read"])}


def unread(user: dict) -> int:
    def f():
        try:
            return inbox(user, limit=40)["unread"]
        except Exception:
            return 0
    return _cached(f"unread:{user['id']}", 8, f)


def mark_read(user: dict) -> None:
    uid, org_id = user["id"], user["org_id"]
    now = _now().isoformat()
    if available():
        try:
            supabase.table("rider_messages").update({"read_at": now}).eq("user_id", uid).eq("org_id", org_id).is_("read_at", "null").execute()
        except Exception as exc:
            log.info("inbox read failed: %s", str(exc)[:120])
    if module(org_id) == rl.SCHOOL:
        try:
            supabase.table("notifications").update({"is_read": True}).eq("org_id", org_id).eq("audience", "parent") \
                .eq("recipient_id", uid).eq("is_read", False).execute()
        except Exception:
            pass
    forget(f"unread:{uid}")


# ── the office's notice (shown on the home screen while it is fresh) ────────
def notice(org_id: str, user_id: str, route_id: Optional[str]) -> Optional[dict]:
    if not route_id:
        return None

    def f():
        since = (_now() - timedelta(hours=2)).isoformat()
        try:
            if module(org_id) == rl.SCHOOL:
                rows = (supabase.table("notifications").select("id, body, created_at").eq("org_id", org_id)
                        .eq("audience", "parent").eq("recipient_id", user_id).eq("type", "bus_delay")
                        .gte("created_at", since).order("created_at", desc=True).limit(1).execute().data)
                if not rows:
                    return None
                parts = (rows[0].get("body") or "").split("\n", 1)
                return {"id": rows[0]["id"], "message_en": parts[0], "message_ar": parts[1] if len(parts) > 1 else parts[0],
                        "created_at": rows[0]["created_at"]}
            rows = (supabase.table("rider_notices").select("id, message_en, message_ar, created_at")
                    .eq("org_id", org_id).eq("route_id", route_id).gt("expires_at", _now().isoformat())
                    .order("created_at", desc=True).limit(1).execute().data)
            return rows[0] if rows else None
        except Exception:
            return None
    return _cached(f"notice:{org_id}:{user_id}:{route_id}", 15, f)
