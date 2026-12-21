"""Riders app API — parents (School) and students (University).

  GET  /rider/config                 what this organisation lets riders see + the rider's own choices
  GET  /rider/school/home            SCHOOL: every child of the parent with their bus (state, ETA, map data)
  GET  /rider/university/home        UNIVERSITY: the student's own bus
  GET  /rider/buses                  other running buses the organisation lets this rider see
  GET  /rider/university/lines       UNIVERSITY: the lines and stops (to browse, and to choose when allowed)
  GET  /rider/university/lines/{id}  one line's road geometry
  PUT  /rider/university/stop        UNIVERSITY: choose my stop (and my line, when the organisation allows it)
  GET  /rider/prefs   PUT /rider/prefs      my language and notification choices
  GET  /rider/inbox   POST /rider/inbox/read  my notifications
  GET  /rider/admin/settings   PUT /rider/admin/settings   dashboard: the organisation's rider settings

Part 2:
  GET  /rider/absences   POST /rider/absences   POST /rider/absences/{id}/cancel   "won't ride"
  GET  /rider/history                         past trips (School: per child)
  GET  /rider/family  POST /rider/family/invite  .../invites/{id}/cancel  .../links/{id}/remove|leave|permissions
  POST /rider/family/accept                   accept an invitation while signed in
  POST /rider/invite/check   POST /rider/invite/accept   (no sign-in) a guardian accepts on the sign-in screen
  GET  /rider/admin/absences   GET /rider/admin/guardians   POST /rider/admin/guardians/{id}/remove

The two modules never share an endpoint that returns ride data: a parent
calling the University home gets 403 and the other way round. A rider passes
no organisation, route or person id — the server derives the scope from the
signed-in identity. Visibility and privacy are applied here, on the server.
"""
from __future__ import annotations

import threading
import time as _time
from datetime import date, datetime, timedelta
from typing import List, Optional

from fastapi import APIRouter, Depends, HTTPException, Query, Request, status
from pydantic import BaseModel, Field

import rider_absence as ra
import rider_family as rf
import rider_history as rh
import rider_logic as rl
import rider_runtime as rt
from auth import require_permission, require_role
from capacity_logic import LOCAL_TZ, require_school_org, require_university_org
from database import supabase

router = APIRouter(prefix="/rider", tags=["rider"])

RIDER = Depends(require_role("passenger"))


def _guard() -> None:
    if not rt.enabled():
        raise HTTPException(status_code=status.HTTP_404_NOT_FOUND, detail="The riders app is switched off.")


def _have(v: Optional[str]) -> set:
    return {x for x in (v or "").split(",") if x}


def _public_settings(st: dict) -> dict:
    return {"visibility": st["visibility"], "show_other_stops": st["show_other_stops"], "default_lang": st["default_lang"],
            "student_choice": st["student_choice"], "notify": st["notify"],
            "absences": bool(st.get("absences", True)), "absence_days_ahead": st.get("absence_days_ahead", 30),
            "sharing": bool(st.get("sharing")), "sharing_max": st.get("sharing_max", 0)}


def _features(org_id: str) -> dict:
    st = rt.settings(org_id)
    school = rt.module(org_id) == rl.SCHOOL
    return {"absences": ra.enabled() and bool(st.get("absences", True)), "history": True,
            "sharing": school and rf.available() and bool(st.get("sharing")), "two_trips": school}


# ── config ──────────────────────────────────────────────────────────────────
@router.get("/config")
def config(current_user: dict = RIDER):
    _guard()
    org_id = current_user["org_id"]
    o = rt.org(org_id)
    row = rt.prefs_row(current_user["id"])
    push = False
    try:
        import notify_channels as nch
        push = nch.channel("mobile_push").configured()
    except Exception:
        push = False
    return {"module": rt.module(org_id), "org": {"name": o.get("name"), "phone": o.get("phone")},
            "settings": _public_settings(rt.settings(org_id)), "lang": row.get("lang"),
            "prefs": rl.prefs_for(row.get("prefs")), "push_configured": push, "features": _features(org_id),
            "options": {"approach_minutes": list(rl.APPROACH_MINUTES), "approach_stops": list(rl.APPROACH_STOPS),
                        "absence_reasons": list(rl.ABSENCE_REASONS), "relations": list(rl.RELATIONS)}}


