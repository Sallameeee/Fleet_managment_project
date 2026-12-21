"""Riders app — "won't ride" (absence notices), both modules.

A parent says a child won't take a trip (School: the morning trip, the trip
home, or both), or a student says they won't ride (University: the day) —
for today, or for chosen days up to the organisation's limit (30 by default).

Who is told, and what changes:
  * the bus's own app user (School: the supervisor; University: the driver)
    is notified when it concerns today — urgent when the bus is already
    running — and sees it in the student list (School) or as one rider fewer
    at the stop (University: never a name);
  * the office sees every notice on the dashboard (Absences); a late one also
    lands in its notifications;
  * everyone who follows the child gets the same confirmation;
  * the trip: no "approaching" or "at your stop" notifications for an absent
    rider; a stop whose every expected rider is absent is skipped — no wait
    added to the arrival times after it, and no "short stop" / "did not stop"
    alert for it.

Giving and taking back follow one cut-off (rider_logic.absence_window).
Nothing here raises into tracking: the trip-side helpers return empty on error.
"""
from __future__ import annotations

import logging
import time
from datetime import date, datetime, timedelta, timezone
from typing import Optional

import rider_logic as rl
import rider_runtime as rt
from capacity_logic import LOCAL_TZ
from database import supabase

log = logging.getLogger("rider.absence")

COLS = ("id, org_id, student_id, trip_date, session, route_id, stop_name, reason, note, reported_by, reporter_role, "
        "reporter_name, late, status, created_at, cancelled_at")
MAX_DAYS_PER_CALL = 31


class AbsenceError(Exception):
    def __init__(self, status: int, message: str, code: str = "absence"):
        super().__init__(message)
        self.status, self.message, self.code = status, message, code


_avail: Optional[bool] = None
_avail_at = 0.0


def available() -> bool:
    """Migration 068 applied? A "no" is asked again at most once a minute, so
    the bus updates do not pay for the check before the migration is run."""
    global _avail, _avail_at
    if _avail or (_avail is False and time.monotonic() - _avail_at < 60):
        return bool(_avail)
    try:
        supabase.table("rider_absences").select("id").limit(1).execute()
        _avail = True
    except Exception:
        _avail = False
    _avail_at = time.monotonic()
    return bool(_avail)


def enabled() -> bool:
    return rt._flag("RIDER_ABSENCES") and available()


def today_local() -> date:
    return datetime.now(LOCAL_TZ).date()


def _trip_day_session(trip: dict) -> tuple:
    dt = rl.parse_dt(trip.get("started_at"))
    local = (dt or datetime.now(timezone.utc)).astimezone(LOCAL_TZ)
    return local.date().isoformat(), rl.session_of(local)


# ── reading ─────────────────────────────────────────────────────────────────
def _day_rows(org_id: str, date_iso: str) -> list:
    def f():
        if not available():
            return []
        try:
            return (supabase.table("rider_absences").select(COLS).eq("org_id", org_id).eq("trip_date", date_iso)
                    .eq("status", "active").execute().data) or []
        except Exception:
            return []
    return rt._cached(f"ab:{org_id}:{date_iso}", 15, f)


def active_map(org_id: str, date_iso: str, student_ids: Optional[list] = None, session: Optional[str] = None) -> dict:
    """{student_id: notice} — active notices for the day that cover `session`
    (None: any notice that day)."""
    want = set(student_ids) if student_ids is not None else None
    out: dict = {}
    for r in _day_rows(org_id, date_iso):
        if want is not None and r["student_id"] not in want:
            continue
        if session is not None and not rl.covers(r.get("session"), session):
            continue
        if r["student_id"] not in out or r.get("session") == session:
            out[r["student_id"]] = r
    return out


def forget(org_id: str) -> None:
    rt.forget(f"ab:{org_id}")
    rt.forget("skip:")
    rt.forget(f"tg:{org_id}")
    rt.forget(f"stopnotes:{org_id}")


