"""TRIP SUMMARY — the measured numbers of one trip, from its own GPS points.

ONE place computes them, and every screen reads the result: the Trips list, the
trip page, the fleet reports and the exports. Stored on the trip
(`trips.summary`, migration 062) so a list of thousands of trips never reads a
single GPS point; recomputed when it is stale (a running trip, a trip that
ended after it was measured, or a newer VERSION of these rules).

What is measured (clean fixes only — gps_filter's one plausibility rule, the
same fixes every map draws):
  distance_km     along consecutive fixes. Across a tracking gap (> GAP_S
                  without a fix) the straight line is counted only when it is
                  physically plausible (<= GAP_MAX_KMH), and reported apart as
                  gap_km, so a silent phone never invents or loses whole roads.
  moving_s        time between fixes (within a gap-free stretch) while the bus
                  was really moving (> MOVING_KMH).
  top_speed_kmh   the highest speed the phone reported on a clean fix, with when
                  and where — the same reading the speeding events use for their
                  peak, so the trip page never shows two different "top" speeds.
  avg_moving_kmh  distance_km / moving time.
  gaps            every stretch without a fix longer than GAP_S (from, to,
                  seconds, the last and first known places).
  tracked_s       time covered by fixes; untracked_s = the gaps.
  coverage        DATA COVERAGE (study item 2): the share of the trip's time
                  [start, end] that has points (no stretch longer than
                  COVER_GAP_S without a fix), the time and the distance
                  without data (straight line across each such stretch), and
                  how the points split by trust (gps_filter: good / medium /
                  poor / stale, unknown speeds). Shown on the trip page, used
                  by driver scoring (GPS criteria weighted by it, not judged
                  below 50 %) and by the reports.

Module-neutral (University and School trips are measured the same way).
Feature flag: TRIP_SUMMARY (on unless "0") — off, nothing is stored and readers
compute nothing (the list shows "—").
"""

from __future__ import annotations

import logging
import os
import threading
import time
from datetime import datetime, timedelta, timezone
from typing import Optional

import gps_filter
from database import supabase

log = logging.getLogger("trip_summary")

VERSION = 2              # 2: data coverage + trust counts
COVER_GAP_S = 60.0       # no fix for this long = time without data (the app records every 5 s)
COVER_FULL_PCT = 90.0
COVER_LOW_PCT = 50.0
GAP_S = 120.0            # no fix for this long = a tracking gap
GAP_MAX_KMH = 130.0      # a gap's straight line counts only below this implied speed
MOVING_KMH = 3.0         # slower than this between two fixes = standing
MAX_FIXES = 40000
LIVE_MAX_AGE_S = 90.0    # a running trip's summary is refreshed after this


def enabled() -> bool:
    return os.getenv("TRIP_SUMMARY", "1") != "0"


def _dt(v) -> Optional[datetime]:
    if not v:
        return None
    try:
        return gps_filter.parse_dt(v)
    except Exception:
        return None


def load_fixes(trip_id: str, cols: str = "id, lat, lng, speed, heading, accuracy, speed_accuracy, recorded_at, is_outlier") -> list:
    """Every clean fix of the trip in time order (paged past PostgREST's 1000-row cap)."""
    rows: list = []
    off, size = 0, 1000
    while off < MAX_FIXES:
        try:
            chunk = (supabase.table("location_pings").select(cols).eq("trip_id", trip_id)
                     .order("recorded_at", desc=False).order("id", desc=False)
                     .range(off, off + size - 1).execute().data) or []
        except Exception as exc:
            if "speed_accuracy" in str(exc) and "speed_accuracy" in cols:
                cols = cols.replace(", speed_accuracy", "")  # before migration 064
                continue
            if "is_outlier" in str(exc) or "accuracy" in str(exc):
                cols = "id, lat, lng, speed, heading, recorded_at"
                continue
            raise
        rows += chunk
        if len(chunk) < size:
            break
        off += size
    return gps_filter.clean_pings(rows)


def kmh(p: dict) -> Optional[float]:
    s = p.get("speed")
    if s is None:
        return None
    try:
        v = float(s) * 3.6  # the phone reports metres / second
    except (TypeError, ValueError):
        return None
    return v if v >= 0 else None


