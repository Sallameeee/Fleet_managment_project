"""EVENTS API (alerts Task 2) — the event model of event_engine.py for the
alerts page (and the premium alerts page of Task 5), the header pulse and a
later relative driver evaluation.

  GET   /events                  list: filter by severity, type, status, driver,
                                 vehicle, trip, route, Cairo date range, read;
                                 sort newest | oldest | severity | longest
  GET   /events/pulse            unread counts by severity + red events notified
                                 since `since` (the dashboard rings for these)
  GET   /events/{id}             one event in full: timeline (start, levels,
                                 escalations, peak, end), limit and its source,
                                 the raw alert rows it covers, and the driven
                                 track for drawing it on a map
  PATCH /events/{id}             {is_read}
  POST  /events/mark-all-read

Org-scoped and shared by both modules (the same code for School and
University). Reading needs manage_trips or view_tracking; marking read needs manage_trips.
"""

from __future__ import annotations

from datetime import date, datetime, time, timedelta, timezone
from typing import Optional

from fastapi import APIRouter, Depends, HTTPException, Query, status
from pydantic import BaseModel

import event_engine
from alert_text import type_label
from auth import require_any_permission, require_permission
from capacity_logic import LOCAL_TZ
from database import supabase

router = APIRouter(prefix="/events", tags=["events"])

# Reading the events: trip managers, and the tracking staff who read the same
# events on the School "Logs" page (now part of Alerts). Changing them
# (read marks) stays with manage_trips.
READ = require_any_permission("manage_trips", "view_tracking")

LIST_COLS = ("id, org_id, trip_id, driver_id, vehicle_id, route_id, assignment_id, type, kind, status, severity, "
             "started_at, ended_at, duration_s, last_seen_at, lat, lng, end_lat, end_lng, peak_value, peak_at, peak_lat, "
             "peak_lng, value_unit, limit_value, limit_source, metrics, levels, escalations, message_en, message_ar, "
             "is_read, notified_at, notify_sound, source, created_at, updated_at")
SORTS = ("newest", "oldest", "severity", "longest")
LIMIT_SOURCE = {"default": ("Default fleet maximum", "الحد الأقصى الافتراضي للأسطول"), "org": ("Fleet maximum", "الحد الأقصى للأسطول"),
                "vehicle": ("Limit for this bus", "حد هذه الحافلة"), "driver": ("Limit for this driver", "حد هذا السائق"),
                "rule": ("Fleet maximum", "الحد الأقصى للأسطول"), "road": ("Road speed limit", "حد سرعة الطريق"),
                "road_inferred": ("Legal limit for this road type", "الحد القانوني لهذا النوع من الطرق"),
                "zone": ("Limit set for this stretch", "الحد المحدد لهذا الجزء من الطريق"),
                "route": ("Limit for this route", "حد هذا المسار")}


class EventUpdate(BaseModel):
    is_read: bool


def _csv(v: Optional[str]) -> list:
    return [x.strip() for x in (v or "").split(",") if x.strip()]


def _day_bounds(d: date) -> tuple:
    start = datetime.combine(d, time.min, tzinfo=LOCAL_TZ)
    return start, start + timedelta(days=1)


def _base_query(org_id: str, *, severity=None, type_=None, status_=None, driver_id=None, vehicle_id=None, trip_id=None,
                route_id=None, date_from=None, date_to=None, is_read=None, cols: str = LIST_COLS):
    q = supabase.table(event_engine.TABLE).select(cols).eq("org_id", org_id)
    sev = [s for s in _csv(severity) if s in event_engine.LEVELS]
    if sev:
        q = q.in_("severity", sev)
    types = _csv(type_)
    if types:
        q = q.in_("type", types)
    if status_ in ("ongoing", "ended"):
        q = q.eq("status", status_)
    for col, v in (("driver_id", driver_id), ("vehicle_id", vehicle_id), ("trip_id", trip_id), ("route_id", route_id)):
        if v:
            q = q.eq(col, v)
    if date_from is not None:
        q = q.gte("started_at", _day_bounds(date_from)[0].isoformat())
    if date_to is not None:
        q = q.lt("started_at", _day_bounds(date_to)[1].isoformat())
    if is_read is not None:
        q = q.eq("is_read", is_read)
    return q