def public(r: dict) -> dict:
    """A notice as riders and staff see it."""
    return {"id": r["id"], "student_id": r["student_id"], "date": r["trip_date"], "session": r.get("session"),
            "reason": r.get("reason"), "note": r.get("note"), "late": bool(r.get("late")),
            "by": r.get("reporter_role"), "by_name": rl.first_name(r.get("reporter_name")), "stop": r.get("stop_name"),
            "status": r.get("status"), "created_at": r.get("created_at")}


def upcoming(org_id: str, student_ids: list, days: int = 62) -> list:
    if not student_ids or not available():
        return []
    t = today_local()
    try:
        rows = (supabase.table("rider_absences").select(COLS).eq("org_id", org_id).in_("student_id", student_ids)
                .eq("status", "active").gte("trip_date", t.isoformat()).lte("trip_date", (t + timedelta(days=days)).isoformat())
                .order("trip_date", desc=False).execute().data) or []
    except Exception:
        return []
    return rows


# ── a leg's state today (for the cut-off) ───────────────────────────────────
def leg_status(org_id: str, route_id: Optional[str], stop_name: Optional[str], session: Optional[str],
               student_id: Optional[str]) -> dict:
    out = {"trip_id": None, "trip_status": None, "visited": False, "boarded": False, "staff_id": None}
    if not route_id:
        return out
    live = rt.route_live(org_id, route_id, session)
    trip = live.get("trip")
    out["staff_id"] = live.get("staff_id")
    if trip:
        out["trip_id"], out["trip_status"] = trip.get("id"), trip.get("status")
        if student_id:
            a = rt._attendance(trip["id"], student_id)
            out["boarded"] = bool(a and a.get("boarded"))
    static = rt.route_static(org_id, route_id)
    my = rt.find_stop(static["stops"], stop_name) if static else None
    v = (live.get("visits") or {}).get(my["id"]) if my else None
    out["visited"] = bool(v and (v.get("arrival_time") or v.get("status") in ("visited", "passed")))
    return out


def window_for(org_id: str, module: str, session: str, day: date, leg: Optional[dict], student_id: str) -> tuple:
    st = rt.settings(org_id)
    t = today_local()
    ls = leg_status(org_id, (leg or {}).get("route_id"), (leg or {}).get("stop"), session if session in rl.SESSIONS else None,
                    student_id) if day == t else {}
    win, why = rl.absence_window(module, session, day, t, trip_status=ls.get("trip_status"), visited=bool(ls.get("visited")),
                                 boarded=bool(ls.get("boarded")), days_ahead=int(st.get("absence_days_ahead") or 30),
                                 late_ok=bool(st.get("absence_late", True)))
    return win, why, ls


def legs_for(org_id: str, module: str, rider: dict, day: date) -> dict:
    """{session: {"route_id", "stop"}} — the trips this rider takes that day."""
    if module == rl.SCHOOL:
        change = rt.change_for(org_id, rider["id"], day.isoformat())
        return {l["session"] or "morning": l for l in rt.school_legs(org_id, rider, day, change)}
    return {"all": {"route_id": rider.get("route_id"), "stop": rider.get("drop_off_stop")}}


