"""Riders app — automatic notifications (parents in School, students in University).

  bus started · approaching my stop · at my stop · running late ·
  boarded / did not board (School) · trip cancelled · the office's message

Each one is written once into the rider's inbox (rider_messages, English and
Arabic) and — when Firebase is configured — pushed to the rider's phones
through the existing alert_delivery.send_mobile. Nothing here ever raises into
the tracking path, and the sending runs on a small background pool so a ping
is never slowed by a notification.

No spam: one message per kind, per trip, per rider and stop (a parent with two
children at one stop gets one message naming both); a database unique key
backs the in-memory guard, so a restart cannot repeat a message.
"""
from __future__ import annotations

import logging
import math
import os
import threading
from concurrent.futures import ThreadPoolExecutor
from datetime import datetime, timedelta, timezone
from typing import Optional

import rider_logic as rl
import rider_runtime as rt
from capacity_logic import LOCAL_TZ
from database import supabase

log = logging.getLogger("rider.notify")

QUIET_AFTER_START_S = 120      # no "approaching" right behind "bus started"
ATTENDANCE_SETTLE_S = 45       # a supervisor's mis-tap is corrected within seconds: wait, then read the final mark
USUAL_BUS_TRIPS = 6
_pool = ThreadPoolExecutor(max_workers=2, thread_name_prefix="rider-notify")
_sent: dict = {}
_sent_lock = threading.Lock()


def enabled() -> bool:
    return os.getenv("RIDER_NOTIFY", "1").strip().lower() not in ("0", "false", "off", "no") and rt.available()


def _now() -> datetime:
    return datetime.now(timezone.utc)


def _first(trip_id: str, key: str) -> bool:
    """True the first time this (trip, key) is seen in this process."""
    with _sent_lock:
        if len(_sent) > 800:
            _sent.clear()
        s = _sent.setdefault(trip_id, set())
        if key in s:
            return False
        s.add(key)
        return True


# ── who rides this trip ─────────────────────────────────────────────────────
def trip_session(trip: Optional[dict]) -> Optional[str]:
    """The trip's session from its LOCAL start ('morning' before noon)."""
    dt = rl.parse_dt((trip or {}).get("started_at"))
    return rl.session_of(dt.astimezone(LOCAL_TZ)) if dt else None


def targets(org_id: str, route_id: str, session: Optional[str] = None) -> dict:
    """{"module", "riders": [{"user_id", "student_ids", "names", "stop_name"}], "prefs": {user_id: prefs}}
    School: one entry per follower (the parent, and each guardian a child is
    shared with) and stop — their children who use that stop today, one-day
    changes and trips home applied. University: one entry per student.
    With a session, riders who said they won't ride that trip are left out."""
    def f():
        mod = rt.module(org_id)
        riders: list = []
        today = datetime.now(LOCAL_TZ).date().isoformat()
        absent: set = set()
        if mod == rl.SCHOOL:
            import notifications_logic as nl
            import rider_family as rf
            studs = nl._effective_students_on_route(org_id, route_id, today)
            if session:
                import rider_absence as ra
                absent = set(ra.active_map(org_id, today, [s["id"] for s in studs], session))
            guards = rf.guardians_of([s["id"] for s in studs])
            groups: dict = {}
            for s in studs:
                if s["id"] in absent:
                    continue
                for uid in dict.fromkeys([s["parent_id"], *guards.get(s["id"], [])]):
                    key = (uid, (s.get("drop_off_stop") or "").strip().lower())
                    g = groups.setdefault(key, {"user_id": uid, "student_ids": [], "names": [],
                                                "stop_name": (s.get("drop_off_stop") or "").strip() or None})
                    g["student_ids"].append(s["id"])
                    g["names"].append(rl.first_name(s.get("name")) or s.get("name"))
            riders = list(groups.values())
        else:
            rows = supabase.table("passengers").select("id, drop_off_stop").eq("org_id", org_id).eq("route_id", route_id).execute().data or []
            if session is not None:
                import rider_absence as ra
                absent = set(ra.active_map(org_id, today, [r["id"] for r in rows], "all"))
            riders = [{"user_id": r["id"], "student_ids": [], "names": [], "stop_name": (r.get("drop_off_stop") or "").strip() or None}
                      for r in rows if r["id"] not in absent]
        ids = sorted({r["user_id"] for r in riders})
        prefs: dict = {}
        if ids:
            try:
                for p in supabase.table("rider_prefs").select("user_id, prefs").in_("user_id", ids).execute().data or []:
                    prefs[p["user_id"]] = p.get("prefs")
            except Exception:
                prefs = {}
        return {"module": mod, "riders": riders, "prefs": {u: rl.prefs_for(prefs.get(u)) for u in ids}}
    return rt._cached(f"tg:{org_id}:{route_id}:{session or '*'}", 120, f)


