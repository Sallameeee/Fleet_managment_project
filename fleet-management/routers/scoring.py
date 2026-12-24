"""Driver evaluation API (docs/driver-scoring-design.md).

  GET   /scoring/overview                  ranking of the week (view_reports)
  GET   /scoring/subjects/{kind}/{id}      one person: breakdown, weeks, trips (view_reports)
  GET   /scoring/trips/{trip_id}           how one trip was judged (view_reports; Trip debug)
  POST  /scoring/exclusions                exclude a trip / missed assignment, with a reason (manage_trips)
  POST  /scoring/exclusions/{id}/restore   undo it; the row is kept (manage_trips)
  GET   /scoring/report                    the weekly management report (view_reports)
  GET   /scoring/highlight                 best of the week + who needs attention (view_tracking)
  GET   /scoring/settings                  presets, weights, bounds, visibility (view_reports)
  PUT   /scoring/settings                  save them (manage_settings), weeks recomputed
  POST  /scoring/recompute                 recompute the organisation now (manage_settings)
  GET   /scoring/me                        the driver's own evaluation, per the organisation's visibility

Every query filters by the caller's org_id. School organisations have two
kinds of people (bus drivers and supervisors); a University has drivers.
"""
from __future__ import annotations

from datetime import date, datetime, timedelta, timezone
from typing import Optional

from fastapi import APIRouter, Depends, HTTPException, Query
from pydantic import BaseModel, Field

import driver_scoring as ds
import driver_scoring_runtime as rt
import driver_scoring_text as tx
from auth import require_permission, require_role
from database import supabase

router = APIRouter(prefix="/scoring", tags=["scoring"])


def _rows(q) -> list:
    try:
        return q.execute().data or []
    except Exception:
        return []


def _need() -> None:
    if not rt.available():
        raise HTTPException(status_code=503, detail="The driver evaluation is not set up yet (migration 055).")


def _module(org_id: str) -> str:
    return rt.org_row(org_id).get("module") or "university"


def _kinds(module: str) -> list:
    return ["bus_driver", "supervisor"] if module == "school" else ["driver"]


def _people(org_id: str, kind: str) -> dict:
    if kind == "bus_driver":
        return {r["id"]: r.get("name") for r in _rows(supabase.table("bus_drivers").select("id, name").eq("org_id", org_id))}
    return {r["id"]: r.get("name") for r in _rows(supabase.table("profiles").select("id, name, role, is_active")
                                                    .eq("org_id", org_id).eq("role", "driver"))}


def _week(param: Optional[str]) -> date:
    if param:
        try:
            return ds.week_start(date.fromisoformat(param[:10]))
        except ValueError:
            raise HTTPException(status_code=422, detail="week must be a date (YYYY-MM-DD)")
    return ds.week_start(datetime.now(ds.LOCAL_TZ).date())


def _week_rows(org_id: str, ws: date, kind: Optional[str] = None) -> list:
    q = supabase.table("driver_scores").select("*").eq("org_id", org_id).eq("period", "week").eq("period_start", ws.isoformat())
    if kind:
        q = q.eq("subject_kind", kind)
    return _rows(q)


def _weeks_available(org_id: str) -> list:
    rows = _rows(supabase.table("driver_scores").select("period_start").eq("org_id", org_id).eq("period", "week")
                 .order("period_start", desc=True).limit(400))
    return sorted({r["period_start"] for r in rows}, reverse=True)[:16]


def _row_out(r: dict, names: dict) -> dict:
    f = r.get("factors") or {}
    return {"kind": r["subject_kind"], "id": r["subject_id"], "name": names.get(r["subject_id"]) or "—",
            "status": r["status"], "score": r.get("score"), "stars": r.get("stars"), "rank": r.get("rank"),
            "rank_of": r.get("rank_of"), "trend": r.get("trend"), "trend_delta": r.get("trend_delta"),
            "trips": r.get("trips") or 0, "days": r.get("days") or 0, "min_trips": f.get("min_trips"),
            "headline": f.get("headline"), "cap": f.get("cap"), "computed_at": r.get("computed_at")}


