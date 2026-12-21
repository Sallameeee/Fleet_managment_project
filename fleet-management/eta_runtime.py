"""ONE ETA everywhere: the server's live prediction for a running trip.

Called by progress_runtime after every ping batch (the shared stop rule has
just updated the trip's state). Produces ONE prediction per remaining stop
(eta_predict: live + Mapbox + learned history, blended by measured accuracy) and
stores it in eta_live; the driver app (/pings response and GET progress), the
parent / student track, the Today screen and the dashboard all read it from
there, so everyone sees the same time.

Also, for Part C (measurement):
  * about once a minute a SNAPSHOT of every source's prediction per remaining
    stop (eta_snapshots), only while the fixes are fresh (a late-uploaded
    backlog is not what anybody saw);
  * when a stop's arrival is decided (visited or passed), the predictions made
    30, 15, 10 and 5 minutes before it are compared with the actual time
    (eta_accuracy), per source.
  * an "unusual delay" decision line in Trip debug the first time a stretch is
    flagged.

Never raises into the ping path. Without migration 054 it does nothing.
"""
from __future__ import annotations

import logging
import time
from datetime import datetime, timezone
from typing import Optional

import eta_learn as el
import eta_metrics as em
import eta_predict as ep
import mapbox_eta
import trip_events
from database import supabase

log = logging.getLogger("eta_runtime")

THROTTLE_S = 15.0
SNAP_EVERY_S = 60.0
FRESH_FIX_S = 90.0
MODEL_TTL_S = 300.0
ACC_TTL_S = 600.0
CURRENT_MAX_AGE_S = 600.0

_model: dict = {}
_acc: dict = {}
_avail: Optional[bool] = None


def available() -> bool:
    global _avail
    if _avail is None:
        try:
            supabase.table("eta_live").select("trip_id").limit(1).execute()
            _avail = True
        except Exception:
            _avail = False
    return _avail


def forget_model(route_id: str) -> None:
    _model.pop(route_id, None)
    _acc.pop(route_id, None)


def model_for(route_id: Optional[str], org_id: str) -> Optional[dict]:
    if not route_id:
        return None
    c = _model.get(route_id)
    if c and time.monotonic() - c[0] < MODEL_TTL_S:
        return c[1]
    m = None
    try:
        rows = (supabase.table("eta_models").select("model, trips_learned").eq("route_id", route_id).eq("org_id", org_id)
                .limit(1).execute().data)
        if rows:
            m = {**(rows[0].get("model") or {}), "trips_learned": rows[0].get("trips_learned") or 0}
    except Exception:
        m = None
    _model[route_id] = (time.monotonic(), m)
    return m


def accuracy_for(route_id: Optional[str], org_id: str) -> dict:
    if not route_id:
        return {}
    c = _acc.get(route_id)
    if c and time.monotonic() - c[0] < ACC_TTL_S:
        return c[1]
    acc = {}
    try:
        since = datetime.fromtimestamp(time.time() - 28 * 86400, tz=timezone.utc).isoformat()
        rows = (supabase.table("eta_accuracy").select("stop_id, source, made_at, actual_at, error_s, tod")
                .eq("route_id", route_id).eq("org_id", org_id).eq("counted", True).gte("actual_at", since)
                .order("actual_at", desc=True).limit(3000).execute().data) or []
        acc = em.route_accuracy(rows)
    except Exception:
        acc = {}
    _acc[route_id] = (time.monotonic(), acc)
    return acc


def _live_row(trip_id: str) -> dict:
    try:
        rows = supabase.table("eta_live").select("computed_at, payload, mapbox, snap_at").eq("trip_id", trip_id).limit(1).execute().data
        return rows[0] if rows else {}
    except Exception:
        return {}


def _with_dwell(stops: list, skip: Optional[set] = None) -> list:
    """Planned wait per stop. A stop in `skip` (every rider expected there
    today said they won't ride) gets none: the bus has no one to wait for."""
    skip = skip or set()
    return [{**s, "dwell_s": 0 if s.get("id") in skip else (s.get("dwell_s") or ((s.get("dwell_minutes") or 0) * 60) or None),
             "skip_dwell": s.get("id") in skip} for s in stops]


