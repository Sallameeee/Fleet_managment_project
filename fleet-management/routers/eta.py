"""ETA accuracy + learning admin API (Parts B-C).

  GET   /eta/accuracy                 super admins: the full picture across orgs
                                      (per route, per stop, per source, weekly
                                      trend, learning progress)
  GET   /eta/accuracy/org             org admins (view_reports): the one line for
                                      the Reports page, hidden until meaningful
  PATCH /eta/trips/{trip_id}/test     org admins (manage_trips): "رحلة تجريبية"
  GET   /eta/routes/{route_id}/quality  org admins (manage_routes): route line
                                      quality + stop pins far from it

Every org-scoped query filters by the caller's org_id; the super-admin view keeps
each route under its own org (and module), never pooled across orgs.
"""
from __future__ import annotations

from datetime import datetime, timedelta, timezone
from typing import Optional

from fastapi import APIRouter, Depends, HTTPException, Query, status
from pydantic import BaseModel

import eta_learn as el
import eta_metrics as em
from auth import require_permission, require_super_admin
import demo_runner
from database import supabase

router = APIRouter(prefix="/eta", tags=["eta"])


def _all(q, page: int = 1000, cap: int = 20000) -> list:
    out, start = [], 0
    while start < cap:
        rows = q.range(start, start + page - 1).execute().data or []
        out += rows
        if len(rows) < page:
            break
        start += page
    return out


def _records(since: datetime, org_id: Optional[str] = None, route_id: Optional[str] = None) -> list:
    q = (supabase.table("eta_accuracy").select("org_id, route_id, stop_id, horizon_min, source, made_at, actual_at, error_s, tod, day_type")
         .eq("counted", True).gte("actual_at", since.isoformat()).order("actual_at", desc=False))
    if org_id:
        q = q.eq("org_id", org_id)
    if route_id:
        q = q.eq("route_id", route_id)
    try:
        return _all(q)
    except Exception:
        return []


@router.get("/accuracy")
def accuracy_overview(days: int = Query(56, ge=7, le=180), org_id: Optional[str] = None,
                      _admin: dict = Depends(require_super_admin)):
    """Accuracy of the predicted arrival times, for platform admins."""
    now = datetime.now(timezone.utc)
    recs = _records(now - timedelta(days=days), org_id)
    orgs = {o["id"]: o for o in (supabase.table("organizations").select("id, name, module, slug").execute().data or [])}
    # Simulated trips say nothing about how good the arrival times are: demo
    # organisations appear only when one is asked for by id.
    demo = set() if org_id else demo_runner.org_ids()
    recs = [r for r in recs if r.get("org_id") not in demo]
    routes = {r["id"]: r for r in (supabase.table("routes").select("id, name, org_id").execute().data or [])}
    models = {m["route_id"]: m for m in (supabase.table("eta_models").select("route_id, org_id, trips_learned, samples, computed_at")
                                         .execute().data or [])} if _has("eta_models") else {}
    logs = _all(supabase.table("eta_trip_log").select("trip_id, org_id, route_id, eligible, reasons, learned_at")) if _has("eta_trip_log") else []
    models = {k: m for k, m in models.items() if m.get("org_id") not in demo}
    logs = [x for x in logs if x.get("org_id") not in demo]
    stop_names = {}
    if routes:
        for s in _all(supabase.table("route_stops").select("id, name, stop_order, route_id")):
            stop_names[s["id"]] = s
    h10 = [r for r in recs if r["horizon_min"] == 10]

    def src_block(rows):
        return {s: em.summarize([r for r in rows if r["source"] == s]) for s in em.SOURCES}

    weekly = []
    for wk, _ in sorted(em.group([r for r in recs if r["source"] == "blended"], "week").items()):
        rows = [r for r in recs if em.week_start(r["actual_at"]) == wk]
        weekly.append({"week": wk, **{s: em.summarize([r for r in rows if r["source"] == s]) for s in em.SOURCES}})
    route_rows = []
    route_ids = {r["route_id"] for r in recs if r.get("route_id")} | {m for m in models} | {l["route_id"] for l in logs if l.get("route_id")}
    for rid in route_ids:
        rt = routes.get(rid) or {}
        oid = rt.get("org_id") or (models.get(rid) or {}).get("org_id")
        if org_id and oid != org_id:
            continue
        rr = [r for r in recs if r.get("route_id") == rid]
        rl = [l for l in logs if l.get("route_id") == rid]
        reasons: dict = {}
        for l in rl:
            if not l["eligible"]:
                for x in l.get("reasons") or []:
                    reasons[x] = reasons.get(x, 0) + 1
        stops = []
        for sid in sorted({r["stop_id"] for r in rr}, key=lambda x: (stop_names.get(x) or {}).get("stop_order") or 0):
            sr = [r for r in rr if r["stop_id"] == sid and r["horizon_min"] == 10]
            stops.append({"stop_id": sid, "name": (stop_names.get(sid) or {}).get("name"),
                          "stop_order": (stop_names.get(sid) or {}).get("stop_order"), **src_block(sr)})
        o = orgs.get(oid) or {}
        route_rows.append({"route_id": rid, "route_name": rt.get("name"), "org_id": oid, "org_name": o.get("name"),
                           "module": o.get("module"), "h10": src_block([r for r in rr if r["horizon_min"] == 10]),
                           "all": src_block(rr), "stops": stops,
                           "learning": {"trips_learned": (models.get(rid) or {}).get("trips_learned", 0),
                                        "samples": (models.get(rid) or {}).get("samples", 0),
                                        "model_at": (models.get(rid) or {}).get("computed_at"),
                                        "trips_seen": len(rl), "trips_excluded": sum(1 for l in rl if not l["eligible"]),
                                        "excluded_reasons": reasons}})
    route_rows.sort(key=lambda r: (-(r["h10"]["blended"]["n"] or 0), r["route_name"] or ""))
    excl: dict = {}
    for l in logs:
        if not l["eligible"] and (not org_id or l["org_id"] == org_id):
            for x in l.get("reasons") or []:
                excl[x] = excl.get(x, 0) + 1
    return {"days": days, "generated_at": now.isoformat(), "within_s": em.WITHIN_S,
            "h10": src_block(h10), "horizons": {h: src_block([r for r in recs if r["horizon_min"] == h]) for h in em.HORIZONS},
            "weekly": weekly, "routes": route_rows,
            "learning": {"trips_learned": sum(1 for l in logs if l["eligible"] and (not org_id or l["org_id"] == org_id)),
                         "trips_excluded": sum(1 for l in logs if not l["eligible"] and (not org_id or l["org_id"] == org_id)),
                         "excluded_reasons": excl,
                         "reason_text": {k: {"en": v[0], "ar": v[1]} for k, v in el.REASONS.items()}},
            "orgs": [{"id": o["id"], "name": o["name"], "module": o.get("module")} for o in orgs.values()]}