@router.get("/overview")
def overview(kind: Optional[str] = None, week: Optional[str] = None,
             current_user: dict = Depends(require_permission("view_reports"))):
    _need()
    org_id = current_user["org_id"]
    module = _module(org_id)
    kinds = _kinds(module)
    kind = kind if kind in kinds else kinds[0]
    ws = _week(week)
    names = _people(org_id, kind)
    rows = [_row_out(r, names) for r in _week_rows(org_id, ws, kind)]
    seen = {r["id"] for r in rows}
    cfg = rt.org_cfg(org_id)
    if ws == ds.week_start(datetime.now(ds.LOCAL_TZ).date()):
        for pid, name in names.items():
            if pid not in seen and not str(name or "").lower().startswith("qa_ "):
                rows.append({"kind": kind, "id": pid, "name": name or "—", "status": "pending", "score": None, "stars": None,
                             "rank": None, "rank_of": None, "trend": None, "trend_delta": None, "trips": 0, "days": 0,
                             "min_trips": cfg["min_trips"], "headline": tx.headline("pending", None, {}, 0, cfg["min_trips"], None),
                             "cap": None, "computed_at": None})
    rows.sort(key=lambda r: (r["status"] != "rated", r["rank"] or 999, -(r["trips"] or 0), str(r["name"])))
    computed = max((r["computed_at"] for r in rows if r.get("computed_at")), default=None)
    return {"module": module, "kind": kind, "kinds": kinds, "week": ws.isoformat(),
            "week_end": (ws + timedelta(days=6)).isoformat(), "weeks": _weeks_available(org_id), "rows": rows,
            "computed_at": computed, "min_trips": cfg["min_trips"], "preset": cfg["preset"]}


def _route_names(org_id: str) -> dict:
    return {r["id"]: r.get("name") for r in _rows(supabase.table("routes").select("id, name").eq("org_id", org_id))}


def _trip_out(r: dict, routes: dict, kind: str) -> dict:
    m = r.get("measures") or {}
    facts = r.get("facts") or []
    own = ds.OWNERS.get(m.get("module") or "university", {}).get(kind, ds.CRITERIA)
    return {"trip_id": r["trip_id"], "date": r.get("trip_date"), "started_at": r.get("started_at"),
            "route": routes.get(r.get("route_id")), "status": r.get("status"), "excluded": r.get("excluded_reasons") or [],
            "total": (r.get("totals") or {}).get(kind),
            "criteria": {c: v.get("score") for c, v in (r.get("criteria") or {}).items() if c in own},
            "facts": [{**f, **tx.fact_text(f)} for f in facts if f.get("crit") in own],
            "decisions": [{**d, **tx.decision_text(d)} for d in r.get("decisions") or []]}