def compute(trip: dict, fixes: Optional[list] = None, now: Optional[datetime] = None) -> dict:
    """The summary dict (pure apart from loading the fixes when not given)."""
    if fixes is None:
        fixes = load_fixes(trip["id"])
    now = now or datetime.now(timezone.utc)
    started = _dt(trip.get("started_at"))
    ended = _dt(trip.get("ended_at")) or (now if trip.get("status") == "active" else None)
    out = {"v": VERSION, "points": len(fixes), "distance_km": 0.0, "gap_km": 0.0, "moving_s": 0, "tracked_s": 0,
           "untracked_s": 0, "top_speed_kmh": None, "top_speed_at": None, "top_speed_lat": None, "top_speed_lng": None,
           "avg_moving_kmh": None, "gaps": [], "first_fix_at": None, "last_fix_at": None, "bbox": None,
           "duration_s": round((ended - started).total_seconds()) if started and ended else None}
    if not fixes:
        return out
    dist = gap_m = moving = tracked = untracked = 0.0
    gaps = []
    top = None
    lats = [p["lat"] for p in fixes]
    lngs = [p["lng"] for p in fixes]
    for a, b in zip(fixes, fixes[1:]):
        ta, tb = a["recorded_dt"], b["recorded_dt"]
        dt = (tb - ta).total_seconds()
        if dt <= 0:
            continue
        d = gps_filter.haversine_m(a["lat"], a["lng"], b["lat"], b["lng"])
        if dt > GAP_S:
            untracked += dt
            if len(gaps) < 200:
                gaps.append({"from": ta.isoformat(), "to": tb.isoformat(), "s": round(dt),
                             "from_lat": a["lat"], "from_lng": a["lng"], "to_lat": b["lat"], "to_lng": b["lng"],
                             "km": round(d / 1000.0, 2)})
            if d / dt * 3.6 <= GAP_MAX_KMH:
                gap_m += d
            continue
        tracked += dt
        dist += d
        if d / dt * 3.6 > MOVING_KMH:
            moving += dt
    for p in fixes:
        v = kmh(p)
        if v is not None and (top is None or v > top[0]):
            top = (v, p)
    total_km = (dist + gap_m) / 1000.0
    out.update({
        "distance_km": round(total_km, 2), "gap_km": round(gap_m / 1000.0, 2), "moving_s": round(moving),
        "tracked_s": round(tracked), "untracked_s": round(untracked), "gaps": gaps,
        "first_fix_at": fixes[0]["recorded_dt"].isoformat(), "last_fix_at": fixes[-1]["recorded_dt"].isoformat(),
        "bbox": [min(lngs), min(lats), max(lngs), max(lats)],
        "avg_moving_kmh": round(dist / 1000.0 / (moving / 3600.0), 1) if moving >= 60 else None,
    })
    if top:
        out.update({"top_speed_kmh": round(top[0], 1), "top_speed_at": top[1]["recorded_dt"].isoformat(),
                    "top_speed_lat": top[1]["lat"], "top_speed_lng": top[1]["lng"]})
    out["coverage"] = coverage(fixes, started, ended)
    return out


def coverage(fixes: list, started: Optional[datetime], ended: Optional[datetime]) -> dict:
    """The trip's data coverage (see the module doc). Pure."""
    trust = {"good": 0, "medium": 0, "poor": 0, "stale": 0}
    unknown_speed = 0
    for p in fixes:
        t = gps_filter.trust_of(p)
        trust[t] = trust.get(t, 0) + 1
        if p.get("speed_src") in ("unknown", "derived"):
            unknown_speed += 1
    out = {"pct": None, "covered_s": 0, "missing_s": None, "no_data_km": 0.0, "level": None, "gaps": 0,
           "points": len(fixes), "trust": trust, "unknown_speed": unknown_speed}
    if not started or not ended or ended <= started:
        return out
    span = (ended - started).total_seconds()
    ts = [p for p in fixes if started - timedelta(seconds=5) <= p["recorded_dt"] <= ended + timedelta(seconds=5)]
    covered = no_data_m = 0.0
    gaps = 0
    edges = [(started, None)] + [(p["recorded_dt"], p) for p in ts] + [(ended, None)]
    for (ta, pa), (tb, pb) in zip(edges, edges[1:]):
        dt = (min(tb, ended) - max(ta, started)).total_seconds()
        if dt <= 0:
            continue
        if dt <= COVER_GAP_S and pa is not None and pb is not None:
            covered += dt
            continue
        if dt <= COVER_GAP_S and ts:  # the first / last few seconds of a trip that has points
            covered += dt
            continue
        gaps += 1
        if pa is not None and pb is not None:
            d = gps_filter.haversine_m(pa["lat"], pa["lng"], pb["lat"], pb["lng"])
            if d / dt * 3.6 <= GAP_MAX_KMH:
                no_data_m += d
    pct = max(0.0, min(100.0, covered / span * 100.0))
    out.update({"pct": round(pct, 1), "covered_s": round(covered), "missing_s": round(max(0.0, span - covered)),
                "no_data_km": round(no_data_m / 1000.0, 2), "gaps": gaps,
                "level": "full" if pct >= COVER_FULL_PCT else ("partial" if pct >= COVER_LOW_PCT else "low")})
    return out