@router.get("")
def list_events(
    current_user: dict = Depends(READ),
    severity: Optional[str] = Query(None, description="green,yellow,red (comma-separated)"),
    type_: Optional[str] = Query(None, alias="type", description="event types (comma-separated)"),
    status_: Optional[str] = Query(None, alias="status", description="ongoing | ended"),
    driver_id: Optional[str] = None,
    vehicle_id: Optional[str] = None,
    trip_id: Optional[str] = None,
    route_id: Optional[str] = None,
    date_from: Optional[date] = Query(None, description="first Cairo day (YYYY-MM-DD)"),
    date_to: Optional[date] = Query(None, description="last Cairo day (YYYY-MM-DD)"),
    day: Optional[date] = Query(None, alias="date", description="one Cairo day (shortcut for from = to)"),
    is_read: Optional[bool] = None,
    sort: str = Query("newest", description="newest | oldest | severity | longest"),
    limit: int = Query(200, ge=1, le=1000),
    offset: int = Query(0, ge=0),
):
    org_id = current_user["org_id"]
    if day is not None:
        date_from = date_to = day
    if sort not in SORTS:
        raise HTTPException(status_code=status.HTTP_400_BAD_REQUEST, detail=f"sort must be one of {', '.join(SORTS)}.")
    filt = dict(severity=severity, type_=type_, status_=status_, driver_id=driver_id, vehicle_id=vehicle_id, trip_id=trip_id,
                route_id=route_id, date_from=date_from, date_to=date_to, is_read=is_read)
    if sort == "severity":
        # red first, then yellow, then green; newest first inside a level (exact paging over the three)
        rows: list = []
        want = offset + limit
        wanted = _csv(severity) or ["red", "yellow", "green"]
        for lv in ("red", "yellow", "green"):
            if lv not in wanted or len(rows) >= want:
                continue
            rows += (_base_query(org_id, **{**filt, "severity": lv}).order("started_at", desc=True)
                     .range(0, want - len(rows) - 1).execute().data or [])
        rows = rows[offset:offset + limit]
    else:
        q = _base_query(org_id, **filt)
        if sort == "longest":
            q = q.order("duration_s", desc=True).order("started_at", desc=True)
        else:
            q = q.order("started_at", desc=(sort == "newest"))
        rows = q.range(offset, offset + limit - 1).execute().data or []
    out = _enrich(rows)
    return {"count": len(out), "offset": offset, "limit": limit, "has_more": len(out) == limit, "events": out}


@router.get("/pulse")
def pulse(
    current_user: dict = Depends(READ),
    since: Optional[datetime] = Query(None, description="red events notified after this moment (ISO)"),
):
    """What the dashboard header needs every few seconds: unread counts per
    level and the red events that were notified since the last poll. `chime`
    says whether the dashboard should ring itself (False for School orgs whose
    manager bell already rings for the same event)."""
    org_id = current_user["org_id"]
    server_now = datetime.now(timezone.utc)  # taken FIRST: the next poll's `since` must not skip anything
    policy = event_engine.policy_enabled()
    rows = (supabase.table(event_engine.TABLE).select("id, severity, status").eq("org_id", org_id).eq("is_read", False)
            .limit(5000).execute().data or [])
    unread = {lv: sum(1 for r in rows if r.get("severity") == lv) for lv in event_engine.LEVELS}
    ongoing = (supabase.table(event_engine.TABLE).select("id, severity").eq("org_id", org_id).eq("status", "ongoing")
               .limit(1000).execute().data or [])
    latest: list = []
    if policy:
        q = (supabase.table(event_engine.TABLE).select("id, type, severity, status, message_en, message_ar, notified_at, notify_sound, started_at, trip_id")
             .eq("org_id", org_id).eq("severity", "red"))
        if since is not None:
            q = q.gt("notified_at", (since if since.tzinfo else since.replace(tzinfo=timezone.utc)).isoformat())
        else:
            q = q.gte("notified_at", (datetime.now(timezone.utc) - timedelta(minutes=10)).isoformat())
        got = q.order("notified_at", desc=True).limit(10).execute().data or []
        nos = {}
        tids = list({r["trip_id"] for r in got if r.get("trip_id")})
        if tids:
            nos = {t["id"]: t.get("trip_no") for t in supabase.table("trips").select("id, trip_no").in_("id", tids).execute().data or []}
        latest = [{**r, "type_label": type_label(r["type"]), "type_label_ar": type_label(r["type"], "ar"),
                   "sound": bool(r.get("notify_sound")),
                   "trip_code": f"TR-{nos[r['trip_id']]}" if nos.get(r.get("trip_id")) else None}
                  for r in got]
    return {
        "policy": policy,
        "chime": policy and not event_engine._has_bell(org_id),
        # Attention = yellow + red still unread (green is recorded only, never counted).
        "unread": unread["yellow"] + unread["red"] if policy else sum(unread.values()),
        "unread_red": unread["red"], "unread_yellow": unread["yellow"],
        "ongoing": len(ongoing), "ongoing_red": sum(1 for r in ongoing if r.get("severity") == "red"),
        "latest": latest,
        "server_now": server_now.isoformat(),
    }


