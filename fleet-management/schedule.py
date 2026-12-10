"""STOP SCHEDULE (alerts Task 3) — planned stop times per TRIP, and the
on-time events that compare them with what the bus really did.

The model
  A route holds ONE schedule TEMPLATE: `routes.start_time` (the bus leaves the
  first stop) and `route_stops.arrival_time` (the time riders are given for each
  stop). Waypoints (route_waypoints) are never part of it.
  Every trip gets its OWN schedule: the template SHIFTED to the trip's own start
      planned(stop) = trip base + (stop time - route start)
  where the trip base is
      * the assignment's start time on its day   (basis "assignment") — the same
        route run at 07:35 and at 14:00, or on different days, each gets times
        that are right for that run;
      * otherwise the route's start time on the trip's day, when the trip started
        within 90 min of it                      (basis "route");
      * otherwise the trip's actual start         (basis "trip_start": a one-off
        run at another hour is judged on the template's spacing, never as
        "7 hours late").
  The result is FROZEN on the trip (trips.schedule, migration 058) the first time
  it is needed, so editing the route never rewrites a running or past trip: the
  driver keeps the times he started with, and the next trips use the new ones.
  A stop added to the route during a trip gets its time from the current
  template with the same base.

What is judged (event_engine, Task 2 policy; both modules, no branching)
  stop_arrival    every scheduled stop the bus really STOPPED at (not the first):
                  early / on time / late vs its time; severity by minutes LATE.
  stop_departure  the FIRST stop (its scheduled time is the departure: early /
                  on time / late), and any stop the bus left — or drove past —
                  BEFORE the time riders were given (severity by minutes EARLY:
                  a rider who comes on time finds no bus).
  running_late    an EPISODE that warns before riders are late: the expected
                  delay at the next scheduled stop (the live ETA, or the time
                  already passed when the bus is not there yet), growing from
                  stop to stop; ends when the bus is back within the on-time
                  window for 3 min, or at the last scheduled stop / trip end.
  On-time window (labels only, per org, Edit Logs): early = more than 2 min
  before the time, late = more than 5 min after it.

Feature flag: STOP_SCHEDULE_ENABLED (ON unless set to 0) — the events, the
per-trip schedule and the times sent to the driver app.
"""

from __future__ import annotations

import logging
import os
import time as _time
from datetime import date, datetime, timedelta, timezone
from typing import Optional
from zoneinfo import ZoneInfo

import trip_lifecycle as lc
from database import retry_transient, supabase

log = logging.getLogger("schedule")

LOCAL_TZ = ZoneInfo("Africa/Cairo")
VERSION = 1
EARLY_MIN = 2.0               # arrived / left more than this before the time = "early"
LATE_MIN = 5.0                # more than this after the time = "late"
WINDOW_BOUNDS = {"early_min": (0, 30), "late_min": (1, 60)}
UNASSIGNED_WINDOW_MIN = 90    # a trip without an assignment uses the route's start only this close to it
EARLY_EVENT_S = 60.0          # a departure counts as early from 1 min before the time
RUN_LATE_EVERY_S = 15.0       # running-late sample spacing (recorded time)
RUN_LATE_CLEAR_S = 180.0      # back within the window this long -> the warning ends
SAMPLE_CAP = 240
ETA_FRESH_S = 120.0
CACHE_S = 60.0


def enabled() -> bool:
    return os.getenv("STOP_SCHEDULE_ENABLED", "1").strip().lower() not in ("0", "false", "off", "no")


def available() -> bool:
    return lc.has_col("trips", "schedule")


# ── small helpers (pure) ────────────────────────────────────────────────────
def hm_min(v) -> Optional[float]:
    """'07:35' / '07:35:00' -> 455.0 minutes after midnight (None when empty)."""
    if v is None:
        return None
    txt = str(v).strip()
    if not txt:
        return None
    try:
        parts = [int(float(p)) for p in txt.split(":")[:3]]
    except ValueError:
        return None
    h, m = parts[0], (parts[1] if len(parts) > 1 else 0)
    s = parts[2] if len(parts) > 2 else 0
    if not (0 <= h < 24 and 0 <= m < 60):
        return None
    return h * 60.0 + m + s / 60.0