def _skip(trip: dict, stops: list) -> set:
    try:
        import rider_absence
        return rider_absence.skip_stops(trip, stops)
    except Exception:
        return set()


def on_progress(trip: dict, state: dict, stops: list, route: Optional[dict], cfg: dict, decisions: list) -> Optional[dict]:
    """Update the trip's live ETA after a ping batch. Returns the payload (also
    sent back to the driver app inside `progress.eta`)."""
    if not available() or not stops:
        return None
    now = datetime.now(timezone.utc)
    row = _live_row(trip["id"])
    arrivals = [(d["stop_id"], d["arrival_time"]) for d in decisions
                if d.get("type") == "visit" and d.get("status") in ("visited", "passed") and d.get("arrival_time")]
    for stop_id, at in arrivals:
        _record_accuracy(trip, stop_id, at)
    moved_stop = any(d.get("type") in ("stop_arrived", "stop_departed", "next_stop_changed", "stop_passed", "stop_skipped")
                     for d in decisions)
    last = row.get("computed_at")
    if last and not arrivals and not moved_stop and (now - el._parse(last)).total_seconds() < THROTTLE_S:
        return row.get("payload")
    stops_d = _with_dwell(stops, _skip(trip, stops))
    ctx = ep.context_from_state(state, stops_d, route, now)
    lf = state.get("last_fix") or {}
    fix_age = (now - el._parse(lf["t"])).total_seconds() if lf.get("t") else None
    mb = row.get("mapbox") or {}
    if fix_age is not None and fix_age <= FRESH_FIX_S and ctx["k"] < len(stops_d):
        try:
            mb = mapbox_eta.refresh(mb, (lf["lat"], lf["lng"]), stops_d, ctx["k"], ctx.get("rem_m"), ctx["at_stop"])
        except Exception as exc:
            log.info("mapbox refresh failed: %s", str(exc)[:120])
    model = model_for(trip.get("route_id"), trip["org_id"])
    acc = accuracy_for(trip.get("route_id"), trip["org_id"])
    pred = ep.predict(ctx, model, mapbox_eta.for_predict(mb, ctx["k"]), acc)
    payload = {"trip_id": trip["id"], "computed_at": now.isoformat(), "next_index": ctx["k"],
               "fresh": fix_age is not None and fix_age <= FRESH_FIX_S, "stops": pred["stops"], "delay": pred["delay"],
               "learned_trips": (model or {}).get("trips_learned", 0),
               "sources": sorted({s for r in pred["stops"] for s in r["sources"]})}
    if pred["delay"]:
        prev = (row.get("payload") or {}).get("delay") or {}
        if prev.get("from_stop_id") != pred["delay"]["from_stop_id"]:
            names = {s["id"]: s.get("name") for s in stops}
            dl = pred["delay"]
            trip_events.emit(trip, "eta_delay",
                             f"unusual delay between {names.get(dl['from_stop_id'])} and {names.get(dl['to_stop_id'])}: "
                             f"{round(dl['late_s'] / 60)} min behind the usual {round(dl['usual_s'] / 60)} min - ETAs moved later",
                             dl)
    snap_at = row.get("snap_at")
    upd = {"trip_id": trip["id"], "org_id": trip["org_id"], "route_id": trip.get("route_id"), "computed_at": now.isoformat(),
           "payload": payload, "mapbox": mb}
    if payload["fresh"] and (not snap_at or (now - el._parse(snap_at)).total_seconds() >= SNAP_EVERY_S):
        snaps = [{"trip_id": trip["id"], "org_id": trip["org_id"], "route_id": trip.get("route_id"), "stop_id": r["stop_id"],
                  "made_at": now.isoformat(), "mapbox_s": r["sources"].get("mapbox"), "history_s": r["sources"].get("history"),
                  "live_s": r["sources"].get("live"), "blended_s": r["eta_s"]}
                 for r in pred["stops"] if not r.get("at_stop")]
        if snaps:
            try:
                supabase.table("eta_snapshots").insert(snaps).execute()
                upd["snap_at"] = now.isoformat()
            except Exception as exc:
                log.info("eta snapshots failed: %s", str(exc)[:120])
    try:
        supabase.table("eta_live").upsert(upd, on_conflict="trip_id").execute()
    except Exception as exc:
        log.info("eta_live upsert failed: %s", str(exc)[:120])
    return payload