# ── giving notice ───────────────────────────────────────────────────────────
def create(user: dict, rider: dict, *, role: str, days: list, session: str, reason: str, note: Optional[str]) -> dict:
    """rider: the passengers row (child or the student). role: parent | guardian | student | office."""
    if not available():
        raise AbsenceError(503, "This is not set up yet (migration 068).", "not_ready")
    org_id = user["org_id"]
    module = rt.module(org_id)
    st = rt.settings(org_id)
    if not st.get("absences", True):
        raise AbsenceError(403, "Your organisation does not take these notices in the app. Please call the office.", "off")
    if reason not in rl.ABSENCE_REASONS:
        reason = "other"
    note = (note or "").strip()[: rl.NOTE_MAX] or None
    picked = sorted({d for d in days if isinstance(d, date)})
    if not picked or len(picked) > MAX_DAYS_PER_CALL:
        raise AbsenceError(422, "Choose between 1 and 31 days.", "days")
    sessions = rl.absence_sessions(module, None if session in ("both", "all", None) else session)
    saved, skipped = [], []
    t = today_local()
    for day in picked:
        legs = legs_for(org_id, module, rider, day)
        for s in sessions:
            leg = legs.get(s)
            if module == rl.SCHOOL and not leg:
                skipped.append({"date": day.isoformat(), "session": s, "why": "no_trip"})
                continue
            win, why, ls = window_for(org_id, module, s, day, leg, rider["id"])
            if win == "closed":
                skipped.append({"date": day.isoformat(), "session": s, "why": why, "message": rl.WINDOW_MESSAGES.get(why)})
                continue
            row = {"org_id": org_id, "student_id": rider["id"], "trip_date": day.isoformat(), "session": s,
                   "route_id": (leg or {}).get("route_id"), "stop_name": (leg or {}).get("stop"), "reason": reason, "note": note,
                   "reported_by": user["id"], "reporter_role": role, "reporter_name": user.get("name"), "late": win == "late"}
            try:
                r = supabase.table("rider_absences").insert(row).execute().data[0]
            except Exception:
                have = (supabase.table("rider_absences").select(COLS).eq("student_id", rider["id"]).eq("trip_date", day.isoformat())
                        .eq("session", s).eq("status", "active").limit(1).execute().data)
                if have:
                    saved.append(have[0])
                    continue
                raise AbsenceError(400, "The notice could not be saved. Please try again.", "save")
            saved.append(r)
            if day == t:
                _tell_staff("absence", org_id, module, r, rider, ls)
    forget(org_id)
    fresh = [r for r in saved if r.get("reported_by") == user["id"] and (rl.parse_dt(r.get("created_at")) or datetime.now(timezone.utc))
             >= datetime.now(timezone.utc) - timedelta(minutes=2)]
    if fresh:
        _tell_family("absence_recorded", org_id, module, rider, fresh, user)
        late = [r for r in fresh if r.get("late")]
        if late and module == rl.SCHOOL:
            _tell_office(org_id, rider, late[0])
    return {"saved": [public(r) for r in saved], "skipped": skipped}


def cancel(user: dict, rider: dict, absence_id: str, *, role: str) -> dict:
    rows = (supabase.table("rider_absences").select(COLS).eq("id", absence_id).eq("org_id", user["org_id"])
            .eq("student_id", rider["id"]).limit(1).execute().data)
    if not rows or rows[0].get("status") != "active":
        raise AbsenceError(404, "This notice was already taken back.", "gone")
    r = rows[0]
    org_id = user["org_id"]
    module = rt.module(org_id)
    day = date.fromisoformat(str(r["trip_date"])[:10])
    leg = {"route_id": r.get("route_id"), "stop": r.get("stop_name")}
    win, why, ls = window_for(org_id, module, r.get("session"), day, leg, rider["id"])
    if win == "closed" and why != "too_far":
        raise AbsenceError(409, rl.WINDOW_MESSAGES.get(why) or "It is too late to change this.", why or "closed")
    supabase.table("rider_absences").update({"status": "cancelled", "cancelled_at": datetime.now(timezone.utc).isoformat(),
                                             "cancelled_by": user["id"]}).eq("id", absence_id).execute()
    forget(org_id)
    if day == today_local():
        _tell_staff("absence_cancelled", org_id, module, r, rider, ls)
    _tell_family("absence_cancelled", org_id, module, rider, [r], user)
    return {"cancelled": True, "id": absence_id}


# ── telling people ──────────────────────────────────────────────────────────
def _staff_for(org_id: str, r: dict, ls: dict) -> Optional[str]:
    if ls.get("staff_id"):
        return ls["staff_id"]
    try:
        q = (supabase.table("assignments").select("driver_id, start_time").eq("org_id", org_id).eq("route_id", r.get("route_id"))
             .eq("trip_date", str(r["trip_date"])[:10]).execute().data) or []
    except Exception:
        q = []
    for a in q:
        if r.get("session") == "all" or rl.session_of(a.get("start_time")) == r.get("session"):
            return a.get("driver_id")
    return None