def _parse(v) -> Optional[datetime]:
    return lc.parse_dt(v) if v else None


def _iso(d: Optional[datetime]) -> Optional[str]:
    return d.astimezone(timezone.utc).isoformat() if d else None


def classify(delta_s: float, early_min: float = EARLY_MIN, late_min: float = LATE_MIN) -> str:
    """delta_s = actual - scheduled (positive = late)."""
    if delta_s > late_min * 60.0:
        return "late"
    if delta_s < -early_min * 60.0:
        return "early"
    return "on_time"


# ── the template (pure) ─────────────────────────────────────────────────────
def template(route_start, stops: list) -> dict:
    """Offsets of every stop's scheduled time from the route's anchor.

    anchor = the route's start time (the bus leaves the first stop) or, without
    it, the first stop's time. The first stop's scheduled time IS the departure
    (route start); the others are arrival times. A time earlier than the start
    (other than the first stop) is a typing mistake and is left out (the editor
    shows it in red); a time > 12 h before the start is the next day."""
    anchor = hm_min(route_start)
    kind = "route_start"
    if anchor is None and stops:
        anchor = hm_min(stops[0].get("arrival_time"))
        kind = "first_stop"
    out = []
    for i, s in enumerate(stops):
        arr = hm_min(s.get("arrival_time"))
        off = None
        bad = False
        if anchor is not None:
            if i == 0:
                off = 0.0
            elif arr is not None:
                off = arr - anchor
                if off < -12 * 60:
                    off += 24 * 60
                if off < 0:
                    off, bad = None, True
        out.append({"id": s["id"], "order": s.get("stop_order"), "name": s.get("name"), "off_min": off,
                    "dwell_min": float(s.get("dwell_minutes") or 0), "first": i == 0, "invalid": bad})
    return {"anchor_min": anchor, "anchor": kind if anchor is not None else None, "stops": out}


def _local_dt(day: date, minutes: float) -> datetime:
    base = datetime(day.year, day.month, day.day, tzinfo=LOCAL_TZ)
    return base + timedelta(minutes=minutes)


def trip_base(started_at: Optional[datetime], assignment: Optional[dict], anchor_min: Optional[float]) -> tuple:
    """(base datetime (aware), basis) — the moment the route's anchor maps to for this trip."""
    started = started_at or datetime.now(timezone.utc)
    local_day = started.astimezone(LOCAL_TZ).date()
    a_start = hm_min((assignment or {}).get("start_time"))
    if a_start is not None:
        try:
            day = date.fromisoformat(str(assignment.get("trip_date"))[:10]) if assignment.get("trip_date") else local_day
        except ValueError:
            day = local_day
        return _local_dt(day, a_start), "assignment"
    if anchor_min is not None:
        cands = [_local_dt(local_day + timedelta(days=d), anchor_min) for d in (-1, 0, 1)]
        best = min(cands, key=lambda c: abs((c - started).total_seconds()))
        if abs((best - started).total_seconds()) <= UNASSIGNED_WINDOW_MIN * 60:
            return best, "route"
    return started.replace(second=0, microsecond=0), "trip_start"


def build(started_at: Optional[datetime], route: dict, stops: list, assignment: Optional[dict]) -> dict:
    """The trip's schedule: {v, basis, base_at, stops: {stop_id: {order, name, at, first, dwell_s}}}."""
    tpl = template((route or {}).get("start_time"), stops)
    base, basis = trip_base(started_at, assignment, tpl["anchor_min"])
    out = {}
    for e in tpl["stops"]:
        at = base + timedelta(minutes=e["off_min"]) if e["off_min"] is not None else None
        out[e["id"]] = {"order": e["order"], "name": e["name"], "at": _iso(at), "first": e["first"],
                        "dwell_s": round(e["dwell_min"] * 60), "invalid": e["invalid"]}
    return {"v": VERSION, "basis": basis, "base_at": _iso(base), "anchor": tpl["anchor"],
            "route_updated_at": (route or {}).get("updated_at"), "made_at": _iso(lc.now_utc()), "stops": out}


def has_times(sched: Optional[dict]) -> bool:
    return bool(sched) and any((e or {}).get("at") for e in (sched.get("stops") or {}).values())


