"""The learning ETA's database side: finished trips -> samples -> route model.

* `learn_trip(trip_id)` — idempotent. Reads the trip, its stored pings, stops and
  route line (READ-ONLY: real trips are evidence, never edited), applies the
  cleaning rules (eta_learn.assess_trip), replays the accepted fixes through the
  shared stop rule with the route line, stores the trip's verdict
  (eta_trip_log) and samples (eta_samples), rebuilds the route's model
  (eta_models) and marks the trip's accuracy rows counted / not counted.
* `sweep()` — called by the lifecycle sweeper: learns a few finished trips that
  have no verdict yet (throttled), and drops old prediction snapshots.
* `set_test_flag()` — the admin's "رحلة تجريبية" switch: sets trips.is_test (the
  only write to a trips row, explicitly asked for by an admin) and re-learns.
* `backfill()` — every finished trip once (tests/qa: `python -m eta_learning --backfill`).

Separation: a model is ONE route's; every query filters by route_id and org_id;
a route belongs to one org, so School and University data never meet.
"""
from __future__ import annotations

import logging
import sys
import time
from datetime import datetime, timedelta, timezone
from typing import Optional

import eta_learn as el
import route_runtime
import stop_progress as sp
from database import supabase

log = logging.getLogger("eta_learning")

SWEEP_EVERY_S = 60.0
SWEEP_BATCH = 3
SNAPSHOT_KEEP_DAYS = 14
_last_sweep = 0.0
_avail: Optional[bool] = None


def available() -> bool:
    global _avail
    if _avail is None:
        try:
            supabase.table("eta_trip_log").select("trip_id").limit(1).execute()
            _avail = True
        except Exception:
            _avail = False
    return _avail


def _rows(q) -> list:
    try:
        return q.execute().data or []
    except Exception as exc:
        log.info("eta learning query failed: %s", str(exc)[:160])
        return []


def _pings(trip_id: str) -> list:
    out, start = [], 0
    while True:
        cols = "lat, lng, speed, accuracy, recorded_at, is_outlier, mocked"
        try:
            page = (supabase.table("location_pings").select(cols).eq("trip_id", trip_id)
                    .order("recorded_at", desc=False).range(start, start + 999).execute().data) or []
        except Exception:
            cols = "lat, lng, speed, accuracy, recorded_at, is_outlier"
            page = (supabase.table("location_pings").select(cols).eq("trip_id", trip_id)
                    .order("recorded_at", desc=False).range(start, start + 999).execute().data) or []
        out += page
        if len(page) < 1000:
            return out
        start += 1000


def _names(trip: dict) -> tuple:
    names = []
    if trip.get("driver_id"):
        r = _rows(supabase.table("profiles").select("name, email").eq("id", trip["driver_id"]).limit(1))
        if r:
            names += [r[0].get("name"), r[0].get("email")]
    if trip.get("route_id"):
        r = _rows(supabase.table("routes").select("name").eq("id", trip["route_id"]).limit(1))
        if r:
            names.append(r[0].get("name"))
    if trip.get("vehicle_id"):
        r = _rows(supabase.table("vehicles").select("bus_number, plate_number").eq("id", trip["vehicle_id"]).limit(1))
        if r:
            names += [r[0].get("bus_number"), r[0].get("plate_number")]
    return tuple(n for n in names if n)


def _org_slug(org_id: str) -> str:
    r = _rows(supabase.table("organizations").select("slug").eq("id", org_id).limit(1))
    return (r[0].get("slug") or "") if r else ""


def stops_for(route_id: str) -> list:
    rows = _rows(supabase.table("route_stops").select("id, stop_order, name, lat, lng, dwell_minutes")
                 .eq("route_id", route_id).order("stop_order", desc=False))
    out = []
    for r in rows:
        if r.get("lat") is None or r.get("lng") is None:
            continue
        out.append({**r, "dwell_s": (r.get("dwell_minutes") or 0) * 60 or None})
    return out