def _tell_staff(kind: str, org_id: str, module: str, r: dict, rider: dict, ls: dict) -> None:
    try:
        staff = _staff_for(org_id, r, ls)
        if not staff:
            return
        text = rl.staff_text(kind, module, {"name": rl.first_name(rider.get("name")), "stop": r.get("stop_name"),
                                            "session": r.get("session"), "reason": r.get("reason"), "late": bool(r.get("late")),
                                            "by": r.get("reporter_role")})
        import alert_delivery as ad
        ad.send_mobile(org_id, [staff], title_ar=text["title_ar"], body_ar=text["body_ar"], title_en=text["title_en"],
                       body_en=text["body_en"], kind="rider_absence", trip_id=ls.get("trip_id"),
                       dedup_key=f"absence:{kind}:{r['id']}", urgent=bool(r.get("late")),
                       data={"rider_kind": kind, "absence_id": r["id"], "trip_id": ls.get("trip_id") or ""})
    except Exception as exc:
        log.info("absence staff note failed: %s", str(exc)[:160])


def _tell_family(kind: str, org_id: str, module: str, rider: dict, rows: list, by: dict) -> None:
    """One confirmation per person who follows the rider (the parent and the
    guardians, or the student), naming the first day; repeats are dropped."""
    try:
        import rider_notify as rn
        if module == rl.SCHOOL:
            import rider_family as rf
            users = [u for u in [rider.get("parent_id"), *rf.guardians_of([rider["id"]]).get(rider["id"], [])] if u]
        else:
            users = [rider["id"]]
        first = min(rows, key=lambda x: (str(x["trip_date"]), x.get("session") or ""))
        day = date.fromisoformat(str(first["trip_date"])[:10])
        sess = {x.get("session") for x in rows if str(x["trip_date"]) == str(first["trip_date"])}
        session = (sess.pop() if len(sess) == 1 else "both") if module == rl.SCHOOL else "all"
        text = rl.text(kind, module, {"names": [rl.first_name(rider.get("name"))], "date": day, "today": today_local(),
                                      "session": session, "reason": first.get("reason"), "late": any(x.get("late") for x in rows)})
        more = len({str(x["trip_date"]) for x in rows}) - 1
        if more > 0:
            text["body_en"] += f" Also {more} more day{'s' if more > 1 else ''}."
            text["body_ar"] += f" وأيضًا {rl.ar_num(more)} {'يوم آخر' if more == 1 else 'أيام أخرى'}."
        rn.emit_direct(org_id, module, [{"user_id": u, "kind": kind, "text": text, "dedup_key": f"{kind}:{first['id']}:{u}",
                                         "student_id": rider["id"] if module == rl.SCHOOL else None, "route_id": first.get("route_id"),
                                         "data": {"absence_id": first["id"], "date": str(first["trip_date"])},
                                         "urgent": False} for u in sorted(set(users))])
    except Exception as exc:
        log.info("absence family note failed: %s", str(exc)[:160])


def _tell_office(org_id: str, rider: dict, r: dict) -> None:
    try:
        import notifications_logic as nl
        nl.create_notification(org_id, "manager", None, "rider_absence_late",
                               f"Late notice: {rider.get('name') or 'a student'} won't ride",
                               f"Reported after the bus set off ({rl.session_en(r.get('session'))}). Reason: {rl.reason_en(r.get('reason'))}."
                               + (f" Stop: {r.get('stop_name')}." if r.get("stop_name") else ""),
                               related_id=r["id"], dedup_key=f"absence_late:{r['id']}")
    except Exception as exc:
        log.info("absence office note failed: %s", str(exc)[:160])


# ── the trip side (arrival times, stop alerts, staff lists) ─────────────────
def _riders_on(org_id: str, module: str, route_id: str, date_iso: str) -> list:
    """[{id, name, stop}] expected on this route that day."""
    if module == rl.SCHOOL:
        from capacity_logic import effective_roster
        riding, _ = effective_roster(org_id, route_id, date_iso)
        return [{"id": s["id"], "name": s.get("name"), "stop": s.get("effective_stop")} for s in riding]
    rows = (supabase.table("passengers").select("id, drop_off_stop").eq("org_id", org_id).eq("route_id", route_id)
            .execute().data) or []
    return [{"id": r["id"], "name": None, "stop": r.get("drop_off_stop")} for r in rows]