# ── SCHOOL: the parent's children ───────────────────────────────────────────
def _children(parent: dict) -> list:
    """The parent's own children, then the children shared with this account."""
    return rf.visible_children(parent)


def _changes_today(org_id: str, student_ids: list) -> dict:
    """{student_id: approved one-day change for today} — the child's EFFECTIVE bus."""
    if not student_ids:
        return {}
    today = datetime.now(LOCAL_TZ).date().isoformat()
    try:
        rows = (supabase.table("change_requests").select("student_id, requested_route_id, requested_stop")
                .eq("org_id", org_id).eq("request_date", today).eq("status", "approved")
                .in_("student_id", student_ids).execute().data) or []
    except Exception:
        rows = []
    return {r["student_id"]: r for r in rows}


_HERO = {"on_the_way": 0, "approaching": 0, "arriving": 0, "at_stop": 0, "delayed_start": 1, "scheduled": 2}


def _hero(rides: list) -> int:
    """Which of the day's trips the home screen leads with: the running one,
    else the next one still to come, else the day's last one."""
    best, key = 0, None
    for i, r in enumerate(rides):
        trip = r.get("trip") or {}
        if trip.get("status") == "active":
            k = (0, i)
        elif r.get("state") in _HERO and not trip.get("ended_at"):
            k = (1 + _HERO[r["state"]], i)
        elif not trip:
            k = (5, i)
        else:
            k = (8, -i)
        if key is None or k < key:
            best, key = i, k
    return best


def _compact(r: dict) -> dict:
    """One of the day's trips without the heavy map data."""
    route = dict(r.get("route") or {}) if r.get("route") else None
    if route:
        route.pop("geometry", None)
        route.pop("stops", None)
    return {k: v for k, v in {**r, "route": route}.items() if k not in ("contacts", "server_now", "notice")}


def _school_rides(parent: dict, have: set) -> list:
    org_id = parent["org_id"]
    kids = _children(parent)
    changes = _changes_today(org_id, [k["id"] for k in kids])
    pf = rt.prefs(parent["id"])
    today = datetime.now(LOCAL_TZ).date()
    upcoming = {}
    if ra.available():
        for a in ra.upcoming(org_id, [k["id"] for k in kids], days=40):
            upcoming.setdefault(a["student_id"], []).append(ra.public(a))
    out = []
    for k in kids:
        ch = changes.get(k["id"])
        subject = {"id": k["id"], "name": k.get("name"), "grade": k.get("grade"), "class_name": k.get("class_name"),
                   "access": k.get("access") or "parent",
                   "permissions": {x: v for x, v in (k.get("permissions") or {}).items() if x in ("absences", "requests", "share")}}
        legs = rt.school_legs(org_id, k, today, ch) or [{"session": None, "route_id": None, "stop": None, "changed": False}]
        multi = len(legs) > 1  # one trip a day: exactly as before (no session filter)
        rides = [rt.ride(org_id, subject, leg["route_id"], leg["stop"], changed_today=bool(leg.get("changed")), user_prefs=pf,
                         have=have, student_id=k["id"], session=leg["session"] if multi else None, absent_id=k["id"])
                 for leg in legs]
        if multi:
            # A run of one of the child's buses outside its planned trip (an extra
            # run, a demo run) is still the child's bus: show it, never hide it.
            seen = {(r.get("trip") or {}).get("id") for r in rides}
            for leg in legs:
                if not leg["route_id"]:
                    continue
                t = rt.route_live(org_id, leg["route_id"]).get("trip")
                if t and t.get("status") == "active" and t.get("id") not in seen:
                    seen.add(t.get("id"))
                    rides.append(rt.ride(org_id, subject, leg["route_id"], leg["stop"], changed_today=bool(leg.get("changed")),
                                         user_prefs=pf, have=have, student_id=k["id"], absent_id=k["id"]))
        h = _hero(rides)
        r = rides[h]
        r["notice"] = rt.notice(org_id, parent["id"], (r.get("route") or {}).get("id"))
        r["day"] = [_compact(x) for x in rides] if len(rides) > 1 else []
        r["day_index"] = h
        r["absences"] = upcoming.get(k["id"], [])[:12]
        out.append(r)
    return out


@router.get("/school/home")
def school_home(have: Optional[str] = Query(None, description="route versions the phone already holds, comma separated"),
                current_user: dict = RIDER):
    _guard()
    require_school_org(current_user["org_id"])
    rides = _school_rides(current_user, _have(have))
    return {"children": rides, "unread": rt.unread(current_user),
            "poll_s": min([r["poll_s"] for r in rides] or [rt.POLL_IDLE_S])}