# ── writing and sending ─────────────────────────────────────────────────────
def _emit(org_id: str, module: str, rows: list) -> int:
    """rows: [{"user_id", "kind", "text": {...}, "dedup_key", "trip_id", "route_id", "student_id", "data", "urgent"}].
    Stores the new ones (the unique key drops repeats) and pushes those."""
    if not rows:
        return 0
    payload = [{"org_id": org_id, "user_id": r["user_id"], "module": module, "student_id": r.get("student_id"),
                "trip_id": r.get("trip_id"), "route_id": r.get("route_id"), "kind": r["kind"],
                "title_en": r["text"]["title_en"], "title_ar": r["text"]["title_ar"], "body_en": r["text"]["body_en"],
                "body_ar": r["text"]["body_ar"], "data": r.get("data") or {}, "dedup_key": r["dedup_key"]} for r in rows]
    try:
        stored = supabase.table("rider_messages").upsert(payload, on_conflict="dedup_key", ignore_duplicates=True).execute().data or []
    except Exception as exc:
        log.warning("rider message store failed: %s", str(exc)[:200])
        return 0
    new_keys = {s.get("dedup_key") for s in stored}
    for r in rows:
        if r["dedup_key"] in new_keys:
            rt.forget(f"unread:{r['user_id']}")
            _pool.submit(_push, org_id, r)
    return len(new_keys)


def emit_direct(org_id: str, module: str, rows: list) -> int:
    """A message to named riders, outside a trip (a "won't ride" confirmation,
    sharing started or stopped). Same store, same push, same no-repeat key."""
    if not enabled():
        return 0
    return _emit(org_id, module, rows)


def _push(org_id: str, r: dict) -> None:
    try:
        import alert_delivery as ad
        t = r["text"]
        ad.send_mobile(org_id, [r["user_id"]], title_ar=t["title_ar"], body_ar=t["body_ar"], title_en=t["title_en"],
                       body_en=t["body_en"], kind="rider", trip_id=r.get("trip_id"), dedup_key=f"rider:{r['dedup_key']}",
                       data={"rider_kind": r["kind"], "trip_id": r.get("trip_id") or "", "student_id": r.get("student_id") or ""},
                       urgent=bool(r.get("urgent", True)))
    except Exception as exc:
        log.info("rider push failed: %s", str(exc)[:160])


def _route_name(org_id: str, route_id: str) -> Optional[str]:
    st = rt.route_static(org_id, route_id)
    return (st or {}).get("route", {}).get("name") if st else None


def _stop_by_name(stops: list, name: Optional[str]) -> Optional[dict]:
    return rt.find_stop(stops, name)


def _schedule(trip: dict) -> dict:
    try:
        import schedule as schedule_mod
        sched = schedule_mod.for_trip(trip) or {}
        return {sid: e.get("at") for sid, e in (sched.get("stops") or {}).items() if e.get("at")}
    except Exception:
        return {}