# ── org window (Edit Logs) ──────────────────────────────────────────────────
_win_cache: dict = {}


def window(org_id: Optional[str]) -> dict:
    """{'early_min', 'late_min'} — organizations.log_settings.schedule over the defaults."""
    if not org_id:
        return {"early_min": EARLY_MIN, "late_min": LATE_MIN}
    hit = _win_cache.get(org_id)
    if hit and _time.monotonic() - hit[1] < CACHE_S:
        return hit[0]
    out = {"early_min": EARLY_MIN, "late_min": LATE_MIN}
    try:
        rows = supabase.table("organizations").select("log_settings").eq("id", org_id).limit(1).execute().data
        ls = rows[0].get("log_settings") if rows else None
        saved = ls.get("schedule") if isinstance(ls, dict) and isinstance(ls.get("schedule"), dict) else {}
        for k in out:
            if saved.get(k) is not None:
                out[k] = float(saved[k])
    except Exception:
        pass
    _win_cache[org_id] = (out, _time.monotonic())
    return out


def forget_window(org_id: str) -> None:
    _win_cache.pop(org_id, None)


def validate_window(body: dict) -> dict:
    out = {}
    for k, (lo, hi) in WINDOW_BOUNDS.items():
        if k not in (body or {}):
            continue
        try:
            v = float(body[k])
        except (TypeError, ValueError):
            raise ValueError(f"'{k}' must be a number.")
        if not (lo <= v <= hi):
            raise ValueError(f"'{k}' must be between {lo} and {hi}.")
        out[k] = v
    return out


# ── per-trip schedule (runtime) ─────────────────────────────────────────────
_cache: dict = {}


class _Unread(Exception):
    """A read the schedule depends on failed (not "missing": failed). A schedule
    built without it would be frozen wrong (2026-12-10, demo TR-1006: the
    assignment read failed, the trip was timed from the route's afternoon start
    and "arrived 76 min early" in red), so nothing is built or stored then."""


def _read(what: str, fn):
    try:
        return retry_transient(fn)
    except Exception as exc:
        raise _Unread(f"{what}: {str(exc)[:120]}") from exc


def _route_row(route_id: Optional[str]) -> dict:
    if not route_id:
        return {}
    rows = _read("route", lambda: supabase.table("routes").select("id, start_time, updated_at").eq("id", route_id).limit(1).execute().data)
    return rows[0] if rows else {}


def _assignment(aid: Optional[str]) -> Optional[dict]:
    if not aid:
        return None
    rows = _read("assignment", lambda: supabase.table("assignments").select("id, trip_date, start_time").eq("id", aid).limit(1).execute().data)
    return rows[0] if rows else None


def _stops(route_id: Optional[str]) -> list:
    if not route_id:
        return []
    return _read("stops", lambda: (supabase.table("route_stops").select("id, stop_order, name, lat, lng, dwell_minutes, arrival_time")
                                   .eq("route_id", route_id).order("stop_order", desc=False).execute().data)) or []


def for_trip(trip: dict, stops: Optional[list] = None, *, store: bool = True) -> Optional[dict]:
    """The trip's frozen schedule (built + stored the first time). Stops added to
    the route later are timed from the current template with the same base.
    None when switched off or the route has no times at all, and for this call
    only when a read it depends on failed (the next call tries again)."""
    if not enabled() or not trip or not trip.get("id"):
        return None
    try:
        return _for_trip(trip, stops, store=store)
    except _Unread as exc:
        log.warning("schedule %s not built this time: %s", trip["id"], exc)
        hit = _cache.get(trip["id"])
        return hit[1] if hit and has_times(hit[1]) else None


