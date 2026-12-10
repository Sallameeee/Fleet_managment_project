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

The two modules never share an endpoint that returns ride data: a parent
calling the University home gets 403 and the other way round. A rider passes
no organisation, route or person id — the server derives the scope from the
signed-in identity. Visibility and privacy are applied here, on the server.
"""
from __future__ import annotations

from datetime import datetime
from typing import Optional

from fastapi import APIRouter, Depends, HTTPException, Query, status
from pydantic import BaseModel, Field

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
            "student_choice": st["student_choice"], "notify": st["notify"]}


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
            "prefs": rl.prefs_for(row.get("prefs")), "push_configured": push,
            "options": {"approach_minutes": list(rl.APPROACH_MINUTES), "approach_stops": list(rl.APPROACH_STOPS)}}


# ── SCHOOL: the parent's children ───────────────────────────────────────────
def _children(parent: dict) -> list:
    rows = (supabase.table("passengers").select("id, name, grade, class_name, route_id, drop_off_stop")
            .eq("org_id", parent["org_id"]).eq("parent_id", parent["id"]).execute().data) or []
    rows.sort(key=lambda c: (c.get("name") or "").lower())
    return rows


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


def _school_rides(parent: dict, have: set) -> list:
    org_id = parent["org_id"]
    kids = _children(parent)
    changes = _changes_today(org_id, [k["id"] for k in kids])
    pf = rt.prefs(parent["id"])
    out = []
    for k in kids:
        ch = changes.get(k["id"])
        route_id = ch["requested_route_id"] if ch else k.get("route_id")
        stop = (ch.get("requested_stop") if ch else k.get("drop_off_stop")) or None
        subject = {"id": k["id"], "name": k.get("name"), "grade": k.get("grade"), "class_name": k.get("class_name")}
        r = rt.ride(org_id, subject, route_id, stop, changed_today=bool(ch), user_prefs=pf, have=have, student_id=k["id"])
        r["notice"] = rt.notice(org_id, parent["id"], route_id)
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
                user_prefs=rt.prefs(current_user["id"]), have=_have(have))
    r["notice"] = rt.notice(org_id, current_user["id"], (s or {}).get("route_id"))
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
                        "nearby_km": rl.NEARBY_M / 1000.0},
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
