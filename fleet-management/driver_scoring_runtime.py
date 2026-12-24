"""The driver evaluation's database side (rules: driver_scoring.py).

* `measure_trip(trip_id)` — once per finished trip: reads its stored fixes,
  stops, route line, alerts, app events and assignment (READ-ONLY: real trips
  are evidence, never edited) and stores what happened
  (driver_trip_scores.measures).
* `recompute_org(org_id)` — judges the organisation's trips as of now and
  writes the trip results and this week's (and today's) row per person;
  `history_weeks` also recomputes past weeks, each as of its own end.
* `sweep()` — called by the 30 s lifecycle sweeper after the ETA learner:
  measures a few finished trips a minute, recomputes the organisations they
  belong to, and every organisation's current week once an hour (missed trips
  and the week rollover need no new trip). No new pipeline, no new service.
* `set_exclusion()` / `restore_exclusion()` — the admin's audited "exclude
  from the evaluation", then the affected weeks are recomputed.

Separation: every query of trips, measures, assignments, exclusions and rows
filters by ONE org_id; only `_outages()` looks across organisations, to
recognise our own server being down for everybody.
"""
from __future__ import annotations

import logging
import threading
import time
from datetime import datetime, timedelta, timezone
from typing import Optional

import driver_scoring as ds
from database import supabase

log = logging.getLogger("driver_scoring")

SWEEP_EVERY_S = 60.0
MEASURE_BATCH = 4
ORG_REFRESH_S = 3600.0
HISTORY_WEEKS = 12
_last_sweep = 0.0
_last_org: dict = {}
_avail: Optional[bool] = None
_outage_cache: dict = {"at": 0.0, "val": []}
_lock = threading.Lock()

EVENT_TYPES = ("app.start", "ready.check", "ready.skip", "ready.override", "ready.trip_broken", "svc.restarted",
               "gps.stall", "queue.error", "lifecycle.app_closed")


def available() -> bool:
    global _avail
    if _avail is None:
        try:
            supabase.table("driver_trip_scores").select("trip_id").limit(1).execute()
            _avail = True
        except Exception:
            _avail = False
    return _avail


def _rows(q) -> list:
    try:
        return q.execute().data or []
    except Exception as exc:
        log.info("driver scoring query failed: %s", str(exc)[:160])
        return []


def _all(build, page: int = 1000, cap: int = 50000) -> list:
    out, start = [], 0
    while start < cap:
        try:
            rows = build().range(start, start + page - 1).execute().data or []
        except Exception as exc:
            log.info("driver scoring paged query failed: %s", str(exc)[:160])
            break
        out += rows
        if len(rows) < page:
            break
        start += page
    return out


# ── organisation settings ───────────────────────────────────────────────────

def org_row(org_id: str) -> dict:
    r = _rows(supabase.table("organizations").select("id, slug, module, log_settings").eq("id", org_id).limit(1))
    return r[0] if r else {"id": org_id, "module": "university", "log_settings": {}}


def org_cfg(org_id: str, row: Optional[dict] = None) -> dict:
    row = row or org_row(org_id)
    ls = row.get("log_settings") if isinstance(row.get("log_settings"), dict) else {}
    speed = None
    sp_ = ls.get("speeding") if isinstance(ls.get("speeding"), dict) else None
    if sp_ and sp_.get("threshold") is not None:
        speed = sp_.get("threshold")
    return ds.config(ls.get("driver_scoring"), module=row.get("module") or "university", edit_logs_speed=speed)


def save_settings(org_id: str, overrides: dict) -> dict:
    """Store the evaluation settings (clamped) inside log_settings.driver_scoring."""
    row = org_row(org_id)
    ls = dict(row.get("log_settings") or {}) if isinstance(row.get("log_settings"), dict) else {}
    cfg = ds.config(overrides, module=row.get("module") or "university")
    keep = {"preset": cfg["preset"] if cfg["preset"] in ds.PRESETS else (overrides.get("preset") or "balanced")}
    if cfg["preset"] == "custom" or (isinstance(overrides.get("weights"), dict) and overrides["weights"]):
        keep["weights"] = cfg["weights"]
    for k in list(ds.BOUNDS) + list(ds.BOOL_KEYS):
        if k in overrides and overrides[k] is not None:
            keep[k] = cfg[k]
    if overrides.get("speed_limit_kmh") is None:
        keep.pop("speed_limit_kmh", None)
    if overrides.get("pass_weight") is None:
        keep.pop("pass_weight", None)
    ls["driver_scoring"] = keep
    supabase.table("organizations").update({"log_settings": ls}).eq("id", org_id).execute()
    return keep