def _for_trip(trip: dict, stops: Optional[list], *, store: bool) -> Optional[dict]:
    tid = trip["id"]
    hit = _cache.get(tid)
    if hit and _time.monotonic() - hit[0] < CACHE_S and (stops is None or all(s["id"] in hit[1]["stops"] for s in stops)):
        return hit[1] if has_times(hit[1]) else None
    stored = None
    if available():
        rows = _read("trip", lambda: supabase.table("trips").select("schedule, started_at, assignment_id, route_id")
                     .eq("id", tid).limit(1).execute().data)
        if rows:
            stored = rows[0].get("schedule")
            trip = {**rows[0], **{k: v for k, v in trip.items() if v is not None}}
    sched = stored if isinstance(stored, dict) and stored.get("v") == VERSION else None
    try:
        full = _stops(trip.get("route_id"))
    except _Unread:
        if sched is None:
            raise
        return sched if has_times(sched) else None   # the frozen schedule stands; added stops wait
    changed = False
    if sched is None:
        sched = build(_parse(trip.get("started_at")), _route_row(trip.get("route_id")), full, _assignment(trip.get("assignment_id")))
        changed = True
    else:
        missing = [s for s in full if s["id"] not in sched.get("stops", {})]
        if missing:
            tpl = template(_route_row(trip.get("route_id")).get("start_time"), full)
            base = _parse(sched.get("base_at"))
            for e in tpl["stops"]:
                if e["id"] in sched["stops"] or base is None:
                    continue
                at = base + timedelta(minutes=e["off_min"]) if e["off_min"] is not None else None
                sched["stops"][e["id"]] = {"order": e["order"], "name": e["name"], "at": _iso(at), "first": e["first"],
                                           "dwell_s": round(e["dwell_min"] * 60), "invalid": e["invalid"], "added": True}
            changed = True
    if changed and store and available():
        try:
            supabase.table("trips").update({"schedule": sched}).eq("id", tid).execute()
        except Exception as exc:
            log.info("schedule store %s failed: %s", tid, str(exc)[:120])
    if len(_cache) > 2000:
        _cache.clear()
    _cache[tid] = (_time.monotonic(), sched)
    return sched if has_times(sched) else None


def stop_times(trip: dict, stops: list) -> dict:
    """{stop_id: scheduled ISO} for the driver app (empty when off / no times)."""
    sched = for_trip(trip, stops)
    if not sched:
        return {}
    return {sid: e.get("at") for sid, e in sched["stops"].items() if e.get("at")}


def preview(route: dict, stops: list, assignment: Optional[dict], day: Optional[date] = None) -> dict:
    """{stop_id: ISO} for a route BEFORE a trip exists (the driver's planned
    stops), shifted to the assignment's start like a trip would be."""
    if not enabled():
        return {}
    start = None
    if assignment and assignment.get("trip_date"):
        try:
            d = date.fromisoformat(str(assignment["trip_date"])[:10])
            start = _local_dt(d, hm_min(assignment.get("start_time")) or hm_min(route.get("start_time")) or 0.0)
        except ValueError:
            start = None
    if start is None:
        anchor = hm_min(route.get("start_time"))
        if anchor is None:
            return {}
        start = _local_dt(day or datetime.now(LOCAL_TZ).date(), anchor)
    sched = build(start, route, stops, assignment)
    return {sid: e.get("at") for sid, e in sched["stops"].items() if e.get("at")}