# ── UNIVERSITY: the student ─────────────────────────────────────────────────
def _student(user: dict) -> Optional[dict]:
    rows = (supabase.table("passengers").select("id, name, route_id, drop_off_stop")
            .eq("id", user["id"]).eq("org_id", user["org_id"]).limit(1).execute().data)
    return rows[0] if rows else None


@router.get("/university/home")
def university_home(have: Optional[str] = Query(None), current_user: dict = RIDER):
    _guard()
    org_id = current_user["org_id"]
    require_university_org(org_id)
    s = _student(current_user)
    subject = {"id": current_user["id"], "name": (s or {}).get("name") or current_user.get("name")}
    r = rt.ride(org_id, subject, (s or {}).get("route_id"), (s or {}).get("drop_off_stop"),
                user_prefs=rt.prefs(current_user["id"]), have=_have(have), absent_id=current_user["id"] if s else None)
    r["notice"] = rt.notice(org_id, current_user["id"], (s or {}).get("route_id"))
    r["absences"] = [ra.public(a) for a in ra.upcoming(org_id, [current_user["id"]], days=40)][:12] if s else []
    return {"ride": r, "unread": rt.unread(current_user), "poll_s": r["poll_s"],
            "student_choice": rt.settings(org_id)["student_choice"]}


@router.get("/university/lines")
def university_lines(current_user: dict = RIDER):
    """The organisation's active lines with their stops. Shown to browse when
    the organisation lets students see every bus, and to choose from when it
    lets them pick their line."""
    _guard()
    org_id = current_user["org_id"]
    require_university_org(org_id)
    st = rt.settings(org_id)
    s = _student(current_user) or {}
    own_only = st["visibility"] == "own" and st["student_choice"] != "route_and_stop"
    q = supabase.table("routes").select("id, name, color, start_time, is_active").eq("org_id", org_id)
    if own_only:
        if not s.get("route_id"):
            return {"student_choice": st["student_choice"], "my_route_id": None, "my_stop": s.get("drop_off_stop"), "lines": []}
        q = q.eq("id", s["route_id"])
    routes = [r for r in (q.execute().data or []) if r.get("is_active", True)]
    ids = [r["id"] for r in routes]
    by_route: dict = {}
    if ids:
        for x in (supabase.table("route_stops").select("id, route_id, name, lat, lng, stop_order, arrival_time")
                  .in_("route_id", ids).order("stop_order", desc=False).execute().data or []):
            by_route.setdefault(x["route_id"], []).append(
                {"id": x["id"], "name": x.get("name"), "lat": x.get("lat"), "lng": x.get("lng"), "stop_order": x.get("stop_order"),
                 "time": (str(x.get("arrival_time") or "")[:5] or None)})
    lines = [{"id": r["id"], "name": r.get("name"), "color": r.get("color"), "start_time": (str(r.get("start_time") or "")[:5] or None),
              "mine": r["id"] == s.get("route_id"), "stops": by_route.get(r["id"], [])} for r in routes]
    lines.sort(key=lambda x: (not x["mine"], (x["name"] or "").lower()))
    return {"student_choice": st["student_choice"], "my_route_id": s.get("route_id"), "my_stop": s.get("drop_off_stop"), "lines": lines}


@router.get("/university/lines/{route_id}")
def university_line(route_id: str, current_user: dict = RIDER):
    _guard()
    org_id = current_user["org_id"]
    require_university_org(org_id)
    st = rt.settings(org_id)
    s = _student(current_user) or {}
    if st["visibility"] == "own" and st["student_choice"] != "route_and_stop" and route_id != s.get("route_id"):
        raise HTTPException(status_code=status.HTTP_403_FORBIDDEN, detail="This line is not yours.")
    static = rt.route_static(org_id, route_id)
    if not static:
        raise HTTPException(status_code=status.HTTP_404_NOT_FOUND, detail="Line not found.")
    return {"id": route_id, "name": static["route"].get("name"), "color": static["route"].get("color"),
            "version": static["version"], "geometry": static["route"].get("geometry")}


class StopIn(BaseModel):
    stop_id: str = Field(..., min_length=8, max_length=64)
    route_id: Optional[str] = Field(None, max_length=64)