def learn_trip(trip_id: str, *, rebuild: bool = True) -> dict:
    """(Re)learn one finished trip. Returns its verdict."""
    cols = "id, org_id, route_id, driver_id, vehicle_id, status, started_at, ended_at, is_test"
    t = _rows(supabase.table("trips").select(cols).eq("id", trip_id).limit(1))
    if not t:
        t = _rows(supabase.table("trips").select("id, org_id, route_id, driver_id, vehicle_id, status, started_at, ended_at")
                  .eq("id", trip_id).limit(1))
    if not t:
        return {"eligible": False, "reasons": ["missing"]}
    trip = t[0]
    route_id = trip.get("route_id")
    stops = stops_for(route_id) if route_id else []
    fixes = _pings(trip_id)
    accepted = [f for f in fixes if not f.get("is_outlier")]
    verdict = el.assess_trip(trip, org_slug=_org_slug(trip["org_id"]), names=_names(trip), fixes=fixes,
                             stops=stops, accepted=accepted)
    samples = []
    if route_id and stops and accepted and verdict["eligible"]:
        import progress_runtime
        cfg = progress_runtime.org_config(trip["org_id"])
        route, _ = route_runtime.load(route_id, stops, cfg["arrive_radius_m"])
        state = el.replay(stops, accepted, cfg, route, trip.get("ended_at"))
        samples = el.extract_samples(stops, el.stop_times(state, stops), route)
        if len(samples) < 1:
            verdict = {**verdict, "eligible": False, "reasons": verdict["reasons"] + ["too_few_stops"]}
            samples = []
    elif not route_id or not stops:
        verdict = {**verdict, "eligible": False, "reasons": verdict["reasons"] + ["too_few_stops"]}
    _write_trip(trip, verdict, samples)
    if rebuild and route_id:
        rebuild_model(route_id, trip["org_id"])
        # A trip whose times are mostly outliers does not teach either.
        mine = _rows(supabase.table("eta_samples").select("outlier").eq("trip_id", trip_id))
        if len(mine) >= 2 and sum(1 for m in mine if m.get("outlier")) >= 0.5 * len(mine):
            verdict = {**verdict, "eligible": False, "reasons": verdict["reasons"] + ["outlier_trip"]}
            _write_trip(trip, verdict, [])
            rebuild_model(route_id, trip["org_id"])
    try:
        supabase.table("eta_accuracy").update({"counted": bool(verdict["eligible"])}).eq("trip_id", trip_id).execute()
    except Exception:
        pass
    return verdict


def _write_trip(trip: dict, verdict: dict, samples: list) -> None:
    supabase.table("eta_samples").delete().eq("trip_id", trip["id"]).execute()
    rows = [{"trip_id": trip["id"], "org_id": trip["org_id"], "route_id": trip["route_id"], "kind": s["kind"],
             "from_stop_id": s["from_stop_id"], "to_stop_id": s["to_stop_id"], "started_at": s["started_at"].isoformat(),
             "day_type": s["day_type"], "tod": s["tod"], "duration_s": round(s["duration_s"], 1),
             "distance_m": None if s.get("distance_m") is None else round(s["distance_m"], 1), "outlier": False}
            for s in samples]
    if rows:
        supabase.table("eta_samples").upsert(rows, on_conflict="trip_id,kind,from_stop_id,to_stop_id").execute()
    supabase.table("eta_trip_log").upsert({
        "trip_id": trip["id"], "org_id": trip["org_id"], "route_id": trip.get("route_id"),
        "eligible": bool(verdict["eligible"]), "reasons": verdict["reasons"], "samples": len(rows),
        "details": verdict.get("stats") or {}, "learned_at": datetime.now(timezone.utc).isoformat()}, on_conflict="trip_id").execute()


def rebuild_model(route_id: str, org_id: str) -> Optional[dict]:
    """Outliers + robust statistics of ONE route (this org's samples only)."""
    rows, start = [], 0
    while True:
        page = _rows(supabase.table("eta_samples").select("id, trip_id, kind, from_stop_id, to_stop_id, started_at, day_type, tod, "
                                                          "duration_s, distance_m, outlier")
                     .eq("route_id", route_id).eq("org_id", org_id).range(start, start + 999))
        rows += page
        if len(page) < 1000:
            break
        start += 1000
    samples = [{**r, "started_at": el._parse(r["started_at"]), "duration_s": float(r["duration_s"])} for r in rows]
    before = {r["id"]: bool(r.get("outlier")) for r in rows}
    el.mark_outliers(samples)
    for s in samples:
        if before.get(s["id"]) != s["outlier"]:
            try:
                supabase.table("eta_samples").update({"outlier": s["outlier"]}).eq("id", s["id"]).execute()
            except Exception:
                pass
    model = el.build_model(samples)
    trips = _rows(supabase.table("eta_trip_log").select("trip_id").eq("route_id", route_id).eq("org_id", org_id).eq("eligible", True))
    supabase.table("eta_models").upsert({"route_id": route_id, "org_id": org_id, "model": model, "trips_learned": len(trips),
                                         "samples": model["samples"], "computed_at": model["computed_at"]},
                                        on_conflict="route_id").execute()
    try:
        import eta_runtime
        eta_runtime.forget_model(route_id)
    except Exception:
        pass
    return model