# ── 1. measure ──────────────────────────────────────────────────────────────

def _pings(trip_id: str) -> list:
    def build(cols):
        return lambda: (supabase.table("location_pings").select(cols).eq("trip_id", trip_id).order("recorded_at", desc=False))
    try:
        return _all(build("lat, lng, speed, accuracy, recorded_at, created_at, is_outlier, mocked"))
    except Exception:
        return _all(build("lat, lng, speed, accuracy, recorded_at, created_at, is_outlier"))


def collect(trip_id: str) -> Optional[dict]:
    """READ-ONLY: one finished trip, measured (nothing is written)."""
    import eta_learning
    import progress_runtime
    import route_runtime
    cols = "id, org_id, assignment_id, driver_id, route_id, vehicle_id, status, started_at, ended_at, end_reason, start_mode, is_test, created_at"
    t = _rows(supabase.table("trips").select(cols).eq("id", trip_id).limit(1))
    if not t:
        return None
    trip = t[0]
    row = org_row(trip["org_id"])
    module = row.get("module") or "university"
    stops = []
    route = None
    route_start = None
    if trip.get("route_id"):
        stops = [s for s in _rows(supabase.table("route_stops").select("id, stop_order, name, lat, lng, dwell_minutes, arrival_time")
                                  .eq("route_id", trip["route_id"]).order("stop_order", desc=False))
                 if s.get("lat") is not None and s.get("lng") is not None]
        r = _rows(supabase.table("routes").select("start_time").eq("id", trip["route_id"]).limit(1))
        route_start = r[0].get("start_time") if r else None
    stop_cfg = progress_runtime.org_config(trip["org_id"])
    if stops:
        route, _ = route_runtime.load(trip["route_id"], stops, stop_cfg["arrive_radius_m"])
    asg = None
    if trip.get("assignment_id"):
        a = _rows(supabase.table("assignments").select("id, start_time, end_time, trip_date, bus_driver_id")
                  .eq("id", trip["assignment_id"]).limit(1))
        asg = a[0] if a else None
    # The alert engine's events (alert_events): the same episodes the Alerts page
    # and the trip page show — one per off-route / wrong-way / speeding episode.
    # Every trip the engine watched has at least its trip_started event; a trip
    # with none (before the engine, or with it off) keeps the earlier measure:
    # speeding from the GPS fixes and off-route / wrong-way from the old alerts.
    import event_engine
    evs = _rows(supabase.table(event_engine.TABLE).select("type, lat, lng, started_at, duration_s, peak_value, limit_value, resolution")
                .eq("trip_id", trip_id).in_("type", ["off_route", "wrong_way", "speeding", "trip_started"]))
    if evs:
        # An alert the admin marked as a false alarm or a test never counts against the driver.
        evs = [e for e in evs if e.get("resolution") not in ("false_alarm", "test")]
        alerts = [{"type": e["type"], "lat": e.get("lat"), "lng": e.get("lng"), "occurred_at": e.get("started_at")}
                  for e in evs if e["type"] in ("off_route", "wrong_way")]
        speed_events: Optional[list] = [e for e in evs if e["type"] == "speeding"]
    else:
        alerts = _rows(supabase.table("alerts").select("type, lat, lng, occurred_at").eq("trip_id", trip_id)
                       .in_("type", ["off_route", "wrong_way"]))
        speed_events = None
    events = _rows(supabase.table("trip_events").select("type, occurred_at, payload").eq("trip_id", trip_id)
                   .in_("type", list(EVENT_TYPES)))
    sil = None
    try:  # the one silence classifier (silence.py) decides what a gap was
        import silence
        if silence.enabled():
            sil = silence.load(trip_id)
    except Exception:
        sil = None
    cov = None
    try:  # the trip's data coverage (trip_summary) — never judge on data we do not have
        tr = _rows(supabase.table("trips").select("summary").eq("id", trip_id).limit(1))
        c = ((tr[0].get("summary") or {}).get("coverage") or {}) if tr else {}
        cov = float(c["pct"]) / 100.0 if c.get("pct") is not None else None
    except Exception:
        cov = None
    m = ds.extract_measures(trip, module=module, fixes=_pings(trip_id), stops=stops, route=route, stop_cfg=stop_cfg,
                            assignment=asg, route_start_time=route_start, alerts=alerts, events=events,
                            org_slug=row.get("slug") or "", names=eta_learning._names(trip), speed_events=speed_events,
                            silence_data=sil, coverage=cov)
    return {"trip": trip, "assignment": asg, "measures": m}