@router.post("/mark-all-read")
def mark_all_read(current_user: dict = Depends(require_permission("manage_trips"))):
    res = (supabase.table(event_engine.TABLE).update({"is_read": True}).eq("org_id", current_user["org_id"])
           .eq("is_read", False).execute())
    return {"updated": len(res.data or [])}


@router.patch("/{event_id}")
def update_event(event_id: str, body: EventUpdate, current_user: dict = Depends(require_permission("manage_trips"))):
    res = (supabase.table(event_engine.TABLE).update({"is_read": body.is_read}).eq("id", event_id)
           .eq("org_id", current_user["org_id"]).execute())
    if not res.data:
        raise HTTPException(status_code=status.HTTP_404_NOT_FOUND, detail="No such event in your organization.")
    return {"id": event_id, "is_read": body.is_read}


@router.get("/{event_id}")
def event_detail(event_id: str, current_user: dict = Depends(READ),
                 with_track: bool = Query(True, description="include the driven track")):
    rows = (supabase.table(event_engine.TABLE).select("*").eq("id", event_id).eq("org_id", current_user["org_id"])
            .limit(1).execute().data)
    if not rows:
        raise HTTPException(status_code=status.HTTP_404_NOT_FOUND, detail="No such event in your organization.")
    ev = rows[0]
    out = _enrich([ev])[0]
    out["context"] = ev.get("context")
    out["timeline"] = _timeline(ev)
    src = ev.get("limit_source")
    if src:
        en, ar = LIMIT_SOURCE.get(src, (src, src))
        out["limit_source_label"], out["limit_source_label_ar"] = en, ar
    out["rules"] = event_engine._rules_for(ev["type"], event_engine.org_rules(ev["org_id"]))
    out["raw_alerts"] = _raw_alerts(ev)
    if with_track:
        start = event_engine._dt(ev["started_at"])
        end = event_engine._dt(ev.get("ended_at")) or (datetime.now(timezone.utc) if ev.get("status") == "ongoing" else start)
        tr = event_engine.track_snapshot(ev.get("trip_id"), start, end) if ev.get("trip_id") else None
        if not tr or not tr.get("pts"):
            tr = ev.get("track")  # the stored snapshot (kept even if the raw fixes are gone)
        out["track"] = tr
    return out


# The raw `alerts` log types an event can cover (connection lost + restored are one event).
RAW_TYPES = {"connection_lost": ["connection_lost", "connection_restored", "offline", "gps_lost"],
             "offline": ["offline"], "trip_not_started": ["trip_not_started"]}