# ── events (runtime) ────────────────────────────────────────────────────────
def _visit_events(trip: dict, sched: dict, stop: dict, v: dict, win: dict, *, first: bool, rec: Optional[dict] = None) -> None:
    import event_engine as ee
    import event_text as tx
    e = (sched.get("stops") or {}).get(stop["id"]) or {}
    planned = _parse(e.get("at"))
    if planned is None:
        return
    status = v.get("status")
    arr = _parse(v.get("arrival_time"))
    dep = _parse(v.get("departure_time"))
    # nobody saw it leave (location / the app was off there): the arrival
    # counts, the departure is not judged
    unseen = bool(v.get("departure_unseen")) and status in ("visited", "passed")
    if unseen and status == "passed":
        return   # it went by while nobody saw: neither early nor late can be told
    if unseen:
        dep = None
    name = stop.get("name") or e.get("name") or f"#{stop.get('stop_order')}"
    base_m = {"stop_id": stop["id"], "stop_order": stop.get("stop_order"), "stop_name": name, "planned_at": _iso(planned),
              "basis": sched.get("basis"), "early_min": win["early_min"], "late_min": win["late_min"]}
    if status not in ("visited", "passed") or arr is None:
        return
    if first:
        if unseen:
            return
        if status == "visited" and dep is None and (rec or {}).get("decided_at"):
            # "arrived near" the start (the pin is off the bay where the bus
            # waits): it left when the stop was closed and the next one began
            dep = _parse(rec["decided_at"])
        if status == "visited" and dep is None:
            return  # still at the start: judged when it leaves
        left = dep or arr
        delta = (left - planned).total_seconds()  # + late, - early
        st = classify(delta, win["early_min"], win["late_min"])
        en, ar = tx.stop_departure(name, left, planned, -delta, st, first=True, passed=status == "passed")
        if "stop_departure" not in win.get("on", {"stop_departure"}):
            return
        ee.instant(trip, "stop_departure", at=left, key=f"stop_departure:{trip['id']}:{stop['id']}",
                   lat=stop.get("lat"), lng=stop.get("lng"), value=-delta / 60.0, messages=(en, ar),
                   metrics={**base_m, "left_at": _iso(left), "delta_s": round(delta), "status": st, "first": True,
                            "passed": status == "passed"})
        return
    if status == "visited":
        delta = (arr - planned).total_seconds()
        st = classify(delta, win["early_min"], win["late_min"])
        en, ar = tx.stop_arrival(name, arr, planned, delta, st, dep)
        m = {**base_m, "arrived_at": _iso(arr), "left_at": _iso(dep), "delta_s": round(delta), "status": st}
        if "stop_arrival" in win.get("on", {"stop_arrival"}):
            ee.instant(trip, "stop_arrival", at=arr, key=f"stop_arrival:{trip['id']}:{stop['id']}",
                       lat=stop.get("lat"), lng=stop.get("lng"), value=delta / 60.0, messages=(en, ar), metrics=m,
                       start=arr, end=dep or arr)
    if unseen:
        return
    left = dep if status == "visited" else arr
    if left is not None and (planned - left).total_seconds() >= EARLY_EVENT_S and "stop_departure" in win.get("on", {"stop_departure"}):
        early = (planned - left).total_seconds()
        en, ar = tx.stop_departure(name, left, planned, early, "early", passed=status == "passed")
        ee.instant(trip, "stop_departure", at=left, key=f"stop_departure:{trip['id']}:{stop['id']}",
                   lat=stop.get("lat"), lng=stop.get("lng"), value=early / 60.0, messages=(en, ar),
                   metrics={**base_m, "left_at": _iso(left), "delta_s": round(-early), "status": "early",
                            "passed": status == "passed"})


def _next_scheduled(sched: dict, stops: list, k: int):
    for s in stops[k:]:
        e = (sched.get("stops") or {}).get(s["id"]) or {}
        if e.get("at"):
            return s, _parse(e["at"])
    return None, None


PAST_STOP_M = 250.0   # this far beyond a stop along the line, the bus is past it


def _past_on_route(state: dict, route: Optional[dict], target: dict) -> bool:
    rm = state.get("rm") or {}
    rs = (route or {}).get("stops") or {} if (route or {}).get("ok") else {}
    b = (rs.get(target["id"]) or {}).get("along")
    return bool(rm.get("on")) and rm.get("prog") is not None and b is not None and float(rm["prog"]) > b + PAST_STOP_M


_last_sample: dict = {}
ETA_HORIZON_S = 30 * 60   # closer than this to the stop, the live ETA is the better judge