_has_cache: dict = {}


def _has(table: str) -> bool:
    if table not in _has_cache:
        try:
            supabase.table(table).select("*").limit(1).execute()
            _has_cache[table] = True
        except Exception:
            _has_cache[table] = False
    return _has_cache[table]


@router.get("/accuracy/org")
def accuracy_org_line(current_user: dict = Depends(require_permission("view_reports"))):
    """One line for the org's Reports page: "% of arrivals predicted within
    +/- 2 min (10 minutes ahead)", with a trend. 'collecting' until meaningful."""
    now = datetime.now(timezone.utc)
    recs = _records(now - timedelta(days=56), current_user["org_id"])
    return em.org_line(recs, now=now)


class TestFlagIn(BaseModel):
    is_test: bool


@router.patch("/trips/{trip_id}/test")
def set_trip_test(trip_id: str, body: TestFlagIn, current_user: dict = Depends(require_permission("manage_trips"))):
    """Mark / unmark a trip as a test trip ("رحلة تجريبية"): it then never teaches
    the ETA and never counts in its accuracy."""
    import eta_learning
    rows = supabase.table("trips").select("id, org_id").eq("id", trip_id).eq("org_id", current_user["org_id"]).limit(1).execute().data
    if not rows:
        raise HTTPException(status_code=status.HTTP_404_NOT_FOUND, detail="Trip not found.")
    try:
        res = eta_learning.set_test_flag(trip_id, current_user["org_id"], body.is_test, current_user.get("id"))
    except Exception as exc:
        raise HTTPException(status_code=status.HTTP_503_SERVICE_UNAVAILABLE, detail=f"Could not update the trip: {str(exc)[:120]}")
    if not res.get("ok"):
        raise HTTPException(status_code=status.HTTP_404_NOT_FOUND, detail="Trip not found.")
    v = res.get("verdict") or {}
    return {"trip_id": trip_id, "is_test": res["is_test"], "learns": bool(v.get("eligible")),
            "reasons": [{"code": r, "en": el.REASONS.get(r, (r, r))[0], "ar": el.REASONS.get(r, (r, r))[1]} for r in v.get("reasons") or []]}


@router.get("/routes/{route_id}/quality")
def route_quality(route_id: str, current_user: dict = Depends(require_permission("manage_routes"))):
    """How good the route's drawn line is for tracking, in plain words."""
    import progress_runtime
    import route_runtime
    r = supabase.table("routes").select("id").eq("id", route_id).eq("org_id", current_user["org_id"]).limit(1).execute().data
    if not r:
        raise HTTPException(status_code=status.HTTP_404_NOT_FOUND, detail="Route not found.")
    stops = progress_runtime.load_stops(route_id)
    cfg = progress_runtime.org_config(current_user["org_id"])
    route, _ = route_runtime.load(route_id, stops, cfg["arrive_radius_m"])
    return {"route_id": route_id, **route_runtime.quality_report(route or {"quality": "missing"}, stops)}