def _usual_bus(org_id: str, route_id: str, this_trip: str) -> Optional[str]:
    """The bus this route usually runs with (most of its last trips), or None
    when there is no clear habit yet."""
    try:
        rows = (supabase.table("trips").select("id, vehicle_id").eq("org_id", org_id).eq("route_id", route_id)
                .eq("status", "completed").order("started_at", desc=True).limit(USUAL_BUS_TRIPS + 1).execute().data) or []
    except Exception:
        return None
    vs = [r["vehicle_id"] for r in rows if r["id"] != this_trip and r.get("vehicle_id")][:USUAL_BUS_TRIPS]
    if len(vs) < 3:
        return None
    top = max(set(vs), key=vs.count)
    return rt._bus_number(top) if vs.count(top) * 3 >= len(vs) * 2 else None


# ── trip start ──────────────────────────────────────────────────────────────
def on_trip_started(trip: dict) -> None:
    if not enabled() or not trip or not trip.get("route_id") or trip.get("is_test"):
        return
    _pool.submit(_safe, _trip_started, trip)


def _safe(fn, *a) -> None:
    try:
        fn(*a)
    except Exception as exc:
        log.warning("%s failed: %s", getattr(fn, "__name__", "rider notify"), str(exc)[:200])


def _trip_started(trip: dict) -> None:
    org_id, route_id, trip_id = trip["org_id"], trip["route_id"], trip["id"]
    st = rt.settings(org_id)
    tg = targets(org_id, route_id, trip_session(trip))
    if not tg["riders"]:
        return
    static = rt.route_static(org_id, route_id) or {"stops": [], "route": {}}
    sched = _schedule(trip)
    bus = rt._bus_number(trip.get("vehicle_id"))
    usual = _usual_bus(org_id, route_id, trip_id) if bus else None
    route = static["route"].get("name")
    by_user: dict = {}
    for r in tg["riders"]:
        g = by_user.setdefault(r["user_id"], {"names": [], "stops": set(), "student_ids": []})
        g["names"] += r["names"]
        g["student_ids"] += r["student_ids"]
        g["stops"].add(r["stop_name"])
    rows = []
    for uid, g in by_user.items():
        if not rl.wants("started", st, tg["prefs"].get(uid, rl.PREF_DEFAULTS)):
            continue
        stop = None
        if len(g["stops"]) == 1:
            stop = _stop_by_name(static["stops"], next(iter(g["stops"])))
        at = rl.parse_dt(sched.get(stop["id"])) if stop else None
        text = rl.text("started", tg["module"], {"names": g["names"], "route": route, "stop": (stop or {}).get("name") if at else None,
                                                 "at": at, "tz": LOCAL_TZ, "bus": bus, "usual_bus": usual})
        rows.append({"user_id": uid, "kind": "started", "text": text, "dedup_key": f"started:{trip_id}:{uid}", "trip_id": trip_id,
                     "route_id": route_id, "student_id": g["student_ids"][0] if len(g["student_ids"]) == 1 else None,
                     "data": {"bus": bus, "bus_changed": bool(bus and usual and bus != usual)}, "urgent": False})
    _emit(org_id, tg["module"], rows)


# ── every progress tick ─────────────────────────────────────────────────────
def on_progress(trip: dict, stops: list, decisions: list, eta: Optional[dict]) -> None:
    """Called after each accepted ping batch (progress_runtime.apply_fixes).
    In memory except when something has to be said."""
    try:
        if not enabled() or not trip or not trip.get("route_id") or trip.get("is_test"):
            return
        _progress(trip, stops, decisions, eta)
    except Exception as exc:
        log.warning("rider notify progress %s failed: %s", (trip or {}).get("id"), str(exc)[:200])