def estimate_late(sched: dict, state: dict, stops: list, target: dict, planned: datetime, t: datetime,
                  eta: Optional[dict], route: Optional[dict]) -> tuple:
    """(seconds behind the schedule at the next scheduled stop, expected arrival, source). Pure.

    * at the stop             its real arrival (the start: still standing there
                              after its time = late by that much)
    * near (ETA <= 30 min)    the live ETA (traffic + learned history + live)
    * far                     SCHEDULE ADHERENCE: where the bus is along the route
                              against where the timetable says it should be now
                              (interpolated between the previous scheduled
                              departure and the next scheduled arrival) — the
                              transit-industry measure; an ETA hours ahead from a
                              town speed would be wildly wrong
    and never less than "the time has passed and the bus is not there yet"."""
    floor = (t - planned).total_seconds()
    e = (sched.get("stops") or {}).get(target["id"]) or {}
    rec = (state.get("stops") or {}).get(target["id"]) or {}
    if state.get("inside") == target["id"]:
        if e.get("first"):
            return floor, t, "at_start"
        if rec.get("arrived") and rec.get("entered_at"):
            arr = _parse(rec["entered_at"])
            return (arr - planned).total_seconds(), arr, "arrived"
    row = None
    if eta and eta.get("computed_at") and abs((_parse(eta["computed_at"]) - t).total_seconds()) <= ETA_FRESH_S:
        row = next((r for r in eta.get("stops") or [] if r.get("stop_id") == target["id"]), None)
    eta_at = _parse(row["eta_at"]) if row and row.get("eta_at") else None
    if eta_at is not None and (eta_at - t).total_seconds() <= ETA_HORIZON_S:
        return max(floor, (eta_at - planned).total_seconds()), eta_at, "eta"
    # schedule adherence between the previous scheduled stop and the target
    idx = next((i for i, s in enumerate(stops) if s["id"] == target["id"]), 0)
    prev, prev_dep = None, None
    for s in reversed(stops[:idx]):
        pe = (sched.get("stops") or {}).get(s["id"]) or {}
        if pe.get("at"):
            prev = s
            prev_dep = _parse(pe["at"]) + (timedelta(0) if pe.get("first") else timedelta(seconds=pe.get("dwell_s") or 0))
            break
    lf = state.get("last_fix") or {}
    frac = None
    if prev is not None and prev_dep is not None and planned > prev_dep:
        rm = state.get("rm") or {}
        rs = (route or {}).get("stops") or {} if (route or {}).get("ok") else {}
        a, b = (rs.get(prev["id"]) or {}).get("along"), (rs.get(target["id"]) or {}).get("along")
        if rm.get("on") and rm.get("prog") is not None and a is not None and b is not None and b > a:
            frac = (float(rm["prog"]) - a) / (b - a)
        elif lf.get("lat") is not None:
            from stop_progress import haversine_m
            whole = haversine_m(prev["lat"], prev["lng"], target["lat"], target["lng"])
            if whole > 0:
                frac = 1.0 - haversine_m(lf["lat"], lf["lng"], target["lat"], target["lng"]) / whole
    if frac is not None:
        frac = max(0.0, min(1.0, frac))
        due_here = prev_dep + (planned - prev_dep) * frac
        behind = (t - due_here).total_seconds()
        return max(floor, behind), planned + timedelta(seconds=behind), "schedule"
    if eta_at is not None:
        return max(floor, (eta_at - planned).total_seconds()), eta_at, "eta"
    return floor, None, "clock"