def measure_trip(trip_id: str) -> Optional[dict]:
    got = collect(trip_id)
    if not got:
        return None
    trip, asg, m = got["trip"], got["assignment"], got["measures"]
    supabase.table("driver_trip_scores").upsert({
        "trip_id": trip_id, "org_id": trip["org_id"], "driver_id": trip.get("driver_id"),
        "bus_driver_id": (asg or {}).get("bus_driver_id"), "route_id": trip.get("route_id"), "trip_date": m.get("date"),
        "started_at": m.get("started_at"), "rules_version": ds.RULES_VERSION, "measures": m, "status": "measured",
        "measured_at": datetime.now(timezone.utc).isoformat()}, on_conflict="trip_id").execute()
    return m


# ── 2. recompute ────────────────────────────────────────────────────────────

def _outages(now: datetime) -> list:
    """Our own outages (all organisations, judged on our system, never on drivers)."""
    if time.monotonic() - _outage_cache["at"] < 600 and _outage_cache.get("now") and abs((now - _outage_cache["now"]).days) < 1:
        return _outage_cache["val"]
    since = (now - timedelta(weeks=HISTORY_WEEKS + 12)).isoformat()
    rows = _all(lambda: supabase.table("driver_trip_scores").select("measures").gte("started_at", since).order("started_at", desc=False))
    iv, eps = [], []
    for r in rows:
        m = r.get("measures") or {}
        if m.get("simulated") or not m.get("started_at") or not m.get("ended_at"):
            continue
        iv.append((m["started_at"], m["ended_at"]))
        eps += [(e["start"], e["end"]) for e in m.get("episodes") or [] if e.get("kind") == "late"]
    val = ds.outage_windows(iv, eps)
    _outage_cache.update(at=time.monotonic(), val=val, now=now)
    return val


def exclusions(org_id: str) -> dict:
    out = {}
    for r in _rows(supabase.table("driver_score_exclusions").select("id, trip_id, assignment_id, reason, created_by, created_at")
                   .eq("org_id", org_id).is_("restored_at", "null")):
        key = r.get("trip_id") or r.get("assignment_id")
        if key:
            out[key] = r
    return out


def _moved(org_id: str, since: datetime) -> set:
    """Assignments whose bus moved without a trip in the app (the alert engine's
    trip_not_started events that carry moved_at — the same ones Alerts shows)."""
    import event_engine
    out = set()
    for e in _rows(supabase.table(event_engine.TABLE).select("assignment_id, metrics").eq("org_id", org_id)
                   .eq("type", "trip_not_started").gte("started_at", since.isoformat())):
        m = e.get("metrics") if isinstance(e.get("metrics"), dict) else {}
        if m.get("moved_at") and e.get("assignment_id"):
            out.add(e["assignment_id"])
    return out