def _progress(trip: dict, stops: list, decisions: list, eta: Optional[dict]) -> None:
    org_id, route_id, trip_id = trip["org_id"], trip["route_id"], trip["id"]
    tg = targets(org_id, route_id, trip_session(trip))
    if not tg["riders"]:
        return
    now = _now()
    st = rt.settings(org_id)
    stale_s = float(os.getenv("RIDER_STALE_S", "600"))
    if stale_s > 0 and trip.get("status") not in (None, "active"):
        return  # a closed trip's late backlog tells riders nothing new
    def _fresh(d: dict) -> bool:
        # A decision made from points that reached the server late (12 Dec 2026:
        # 'arrived 9:53 PM' decided at 11:57 PM) is history, not news.
        at = rl.parse_dt(d.get("at"))
        return stale_s <= 0 or at is None or (now - at).total_seconds() <= stale_s
    arrived = {d.get("stop_id") for d in decisions if d.get("type") == "stop_arrived" and _fresh(d)}
    rows_by_stop = {r["stop_id"]: r for r in ((eta or {}).get("stops") or [])} if (eta or {}).get("fresh") else {}
    if not arrived and not rows_by_stop:
        return
    k = (eta or {}).get("next_index")
    order = {s["id"]: i for i, s in enumerate(stops)}
    started = rl.parse_dt(trip.get("started_at"))
    just_started = started is not None and (now - started).total_seconds() < QUIET_AFTER_START_S
    sched: Optional[dict] = None
    window = None
    out = []
    for r in tg["riders"]:
        stop = _stop_by_name(stops, r["stop_name"])
        if not stop:
            continue
        sid, uid = stop["id"], r["user_id"]
        pf = tg["prefs"].get(uid, rl.PREF_DEFAULTS)
        base = {"user_id": uid, "trip_id": trip_id, "route_id": route_id,
                "student_id": r["student_ids"][0] if len(r["student_ids"]) == 1 else None}
        ctx = {"names": r["names"], "stop": stop.get("name"), "tz": LOCAL_TZ}
        if sid in arrived:
            _first(trip_id, f"approaching:{uid}:{sid}")  # no "approaching" after "arrived"
            if rl.wants("arrived", st, pf) and _first(trip_id, f"arrived:{uid}:{sid}"):
                out.append({**base, "kind": "arrived", "text": rl.text("arrived", tg["module"], ctx),
                            "dedup_key": f"arrived:{trip_id}:{uid}:{sid}"})
            continue
        row = rows_by_stop.get(sid)
        if not row or row.get("at_stop") or not row.get("eta_at"):
            continue
        at = rl.parse_dt(row["eta_at"])
        secs = (at - now).total_seconds() if at else None
        if secs is None or secs < 0:
            continue
        if rl.wants("approaching", st, pf) and not just_started:
            hit, c2 = False, dict(ctx, at=at)
            if pf.get("approach_mode") == "stops":
                n = int(pf.get("approach_stops") or 2)
                if isinstance(k, int) and sid in order and 0 <= order[sid] - k < n:
                    hit, c2["stops"] = True, order[sid] - k + 1
            else:
                lead = int(pf.get("approach_minutes") or 10)
                if secs <= lead * 60:
                    hit, c2["minutes"] = True, max(1, int(math.ceil(secs / 60.0)))
            if hit and _first(trip_id, f"approaching:{uid}:{sid}"):
                out.append({**base, "kind": "approaching", "text": rl.text("approaching", tg["module"], c2),
                            "dedup_key": f"approaching:{trip_id}:{uid}:{sid}"})
        if rl.wants("late", st, pf):
            if sched is None:
                sched = _schedule(trip)
                window = rt.late_window_min(org_id)
            lm = rl.late_minutes(row, sched.get(sid), now, max(window or 5.0, 5.0))
            if lm and _first(trip_id, f"late:{uid}:{sid}"):
                out.append({**base, "kind": "late", "text": rl.text("late", tg["module"], dict(ctx, late=lm, at=at)),
                            "dedup_key": f"late:{trip_id}:{uid}:{sid}", "data": {"late_min": lm}})
    _emit(org_id, tg["module"], out)


# ── attendance (School) ─────────────────────────────────────────────────────
def on_attendance(trip: dict, student_id: str) -> None:
    """The supervisor marked a child. Waits a moment (mis-taps are corrected
    within seconds), then tells the parent what the mark finally says."""
    if not enabled() or not trip or trip.get("is_test") or rt.module(trip["org_id"]) != rl.SCHOOL:
        return
    t = threading.Timer(ATTENDANCE_SETTLE_S, _safe, args=(_attendance, trip, student_id))
    t.daemon = True
    t.start()