@router.put("/university/stop")
def university_choose_stop(body: StopIn, current_user: dict = RIDER):
    """The student chooses where they board: a stop of their own line, or —
    when the organisation allows it — a stop of another line."""
    _guard()
    org_id = current_user["org_id"]
    require_university_org(org_id)
    st = rt.settings(org_id)
    choice = st["student_choice"]
    if choice == "none":
        raise HTTPException(status_code=status.HTTP_403_FORBIDDEN, detail="Your transport office sets your stop. Please contact them to change it.")
    s = _student(current_user)
    if not s:
        raise HTTPException(status_code=status.HTTP_404_NOT_FOUND, detail="Your rider record was not found.")
    route_id = body.route_id or s.get("route_id")
    if not route_id:
        raise HTTPException(status_code=status.HTTP_400_BAD_REQUEST, detail="Choose a line first.")
    if route_id != s.get("route_id") and choice != "route_and_stop":
        raise HTTPException(status_code=status.HTTP_403_FORBIDDEN, detail="Your transport office sets your line. You can choose your stop on it.")
    static = rt.route_static(org_id, route_id)
    if not static or static["route"].get("is_active") is False:
        raise HTTPException(status_code=status.HTTP_404_NOT_FOUND, detail="Line not found.")
    stop = next((x for x in static["stops"] if x["id"] == body.stop_id), None)
    if not stop:
        raise HTTPException(status_code=status.HTTP_400_BAD_REQUEST, detail="That stop is not on this line.")
    supabase.table("passengers").update({"route_id": route_id, "drop_off_stop": stop.get("name")}) \
        .eq("id", current_user["id"]).eq("org_id", org_id).execute()
    return {"route_id": route_id, "stop": {"id": stop["id"], "name": stop.get("name")}}


# ── other buses ─────────────────────────────────────────────────────────────
@router.get("/buses")
def buses(current_user: dict = RIDER):
    """Other running buses, as far as the organisation's visibility allows.
    'own' returns none. Each bus is anonymous: number, line name, position."""
    _guard()
    org_id = current_user["org_id"]
    st = rt.settings(org_id)
    if st["visibility"] == "own":
        return {"visibility": "own", "buses": []}
    own_routes: set = set()
    my_stops: list = []
    if rt.module(org_id) == rl.SCHOOL:
        kids = _children(current_user)
        changes = _changes_today(org_id, [k["id"] for k in kids])
        pairs = [((changes[k["id"]]["requested_route_id"], changes[k["id"]].get("requested_stop")) if k["id"] in changes
                  else (k.get("route_id"), k.get("drop_off_stop"))) for k in kids]
    else:
        s = _student(current_user) or {}
        pairs = [(s.get("route_id"), s.get("drop_off_stop"))]
    for route_id, stop_name in pairs:
        if not route_id:
            continue
        own_routes.add(route_id)
        static = rt.route_static(org_id, route_id)
        if static:
            my_stops.append(rt.find_stop(static["stops"], stop_name))
    return {"visibility": st["visibility"], "buses": rt.other_buses(org_id, own_routes, my_stops)}


# ── my preferences ──────────────────────────────────────────────────────────
class PrefsIn(BaseModel):
    lang: Optional[str] = None
    started: Optional[bool] = None
    approaching: Optional[bool] = None
    arrived: Optional[bool] = None
    late: Optional[bool] = None
    attendance: Optional[bool] = None
    approach_mode: Optional[str] = None
    approach_minutes: Optional[int] = None
    approach_stops: Optional[int] = None
    onboarded: Optional[bool] = None


@router.get("/prefs")
def get_prefs(current_user: dict = RIDER):
    _guard()
    row = rt.prefs_row(current_user["id"])
    return {"lang": row.get("lang"), **rl.prefs_for(row.get("prefs"))}


@router.put("/prefs")
def put_prefs(body: PrefsIn, current_user: dict = RIDER):
    _guard()
    if not rt.available():
        raise HTTPException(status_code=status.HTTP_503_SERVICE_UNAVAILABLE, detail="Preferences are not set up yet (migration 066).")
    data = body.model_dump(exclude_none=True)
    lang = data.pop("lang", None)
    if lang is not None and lang not in ("ar", "en"):
        raise HTTPException(status_code=status.HTTP_422_UNPROCESSABLE_ENTITY, detail="'lang' must be 'ar' or 'en'.")
    try:
        patch = rl.validate_prefs(data)
    except ValueError as e:
        raise HTTPException(status_code=status.HTTP_422_UNPROCESSABLE_ENTITY, detail=str(e))
    return rt.save_prefs(current_user["id"], current_user["org_id"], patch, lang)