@router.get("/subjects/{kind}/{subject_id}")
def subject(kind: str, subject_id: str, week: Optional[str] = None,
            current_user: dict = Depends(require_permission("view_reports"))):
    _need()
    org_id = current_user["org_id"]
    module = _module(org_id)
    if kind not in _kinds(module):
        raise HTTPException(status_code=404, detail="Unknown evaluation kind for this organisation.")
    names = _people(org_id, kind)
    if subject_id not in names:
        raise HTTPException(status_code=404, detail="No such person in your organisation.")
    ws = _week(week)
    cfg = rt.org_cfg(org_id)
    series = _rows(supabase.table("driver_scores").select("period_start, status, score, stars, rank, rank_of, trips")
                   .eq("org_id", org_id).eq("period", "week").eq("subject_kind", kind).eq("subject_id", subject_id)
                   .order("period_start", desc=True).limit(12))
    cur = next(iter(_rows(supabase.table("driver_scores").select("*").eq("org_id", org_id).eq("period", "week")
                          .eq("subject_kind", kind).eq("subject_id", subject_id).eq("period_start", ws.isoformat()))), None)
    col = "bus_driver_id" if kind == "bus_driver" else "driver_id"
    since = (ds.week_end_utc(ws) - timedelta(weeks=cfg["window_weeks"])).isoformat()
    trips = _rows(supabase.table("driver_trip_scores").select("trip_id, route_id, trip_date, started_at, status, excluded_reasons, "
                                                              "criteria, facts, decisions, totals, measures")
                  .eq("org_id", org_id).eq(col, subject_id).gte("started_at", since).lt("started_at", ds.week_end_utc(ws).isoformat())
                  .order("started_at", desc=True).limit(200))
    routes = _route_names(org_id)
    tout = [_trip_out(t, routes, kind) for t in trips]
    excl = _rows(supabase.table("driver_score_exclusions").select("*").eq("org_id", org_id)
                 .in_("trip_id", [t["trip_id"] for t in trips] or ["00000000-0000-0000-0000-000000000000"]))
    f = (cur or {}).get("factors") or {}
    missed = []
    if f.get("missed"):
        for a in _rows(supabase.table("assignments").select("id, trip_date, start_time, route_id").eq("org_id", org_id).in_("id", f["missed"])):
            missed.append({"assignment_id": a["id"], "date": a.get("trip_date"), "start_time": str(a.get("start_time") or "")[:5],
                           "route": routes.get(a.get("route_id"))})
    crit = []
    for c, v in ((cur or {}).get("criteria") or {}).items():
        crit.append({"key": c, "name": dict(zip(("ar", "en"), tx.CRIT_NAMES[c])), "score": v.get("score"), "raw": v.get("raw"),
                     "weight": v.get("weight"), "impact": v.get("impact"), "trips": v.get("trips")})
    crit.sort(key=lambda x: -(x["weight"] or 0))
    return {"kind": kind, "id": subject_id, "name": names.get(subject_id), "module": module, "week": ws.isoformat(),
            "current": _row_out(cur, names) if cur else None, "criteria": crit,
            "positive": f.get("positive") or [], "negative": f.get("negative") or [], "tips": f.get("tips") or [],
            "best": f.get("best") or [], "worst": f.get("worst") or [], "missed": missed,
            "series": [{"week": s["period_start"], "status": s["status"], "score": s.get("score"), "stars": s.get("stars"),
                        "rank": s.get("rank"), "rank_of": s.get("rank_of"), "trips": s.get("trips")} for s in reversed(series)],
            "trips": tout, "exclusions": excl, "window_weeks": cfg["window_weeks"], "prior": cfg["prior"],
            "strictness": ds.STRICTNESS}


@router.get("/trips/{trip_id}")
def trip_scoring(trip_id: str, current_user: dict = Depends(require_permission("view_reports"))):
    _need()
    org_id = current_user["org_id"]
    r = _rows(supabase.table("driver_trip_scores").select("*").eq("trip_id", trip_id).eq("org_id", org_id).limit(1))
    excl = _rows(supabase.table("driver_score_exclusions").select("*").eq("org_id", org_id).eq("trip_id", trip_id)
                 .order("created_at", desc=True))
    if not r:
        return {"trip_id": trip_id, "measured": False, "exclusions": excl}
    t = r[0]
    m = t.get("measures") or {}
    out = {"trip_id": trip_id, "measured": True, "status": t.get("status"), "module": m.get("module"),
           "excluded": [{"code": c, **dict(zip(("ar", "en"), tx.EXCLUDED.get(c, (c, c))))} for c in t.get("excluded_reasons") or []],
           "totals": t.get("totals") or {}, "criteria": [], "facts": [{**f, **tx.fact_text(f)} for f in t.get("facts") or []],
           "decisions": [{**d, **tx.decision_text(d)} for d in t.get("decisions") or []], "exclusions": excl,
           "scored_at": t.get("scored_at"), "measured_at": t.get("measured_at"),
           "subjects": [{"kind": k, "id": i} for k, i in ds.subjects_of(m)]}
    for c, v in (t.get("criteria") or {}).items():
        out["criteria"].append({"key": c, "name": dict(zip(("ar", "en"), tx.CRIT_NAMES[c])), "score": v.get("score")})
    return out


class ExclusionIn(BaseModel):
    trip_id: Optional[str] = None
    assignment_id: Optional[str] = None
    reason: str = Field(..., min_length=3, max_length=500)


@router.post("/exclusions")
def exclude(body: ExclusionIn, current_user: dict = Depends(require_permission("manage_trips"))):
    _need()
    if bool(body.trip_id) == bool(body.assignment_id):
        raise HTTPException(status_code=422, detail="Give either trip_id or assignment_id.")
    res = rt.set_exclusion(current_user["org_id"], trip_id=body.trip_id, assignment_id=body.assignment_id,
                           reason=body.reason, admin_id=current_user.get("id"))
    if not res["ok"]:
        raise HTTPException(status_code=404 if res["error"] == "not_found" else 409,
                            detail="Not found in your organisation." if res["error"] == "not_found" else "Already excluded.")
    return res