def _running_late(trip: dict, sched: dict, state: dict, stops: list, win: dict, summ: Optional[dict], eta: Optional[dict],
                  route: Optional[dict] = None) -> None:
    import event_engine as ee
    import event_text as tx
    lf = state.get("last_fix") or {}
    t = _parse(lf.get("t"))
    if t is None:
        return
    prev = _last_sample.get(trip["id"])
    if prev is not None and abs((t - prev).total_seconds()) < RUN_LATE_EVERY_S:
        return
    _last_sample[trip["id"]] = t
    if len(_last_sample) > 5000:
        _last_sample.clear()
    k = int(state.get("k") or 0)
    target, planned = _next_scheduled(sched, stops, k)
    ongoing = ee.ongoing_of(trip["id"], "running_late")
    if target is None:  # every scheduled stop is behind the bus: the warning is over
        for r in ongoing:
            _end_running_late(trip, r, t)
        return
    if _past_on_route(state, route, target):
        # the bus is already beyond this stop along the line (tracking came back
        # after a gap): stop progress decides the stop first; judging lateness
        # against it now would say "20 min late" about a stop left behind
        # (seen live on 2026-12-10, demo TR-1008 after 22 min of location off)
        return
    late_s, expected, source = estimate_late(sched, state, stops, target, planned, t, eta, route)
    late_min = late_s / 60.0
    name = target.get("name") or f"#{target.get('stop_order')}"
    if late_s >= win["late_min"] * 60.0:
        r = ongoing[0] if ongoing else _reopenable(trip["id"], t)
        m = dict((r or {}).get("metrics") or {})
        m.pop("closed_by", None)
        samples = list(m.get("samples") or [])
        samples.append([_iso(t), round(late_min, 2), lf.get("lat"), lf.get("lng")])
        samples = samples[-SAMPLE_CAP:]
        start = _parse(r["started_at"]) if r else t
        peak_v = float((r or {}).get("peak_value") or 0.0)
        peak = ((r or {}).get("peak_value"), _parse((r or {}).get("peak_at")), (r or {}).get("peak_lat"), (r or {}).get("peak_lng"))
        if late_min > peak_v or not r:
            peak = (round(late_min, 1), t, lf.get("lat"), lf.get("lng"))
            m["peak_stop_id"], m["peak_stop_name"] = target["id"], name
        trail = [x for x in (m.get("stops") or []) if x.get("stop_id") != target["id"]]
        trail.append({"stop_id": target["id"], "name": name, "planned_at": _iso(planned), "expected_at": _iso(expected),
                      "late_min": round(late_min, 1), "source": source})
        m.update({"samples": samples, "stops": trail[-30:], "next_stop_id": target["id"], "next_stop_name": name,
                  "next_planned_at": _iso(planned), "expected_at": _iso(expected), "source": source,
                  "below_since": None, "basis": sched.get("basis")})
        en, ar = tx.running_late(late_s, name, expected, planned, ongoing=True)
        tup = [(_parse(x[0]), x[1], None, x[2], x[3]) for x in samples]
        ee.record(trip, "running_late", start=start, ongoing=True, key=(r or {}).get("event_key") or f"running_late:{trip['id']}:{_iso(t)}",
                  match="key", samples=tup, peak=peak, lat=(r or {}).get("lat", lf.get("lat")), lng=(r or {}).get("lng", lf.get("lng")),
                  end_lat=lf.get("lat"), end_lng=lf.get("lng"), metrics=m, messages=(en, ar), last_seen=t)
        return
    for r in ongoing:  # back within the on-time window
        m = dict(r.get("metrics") or {})
        since = _parse(m.get("below_since"))
        if since is None:
            m["below_since"] = _iso(t)
            ee.update_instant_metrics(r, m)
        elif (t - since).total_seconds() >= RUN_LATE_CLEAR_S:
            _end_running_late(trip, r, since)


def _reopenable(trip_id: str, t: datetime) -> Optional[dict]:
    """A warning closed only because the trip LOOKED over (the system's
    provisional end after a long silence) continues when the same trip goes on —
    one late stretch stays one event."""
    import event_engine as ee
    best = None
    for r in ee._select(trip_id=trip_id, type="running_late"):
        end = _parse(r.get("ended_at"))
        if r.get("status") != "ended" or end is None or (r.get("metrics") or {}).get("closed_by") != "trip_ended":
            continue
        if timedelta(0) <= t - end <= timedelta(hours=1) and (best is None or end > _parse(best["ended_at"])):
            best = r
    return best


def _end_running_late(trip: dict, r: dict, at: datetime) -> None:
    import event_engine as ee
    import event_text as tx
    s = _parse(r["started_at"])
    end = max(s, at)
    m = {**(r.get("metrics") or {}), "closed_by": "back_on_time"}
    pk = float(r.get("peak_value") or 0.0)
    en, ar = tx.running_late(pk * 60, None, None, None, ongoing=False, start=s, end=end, peak_s=pk * 60,
                             peak_name=m.get("peak_stop_name"))
    ee.record(trip, "running_late", start=s, end=end, key=r["event_key"], match="key", lat=r.get("lat"), lng=r.get("lng"),
              end_lat=r.get("end_lat"), end_lng=r.get("end_lng"), metrics=m, messages=(en, ar),
              peak=(r.get("peak_value"), _parse(r.get("peak_at")), r.get("peak_lat"), r.get("peak_lng")))