def stop_counts(org_id: str, route_id: str, date_iso: str, session: Optional[str]) -> dict:
    """{stop name (lower): {"expected": n, "absent": m}} for the day and session."""
    def f():
        module = rt.module(org_id)
        riders = _riders_on(org_id, module, route_id, date_iso)
        absent = active_map(org_id, date_iso, [x["id"] for x in riders], session)
        out: dict = {}
        for x in riders:
            k = (x.get("stop") or "").strip().lower()
            if not k:
                continue
            c = out.setdefault(k, {"expected": 0, "absent": 0})
            c["expected"] += 1
            c["absent"] += 1 if x["id"] in absent else 0
        return out
    return rt._cached(f"stopnotes:{org_id}:{route_id}:{date_iso}:{session}", 30, f)


def skip_stops(trip: dict, stops: list) -> set:
    """Stop ids of this trip where every rider expected today said they won't
    ride. Empty when nobody did (or on any error): the trip runs as planned."""
    try:
        if not enabled() or not trip.get("route_id") or not stops:
            return set()
        org_id = trip["org_id"]
        day, session = _trip_day_session(trip)

        def f():
            counts = stop_counts(org_id, trip["route_id"], day, session)
            empty = {k for k, c in counts.items() if c["expected"] and c["absent"] >= c["expected"]}
            return {s["id"] for s in stops if (s.get("name") or "").strip().lower() in empty}
        return rt._cached(f"skip:{trip['id']}", 60, f)
    except Exception as exc:
        log.info("skip stops %s failed: %s", trip.get("id"), str(exc)[:120])
        return set()


def stop_notes(trip: dict, stops: list) -> list:
    """What the driver's / supervisor's stop list shows: per stop, how many
    expected riders said they won't ride, and whether the stop can be skipped."""
    if not enabled() or not trip.get("route_id"):
        return []
    day, session = _trip_day_session(trip)
    counts = stop_counts(trip["org_id"], trip["route_id"], day, session)
    out = []
    for s in stops:
        c = counts.get((s.get("name") or "").strip().lower())
        if not c or not c["absent"]:
            continue
        out.append({"stop_id": s["id"], "name": s.get("name"), "stop_order": s.get("stop_order"), "expected": c["expected"],
                    "not_riding": c["absent"], "skip": c["absent"] >= c["expected"]})
    return out


# ── the office (dashboard) ──────────────────────────────────────────────────
def admin_list(org_id: str, start: date, end: date, include_cancelled: bool = True) -> dict:
    if not available():
        return {"ready": False, "items": []}
    q = (supabase.table("rider_absences").select(COLS + ", cancelled_by").eq("org_id", org_id)
         .gte("trip_date", start.isoformat()).lte("trip_date", end.isoformat()))
    if not include_cancelled:
        q = q.eq("status", "active")
    rows = q.order("trip_date", desc=False).order("created_at", desc=False).limit(2000).execute().data or []
    sids = list({r["student_id"] for r in rows})
    rids = list({r["route_id"] for r in rows if r.get("route_id")})
    kids = {k["id"]: k for k in (supabase.table("passengers").select("id, name, grade, class_name").in_("id", sids).execute().data or [])} if sids else {}
    routes = {x["id"]: x for x in (supabase.table("routes").select("id, name, color").in_("id", rids).execute().data or [])} if rids else {}
    items = []
    for r in rows:
        k = kids.get(r["student_id"]) or {}
        ro = routes.get(r.get("route_id")) or {}
        items.append({**public(r), "student": k.get("name"), "grade": k.get("grade"), "class_name": k.get("class_name"),
                      "route_id": r.get("route_id"), "route": ro.get("name"), "route_color": ro.get("color"),
                      "reporter": r.get("reporter_name"), "cancelled_at": r.get("cancelled_at")})
    return {"ready": True, "items": items}