class RestoreIn(BaseModel):
    note: Optional[str] = Field(None, max_length=500)


@router.post("/exclusions/{exclusion_id}/restore")
def restore(exclusion_id: str, body: Optional[RestoreIn] = None, current_user: dict = Depends(require_permission("manage_trips"))):
    _need()
    res = rt.restore_exclusion(current_user["org_id"], exclusion_id, current_user.get("id"), (body.note if body else None))
    if not res["ok"]:
        raise HTTPException(status_code=404 if res["error"] == "not_found" else 409, detail=res["error"])
    return res


def _eta_line(org_id: str) -> dict:
    try:
        import eta_metrics as em
        from routers.eta import _records
        recs = _records(datetime.now(timezone.utc) - timedelta(days=56), org_id)
        return em.org_line([r for r in recs if r.get("org_id") == org_id])
    except Exception:
        return {"ready": False}


@router.get("/report")
def weekly_report(week: Optional[str] = None, kind: Optional[str] = None,
                  current_user: dict = Depends(require_permission("view_reports"))):
    """The weekly management report. Default: the last COMPLETE week."""
    _need()
    org_id = current_user["org_id"]
    org = _rows(supabase.table("organizations").select("id, name, module, logo_url").eq("id", org_id).limit(1))
    org = org[0] if org else {"name": "", "module": "university"}
    module = org.get("module") or "university"
    kinds = _kinds(module)
    kind = kind if kind in kinds else kinds[0]
    this_ws = ds.week_start(datetime.now(ds.LOCAL_TZ).date())
    ws = _week(week) if week else this_ws - timedelta(days=7)
    end = ds.week_end_utc(ws)
    start = end - timedelta(days=7)
    names = _people(org_id, kind)
    rows = [_row_out(r, names) for r in _week_rows(org_id, ws, kind)]
    rated = sorted([r for r in rows if r["status"] == "rated"], key=lambda r: r["rank"] or 999)
    pending = [r for r in rows if r["status"] != "rated"]
    tr = _rows(supabase.table("driver_trip_scores").select("trip_id, status, criteria, facts, measures, totals")
               .eq("org_id", org_id).gte("started_at", start.isoformat()).lt("started_at", end.isoformat()))
    scored = [t for t in tr if t.get("status") == "scored"]
    starts = [f["code"] for t in scored for f in t.get("facts") or [] if f["code"] in ("on_time_start", "late_start", "early_start")]
    arrivals = on_arr = 0
    for t in scored:
        m = t.get("measures") or {}
        for s in m.get("stops") or []:
            if s.get("timetable") and s.get("arrival") and s.get("status") in ("visited", "passed"):
                sch = ds._at_local(m.get("date"), ds._hm(s["timetable"]))
                if sch is None:
                    continue
                late = (ds._p(s["arrival"]) - sch).total_seconds() / 60.0
                if abs(late) > 120:
                    continue
                arrivals += 1
                on_arr += late <= 5
    speeding = sum(1 for t in scored for f in t.get("facts") or [] if f["code"] == "speeding")
    skipped = sum(1 for t in scored for f in t.get("facts") or [] if f["code"] in ("stop_skipped", "stop_passed"))
    excluded = sum(1 for t in tr if t.get("status") == "excluded")
    improved = sorted([r for r in rated if (r.get("trend_delta") or 0) >= 2], key=lambda r: -(r["trend_delta"] or 0))
    attention = [r for r in rated if (r.get("stars") or 5) <= 3 or (r.get("trend_delta") or 0) <= -5 or r.get("cap")]
    attention.sort(key=lambda r: (r.get("score") or 0))
    prev = {r["subject_id"]: r for r in _week_rows(org_id, ws - timedelta(days=7), kind)}
    avg = round(sum(r["score"] for r in rated) / len(rated), 1) if rated else None
    pavg_rows = [p for p in prev.values() if p.get("status") == "rated" and p.get("score") is not None]
    pavg = round(sum(float(p["score"]) for p in pavg_rows) / len(pavg_rows), 1) if pavg_rows else None
    return {"org": {"name": org.get("name"), "module": module, "logo_url": org.get("logo_url")}, "kind": kind, "kinds": kinds,
            "week": ws.isoformat(), "week_end": (ws + timedelta(days=6)).isoformat(), "is_complete": ws < this_ws,
            "weeks": _weeks_available(org_id),
            "summary": {"trips": len(scored), "excluded": excluded, "people": len(rows), "rated": len(rated),
                        "average": avg, "average_prev": pavg,
                        "on_time_start_pct": round(100 * starts.count("on_time_start") / len(starts)) if starts else None,
                        "on_time_start_n": len(starts),
                        "on_time_arrival_pct": round(100 * on_arr / arrivals) if arrivals else None, "arrivals_n": arrivals,
                        "speeding": speeding, "stops_missed": skipped},
            "eta": _eta_line(org_id), "ranking": rated, "pending": pending, "improved": improved[:5],
            "attention": attention[:5], "email": False,
            "generated_at": datetime.now(timezone.utc).isoformat()}