def sweep_running_late(trip: dict, r: dict, now: datetime) -> Optional[dict]:
    """No fix arrives but the trip runs: the delay keeps growing with the clock
    while the bus has not reached its next scheduled stop."""
    import event_engine as ee
    import event_text as tx
    m = dict(r.get("metrics") or {})
    planned = _parse(m.get("next_planned_at"))
    last = _parse(r.get("last_seen_at")) or _parse(r.get("started_at"))
    if planned is None or last is None or (now - last).total_seconds() < 60:
        return None
    late_s = (now - planned).total_seconds()
    samples = list(m.get("samples") or [])
    if not samples or late_s / 60.0 <= float(samples[-1][1]) + 0.5:
        return None
    samples = (samples + [[_iso(now), round(late_s / 60.0, 2), None, None]])[-SAMPLE_CAP:]
    m["samples"] = samples
    pk = float(r.get("peak_value") or 0.0)
    peak = (r.get("peak_value"), _parse(r.get("peak_at")), r.get("peak_lat"), r.get("peak_lng"))
    if late_s / 60.0 > pk:
        peak = (round(late_s / 60.0, 1), now, r.get("end_lat"), r.get("end_lng"))
        m["peak_stop_name"] = m.get("next_stop_name")
    en, ar = tx.running_late(late_s, m.get("next_stop_name"), None, None, ongoing=True)
    tup = [(_parse(x[0]), x[1], None, x[2], x[3]) for x in samples]
    return ee.record(trip, "running_late", start=_parse(r["started_at"]), ongoing=True, key=r["event_key"], match="key",
                     samples=tup, peak=peak, lat=r.get("lat"), lng=r.get("lng"), end_lat=r.get("end_lat"),
                     end_lng=r.get("end_lng"), metrics=m, messages=(en, ar), last_seen=last, now=now)


_types_cache: dict = {}


def types_on(org_id: Optional[str]) -> set:
    """The schedule event types this org logs (Edit Logs on/off), cached."""
    all_ = {"stop_arrival", "stop_departure", "running_late"}
    if not org_id:
        return all_
    hit = _types_cache.get(org_id)
    if hit and _time.monotonic() - hit[1] < CACHE_S:
        return hit[0]
    try:
        from log_settings_logic import effective_log_settings
        eff = effective_log_settings(org_id)
        on = {t for t in all_ if (eff.get(t) or {}).get("enabled", True)}
    except Exception:
        on = all_
    _types_cache[org_id] = (on, _time.monotonic())
    return on


def on_progress(trip: dict, state: dict, stops: list, decisions: list, summ: Optional[dict] = None,
                eta: Optional[dict] = None, route: Optional[dict] = None) -> None:
    """After a ping batch (progress_runtime): arrival / departure events for the
    stops just decided, and the running-late warning. Never raises."""
    if not enabled() or not stops:
        return
    try:
        sched = for_trip(trip, stops)
        if not sched:
            return
        win = window(trip.get("org_id"))
        on = types_on(trip.get("org_id"))
        win = {**win, "on": on}
        by_id = {s["id"]: s for s in stops}
        final: dict = {}
        import progress_runtime as pr
        unseen = {d.get("stop_id") for d in decisions if pr.departure_unseen(d) or pr.pass_unseen(trip["id"], d)}
        for d in decisions:
            if d.get("type") == "visit" and d.get("stop_id") in by_id:
                final[d["stop_id"]] = {**final.get(d["stop_id"], {}), **{k: x for k, x in d.items() if x is not None}}
        for sid in unseen & set(final):
            final[sid]["departure_unseen"] = True
        for sid, v in final.items():
            try:
                _visit_events(trip, sched, by_id[sid], v, win, first=sid == stops[0]["id"],
                              rec=(state.get("stops") or {}).get(sid))
            except Exception as exc:
                log.warning("schedule visit %s/%s failed: %s", trip.get("id"), sid, str(exc)[:160])
        if "running_late" in on:
            _running_late(trip, sched, state, stops, win, summ, eta, route)
    except Exception as exc:
        log.warning("schedule progress %s failed: %s", trip.get("id"), str(exc)[:200])


def driver_status(scheduled: Optional[str], expected: Optional[str], win: dict) -> Optional[dict]:
    """{'status': early|on_time|late, 'minutes'} for the driver's next stop."""
    a, b = _parse(scheduled), _parse(expected)
    if a is None or b is None:
        return None
    d = (b - a).total_seconds()
    return {"status": classify(d, win["early_min"], win["late_min"]), "minutes": int(round(abs(d) / 60.0))}