def _attendance(trip: dict, student_id: str) -> None:
    org_id, trip_id = trip["org_id"], trip["id"]
    rows = (supabase.table("attendance").select("boarded, recorded_at, session, drop_off_stop")
            .eq("trip_id", trip_id).eq("student_id", student_id).limit(1).execute().data)
    if not rows:
        return  # the mark was cleared
    a = rows[0]
    st_rows = supabase.table("passengers").select("name, parent_id").eq("id", student_id).eq("org_id", org_id).limit(1).execute().data
    if not st_rows or not st_rows[0].get("parent_id"):
        return
    boarded = bool(a.get("boarded"))
    if not boarded:
        import rider_absence as ra
        if ra.active_map(org_id, datetime.now(LOCAL_TZ).date().isoformat(), [student_id], a.get("session")):
            return  # the family said so themselves: "did not board" tells them nothing
    import rider_family as rf
    settings = rt.settings(org_id)
    followers = [u for u in dict.fromkeys([st_rows[0]["parent_id"], *rf.guardians_of([student_id]).get(student_id, [])])
                 if rl.wants("attendance", settings, rt.prefs(u))]
    if not followers:
        return
    name = rl.first_name(st_rows[0].get("name")) or st_rows[0].get("name")
    text = rl.text("boarded" if boarded else "absent", rl.SCHOOL,
                   {"names": [name], "at": rl.parse_dt(a.get("recorded_at")), "tz": LOCAL_TZ, "session": a.get("session"),
                    "stop": a.get("drop_off_stop")})
    _emit(org_id, rl.SCHOOL, [{"user_id": u, "kind": "boarded" if boarded else "absent", "text": text,
                               "dedup_key": f"att:{trip_id}:{student_id}:{'in' if boarded else 'out'}" + ("" if i == 0 else f":{u}"),
                               "trip_id": trip_id, "route_id": trip.get("route_id"), "student_id": student_id, "urgent": not boarded}
                              for i, u in enumerate(followers)])


# ── trip cancelled ──────────────────────────────────────────────────────────
def on_trip_ended(trip: dict, reason: str) -> None:
    if reason not in ("cancelled", "driver_deactivated"):
        return
    if not enabled() or not trip or not trip.get("route_id") or trip.get("is_test"):
        return
    _pool.submit(_safe, _cancelled, trip)


def _cancelled(trip: dict) -> None:
    org_id, route_id, trip_id = trip["org_id"], trip["route_id"], trip["id"]
    st = rt.settings(org_id)
    if not rl.wants("cancelled", st, {}):
        return
    tg = targets(org_id, route_id, trip_session(trip))
    route = _route_name(org_id, route_id)
    users: dict = {}
    for r in tg["riders"]:
        users.setdefault(r["user_id"], []).extend(r["names"])
    rows = [{"user_id": uid, "kind": "cancelled", "text": rl.text("cancelled", tg["module"], {"names": names, "route": route}),
             "dedup_key": f"cancelled:{trip_id}:{uid}", "trip_id": trip_id, "route_id": route_id} for uid, names in users.items()]
    _emit(org_id, tg["module"], rows)
    rt.forget(f"rl:{org_id}:{route_id}")


# ── the office's own message (Alerts page → "tell the riders") ──────────────
def office_notice(org_id: str, route_id: str, trip_id: Optional[str], event_id: str, stamp: int, en: str, ar: str) -> int:
    try:
        if not enabled() or not route_id:
            return 0
        st = rt.settings(org_id)
        if not rl.wants("office", st, {}):
            return 0
        tg = targets(org_id, route_id)
        users = sorted({r["user_id"] for r in tg["riders"]})
        text = rl.text("office", tg["module"], {"message_en": en, "message_ar": ar})
        rows = [{"user_id": uid, "kind": "office", "text": text, "dedup_key": f"office:{event_id}:{stamp}:{uid}",
                 "trip_id": trip_id, "route_id": route_id} for uid in users]
        return _emit(org_id, tg["module"], rows)
    except Exception as exc:
        log.warning("office notice failed: %s", str(exc)[:200])
        return 0