# ── my notifications ────────────────────────────────────────────────────────
@router.get("/inbox")
def get_inbox(current_user: dict = RIDER):
    _guard()
    return rt.inbox(current_user)


@router.post("/inbox/read")
def read_inbox(current_user: dict = RIDER):
    _guard()
    rt.mark_read(current_user)
    return {"unread": 0}


# ── dashboard: the organisation's rider settings ────────────────────────────
ADMIN = Depends(require_permission("manage_settings"))


def _admin_view(org_id: str) -> dict:
    mod = rt.module(org_id)
    meta = {}
    if rt.available():
        try:
            rows = (supabase.table("rider_org_settings").select("updated_at, updated_by_name").eq("org_id", org_id)
                    .limit(1).execute().data)
            meta = rows[0] if rows else {}
        except Exception:
            meta = {}
    return {"module": mod, "settings": rt.settings(org_id), "defaults": rl.settings_for({}, mod),
            "options": {"visibility": list(rl.VISIBILITY), "default_lang": list(rl.LANGS),
                        "student_choice": list(rl.STUDENT_CHOICE) if mod == rl.UNIVERSITY else [],
                        "notify": [k for k in rl.NOTIFY_KINDS if not (k == "attendance" and mod != rl.SCHOOL)],
                        "nearby_km": rl.NEARBY_M / 1000.0,
                        "absence_days_ahead": list(rl.ABSENCE_DAYS),
                        "sharing_max": list(rl.SHARING_MAX) if mod == rl.SCHOOL else []},
            "part2_ready": ra.available() and rf.available(),
            "updated_at": meta.get("updated_at"), "updated_by_name": meta.get("updated_by_name"), "ready": rt.available()}


@router.get("/admin/settings")
def admin_get(current_user: dict = ADMIN):
    _guard()
    return _admin_view(current_user["org_id"])


@router.put("/admin/settings")
def admin_put(body: dict, current_user: dict = ADMIN):
    _guard()
    org_id = current_user["org_id"]
    if not rt.available():
        raise HTTPException(status_code=status.HTTP_503_SERVICE_UNAVAILABLE, detail="Rider settings are not set up yet (migration 066).")
    try:
        patch = rl.validate_settings(body, rt.module(org_id))
    except ValueError as e:
        raise HTTPException(status_code=status.HTTP_422_UNPROCESSABLE_ENTITY, detail=str(e))
    rt.save_settings(org_id, patch, current_user)
    return _admin_view(org_id)


# ═══ Part 2 ═════════════════════════════════════════════════════════════════
def _fail(e: Exception):
    if isinstance(e, (ra.AbsenceError, rf.FamilyError)):
        raise HTTPException(status_code=e.status, detail={"code": e.code, "message": e.message})
    raise e


def _rider_for(user: dict, student_id: Optional[str], perm: str) -> tuple:
    """(passengers row, role) — School: a child this account follows with the
    permission; University: the student themself."""
    org_id = user["org_id"]
    if rt.module(org_id) == rl.SCHOOL:
        if not student_id:
            raise HTTPException(status_code=status.HTTP_422_UNPROCESSABLE_ENTITY, detail="Choose a child.")
        c = rf.child_for(user, student_id)
        if not c:
            raise HTTPException(status_code=status.HTTP_404_NOT_FOUND, detail="That child is not linked to your account.")
        if perm and not (c.get("permissions") or {}).get(perm):
            raise HTTPException(status_code=status.HTTP_403_FORBIDDEN,
                                detail={"code": "permission", "message": "The child's parent has not allowed this for your account."})
        return c, ("parent" if c.get("access") == "parent" else "guardian")
    rows = _children_rows_self(user)
    if not rows:
        raise HTTPException(status_code=status.HTTP_404_NOT_FOUND, detail="Your rider record was not found.")
    return rows[0], "student"


def _children_rows_self(user: dict) -> list:
    return (supabase.table("passengers").select("id, name, route_id, drop_off_stop, parent_id")
            .eq("id", user["id"]).eq("org_id", user["org_id"]).limit(1).execute().data) or []