def sweep(*, now: Optional[datetime] = None) -> int:
    """Learn up to SWEEP_BATCH finished trips without a verdict (newest first),
    once a minute; drop prediction snapshots older than SNAPSHOT_KEEP_DAYS."""
    global _last_sweep
    if time.monotonic() - _last_sweep < SWEEP_EVERY_S or not available():
        return 0
    _last_sweep = time.monotonic()
    now = now or datetime.now(timezone.utc)
    since = (now - timedelta(days=30)).isoformat()
    done = 0
    from module_orgs import without_transport
    cand = _rows(without_transport(supabase.table("trips").select("id").in_("status", ["completed", "cancelled"]).gte("ended_at", since))
                 .order("ended_at", desc=True).limit(60))
    if cand:
        have = {r["trip_id"] for r in _rows(supabase.table("eta_trip_log").select("trip_id").in_("trip_id", [c["id"] for c in cand]))}
        for c in cand:
            if c["id"] in have:
                continue
            try:
                learn_trip(c["id"])
            except Exception as exc:
                log.warning("eta learn %s failed: %s", c["id"], str(exc)[:160])
                try:
                    supabase.table("eta_trip_log").upsert({"trip_id": c["id"], "org_id": _trip_org(c["id"]), "eligible": False,
                                                           "reasons": ["error"], "details": {"error": str(exc)[:200]}},
                                                          on_conflict="trip_id").execute()
                except Exception:
                    pass
            done += 1
            if done >= SWEEP_BATCH:
                break
    try:
        supabase.table("eta_snapshots").delete().lt("made_at", (now - timedelta(days=SNAPSHOT_KEEP_DAYS)).isoformat()).execute()
    except Exception:
        pass
    return done


def _trip_org(trip_id: str) -> Optional[str]:
    r = _rows(supabase.table("trips").select("org_id").eq("id", trip_id).limit(1))
    return r[0]["org_id"] if r else None


def set_test_flag(trip_id: str, org_id: str, is_test: bool, admin_id: Optional[str]) -> dict:
    """The admin switch "رحلة تجريبية". Only for a finished or running trip of the
    admin's own org. Re-learns the trip at once (its samples leave the model)."""
    upd = {"is_test": bool(is_test), "is_test_set_by": admin_id, "is_test_set_at": datetime.now(timezone.utc).isoformat()}
    try:  # migration 064: an admin's decision is final (the automatic test-trip check never changes it)
        import trip_lifecycle
        if trip_lifecycle.has_col("trips", "is_test_source"):
            upd.update(is_test_source="admin", is_test_reasons=None)
    except Exception:
        pass
    res = supabase.table("trips").update(upd).eq("id", trip_id).eq("org_id", org_id).execute()
    if not res.data:
        return {"ok": False}
    verdict = learn_trip(trip_id) if available() else {"eligible": not is_test, "reasons": ["marked_test"] if is_test else []}
    return {"ok": True, "is_test": bool(is_test), "verdict": verdict}


def backfill(limit: int = 1000) -> dict:
    """Learn every finished trip once (read-only on trips / pings)."""
    out = {"trips": 0, "eligible": 0, "reasons": {}}
    rows = _rows(supabase.table("trips").select("id, route_id, org_id").in_("status", ["completed", "cancelled"])
                 .order("started_at", desc=False).limit(limit))
    routes = set()
    for r in rows:
        v = learn_trip(r["id"], rebuild=False)
        out["trips"] += 1
        out["eligible"] += bool(v.get("eligible"))
        for x in v.get("reasons") or []:
            out["reasons"][x] = out["reasons"].get(x, 0) + 1
        if r.get("route_id"):
            routes.add((r["route_id"], r["org_id"]))
    for rid, oid in routes:
        rebuild_model(rid, oid)
    out["routes"] = len(routes)
    return out


if __name__ == "__main__":
    logging.basicConfig(level=logging.INFO)
    if "--backfill" in sys.argv:
        print(backfill())