def load_org(org_id: str, since: datetime) -> dict:
    rows = _all(lambda: supabase.table("driver_trip_scores").select("trip_id, measures, rules_version")
                .eq("org_id", org_id).gte("started_at", since.isoformat()).order("started_at", desc=False))
    measures = [r["measures"] for r in rows if isinstance(r.get("measures"), dict) and r["measures"].get("trip_id")]
    asg = _all(lambda: supabase.table("assignments").select("id, driver_id, bus_driver_id, route_id, trip_date, start_time, end_time, created_at")
               .eq("org_id", org_id).gte("trip_date", since.date().isoformat()).order("trip_date", desc=False))
    trips = _all(lambda: supabase.table("trips").select("id, assignment_id, driver_id, route_id, started_at, status")
                 .eq("org_id", org_id).gte("started_at", (since - timedelta(days=1)).isoformat()).order("started_at", desc=False))
    return {"measures": measures, "assignments": asg, "trips": trips}


def _week_row(org_id: str, s: dict, ws, cfg: dict, prev: Optional[dict], now: datetime) -> dict:
    tr, delta = ds.trend(s.get("score"), (prev or {}).get("score") if (prev or {}).get("status") == "rated" else None)
    return {"org_id": org_id, "subject_kind": s["kind"], "subject_id": s["id"], "period": "week", "period_start": ws.isoformat(),
            "status": s["status"], "score": s.get("score"), "stars": s.get("stars"), "rank": s.get("rank"),
            "rank_of": s.get("rank_of"), "trend": tr, "trend_delta": delta, "trips": s["trips"], "days": s["days"],
            "criteria": s["criteria"],
            "factors": {"positive": s["factors"]["positive"], "negative": s["factors"]["negative"], "headline": s["headline"],
                        "tips": s["tips"], "summary": s["summary"], "missed": s["missed"], "best": s["best"],
                        "worst": s["worst"], "cap": s.get("cap"), "min_trips": s["min_trips"], "min_days": s["min_days"],
                        "provisional": s.get("provisional")},
            "config_fp": ds.fingerprint(cfg), "rules_version": ds.RULES_VERSION, "computed_at": now.isoformat()}


def _stored_week(org_id: str, ws) -> dict:
    return {(r["subject_kind"], r["subject_id"]): r for r in
            _rows(supabase.table("driver_scores").select("subject_kind, subject_id, status, score")
                  .eq("org_id", org_id).eq("period", "week").eq("period_start", ws.isoformat()))}