def _raw_alerts(ev: dict) -> list:
    """The raw log rows this event stands for: the linked ids, plus (for live
    events) the trip's rows of the same kind inside the event's time span."""
    cols = "id, type, detail, occurred_at, lat, lng"
    ids = [i for i in (ev.get("alert_ids") or []) if i]
    rows = {}
    if ids:
        for r in supabase.table("alerts").select(cols).in_("id", ids).execute().data or []:
            rows[r["id"]] = r
    if ev.get("trip_id"):
        start = event_engine._dt(ev["started_at"]) - timedelta(seconds=40)
        end = (event_engine._dt(ev.get("ended_at")) or datetime.now(timezone.utc)) + timedelta(seconds=40)
        try:
            for r in (supabase.table("alerts").select(cols).eq("trip_id", ev["trip_id"])
                      .in_("type", RAW_TYPES.get(ev["type"], [ev["type"]]))
                      .gte("occurred_at", start.isoformat()).lte("occurred_at", end.isoformat()).execute().data or []):
                rows[r["id"]] = r
        except Exception:
            pass
    return sorted(rows.values(), key=lambda r: r.get("occurred_at") or "")


def _timeline(ev: dict) -> list:
    """Start, every level reached, escalations seen live, the peak, the end —
    in time order, each with its place when known."""
    items = [{"at": ev["started_at"], "kind": "start", "lat": ev.get("lat"), "lng": ev.get("lng")}]
    for lv, c in (ev.get("levels") or {}).items():
        items.append({"at": c.get("at"), "kind": "level", "level": lv, "by": c.get("by"), "value": c.get("value"),
                      "minutes": c.get("minutes"), "lat": c.get("lat"), "lng": c.get("lng")})
    for e in ev.get("escalations") or []:
        items.append({"at": e.get("at"), "kind": "escalation", "from": e.get("from"), "to": e.get("to"),
                      "seen_at": e.get("seen_at"), "text_en": e.get("text_en"), "text_ar": e.get("text_ar"),
                      "lat": e.get("lat"), "lng": e.get("lng")})
    if ev.get("peak_at"):
        items.append({"at": ev["peak_at"], "kind": "peak", "value": ev.get("peak_value"), "unit": ev.get("value_unit"),
                      "lat": ev.get("peak_lat"), "lng": ev.get("peak_lng")})
    if ev.get("notified_at"):
        items.append({"at": ev["notified_at"], "kind": "notified", "sound": bool(ev.get("notify_sound"))})
    if ev.get("status") == "ended" and ev.get("ended_at") and ev.get("kind") == "episode":
        items.append({"at": ev["ended_at"], "kind": "end", "lat": ev.get("end_lat"), "lng": ev.get("end_lng")})
    items = [i for i in items if i.get("at")]
    items.sort(key=lambda i: (event_engine._dt(i["at"]) or datetime.min.replace(tzinfo=timezone.utc)))
    return items


def _enrich(rows: list) -> list:
    if not rows:
        return []

    def names(table, col, ids, label):
        ids = [i for i in ids if i]
        if not ids:
            return {}
        try:
            return {r["id"]: r.get(label) for r in supabase.table(table).select(f"id, {label}").in_(col, ids).execute().data or []}
        except Exception:
            return {}

    drivers = names("profiles", "id", list({r.get("driver_id") for r in rows}), "name")
    vehicles = names("vehicles", "id", list({r.get("vehicle_id") for r in rows}), "bus_number")
    routes = names("routes", "id", list({r.get("route_id") for r in rows}), "name")
    trip_nos = names("trips", "id", list({r.get("trip_id") for r in rows}), "trip_no")
    out = []
    for r in rows:
        e = {k: v for k, v in r.items() if k != "track"}
        e.update({
            "type_label": type_label(r.get("type"), "en"), "type_label_ar": type_label(r.get("type"), "ar"),
            "driver_name": drivers.get(r.get("driver_id")), "vehicle_bus_number": vehicles.get(r.get("vehicle_id")),
            "route_name": routes.get(r.get("route_id")),
            "trip_no": trip_nos.get(r.get("trip_id")),
            "trip_code": f"TR-{trip_nos[r['trip_id']]}" if trip_nos.get(r.get("trip_id")) else None,
            "escalation_count": len(r.get("escalations") or []),
        })
        out.append(e)
    return out