# ── "won't ride" ────────────────────────────────────────────────────────────
class AbsenceIn(BaseModel):
    student_id: Optional[str] = Field(None, max_length=64)
    dates: List[date] = Field(..., min_length=1, max_length=31)
    session: str = Field("both", pattern="^(morning|afternoon|both|all)$")
    reason: str = Field("other", max_length=20)
    note: Optional[str] = Field(None, max_length=400)


@router.get("/absences")
def absences(current_user: dict = RIDER):
    """Upcoming notices of the riders this account follows, each with whether
    it can still be taken back."""
    _guard()
    org_id = current_user["org_id"]
    mod = rt.module(org_id)
    if mod == rl.SCHOOL:
        kids = _children(current_user)
    else:
        kids = _children_rows_self(current_user)
    names = {k["id"]: k.get("name") for k in kids}
    items = []
    today = ra.today_local()
    for a in ra.upcoming(org_id, list(names), days=62):
        p = ra.public(a)
        day = date.fromisoformat(str(a["trip_date"])[:10])
        win = "open"
        if day == today:
            win, _, _ = ra.window_for(org_id, mod, a.get("session"), day, {"route_id": a.get("route_id"), "stop": a.get("stop_name")},
                                      a["student_id"])
        p["can_cancel"] = win != "closed"
        p["student_name"] = names.get(a["student_id"])
        items.append(p)
    return {"ready": ra.available(), "items": items, "reasons": list(rl.ABSENCE_REASONS),
            "days_ahead": rt.settings(org_id).get("absence_days_ahead", 30), "today": today.isoformat()}


@router.post("/absences")
def absence_create(body: AbsenceIn, current_user: dict = RIDER):
    _guard()
    rider, role = _rider_for(current_user, body.student_id, "absences")
    try:
        return ra.create(current_user, rider, role=role, days=body.dates, session=body.session, reason=body.reason, note=body.note)
    except Exception as e:
        _fail(e)


@router.post("/absences/{absence_id}/cancel")
def absence_cancel(absence_id: str, current_user: dict = RIDER):
    _guard()
    org_id = current_user["org_id"]
    row = (supabase.table("rider_absences").select("student_id").eq("id", absence_id).eq("org_id", org_id).limit(1).execute().data) \
        if ra.available() else None
    if not row:
        raise HTTPException(status_code=status.HTTP_404_NOT_FOUND, detail="Notice not found.")
    rider, role = _rider_for(current_user, row[0]["student_id"], "absences")
    try:
        return ra.cancel(current_user, rider, absence_id, role=role)
    except Exception as e:
        _fail(e)


# ── history ─────────────────────────────────────────────────────────────────
@router.get("/history")
def history(student_id: Optional[str] = Query(None), days: int = Query(30, ge=1, le=60), current_user: dict = RIDER):
    _guard()
    org_id = current_user["org_id"]
    rider, _ = _rider_for(current_user, student_id, "")
    return {"student_id": rider["id"], **rh.history(org_id, rt.module(org_id), rider, days)}


# ── family and sharing (School) ─────────────────────────────────────────────
class InviteIn(BaseModel):
    student_ids: List[str] = Field(default_factory=list, max_length=10)
    name: Optional[str] = Field(None, max_length=80)
    email: str = Field(..., min_length=5, max_length=160)
    relation: Optional[str] = Field(None, max_length=20)
    permissions: Optional[dict] = None


class CodeIn(BaseModel):
    code: str = Field(..., min_length=8, max_length=20)


class PermsIn(BaseModel):
    absences: Optional[bool] = None
    requests: Optional[bool] = None


@router.get("/family")
def family(current_user: dict = RIDER):
    _guard()
    require_school_org(current_user["org_id"])
    return rf.family(current_user)


@router.post("/family/invite")
def family_invite(body: InviteIn, current_user: dict = RIDER):
    _guard()
    require_school_org(current_user["org_id"])
    try:
        return rf.create_invite(current_user, body.student_ids, body.name, body.email, body.relation, body.permissions)
    except Exception as e:
        _fail(e)


@router.post("/family/invites/{invite_id}/cancel")
def family_invite_cancel(invite_id: str, current_user: dict = RIDER):
    _guard()
    try:
        rf.cancel_invite(current_user, invite_id)
        return {"cancelled": True}
    except Exception as e:
        _fail(e)