@router.get("/highlight")
def highlight(current_user: dict = Depends(require_permission("view_tracking"))):
    if not rt.available():
        return {"ready": False}
    org_id = current_user["org_id"]
    module = _module(org_id)
    kind = _kinds(module)[0]
    ws = _week(None)
    names = _people(org_id, kind)
    rows = [_row_out(r, names) for r in _week_rows(org_id, ws, kind)]
    rated = sorted([r for r in rows if r["status"] == "rated"], key=lambda r: r["rank"] or 999)
    attention = sorted([r for r in rated if (r.get("stars") or 5) <= 3 or (r.get("trend_delta") or 0) <= -5 or r.get("cap")],
                       key=lambda r: r.get("score") or 0)
    return {"ready": True, "kind": kind, "week": ws.isoformat(), "best": rated[0] if rated else None,
            "attention": attention[:3], "rated": len(rated), "pending": sum(1 for r in rows if r["status"] != "rated")}


@router.get("/settings")
def get_settings(current_user: dict = Depends(require_permission("view_reports"))):
    org_id = current_user["org_id"]
    row = rt.org_row(org_id)
    cfg = rt.org_cfg(org_id, row)
    saved = ((row.get("log_settings") or {}).get("driver_scoring") if isinstance(row.get("log_settings"), dict) else None) or {}
    return {"effective": cfg, "saved": saved, "presets": ds.PRESETS, "bounds": {k: list(v) for k, v in ds.BOUNDS.items()},
            "weight_bounds": list(ds.WEIGHT_BOUNDS), "criteria": [{"key": c, "group": ds.GROUP[c],
                                                                   "name": dict(zip(("ar", "en"), tx.CRIT_NAMES[c]))} for c in ds.CRITERIA],
            "owners": {k: list(v) for k, v in ds.OWNERS.get(row.get("module") or "university", {}).items()},
            "defaults": {k: v for k, v in ds.DEFAULTS.items() if k != "weights"}, "available": rt.available()}


class SettingsIn(BaseModel):
    preset: Optional[str] = None
    weights: Optional[dict] = None
    speed_limit_kmh: Optional[float] = None
    start_grace_min: Optional[float] = None
    start_zero_min: Optional[float] = None
    early_grace_min: Optional[float] = None
    stop_early_grace_min: Optional[float] = None
    running_tolerance: Optional[float] = None
    running_zero_excess: Optional[float] = None
    pass_weight: Optional[float] = None
    auto_end_deduction: Optional[float] = None
    count_missed: Optional[bool] = None
    min_trips: Optional[int] = None
    min_days: Optional[int] = None
    window_weeks: Optional[int] = None
    half_life_weeks: Optional[float] = None
    shrink_trips: Optional[float] = None
    prior: Optional[float] = None
    severe_cap: Optional[bool] = None
    severe_cap_count: Optional[int] = None
    severe_cap_days: Optional[int] = None
    severe_cap_score: Optional[float] = None
    driver_sees_score: Optional[bool] = None
    driver_sees_rank: Optional[bool] = None
    leaderboard_top3: Optional[bool] = None


