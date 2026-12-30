"""TRANSPORT MODULE — what the driver's phone asks for and tells.

One `home` answer holds everything the app needs to work without internet:
today and tomorrow, every stop with its time, the changes to show, the running
trip, the office's phone. Every action carries its own id and the moment it was
pressed, so a phone that was offline can send them later, twice, in any order.
"""

from __future__ import annotations

from datetime import date, datetime, timedelta, timezone
from typing import Optional

from fastapi import HTTPException

import transport_core as tc
import transport_engine as eng
import transport_plan as tp
import transport_rules as rules
from database import supabase

PROBLEMS = {
    "sick": ("أنا مريض", "I am ill"),
    "cannot_come": ("لن أتمكن من الحضور", "I cannot come"),
    "late": ("سأتأخر", "I will be late"),
    "bus": ("عطل في الباص", "The bus has a fault"),
    "breakdown": ("الباص تعطّل في الطريق", "The bus broke down on the road"),
    "accident": ("وقع حادث", "There was an accident"),
    "other": ("مشكلة أخرى", "Another problem"),
}
BEFORE = ("sick", "cannot_come", "late", "bus", "other")
DURING = ("breakdown", "accident", "late", "other")


def _stops(route_ids: list) -> dict:
    out: dict = {}
    for part in tc.chunks([r for r in dict.fromkeys(route_ids) if r], 40):
        for s in tc.rows(supabase.table("route_stops").select("id, route_id, name, stop_order, lat, lng, arrival_time, dwell_minutes")
                         .in_("route_id", part).order("stop_order")):
            out.setdefault(s["route_id"], []).append(s)
    return out


def _days(now: Optional[datetime] = None) -> list:
    """Today and tomorrow; and yesterday while a night trip of it is still running."""
    t = tc.today()
    return [t - timedelta(days=1), t, t + timedelta(days=1)]


def _mine(org_id: str, driver_id: str, d: tp.Day) -> list:
    return sorted((r for r in d.rows.values() if (r.get("pub") or {}).get("driver_id") == driver_id and (r["pub"] or {}).get("status") == "planned"),
                  key=lambda r: r["pub"].get("depart_min", r["depart_min"]))


def _trip(refs: tc.Refs, day: date, r: dict, stops: dict, lang: str = "ar") -> dict:
    p = {**r, **{k: v for k, v in (r.get("pub") or {}).items() if v is not None}}
    line, client = refs.lines.get(r.get("line_id")) or {}, refs.clients.get(r.get("client_id")) or {}
    bus = refs.vehicles.get(p.get("vehicle_id")) or {}
    ss = stops.get(p.get("route_id")) or []
    t0 = tc.parse_time(str(ss[0]["arrival_time"])[:5]) if ss and ss[0].get("arrival_time") else None
    dep = p["depart_min"]
    rows = []
    for i, s in enumerate(ss):
        a = tc.parse_time(str(s.get("arrival_time") or "")[:5])
        rows.append({"id": s["id"], "order": i + 1, "name": s["name"], "lat": s["lat"], "lng": s["lng"], "dwell": s.get("dwell_minutes") or 0,
                     "at": tc.at(day, dep + ((a - t0) % 1440 if a is not None and t0 is not None else 0)).isoformat()})
    done = bool(r.get("ended_at") or r.get("outcome"))
    return {"id": r["id"], "assignment_id": r.get("assignment_id"), "date": day.isoformat(), "direction": r["direction"],
            "line": {"code": line.get("code"), "name": line.get("name") or refs.row_name(r)}, "client": client.get("name") or refs.row_for(r),
            "bus": {"id": bus.get("id"), "no": bus.get("no"), "plate": bus.get("plate"), "seats": bus.get("seats")} if bus else None,
            "depart_at": tc.at(day, dep).isoformat(), "arrive_at": tc.at(day, dep + r["duration_min"]).isoformat(), "route_id": p.get("route_id"),
            "stops": rows, "expected": r.get("expected"), "note": r.get("note"),
            "seen_at": r.get("seen_at"), "confirmed_at": r.get("confirmed_at"), "problem": r.get("problem") if (r.get("problem") or {}).get("driver_id") == p.get("driver_id") else None,
            "trip_id": r.get("trip_id"), "started_at": r.get("started_at"), "ended_at": r.get("ended_at"), "done": done, "outcome": r.get("outcome")}