@router.post("/family/links/{link_id}/remove")
def family_remove(link_id: str, current_user: dict = RIDER):
    _guard()
    try:
        return rf.remove_link(current_user, link_id)
    except Exception as e:
        _fail(e)


@router.post("/family/links/{link_id}/leave")
def family_leave(link_id: str, current_user: dict = RIDER):
    _guard()
    try:
        return rf.leave(current_user, link_id)
    except Exception as e:
        _fail(e)


@router.post("/family/links/{link_id}/permissions")
def family_permissions(link_id: str, body: PermsIn, current_user: dict = RIDER):
    _guard()
    try:
        return rf.update_permissions(current_user, link_id, body.model_dump(exclude_none=True))
    except Exception as e:
        _fail(e)


@router.post("/family/accept")
def family_accept(body: CodeIn, current_user: dict = RIDER):
    _guard()
    require_school_org(current_user["org_id"])
    try:
        return rf.accept_signed_in(current_user, body.code)
    except Exception as e:
        _fail(e)


# ── accepting on the sign-in screen (no account yet) ────────────────────────
_tries: dict = {}
_tries_lock = threading.Lock()
TRIES_PER_10_MIN = 20


def _throttle(request: Request) -> None:
    """A few tries per phone per 10 minutes: codes cannot be guessed online."""
    ip = (request.headers.get("x-forwarded-for") or "").split(",")[0].strip() or (request.client.host if request.client else "?")
    now = _time.monotonic()
    with _tries_lock:
        if len(_tries) > 5000:
            _tries.clear()
        hits = [t for t in _tries.get(ip, []) if now - t < 600]
        if len(hits) >= TRIES_PER_10_MIN:
            raise HTTPException(status_code=status.HTTP_429_TOO_MANY_REQUESTS,
                                detail={"code": "slow_down", "message": "Too many tries. Please wait a few minutes."})
        hits.append(now)
        _tries[ip] = hits


class InviteCheckIn(BaseModel):
    code: str = Field(..., min_length=8, max_length=20)
    email: str = Field(..., min_length=5, max_length=160)


class InviteAcceptIn(InviteCheckIn):
    password: str = Field(..., min_length=8, max_length=128)
    name: Optional[str] = Field(None, max_length=80)


@router.post("/invite/check")
def invite_check(body: InviteCheckIn, request: Request):
    _guard()
    _throttle(request)
    try:
        return rf.check_invite(body.code, body.email)
    except Exception as e:
        _fail(e)


@router.post("/invite/accept")
def invite_accept(body: InviteAcceptIn, request: Request):
    """Creates the guardian's own account (or, for an existing rider account
    with that e-mail, checks its password), links it, and signs it in: the
    answer is the same as the normal rider sign-in."""
    _guard()
    _throttle(request)
    from routers.auth import PassengerLoginRequest, passenger_login
    try:
        email = rf.accept_new(body.code, body.email, body.password, body.name)
    except Exception as e:
        _fail(e)
    session = passenger_login(PassengerLoginRequest(email=email, password=body.password))
    user = session.get("user") or {}
    try:
        rf.link_after_login(body.code, email, user.get("id"), user.get("org_id"))
    except Exception as e:
        _fail(e)
    return session


# ── the office (dashboard) ──────────────────────────────────────────────────
VIEW = Depends(require_permission("manage_passengers"))


@router.get("/admin/absences")
def admin_absences(start: Optional[date] = Query(None, alias="from"), end: Optional[date] = Query(None, alias="to"),
                   current_user: dict = VIEW):
    _guard()
    today = datetime.now(LOCAL_TZ).date()
    start = start or today
    end = end or (start + timedelta(days=13))
    if (end - start).days > 92:
        end = start + timedelta(days=92)
    return {"from": start.isoformat(), "to": end.isoformat(), "module": rt.module(current_user["org_id"]),
            **ra.admin_list(current_user["org_id"], start, end)}


@router.get("/admin/guardians")
def admin_guardians(current_user: dict = VIEW):
    _guard()
    require_school_org(current_user["org_id"])
    return rf.admin_list(current_user["org_id"])


@router.post("/admin/guardians/{link_id}/remove")
def admin_guardian_remove(link_id: str, current_user: dict = VIEW):
    _guard()
    try:
        return rf.remove_link(current_user, link_id, admin=True)
    except Exception as e:
        _fail(e)