def recompute_org(org_id: str, *, now: Optional[datetime] = None, history_weeks: int = 0) -> dict:
    """Judge ONE organisation as of now (and, optionally, past weeks as of their
    own end). Writes trip results + week rows + day rows."""
    if not available():
        return {"ok": False}
    with _lock:
        now = now or datetime.now(timezone.utc)
        row = org_row(org_id)
        module = row.get("module") or "university"
        cfg = org_cfg(org_id, row)
        since = now - timedelta(weeks=cfg["window_weeks"] + history_weeks + 1)
        data = load_org(org_id, since)
        excl = exclusions(org_id)
        outs = _outages(now)
        moved = _moved(org_id, since)
        ws_now = ds.week_start(now.astimezone(ds.LOCAL_TZ).date())
        args = dict(module=module, cfg=cfg, exclusions=excl, outages=outs, moved=moved, assignments=data["assignments"],
                    trips=data["trips"])
        # past weeks first (oldest -> newest) so each week's trend can use the one two weeks before
        written = 0
        past_scores: dict = {}
        for i in range(history_weeks, 0, -1):
            ws = ws_now - timedelta(days=7 * i)
            ev = ds.evaluate(data["measures"], as_of=ds.week_end_utc(ws), **args)
            prev = past_scores.get(ws - timedelta(days=14)) or _stored_week(org_id, ws - timedelta(days=14))
            rows = [_week_row(org_id, s, ws, cfg, prev.get((s["kind"], s["id"])), now) for s in ev["subjects"]]
            past_scores[ws] = {(r["subject_kind"], r["subject_id"]): r for r in rows}
            if rows:
                supabase.table("driver_scores").upsert(rows, on_conflict="org_id,subject_kind,subject_id,period,period_start").execute()
                written += len(rows)
        ev = ds.evaluate(data["measures"], as_of=now, **args)
        prev = past_scores.get(ws_now - timedelta(days=14)) or _stored_week(org_id, ws_now - timedelta(days=14))
        rows = [_week_row(org_id, s, ws_now, cfg, prev.get((s["kind"], s["id"])), now) for s in ev["subjects"]]
        if rows:
            supabase.table("driver_scores").upsert(rows, on_conflict="org_id,subject_kind,subject_id,period,period_start").execute()
            written += len(rows)
        # trip results
        trows = []
        for m in data["measures"]:
            r = ev["trips"].get(m["trip_id"])
            if not r:
                continue
            trows.append({"trip_id": m["trip_id"], "org_id": org_id, "status": r["status"], "excluded_reasons": r["excluded"],
                          "criteria": r["criteria"], "facts": r["facts"], "decisions": r["decisions"],
                          "totals": ev["totals"].get(m["trip_id"], {}), "scored_at": now.isoformat()})
        for i in range(0, len(trows), 200):
            supabase.table("driver_trip_scores").upsert(trows[i:i + 200], on_conflict="trip_id").execute()
        # day rows (the last 7 days with trips): the day's own average, unshrunk
        drows = []
        by_day: dict = {}
        for m in data["measures"]:
            d = m.get("date")
            if not d or d < (now - timedelta(days=7)).astimezone(ds.LOCAL_TZ).date().isoformat():
                continue
            for kind, sid in ds.subjects_of(m):
                t = (ev["totals"].get(m["trip_id"]) or {}).get(kind)
                if t is not None:
                    by_day.setdefault((kind, sid, d), []).append(t)
        for (kind, sid, d), ts in by_day.items():
            avg = round(sum(ts) / len(ts), 1)
            drows.append({"org_id": org_id, "subject_kind": kind, "subject_id": sid, "period": "day", "period_start": d,
                          "status": "rated", "score": avg, "stars": ds.stars_for(avg), "trips": len(ts), "days": 1,
                          "config_fp": ds.fingerprint(cfg), "rules_version": ds.RULES_VERSION, "computed_at": now.isoformat()})
        if drows:
            supabase.table("driver_scores").upsert(drows, on_conflict="org_id,subject_kind,subject_id,period,period_start").execute()
        _last_org[org_id] = time.monotonic()
        return {"ok": True, "subjects": len(ev["subjects"]), "trips": len(trows), "rows": written + len(drows),
                "missed": len(ev["missed"])}


def recompute_async(org_id: str, history_weeks: int = 0) -> None:
    def run():
        try:
            recompute_org(org_id, history_weeks=history_weeks)
        except Exception as exc:
            log.warning("driver scoring recompute %s failed: %s", org_id, str(exc)[:200])
    threading.Thread(target=run, name="driver-scoring-recompute", daemon=True).start()


# ── 3. the sweeper hook ─────────────────────────────────────────────────────

def sweep(*, now: Optional[datetime] = None) -> int:
    """Measure up to MEASURE_BATCH finished trips without a measurement (newest
    first), recompute their organisations; refresh every organisation's current
    week once an hour (and finish last week after the Saturday rollover)."""
    global _last_sweep
    if time.monotonic() - _last_sweep < SWEEP_EVERY_S or not available():
        return 0
    _last_sweep = time.monotonic()
    now = now or datetime.now(timezone.utc)
    since = (now - timedelta(days=30)).isoformat()
    until = (now - timedelta(minutes=2)).isoformat()
    done, touched = 0, set()
    from module_orgs import is_transport, without_transport   # transport has its own rating (transport_rating.py)
    cand = _rows(without_transport(supabase.table("trips").select("id, org_id").in_("status", ["completed", "cancelled"])
                 .gte("ended_at", since).lte("ended_at", until)).order("ended_at", desc=True).limit(80))
    if cand:
        have = {r["trip_id"]: r.get("rules_version") for r in
                _rows(supabase.table("driver_trip_scores").select("trip_id, rules_version").in_("trip_id", [c["id"] for c in cand]))}
        for c in cand:
            if c["id"] in have and (have[c["id"]] or 0) >= ds.RULES_VERSION:
                continue
            try:
                measure_trip(c["id"])
                touched.add(c["org_id"])
            except Exception as exc:
                log.warning("driver scoring measure %s failed: %s", c["id"], str(exc)[:200])
            done += 1
            if done >= MEASURE_BATCH:
                break
    for org_id in touched:
        try:
            recompute_org(org_id, now=now)
        except Exception as exc:
            log.warning("driver scoring recompute %s failed: %s", org_id, str(exc)[:200])
    # hourly refresh of every organisation (missed trips, week rollover)
    for o in _rows(supabase.table("organizations").select("id")):
        oid = o["id"]
        if is_transport(oid) or oid in touched or time.monotonic() - _last_org.get(oid, -1e9) < ORG_REFRESH_S:
            continue
        try:
            ws_now = ds.week_start(now.astimezone(ds.LOCAL_TZ).date())
            last = _rows(supabase.table("driver_scores").select("computed_at").eq("org_id", oid).eq("period", "week")
                         .eq("period_start", (ws_now - timedelta(days=7)).isoformat()).limit(1))
            finish_last = bool(last) and ds._p(last[0]["computed_at"]) < ds.week_end_utc(ws_now - timedelta(days=7))
            recompute_org(oid, now=now, history_weeks=1 if finish_last else 0)
        except Exception as exc:
            log.warning("driver scoring refresh %s failed: %s", oid, str(exc)[:200])
            _last_org[oid] = time.monotonic()
        break  # one organisation per sweep pass keeps each pass short
    return done