def home(user: dict) -> dict:
    org_id, me = user["org_id"], user["id"]
    refs = tc.refs(org_id)
    now = tc.now_utc()
    days = _days()
    mine = []
    for day in days:
        d = tp.get_day(org_id, day)
        for r in _mine(org_id, me, d):
            if day == days[0] and (r.get("ended_at") or r.get("outcome") or tc.minute_of(day, now) > r["depart_min"] + r["duration_min"] + 90):
                continue
            mine.append((day, r))
    stops = _stops([(r.get("pub") or {}).get("route_id") or r.get("route_id") for _, r in mine])
    trips = [_trip(refs, day, r, stops) for day, r in mine]
    notes = tc.rows(supabase.table("tr_notices").select("*").eq("org_id", org_id).eq("driver_id", me).is_("seen_at", "null")
                    .gte("created_at", (now - timedelta(days=2)).isoformat()).order("created_at", desc=True).limit(20))
    active = tc.rows(supabase.table("trips").select("id, assignment_id, route_id, vehicle_id, status, started_at, tracking_source").eq("org_id", org_id)
                     .eq("driver_id", me).eq("status", "active").limit(1))
    org = tc.rows(supabase.table("organizations").select("name").eq("id", org_id).limit(1))
    cfg = tc.settings(org_id)
    d = refs.drivers.get(me) or {}
    later: dict = {}
    for n in notes:
        later.setdefault(n.get("plan_id") or n["id"], n)     # the newest word about each trip
    out_notes = []
    for n in later.values():
        w = (n.get("payload") or {}).get("was") or {}
        row = next((r for _, r in mine if r["id"] == n.get("plan_id")), None)
        if n["kind"] in ("assigned", "changed") and row is None:
            continue
        line = None
        src = row or tp.get_day(org_id, date.fromisoformat(n["plan_date"])).rows.get(n.get("plan_id")) if n.get("plan_date") else row
        if src:
            line = (refs.lines.get(src.get("line_id")) or {}).get("name") or refs.row_name(src)
        out_notes.append({"id": n["id"], "kind": n["kind"], "plan_id": n.get("plan_id"), "date": n.get("plan_date"), "line": line, "at": n["created_at"],
                          "was_depart_at": tc.at(date.fromisoformat(n["plan_date"]), w["depart_min"]).isoformat() if w.get("depart_min") is not None and n.get("plan_date") else None,
                          "was_bus": (refs.vehicles.get(w.get("vehicle_id")) or {}).get("no"), "stops": (n.get("payload") or {}).get("stops")})
    out = {"now": now.isoformat(), "today": days[1].isoformat(), "tomorrow": days[2].isoformat(), "company": (org[0] if org else {}).get("name"),
           "driver": {"id": me, "name": user.get("name"), "phone": d.get("phone")}, "trips": trips, "notices": out_notes,
           "active_trip": active[0] if active else None, "office_phone": cfg.get("office_phone"), "confirm_required": cfg.get("confirm_required", True),
           "published": {x.isoformat(): bool(tp.get_day(org_id, x).meta.get("published_at")) for x in days[1:]},
           "problems": {"before": [{"kind": k, "ar": PROBLEMS[k][0], "en": PROBLEMS[k][1]} for k in BEFORE],
                        "during": [{"kind": k, "ar": PROBLEMS[k][0], "en": PROBLEMS[k][1]} for k in DURING]}}
    supabase.table("tr_drivers").update({"app_seen_at": now.isoformat()}).eq("profile_id", me).execute()
    return out


def _moment(v: Optional[str]) -> datetime:
    now = tc.now_utc()
    try:
        t = datetime.fromisoformat(str(v).replace("Z", "+00:00")) if v else now
        t = t if t.tzinfo else t.replace(tzinfo=timezone.utc)
    except ValueError:
        t = now
    return now if t > now or t < now - timedelta(days=3) else t