@router.put("/settings")
def put_settings(body: SettingsIn, current_user: dict = Depends(require_permission("manage_settings"))):
    org_id = current_user["org_id"]
    data = {k: v for k, v in body.model_dump().items() if v is not None}
    if "preset" in data and data["preset"] not in ds.PRESETS and data["preset"] != "custom":
        raise HTTPException(status_code=422, detail="Unknown preset.")
    if data.get("preset") in ds.PRESETS and "weights" not in data:
        data["weights"] = None
    saved = rt.save_settings(org_id, data)
    if rt.available():
        rt.recompute_async(org_id, history_weeks=rt.HISTORY_WEEKS)
    return {"saved": saved, "effective": rt.org_cfg(org_id), "recomputing": rt.available()}


@router.post("/recompute")
def recompute(history_weeks: int = Query(0, ge=0, le=12), current_user: dict = Depends(require_permission("manage_settings"))):
    _need()
    return rt.recompute_org(current_user["org_id"], history_weeks=history_weeks)


@router.get("/me")
def me(current_user: dict = Depends(require_role("driver"))):
    """The driver's (University) or supervisor's (School) own evaluation:
    stars, score, trend, strengths, 1-3 tips, recent trips. Rank and the top-3
    board only when the organisation switched them on. Never anyone's low rank."""
    org_id, uid = current_user["org_id"], current_user["id"]
    module = _module(org_id)
    cfg = rt.org_cfg(org_id)
    if module not in ds.OWNERS or not cfg["driver_sees_score"] or not rt.available():
        return {"enabled": False}
    kind = "supervisor" if module == "school" else "driver"
    ws = _week(None)
    r = next(iter(_rows(supabase.table("driver_scores").select("*").eq("org_id", org_id).eq("period", "week")
                        .eq("subject_kind", kind).eq("subject_id", uid).eq("period_start", ws.isoformat()))), None)
    f = (r or {}).get("factors") or {}
    out = {"enabled": True, "module": module, "kind": kind, "week": ws.isoformat(),
           "status": (r or {}).get("status") or "pending", "score": (r or {}).get("score"), "stars": (r or {}).get("stars"),
           "trend": (r or {}).get("trend"), "trend_delta": (r or {}).get("trend_delta"),
           "trips": (r or {}).get("trips") or 0, "min_trips": f.get("min_trips") or cfg["min_trips"],
           "strengths": f.get("positive") or [], "tips": f.get("tips") or [],
           "criteria": [{"key": c, "name": dict(zip(("ar", "en"), tx.CRIT_NAMES[c])), "score": v.get("score")}
                        for c, v in ((r or {}).get("criteria") or {}).items() if v.get("score") is not None],
           "rank": None, "rank_of": None, "leaderboard": None}
    if cfg["driver_sees_rank"] and r and r.get("status") == "rated":
        out["rank"], out["rank_of"] = r.get("rank"), r.get("rank_of")
    if cfg["leaderboard_top3"]:
        names = _people(org_id, kind)
        top = sorted([x for x in _week_rows(org_id, ws, kind) if x.get("status") == "rated"], key=lambda x: x.get("rank") or 999)[:3]
        out["leaderboard"] = [{"rank": x["rank"], "name": names.get(x["subject_id"]) or "—", "stars": x.get("stars"),
                               "me": x["subject_id"] == uid} for x in top]
    routes = _route_names(org_id)
    recent = _rows(supabase.table("driver_trip_scores").select("trip_id, route_id, trip_date, started_at, status, totals, facts")
                   .eq("org_id", org_id).eq("driver_id", uid).eq("status", "scored").order("started_at", desc=True).limit(6))
    own = ds.OWNERS[module][kind]
    out["recent"] = []
    for t in recent:
        fs = [f for f in t.get("facts") or [] if f.get("crit") in own]
        worst = min(fs, key=lambda f: f.get("impact") or 0, default=None)
        note = tx.fact_text(worst) if worst and (worst.get("impact") or 0) < 0 else None
        out["recent"].append({"date": t.get("trip_date"), "route": routes.get(t.get("route_id")),
                              "total": (t.get("totals") or {}).get(kind), "note": note})
    return out