def _record_accuracy(trip: dict, stop_id: str, actual_at) -> None:
    """Predicted vs actual for one stop arrival (once: unique per trip/stop/horizon/source)."""
    try:
        have = (supabase.table("eta_accuracy").select("id").eq("trip_id", trip["id"]).eq("stop_id", stop_id)
                .limit(1).execute().data)
        if have:
            return
        snaps = (supabase.table("eta_snapshots").select("made_at, mapbox_s, history_s, live_s, blended_s")
                 .eq("trip_id", trip["id"]).eq("stop_id", stop_id).order("made_at", desc=False).limit(200).execute().data) or []
        recs = em.accuracy_records(snaps, actual_at)
        if not recs:
            return
        actual = el._parse(actual_at)
        counted = not trip.get("is_test")
        rows = [{"trip_id": trip["id"], "org_id": trip["org_id"], "route_id": trip.get("route_id"), "stop_id": stop_id,
                 "horizon_min": r["horizon_min"], "source": r["source"], "made_at": r["made_at"],
                 "predicted_at": r["predicted_at"], "actual_at": actual.isoformat(), "error_s": r["error_s"],
                 "day_type": el.day_type(actual), "tod": el.tod(actual), "counted": counted} for r in recs]
        supabase.table("eta_accuracy").upsert(rows, on_conflict="trip_id,stop_id,horizon_min,source").execute()
    except Exception as exc:
        log.info("eta accuracy %s/%s failed: %s", trip.get("id"), stop_id, str(exc)[:160])


def ar_minutes(n: int) -> str:
    """Formal Arabic count of minutes (1 دقيقة واحدة, 2 دقيقتان, 3-10 دقائق, 11+ دقيقة)."""
    if n == 1:
        return "دقيقة واحدة"
    if n == 2:
        return "دقيقتين"
    if 3 <= n <= 10:
        return f"{n} دقائق"
    return f"{n} دقيقة"


def current(trip: dict) -> Optional[dict]:
    """The stored prediction of a trip (None when missing / stale / trip over)."""
    if not available() or (trip.get("status") and trip["status"] != "active"):
        return None
    row = _live_row(trip["id"])
    p = row.get("payload")
    if not p or not row.get("computed_at"):
        return None
    if (datetime.now(timezone.utc) - el._parse(row["computed_at"])).total_seconds() > CURRENT_MAX_AGE_S:
        return None
    return p


def for_stop(trip: dict, stop_id: str) -> Optional[dict]:
    """The prediction for ONE stop of a running trip, shaped for passengers:
    {"state": arriving | en_route | at_stop | passed, "at", "minutes", "approx",
     "text_en", "text_ar"}. None when unknown."""
    p = current(trip)
    if not p:
        return None
    row = next((r for r in p.get("stops") or [] if r["stop_id"] == stop_id), None)
    if row is None:
        return {"state": "passed", "at": None, "minutes": None, "approx": False,
                "text_en": "The bus has passed this stop.", "text_ar": "تجاوزت الحافلة هذه المحطة."}
    if row.get("at_stop"):
        return {"state": "at_stop", "at": row["eta_at"], "minutes": 0, "approx": False,
                "text_en": "The bus is at the stop.", "text_ar": "الحافلة في المحطة."}
    mins = max(0, int(round(row["eta_s"] / 60.0)))
    at_local = el._parse(row["eta_at"]).astimezone(el.LOCAL_TZ)
    hm = at_local.strftime("%H:%M")
    approx = bool(row.get("approx"))
    if mins <= 1:
        return {"state": "arriving", "at": row["eta_at"], "minutes": mins, "approx": approx,
                "text_en": "Arriving now.", "text_ar": "تصل الآن."}
    return {"state": "en_route", "at": row["eta_at"], "minutes": mins, "approx": approx,
            "time_local": hm,
            "text_en": f"{'About ' if approx else ''}{hm}" + f" (in {'about ' if approx else ''}{mins} min)",
            "text_ar": f"{'حوالي ' if approx else ''}{hm}" + f" (بعد {'حوالي ' if approx else ''}{ar_minutes(mins)})"}