def save(trip_id: str, summary: dict) -> None:
    try:
        supabase.table("trips").update({"summary": summary, "summary_at": datetime.now(timezone.utc).isoformat()}) \
            .eq("id", trip_id).execute()
    except Exception as exc:
        log.warning("trip summary save %s: %s", trip_id, str(exc)[:160])


def stale(trip: dict, now: Optional[datetime] = None) -> bool:
    s = trip.get("summary")
    if not isinstance(s, dict) or s.get("v") != VERSION:
        return True
    at = _dt(trip.get("summary_at"))
    if at is None:
        return True
    if trip.get("status") == "active":
        return ((now or datetime.now(timezone.utc)) - at).total_seconds() > LIVE_MAX_AGE_S
    end = _dt(trip.get("ended_at"))
    return end is not None and at < end + timedelta(seconds=5)


def ensure(trip: dict, fixes: Optional[list] = None, store: bool = True) -> Optional[dict]:
    """The trip's summary, recomputed (and stored) when stale."""
    if not enabled():
        return trip.get("summary") if isinstance(trip.get("summary"), dict) else None
    if not stale(trip) and fixes is None:
        return trip["summary"]
    try:
        s = compute(trip, fixes)
    except Exception as exc:
        log.warning("trip summary %s: %s", trip.get("id"), str(exc)[:160])
        return trip.get("summary") if isinstance(trip.get("summary"), dict) else None
    if store:
        save(trip["id"], s)
        if trip.get("status") and trip.get("status") != "active":
            try:  # a finished trip measured for the first time (or again): is it a test trip?
                import trip_quality
                trip_quality.check_id(trip["id"])
            except Exception:
                pass
    trip["summary"] = s
    return s


SUMMARY_TRIP_COLS = "id, org_id, status, started_at, ended_at, summary, summary_at"


def backfill(limit: int = 20) -> int:
    """Measure finished trips that have no (or an outdated) summary."""
    if not enabled():
        return 0
    done = 0
    from module_orgs import without_transport   # transport trips are measured by transport_engine.py
    rows = (without_transport(supabase.table("trips").select(SUMMARY_TRIP_COLS).neq("status", "active").is_("summary_at", "null"))
            .order("ended_at", desc=True).limit(limit).execute().data) or []
    # ended after their summary (late fixes, reopened trips) or an older VERSION
    rows += [r for r in (without_transport(supabase.table("trips").select(SUMMARY_TRIP_COLS).neq("status", "active")
                         .not_.is_("summary_at", "null")).order("summary_at", desc=False).limit(200).execute().data or [])
             if stale(r)][:limit]
    for r in rows[:limit]:
        if ensure(r) is not None:
            done += 1
    return done


_maint_started = False


def start_maintenance(interval_s: int = 120) -> None:
    global _maint_started
    if _maint_started or not enabled() or os.getenv("LIFECYCLE_SWEEP", "1") == "0":
        return
    _maint_started = True

    def _loop():
        time.sleep(60)
        while True:
            try:
                backfill()
            except Exception as exc:
                log.warning("trip summary maintenance: %s", str(exc)[:160])
            time.sleep(interval_s)

    threading.Thread(target=_loop, name="trip-summary-maintenance", daemon=True).start()