# ── 4. admin exclusion (audited) ────────────────────────────────────────────

def set_exclusion(org_id: str, *, trip_id: Optional[str], assignment_id: Optional[str], reason: str, admin_id: Optional[str]) -> dict:
    if trip_id:
        ok = _rows(supabase.table("trips").select("id").eq("id", trip_id).eq("org_id", org_id).limit(1))
    else:
        ok = _rows(supabase.table("assignments").select("id").eq("id", assignment_id).eq("org_id", org_id).limit(1))
    if not ok:
        return {"ok": False, "error": "not_found"}
    key_col, key = ("trip_id", trip_id) if trip_id else ("assignment_id", assignment_id)
    if _rows(supabase.table("driver_score_exclusions").select("id").eq("org_id", org_id).eq(key_col, key).is_("restored_at", "null")):
        return {"ok": False, "error": "already_excluded"}
    row = supabase.table("driver_score_exclusions").insert({"org_id": org_id, key_col: key, "reason": reason.strip(),
                                                            "created_by": admin_id}).execute().data
    recompute_async(org_id, history_weeks=HISTORY_WEEKS)
    return {"ok": True, "exclusion": row[0] if row else None}


def restore_exclusion(org_id: str, exclusion_id: str, admin_id: Optional[str], note: Optional[str] = None) -> dict:
    r = _rows(supabase.table("driver_score_exclusions").select("id, restored_at").eq("id", exclusion_id).eq("org_id", org_id).limit(1))
    if not r:
        return {"ok": False, "error": "not_found"}
    if r[0].get("restored_at"):
        return {"ok": False, "error": "already_restored"}
    supabase.table("driver_score_exclusions").update({"restored_at": datetime.now(timezone.utc).isoformat(), "restored_by": admin_id,
                                                      "restore_note": (note or "")[:500] or None}).eq("id", exclusion_id).execute()
    recompute_async(org_id, history_weeks=HISTORY_WEEKS)
    return {"ok": True}


def backfill(org_id: Optional[str] = None, limit: int = 2000) -> dict:
    """Measure every finished trip once, then recompute HISTORY_WEEKS per org."""
    q = supabase.table("trips").select("id, org_id").in_("status", ["completed", "cancelled"]).order("started_at", desc=False).limit(limit)
    if org_id:
        q = q.eq("org_id", org_id)
    out = {"measured": 0, "orgs": {}}
    orgs = set()
    for t in _rows(q):
        try:
            measure_trip(t["id"])
            out["measured"] += 1
            orgs.add(t["org_id"])
        except Exception as exc:
            log.warning("backfill measure %s: %s", t["id"], str(exc)[:160])
    for o in orgs:
        out["orgs"][o] = recompute_org(o, history_weeks=HISTORY_WEEKS)
    return out


if __name__ == "__main__":
    import sys
    logging.basicConfig(level=logging.INFO)
    if "--backfill" in sys.argv:
        print(backfill())