def act(user: dict, actions: list) -> dict:
    """[{key, kind: seen|confirmed|problem|resolved|notices|position, ids, at, problem, note, lat, lng}] — any order, any number of times."""
    org_id, me = user["org_id"], user["id"]
    done = []
    for a in sorted(actions[:60], key=lambda a: str(a.get("at") or "")):
        at, kind, ids = _moment(a.get("at")), a.get("kind"), [str(i) for i in a.get("ids") or []][:60]
        if a.get("lat") is not None and a.get("lng") is not None:
            eng.driver_seen(me, float(a["lat"]), float(a["lng"]), at)
        try:
            if kind in ("seen", "confirmed"):
                tp.answer(org_id, me, kind, ids, at)
            elif kind == "problem":
                tc.need(a.get("problem") in PROBLEMS, 400, "Unknown problem.")
                tp.answer(org_id, me, "problem", ids, at, {"kind": a["problem"], "note": tc.clean(a.get("note") or "")[:300] or None, "key": a.get("key")})
            elif kind == "resolved":
                _resolved(org_id, me, ids, at)
            elif kind == "notices":
                if ids:
                    supabase.table("tr_notices").update({"seen_at": at.isoformat()}).eq("org_id", org_id).eq("driver_id", me).in_("id", ids).execute()
            done.append(a.get("key"))
        except Exception as exc:
            if getattr(exc, "status_code", 500) < 500:
                done.append(a.get("key"))                    # a wrong action never blocks the queue behind it
            else:
                raise
    return {"done": done}


def _resolved(org_id: str, me: str, ids: list, at: datetime) -> None:
    for r in tc.rows(supabase.table("tr_trips").select("id, plan_date, problem").eq("org_id", org_id).eq("driver_id", me).in_("id", ids)):
        p = r.get("problem") or {}
        if p and not p.get("resolved_at"):
            tp.set_fields(org_id, date.fromisoformat(r["plan_date"]), [{"id": r["id"], "set": {"problem": {**p, "resolved_at": at.isoformat(), "resolved_by": "driver"}}}],
                          who={"id": me, "name": None}, source="driver", log_it=True, note="resolved")


def start(user: dict, plan_id: str, at: Optional[str] = None) -> dict:
    """The driver pressed Start. Pressed twice, or after the bus's device already opened the trip: the same trip comes back."""
    org_id, me = user["org_id"], user["id"]
    got = tc.rows(supabase.table("tr_trips").select("id, plan_date").eq("org_id", org_id).eq("id", plan_id).limit(1))
    tc.need(got, 404, "This trip is not in your plan.")
    day = date.fromisoformat(got[0]["plan_date"])
    d = tp.get_day(org_id, day)
    r = d.rows.get(plan_id) or {}
    pub = r.get("pub") or {}
    if pub.get("driver_id") != me or r.get("driver_id") != me or r.get("status") != "planned":
        raise tc.bad("تغيّر هذا التكليف. راجع جدولك الآن.", "This assignment changed. Check your plan.", 409)
    if r.get("trip_id"):
        t = tc.rows(supabase.table("trips").select("*").eq("id", r["trip_id"]).limit(1))
        if t:
            if not (r.get("facts") or {}).get("started_by"):
                tp.set_fields(org_id, day, [{"id": r["id"], "set": {"facts": {**(r.get("facts") or {}), "driver_start": _moment(at).isoformat()}}}])
            elif at and t[0]["status"] == "active":
                eng.began_earlier(t[0], _moment(at))         # pressed offline: the points came first, the press itself only now
            return t[0]
    when = _moment(at)
    if tc.minute_of(day, when) < r["depart_min"] - 90:
        raise tc.bad("ما زال الوقت مبكرًا لبدء هذه الرحلة.", "It is too early to start this trip.", 409)
    lv = eng.start(org_id, day, r, when, source="phone", by="driver")
    if lv is None:
        raise tc.bad("لديك رحلة أخرى جارية. أنهِها أولًا.", "You have another trip running. End it first.", 409)
    return lv.trip


def open_late(user: dict, plan_id: str, at: Optional[datetime] = None) -> bool:
    """Points (or an End) of a trip the server never heard start: the phone had no connection when the driver pressed Start."""
    try:
        start(user, str(plan_id), at.isoformat() if at else None)
        return True
    except HTTPException:
        return False


def start_assignment(user: dict, assignment: dict, vehicle_id: Optional[str] = None) -> dict:
    got = tc.rows(supabase.table("tr_trips").select("id").eq("org_id", user["org_id"]).eq("assignment_id", assignment["id"]).limit(1))
    tc.need(got, 404, "This trip is not in your plan.")
    return start(user, got[0]["id"])


def end(user: dict, trip_id: str, at: Optional[str] = None) -> dict:
    t = tc.rows(supabase.table("trips").select("*").eq("org_id", user["org_id"]).eq("id", trip_id).eq("driver_id", user["id"]).limit(1))
    tc.need(t, 404, "Trip not found.")
    return eng.end_from_app(t[0], _moment(at)) if t[0]["status"] == "active" else t[0]
