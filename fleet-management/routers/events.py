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

Task 5 (closing the loop; flag ALERT_ACTIONS, on by default):
  POST  /events/{id}/resolve       handled | false_alarm | test | reopen, + note
  POST  /events/bulk               the same (and read) for many alerts at once
  POST  /events/{id}/note          a note on the alert (who, when)
  POST  /events/{id}/feedback      "this kind of alert isn't useful"
  POST  /events/{id}/called        the admin called the driver (logged)
  POST  /events/{id}/notify-riders a delay notice to the riders (School: the
                                   parents' notifications; University: the
                                   riders' app) — two separate channels
  GET   /events/{id}/context       the trip at that moment, the driver's
                                   history, the place's history, actions
  GET   /events/digest             a day / a week in a few numbers
  GET   /events/tuning             quieter rules suggested from feedback
  POST  /events/tuning/apply       apply one suggestion to the org's rules
  GET   /events/export             CSV / Excel with the current filters

Org-scoped and shared by both modules (the same code for School and
University). Reading needs manage_trips or view_tracking; marking read needs manage_trips.
"""

from __future__ import annotations

import csv
import io
import logging
import os
import threading
from datetime import date, datetime, time, timedelta, timezone
from typing import List, Optional

from fastapi import APIRouter, Depends, HTTPException, Query, Response, status
from pydantic import BaseModel, Field

import alert_insights as ai
import event_engine
from alert_text import type_label
from auth import require_any_permission, require_permission
from capacity_logic import LOCAL_TZ
from database import supabase

router = APIRouter(prefix="/events", tags=["events"])
log = logging.getLogger("events")


def actions_enabled() -> bool:
    return os.getenv("ALERT_ACTIONS", "1").strip().lower() not in ("0", "false", "off", "no")


def _actions_guard() -> None:
    if not actions_enabled():
        raise HTTPException(status_code=status.HTTP_404_NOT_FOUND, detail="Alert actions are switched off.")

# Reading the events: trip managers, and the tracking staff who read the same
# events on the School "Logs" page (now part of Alerts). Changing them
# (read marks) stays with manage_trips.
READ = require_any_permission("manage_trips", "view_tracking")

LIST_COLS = ("id, org_id, trip_id, driver_id, vehicle_id, route_id, assignment_id, type, kind, status, severity, "
             "started_at, ended_at, duration_s, last_seen_at, lat, lng, end_lat, end_lng, peak_value, peak_at, peak_lat, "
             "peak_lng, value_unit, limit_value, limit_source, metrics, levels, escalations, message_en, message_ar, "
             "is_read, notified_at, notify_sound, source, created_at, updated_at, resolution, resolved_at, resolved_by, "
             "resolved_by_name, resolution_note")
LIST_COLS_OLD = LIST_COLS.split(", resolution,")[0]  # before migration 063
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


RESOLUTIONS = ("open", "closed", "handled", "false_alarm", "test", "dismissed")


def _base_query(org_id: str, *, severity=None, type_=None, status_=None, driver_id=None, vehicle_id=None, trip_id=None,
                route_id=None, date_from=None, date_to=None, is_read=None, resolution=None, updated_since=None,
                cols: str = LIST_COLS):
    q = supabase.table(event_engine.TABLE).select(cols).eq("org_id", org_id)
    if resolution == "open":
        q = q.is_("resolution", "null")
    elif resolution == "closed":
        q = q.not_.is_("resolution", "null")
    elif resolution in ("handled", "false_alarm", "test"):
        q = q.eq("resolution", resolution)
    elif resolution == "dismissed":  # false alarms and tests together
        q = q.in_("resolution", ["false_alarm", "test"])
    if updated_since is not None:
        q = q.gt("updated_at", (updated_since if updated_since.tzinfo else updated_since.replace(tzinfo=timezone.utc)).isoformat())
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
    resolution: Optional[str] = Query(None, description="open | closed | handled | false_alarm | test"),
    q: Optional[str] = Query(None, description="a trip number (TR-1042 / 1042)"),
    updated_since: Optional[datetime] = Query(None, description="only alerts changed after this moment (live refresh)"),
    sort: str = Query("newest", description="newest | oldest | severity | longest"),
    limit: int = Query(200, ge=1, le=1000),
    offset: int = Query(0, ge=0),
):
    org_id = current_user["org_id"]
    if day is not None:
        date_from = date_to = day
    if sort not in SORTS:
        raise HTTPException(status_code=status.HTTP_400_BAD_REQUEST, detail=f"sort must be one of {', '.join(SORTS)}.")
    filt = _filters(org_id, severity=severity, type_=type_, status_=status_, driver_id=driver_id, vehicle_id=vehicle_id,
                    trip_id=trip_id, route_id=route_id, date_from=date_from, date_to=date_to, is_read=is_read,
                    resolution=resolution, q=q, updated_since=updated_since)
    if filt is None:
        return {"count": 0, "offset": offset, "limit": limit, "has_more": False, "events": []}
    rows = _list_rows(org_id, filt, sort=sort, limit=limit, offset=offset, severity=severity)
    out = _enrich(rows)
    return {"count": len(out), "offset": offset, "limit": limit, "has_more": len(out) == limit, "events": out}


def _filters(org_id: str, *, q: Optional[str] = None, resolution: Optional[str] = None, **kw) -> Optional[dict]:
    """The list filters; a trip number in `q` becomes the trip (None = no such trip)."""
    if resolution and resolution not in RESOLUTIONS:
        raise HTTPException(status_code=status.HTTP_400_BAD_REQUEST, detail=f"resolution must be one of {', '.join(RESOLUTIONS)}.")
    filt = dict(kw, resolution=resolution)
    if q and q.strip():
        import re
        m = re.search(r"(\d{3,})", q)
        if not m:
            return None
        t = (supabase.table("trips").select("id").eq("org_id", org_id).eq("trip_no", int(m.group(1))).limit(1).execute().data or [])
        if not t:
            return None
        filt["trip_id"] = t[0]["id"]
    return filt


def _list_rows(org_id: str, filt: dict, *, sort: str, limit: int, offset: int, severity: Optional[str]) -> list:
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
    return rows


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


# ── Task 5: close the loop ──────────────────────────────────────────────────
ACT = require_permission("manage_trips")
RESOLVE = ("handled", "false_alarm", "test", "reopen")
DELAY_TYPES = ("running_late", "trip_not_started")


class ResolveIn(BaseModel):
    resolution: str = Field(..., description="handled | false_alarm | test | reopen")
    note: Optional[str] = Field(None, max_length=1000)


class BulkIn(BaseModel):
    ids: List[str] = Field(..., min_length=1, max_length=500)
    action: str = Field(..., description="read | handled | false_alarm | test | reopen")
    note: Optional[str] = Field(None, max_length=1000)


class NoteIn(BaseModel):
    note: str = Field(..., min_length=1, max_length=1000)


class FeedbackIn(BaseModel):
    useful: bool = False
    note: Optional[str] = Field(None, max_length=500)


class CalledIn(BaseModel):
    who: str = Field("driver", description="driver | bus_driver")


class NotifyIn(BaseModel):
    message_en: Optional[str] = Field(None, max_length=400)
    message_ar: Optional[str] = Field(None, max_length=400)
    again: bool = False


class TuneIn(BaseModel):
    type: str
    severity: str = "yellow"


def _actor(user: dict) -> dict:
    return {"actor_id": user.get("id"), "actor_name": user.get("name") or user.get("username") or user.get("email")}


def _log_action(org_id: str, ev: dict, kind: str, user: dict, note: Optional[str] = None, meta: Optional[dict] = None) -> dict:
    row = {"org_id": org_id, "event_id": ev["id"], "kind": kind, "note": (note or "").strip() or None, **_actor(user),
           "meta": {"type": ev.get("type"), "severity": ev.get("severity"), **(meta or {})}}
    try:
        res = supabase.table("alert_event_actions").insert(row).execute().data
        return res[0] if res else row
    except Exception as exc:
        log.warning("alert action %s failed: %s", kind, str(exc)[:160])
        return row


def _load(org_id: str, event_id: str, cols: str = LIST_COLS) -> dict:
    rows = (supabase.table(event_engine.TABLE).select(cols).eq("id", event_id).eq("org_id", org_id).limit(1).execute().data)
    if not rows:
        raise HTTPException(status_code=status.HTTP_404_NOT_FOUND, detail="No such event in your organization.")
    return rows[0]


def _rescore(trips: set, org_id: str) -> None:
    """A false alarm / test changes the driver's evaluation: measure the trips
    again and refresh the org's scores (background, never blocks the admin)."""
    if not trips:
        return

    def run():
        try:
            import driver_scoring_runtime as dsr
            for tid in trips:
                try:
                    dsr.measure_trip(tid)
                except Exception as exc:
                    log.warning("rescore %s failed: %s", tid, str(exc)[:160])
            dsr.recompute_org(org_id)
        except Exception as exc:
            log.warning("rescore org %s failed: %s", org_id, str(exc)[:160])
    threading.Thread(target=run, name="alert-rescore", daemon=True).start()


def _resolve(org_id: str, ev: dict, resolution: str, user: dict, note: Optional[str]) -> dict:
    now = datetime.now(timezone.utc).isoformat()
    if resolution == "reopen":
        fields = {"resolution": None, "resolved_at": None, "resolved_by": None, "resolved_by_name": None, "resolution_note": None}
    else:
        a = _actor(user)
        fields = {"resolution": resolution, "resolved_at": now, "resolved_by": a["actor_id"], "resolved_by_name": a["actor_name"],
                  "resolution_note": (note or "").strip() or None, "is_read": True}
    supabase.table(event_engine.TABLE).update(fields).eq("id", ev["id"]).eq("org_id", org_id).execute()
    _log_action(org_id, ev, "reopened" if resolution == "reopen" else resolution, user, note,
                {"was": ev.get("resolution")})
    if resolution != "reopen":  # handled = acknowledged: no email safety net, no escalation
        try:
            import alert_delivery as ad
            ad.ack(org_id, ev["id"], user=user, via="resolved")
        except Exception:
            pass
    return fields


@router.post("/{event_id}/resolve")
def resolve_event(event_id: str, body: ResolveIn, current_user: dict = Depends(ACT)):
    """Close the loop: handled (with a short note), a false alarm, a test — or
    reopen. Who and when are kept. False alarms and tests leave the driver's
    evaluation and the reports."""
    _actions_guard()
    if body.resolution not in RESOLVE:
        raise HTTPException(status_code=status.HTTP_400_BAD_REQUEST, detail=f"resolution must be one of {', '.join(RESOLVE)}.")
    org_id = current_user["org_id"]
    ev = _load(org_id, event_id)
    fields = _resolve(org_id, ev, body.resolution, current_user, body.note)
    if ev.get("trip_id") and ({body.resolution, ev.get("resolution")} & set(ai.EXCLUDED)):
        _rescore({ev["trip_id"]}, org_id)
    return {"id": event_id, **fields}


@router.post("/bulk")
def bulk_events(body: BulkIn, current_user: dict = Depends(ACT)):
    _actions_guard()
    org_id = current_user["org_id"]
    if body.action not in RESOLVE + ("read",):
        raise HTTPException(status_code=status.HTTP_400_BAD_REQUEST, detail="Unknown action.")
    rows = []
    ids = list(dict.fromkeys(body.ids))
    for i in range(0, len(ids), 100):
        rows += (supabase.table(event_engine.TABLE).select(LIST_COLS).eq("org_id", org_id).in_("id", ids[i:i + 100])
                 .execute().data or [])
    if body.action == "read":
        for i in range(0, len(ids), 100):
            supabase.table(event_engine.TABLE).update({"is_read": True}).eq("org_id", org_id).in_("id", ids[i:i + 100]).execute()
        return {"updated": len(rows)}
    trips = set()
    for ev in rows:
        _resolve(org_id, ev, body.action, current_user, body.note)
        if ev.get("trip_id") and ({body.action, ev.get("resolution")} & set(ai.EXCLUDED)):
            trips.add(ev["trip_id"])
    _rescore(trips, org_id)
    return {"updated": len(rows)}


@router.post("/{event_id}/note")
def note_event(event_id: str, body: NoteIn, current_user: dict = Depends(ACT)):
    _actions_guard()
    org_id = current_user["org_id"]
    ev = _load(org_id, event_id)
    return _log_action(org_id, ev, "note", current_user, body.note)


@router.post("/{event_id}/feedback")
def feedback_event(event_id: str, body: FeedbackIn, current_user: dict = Depends(ACT)):
    """'This kind of alert isn't useful' — counted per kind and level; enough of
    them (with false alarms) suggests a quieter rule (GET /events/tuning)."""
    _actions_guard()
    org_id = current_user["org_id"]
    ev = _load(org_id, event_id)
    row = _log_action(org_id, ev, "useful" if body.useful else "not_useful", current_user, body.note)
    sugg = [t for t in ai.tuning(org_id) if t["type"] == ev.get("type") and t["severity"] == ev.get("severity")]
    return {"action": row, "suggestion": sugg[0] if sugg else None}


@router.post("/{event_id}/called")
def called_event(event_id: str, body: CalledIn, current_user: dict = Depends(ACT)):
    _actions_guard()
    org_id = current_user["org_id"]
    ev = _load(org_id, event_id)
    return _log_action(org_id, ev, "called_driver", current_user, None, {"who": body.who})


def _delay_minutes(ev: dict) -> Optional[int]:
    if ev.get("type") == "running_late" and ev.get("peak_value") is not None:
        return int(round(float(ev["peak_value"])))
    m = ev.get("metrics") or {}
    if ev.get("type") == "trip_not_started" and m.get("late_s") is not None:
        return int(round(float(m["late_s"]) / 60.0))
    if ev.get("duration_s"):
        return int(round(float(ev["duration_s"]) / 60.0))
    return None


def _notice_text(ev: dict, route: Optional[str], bus: Optional[str]) -> tuple[str, str]:
    from alert_text import ar_num
    n = _delay_minutes(ev)
    r_en = f" on route {route}" if route else ""
    r_ar = f" على المسار {route}" if route else ""
    if n and n > 0:
        return (f"Your bus{r_en} is running about {n} min late. Sorry for the wait — you can follow it live in the app.",
                f"حافلتك{r_ar} متأخرة نحو {ar_num(n)} دقيقة. نعتذر عن الانتظار، ويمكنك متابعتها مباشرة في التطبيق.")
    return (f"Your bus{r_en} is running late. Sorry for the wait — you can follow it live in the app.",
            f"حافلتك{r_ar} متأخرة. نعتذر عن الانتظار، ويمكنك متابعتها مباشرة في التطبيق.")


@router.post("/{event_id}/notify-riders")
def notify_riders(event_id: str, body: NotifyIn, current_user: dict = Depends(ACT)):
    """Tell the riders about a delay. School: each parent whose child rides the
    route today gets the existing notification. University: the riders of the
    route see the notice in their app (rider_notices). Two separate channels;
    nothing crosses between the modules."""
    _actions_guard()
    org_id = current_user["org_id"]
    ev = _load(org_id, event_id)
    if ev.get("type") not in DELAY_TYPES:
        raise HTTPException(status_code=status.HTTP_400_BAD_REQUEST, detail="Riders can be told about a delay only.")
    if not ev.get("route_id"):
        raise HTTPException(status_code=status.HTTP_400_BAD_REQUEST, detail="This alert has no route, so no riders to tell.")
    done = [a for a in ai.actions(event_id) if a.get("kind") == "riders_notified"]
    if done and not body.again:
        raise HTTPException(status_code=status.HTTP_409_CONFLICT, detail="The riders were already told about this delay.")
    route = (supabase.table("routes").select("name").eq("id", ev["route_id"]).limit(1).execute().data or [{}])[0].get("name")
    bus = None
    if ev.get("vehicle_id"):
        bus = (supabase.table("vehicles").select("bus_number").eq("id", ev["vehicle_id"]).limit(1).execute().data or [{}])[0].get("bus_number")
    d_en, d_ar = _notice_text(ev, route, bus)
    en = (body.message_en or "").strip() or d_en
    ar = (body.message_ar or "").strip() or d_ar
    from capacity_logic import org_module
    module = org_module(org_id)
    recipients = 0
    if module == "school":
        import notifications_logic as nl
        today = datetime.now(LOCAL_TZ).date().isoformat()
        parents = sorted({s["parent_id"] for s in nl._effective_students_on_route(org_id, ev["route_id"], today)})
        stamp = len(done)
        for pid in parents:
            nl.create_notification(org_id, "parent", pid, "bus_delay", "Bus running late — الحافلة متأخرة", f"{en}\n{ar}",
                                   related_id=ev.get("trip_id"), dedup_key=f"delay:{event_id}:{stamp}:{pid}")
        recipients = len(parents)
        channel = "parents"
    else:
        a = _actor(current_user)
        supabase.table("rider_notices").insert({
            "org_id": org_id, "route_id": ev["route_id"], "trip_id": ev.get("trip_id"), "event_id": event_id,
            "message_en": en, "message_ar": ar, "created_by": a["actor_id"], "created_by_name": a["actor_name"],
            "expires_at": (datetime.now(timezone.utc) + timedelta(hours=2)).isoformat()}).execute()
        recipients = len(supabase.table("passengers").select("id").eq("org_id", org_id).eq("route_id", ev["route_id"])
                         .execute().data or [])
        channel = "riders_app"
    try:  # Riders app: the same message in each rider's inbox (+ push when configured)
        import rider_notify
        rider_notify.office_notice(org_id, ev["route_id"], ev.get("trip_id"), event_id, len(done), en, ar)
    except Exception:
        pass
    act = _log_action(org_id, ev, "riders_notified", current_user, None,
                      {"channel": channel, "recipients": recipients, "message_en": en, "message_ar": ar})
    return {"channel": channel, "recipients": recipients, "message_en": en, "message_ar": ar, "action": act}


@router.get("/{event_id}/context")
def event_context(event_id: str, current_user: dict = Depends(READ)):
    """Everything that helps decide about one alert, beside its own record:
    the trip at that moment, the driver's history, the place's history, the
    silence verdict in words, and what was done about it."""
    org_id = current_user["org_id"]
    ev = _load(org_id, event_id)
    out = {"event_id": event_id, "trip": None, "driver_history": None, "hotspot": None, "actions": [], "cause": None,
           "ongoing": ev.get("status") == "ongoing", "server_now": datetime.now(timezone.utc).isoformat()}
    for k, fn in (("trip", ai.trip_context), ("driver_history", ai.driver_history), ("hotspot", ai.hotspot)):
        try:
            out[k] = fn(ev)
        except Exception as exc:
            log.warning("context %s %s failed: %s", k, event_id, str(exc)[:160])
    out["actions"] = ai.actions(event_id)
    try:  # who was told about it, how and when (alert_delivery, migration 065)
        import alert_delivery as ad
        out["delivery"] = ad.for_event(org_id, event_id) if ad.available() else None
    except Exception as exc:
        log.warning("context delivery %s failed: %s", event_id, str(exc)[:160])
        out["delivery"] = None
    m = ev.get("metrics") or {}
    if m.get("cause"):
        import silence
        w = silence.words(m["cause"], m.get("cause_evidence"), ongoing=out["ongoing"])
        lb = silence.label(m["cause"], m.get("cause_evidence"))
        out["cause"] = {"code": m["cause"], "basis": m.get("cause_basis"), "evidence": m.get("cause_evidence") or {},
                        "label_en": lb[0] if lb else None, "label_ar": lb[1] if lb else None,
                        "text_en": w[0] if w else None, "text_ar": w[1] if w else None}
    return out


@router.get("/digest")
def events_digest(current_user: dict = Depends(READ), period: str = Query("day", pattern="^(day|week)$"),
                  day: Optional[date] = Query(None, alias="date")):
    return ai.digest(current_user["org_id"], period, day)


@router.get("/tuning")
def events_tuning(current_user: dict = Depends(READ)):
    return {"suggestions": ai.tuning(current_user["org_id"]) if actions_enabled() else []}


@router.post("/tuning/apply")
def events_tuning_apply(body: TuneIn, current_user: dict = Depends(require_permission("manage_settings"))):
    """Apply one quieter-rule suggestion (the same save as Alert settings)."""
    _actions_guard()
    org_id = current_user["org_id"]
    sugg = [t for t in ai.tuning(org_id) if t["type"] == body.type and t["severity"] == body.severity]
    if not sugg:
        raise HTTPException(status_code=status.HTTP_404_NOT_FOUND, detail="No suggestion for this kind of alert now.")
    from routers.log_settings import patch_severity
    view = patch_severity(sugg[0]["patch"], current_user)
    return {"applied": sugg[0], "settings": view}


EXPORT_HEAD = {
    "en": ["Trip no.", "Type", "Severity", "Status", "Started", "Ended", "Duration (min)", "Driver", "Bus", "Route",
           "What happened", "Cause", "Outcome", "By", "At", "Note"],
    "ar": ["رقم الرحلة", "النوع", "الخطورة", "الحالة", "البداية", "النهاية", "المدة (دقيقة)", "السائق", "الحافلة", "المسار",
           "ماذا حدث", "السبب", "النتيجة", "بواسطة", "في", "ملاحظة"],
}
SEV_TEXT = {"red": ("Urgent", "عاجل"), "yellow": ("Needs attention", "يحتاج انتباهًا"), "green": ("Normal", "عادي")}
RES_TEXT = {"handled": ("Handled", "تم التعامل معه"), "false_alarm": ("False alarm", "إنذار خاطئ"), "test": ("Test", "تجربة")}


def _local(v) -> str:
    d = event_engine._dt(v)
    return d.astimezone(LOCAL_TZ).strftime("%Y-%m-%d %H:%M") if d else ""


@router.get("/export")
def export_events(
    current_user: dict = Depends(READ),
    format: str = Query("xlsx", pattern="^(csv|xlsx)$"),
    lang: str = Query("en", pattern="^(en|ar)$"),
    severity: Optional[str] = None,
    type_: Optional[str] = Query(None, alias="type"),
    status_: Optional[str] = Query(None, alias="status"),
    driver_id: Optional[str] = None,
    vehicle_id: Optional[str] = None,
    trip_id: Optional[str] = None,
    route_id: Optional[str] = None,
    date_from: Optional[date] = None,
    date_to: Optional[date] = None,
    day: Optional[date] = Query(None, alias="date"),
    is_read: Optional[bool] = None,
    resolution: Optional[str] = None,
    q: Optional[str] = None,
    sort: str = "newest",
):
    org_id = current_user["org_id"]
    if day is not None:
        date_from = date_to = day
    filt = _filters(org_id, severity=severity, type_=type_, status_=status_, driver_id=driver_id, vehicle_id=vehicle_id,
                    trip_id=trip_id, route_id=route_id, date_from=date_from, date_to=date_to, is_read=is_read,
                    resolution=resolution, q=q, updated_since=None)
    rows: list = []
    if filt is not None:
        off = 0
        while off < 10000:
            ch = _list_rows(org_id, filt, sort=sort if sort in SORTS else "newest", limit=1000, offset=off, severity=severity)
            rows += ch
            if len(ch) < 1000:
                break
            off += 1000
    evs = _enrich(rows)
    ar = lang == "ar"
    import silence
    table = []
    for e in evs:
        m = e.get("metrics") or {}
        lb = silence.label(m.get("cause"), m.get("cause_evidence")) if m.get("cause") else None
        st = ("مستمر" if ar else "Ongoing") if e.get("status") == "ongoing" else ("انتهى" if ar else "Ended")
        res = RES_TEXT.get(e.get("resolution") or "")
        table.append([
            e.get("trip_code") or "", e.get("type_label_ar") if ar else e.get("type_label"),
            SEV_TEXT.get(e.get("severity"), ("", ""))[1 if ar else 0], st, _local(e.get("started_at")), _local(e.get("ended_at")),
            round(float(e["duration_s"]) / 60, 1) if e.get("duration_s") else "", e.get("driver_name") or "",
            e.get("vehicle_bus_number") or "", e.get("route_name") or "",
            (e.get("message_ar") if ar else e.get("message_en")) or e.get("message_en") or "",
            (lb[1] if ar else lb[0]) if lb else "", (res[1] if ar else res[0]) if res else "",
            e.get("resolved_by_name") or "", _local(e.get("resolved_at")), e.get("resolution_note") or "",
        ])
    head = EXPORT_HEAD["ar" if ar else "en"]
    name = f"alerts-{datetime.now(LOCAL_TZ).strftime('%Y%m%d-%H%M')}"
    if format == "csv":
        buf = io.StringIO()
        w = csv.writer(buf)
        w.writerow(head)
        w.writerows(table)
        return Response("\ufeff" + buf.getvalue(), media_type="text/csv; charset=utf-8",
                        headers={"Content-Disposition": f'attachment; filename="{name}.csv"'})
    from openpyxl import Workbook
    from openpyxl.styles import Alignment, Font, PatternFill
    from openpyxl.utils import get_column_letter
    wb = Workbook()
    ws = wb.active
    ws.title = "التنبيهات" if ar else "Alerts"
    if ar:
        ws.sheet_view.rightToLeft = True
    ws.append(head)
    for c in ws[1]:
        c.font = Font(bold=True, color="FFFFFF")
        c.fill = PatternFill("solid", fgColor="2C8255")
        c.alignment = Alignment(vertical="center")
    fills = {"red": "FDE2E2", "yellow": "FEF3C7"}
    for row, e in zip(table, evs):
        ws.append(row)
        f = fills.get(e.get("severity"))
        if f:
            ws.cell(row=ws.max_row, column=3).fill = PatternFill("solid", fgColor=f)
    for i, h in enumerate(head, 1):
        longest = max([len(str(h))] + [len(str(r[i - 1])) for r in table]) if table else len(str(h))
        ws.column_dimensions[get_column_letter(i)].width = min(60, max(10, longest + 2))
    ws.freeze_panes = "B2"
    out = io.BytesIO()
    wb.save(out)
    return Response(out.getvalue(), media_type="application/vnd.openxmlformats-officedocument.spreadsheetml.sheet",
                    headers={"Content-Disposition": f'attachment; filename="{name}.xlsx"'})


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
    # A trip that ended: what happened on it, in one line (counts + what is still open)
    ended = [r["trip_id"] for r in rows if r.get("type") == "trip_ended" and r.get("trip_id")]
    summaries: dict = {}
    if ended:
        try:
            got = (supabase.table(event_engine.TABLE).select("trip_id, type, severity, resolution")
                   .in_("trip_id", list(set(ended))).limit(5000).execute().data or [])
        except Exception:
            got = []
        for g in got:
            if g["type"] in ("trip_started", "trip_ended") or g.get("resolution") in ai.EXCLUDED:
                continue
            sm = summaries.setdefault(g["trip_id"], {"red": 0, "yellow": 0, "green": 0, "open": 0, "types": {}})
            sm[g["severity"]] = sm.get(g["severity"], 0) + 1
            if g["severity"] in ("red", "yellow"):
                if not g.get("resolution"):
                    sm["open"] += 1
                sm["types"][g["type"]] = sm["types"].get(g["type"], 0) + 1
    import silence
    out = []
    for r in rows:
        e = {k: v for k, v in r.items() if k != "track"}
        cause = (r.get("metrics") or {}).get("cause") if isinstance(r.get("metrics"), dict) else None
        lb = silence.label(cause, (r.get("metrics") or {}).get("cause_evidence")) if cause else None
        if lb:
            e["cause_label"], e["cause_label_ar"] = lb
        if r.get("type") == "trip_ended" and r.get("trip_id"):
            sm = dict(summaries.get(r["trip_id"]) or {"red": 0, "yellow": 0, "green": 0, "open": 0, "types": {}})
            sm["top"] = [{"type": t, "label": type_label(t), "label_ar": type_label(t, "ar"), "count": n}
                         for t, n in sorted(sm.pop("types", {}).items(), key=lambda kv: -kv[1])[:3]]
            e["trip_summary"] = sm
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
