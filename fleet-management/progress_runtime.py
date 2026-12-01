"""Server runtime for the shared stop progression (stop_progress.py).

Owns the per-trip state (trips.progress_state, migration 048) and turns the
pure decisions into side effects:
  * stop_visits upserts (status visited | passed | skipped, closest_m,
    decided_by='server') — NEVER downgrading a stop (visited > passed > skipped),
    so an app-reported arrival is never overwritten by a weaker server verdict;
  * trip decision log rows (stop_entered / stop_arrived / stop_passed /
    stop_skipped / stop_departed / next_stop_changed / stop_upgraded / ...).

Concurrency: two ping requests of one trip can run at once (a buffered flush
racing a live fix). The state is saved with an optimistic version check
(trips.progress_version); the loser reloads and re-applies only the fixes newer
than the winner's last fix. Fixes older than the state's last fix are ignored
for progression (the decision log says so) — the pings themselves are stored.

Module-agnostic: the same code for School and University; config comes from the
trip's own org (organizations.log_settings.stop_progress.arrive_radius_m).
"""

from __future__ import annotations

import logging
from datetime import datetime, timezone
from typing import Optional

import route_runtime
import stop_progress as sp
import trip_events
import trip_lifecycle as lifecycle
from database import supabase

log = logging.getLogger("progress_runtime")

RANK = {"skipped": 1, "passed": 2, "visited": 3}
_RANK = RANK
MAX_RETRIES = 3


def available() -> bool:
    return lifecycle.has_col("trips", "progress_state") and lifecycle.has_col("stop_visits", "closest_m")


def load_stops(route_id: Optional[str]) -> list:
    if not route_id:
        return []
    rows = (supabase.table("route_stops").select("id, stop_order, name, lat, lng, dwell_minutes")
            .eq("route_id", route_id).order("stop_order", desc=False).execute().data) or []
    return [r for r in rows if r.get("lat") is not None and r.get("lng") is not None]


def org_config(org_id: str) -> dict:
    try:
        rows = supabase.table("organizations").select("log_settings").eq("id", org_id).limit(1).execute().data
        ls = (rows[0].get("log_settings") or {}) if rows else {}
        return sp.config(ls.get("stop_progress") if isinstance(ls, dict) else None)
    except Exception:
        return sp.config()


def stop_config(org_id: str) -> dict:
    """The org's EFFECTIVE stop thresholds (every org-configurable key), sent to
    the driver app so the phone decides with exactly the server's numbers."""
    cfg = org_config(org_id)
    return {k: cfg[k] for k in sp.BOUNDS}


def _load_state(trip_id: str) -> tuple:
    rows = supabase.table("trips").select("progress_state, progress_version").eq("id", trip_id).limit(1).execute().data
    if not rows:
        return sp.new_state(), 0
    st = rows[0].get("progress_state")
    if not isinstance(st, dict) or st.get("v") != sp.VERSION:
        st = sp.new_state()
    return st, int(rows[0].get("progress_version") or 0)


def _save_state(trip_id: str, state: dict, version: int) -> bool:
    res = (supabase.table("trips").update({"progress_state": state, "progress_version": version + 1})
           .eq("id", trip_id).eq("progress_version", version).execute())
    return bool(res.data)


def _apply_visits(trip: dict, visits: list) -> int:
    """Upsert visit decisions, never downgrading an existing row."""
    if not visits:
        return 0
    existing, existing_arrival = {}, {}
    try:
        for r in (supabase.table("stop_visits").select("stop_id, status, arrival_time")
                  .eq("trip_id", trip["id"]).execute().data or []):
            existing[r["stop_id"]] = r.get("status") or "visited"
            existing_arrival[r["stop_id"]] = r.get("arrival_time")
    except Exception:
        pass
    stops = {s["id"]: s for s in load_stops(trip.get("route_id"))}
    written = 0
    final: dict = {}
    for v in visits:  # the last decision per stop wins (arrival then departure)
        final[v["stop_id"]] = {**final.get(v["stop_id"], {}), **{k: x for k, x in v.items() if x is not None}}
    for sid, v in final.items():
        have = existing.get(sid)
        if have and _RANK.get(v["status"], 0) < _RANK.get(have, 0):
            continue
        st = stops.get(sid) or {}
        arrival = v.get("arrival_time")
        if have and have == v["status"] and existing_arrival.get(sid):
            arrival = existing_arrival[sid]  # same verdict already stored (e.g. by the app): keep its arrival
        departure = v.get("departure_time") if v["status"] == "visited" else None
        dwell = None
        if arrival and departure:
            dwell = max(0, int((sp._parse(departure) - sp._parse(arrival)).total_seconds()))
        row = {"trip_id": trip["id"], "org_id": trip["org_id"], "stop_id": sid, "stop_order": v.get("stop_order"),
               "arrival_time": arrival or datetime.now(timezone.utc).isoformat(), "departure_time": departure,
               "planned_dwell_seconds": (st.get("dwell_minutes") or 0) * 60, "actual_dwell_seconds": dwell,
               "status": v["status"], "closest_m": v.get("closest_m"), "decided_by": "server"}
        try:
            supabase.table("stop_visits").upsert(row, on_conflict="trip_id,stop_id").execute()
            written += 1
        except Exception as exc:
            log.warning("stop_visits upsert %s/%s failed: %s", trip["id"], sid, str(exc)[:160])
            continue
        if v["status"] == "visited" and have != "visited":
            # The bus really stopped here: school parents get "bus arrived" even
            # when the app's own /stop-visits report never arrives (offline,
            # killed, old APK). School-gated + deduped per trip+child inside.
            try:
                import notifications_logic as notify
                notify.child_arrived(trip, sid)
            except Exception as exc:
                log.warning("child_arrived %s/%s failed: %s", trip["id"], sid, str(exc)[:160])
    return written


def _events(trip: dict, decisions: list, cfg: dict) -> list:
    rows = []
    for d in decisions:
        if d["type"] == "visit":
            continue
        payload = {**d.get("payload", {}), "stop_id": d.get("stop_id"), "stop_order": d.get("stop_order"),
                   "arrive_radius_m": cfg["arrive_radius_m"], "pass_radius_m": cfg["pass_radius_m"]}
        rows.append(trip_events.make(trip, d["type"], d["message"], payload, occurred_at=d["at"]))
    return rows


def _alert_types_ok(type_: str) -> bool:
    def _f():
        supabase.table("alerts").select("id").eq("type", type_).limit(1).execute()
        return True
    return lifecycle._cached(f"enum:{type_}", _f)


def _stop_alert(trip: dict, type_: str, stop: dict, at: str, en: str, ar: str, meta: dict) -> bool:
    """Insert one stop alert (deduped on trip + type + time). Never raises."""
    try:
        q = (supabase.table("alerts").select("id").eq("trip_id", trip["id"]).eq("type", type_)
             .eq("occurred_at", at).limit(1).execute().data)
        if q:
            return False
        row = {"org_id": trip["org_id"], "trip_id": trip["id"], "driver_id": trip.get("driver_id"), "type": type_,
               "lat": stop.get("lat"), "lng": stop.get("lng"), "detail": en, "occurred_at": at}
        if lifecycle.has_col("alerts", "meta"):
            row["meta"] = {"event": type_, **meta, "message_en": en, "message_ar": ar}
        supabase.table("alerts").insert(row).execute()
        return True
    except Exception as exc:
        log.warning("stop alert %s/%s failed: %s", trip.get("id"), type_, str(exc)[:160])
        return False


def stop_alerts(trip: dict, decisions: list, stops: list) -> dict:
    """Stop alerts from the SHARED stop progression — the one place that knows
    whether the bus really STOPPED at a stop (stood still) or only drove through
    its radius. Both modules, no branching.

      * visited, but left before the stop's required wait  -> short_stop
            "Stopped 1.5 min at X, required 4 min"
      * drove past WITHOUT stopping (a stop with a required wait)  -> stop_missed
            "Did not stop at X: passed at up to 82 km/h; the stop requires a 4-minute wait"
        (the old geofence rule called this "Stopped 0.0 min", on every highway stop)
      * a stop upgraded to visited on a later pass: its stop_missed alert is removed.
    Each honours Edit Logs (short_stop / stop_missed). Returns counters."""
    out = {"short_stop": 0, "stop_missed": 0}
    if not decisions:
        return out
    try:
        from alert_text import alert_message_ar, stop_missed_messages
        from log_settings_logic import effective_log_settings
        settings = effective_log_settings(trip["org_id"])
        short_on = bool((settings.get("short_stop") or {}).get("enabled", True))
        if short_on:
            try:  # legacy targeting: a short_stop rule limited to some buses / drivers
                rules = (supabase.table("alert_rules").select("type, target_kind, target_ids")
                         .eq("org_id", trip["org_id"]).eq("is_active", True).eq("type", "short_stop").execute().data) or []
            except Exception:
                rules = []
            if rules:
                from routers.trips import _rule_applies
                short_on = any(_rule_applies(r, trip) for r in rules)
        missed_on = bool((settings.get("stop_missed") or {}).get("enabled", True)) and _alert_types_ok("stop_missed")
        by_id = {s["id"]: s for s in stops}
        for d in decisions:
            s = by_id.get(d.get("stop_id"))
            if not s:
                continue
            req_min = float(s.get("dwell_minutes") or 0)
            p = d.get("payload") or {}
            name = s.get("name") or f"stop {s.get('stop_order')}"
            if d["type"] == "stop_departed" and short_on and req_min > 0:
                dwell = p.get("dwell_s")
                if dwell is not None and float(dwell) < req_min * 60:
                    en = f"Stopped {float(dwell) / 60.0:.1f} min at {name}, required {int(req_min) if req_min == int(req_min) else req_min} min"
                    ar = alert_message_ar("short_stop", en) or en
                    if _stop_alert(trip, "short_stop", s, p.get("departure") or d["at"], en, ar,
                                   {"stop_id": s["id"], "stop_order": s.get("stop_order"), "dwell_s": dwell,
                                    "required_s": req_min * 60, "stand_s": p.get("stand_s"), "how": p.get("how")}):
                        out["short_stop"] += 1
            elif d["type"] == "stop_passed" and missed_on and req_min > 0:
                top = p.get("max_speed_mps")
                top_kmh = float(top) * 3.6 if top is not None else None
                en, ar = stop_missed_messages(name, req_min, top_kmh)
                if _stop_alert(trip, "stop_missed", s, p.get("closest_at") or d["at"], en, ar,
                               {"stop_id": s["id"], "stop_order": s.get("stop_order"), "closest_m": p.get("closest_m"),
                                "max_speed_kmh": round(top_kmh, 1) if top_kmh is not None else None,
                                "required_s": req_min * 60}):
                    out["stop_missed"] += 1
            elif d["type"] == "stop_upgraded" and "now visited" in (d.get("message") or ""):
                try:
                    rows = (supabase.table("alerts").select("id, meta").eq("trip_id", trip["id"])
                            .eq("type", "stop_missed").execute().data) or []
                    for r in rows:
                        if isinstance(r.get("meta"), dict) and r["meta"].get("stop_id") == s["id"]:
                            supabase.table("alerts").delete().eq("id", r["id"]).execute()
                except Exception:
                    pass
    except Exception as exc:
        log.warning("stop alerts %s failed: %s", trip.get("id"), str(exc)[:160])
    return out


def apply_fixes(trip: dict, accepted: list) -> Optional[dict]:
    """Run the progression over newly ACCEPTED fixes (chronological). Returns the
    summary (next stop / progress) or None when unavailable. Never raises."""
    if not accepted or not available():
        return None
    try:
        stops = load_stops(trip.get("route_id"))
        if not stops:
            return None
        cfg = org_config(trip["org_id"])
        route, _coords = route_runtime.load(trip.get("route_id"), stops, cfg["arrive_radius_m"])
        fixes = [{"lat": a["lat"], "lng": a["lng"], "speed": a.get("speed"),
                  "recorded_at": a["recorded_dt"].isoformat() if a.get("recorded_dt") else a["recorded_at"]}
                 for a in accepted]
        for _ in range(MAX_RETRIES):
            state, version = _load_state(trip["id"])
            decisions: list = []
            for f in fixes:
                state, ds = sp.step(state, stops, f, cfg, route)
                decisions += ds
            if _save_state(trip["id"], state, version):
                _apply_visits(trip, [d for d in decisions if d["type"] == "visit"])
                ignored = [d for d in decisions if d["type"] == "fix_out_of_order"]
                rows = _events(trip, [d for d in decisions if d["type"] != "fix_out_of_order"], cfg)
                if ignored:
                    rows.append(trip_events.make(trip, "progress_fixes_ignored",
                                                 f"{len(ignored)} fix(es) older than the last one used were ignored for stop progress",
                                                 {"count": len(ignored), "first": ignored[0]["payload"]}))
                trip_events.write(rows)
                stop_alerts(trip, decisions, stops)
                for d in decisions:
                    if d["type"] == "route_wrong_way":
                        try:
                            import anomalies
                            anomalies.wrong_way_detected(trip, d, state.get("last_fix"))
                        except Exception as exc:
                            log.warning("wrong-way alert %s failed: %s", trip.get("id"), str(exc)[:160])
                summ = {**sp.summary(state, stops, cfg, route), "stop_config": {k: cfg[k] for k in sp.BOUNDS}}
                try:
                    import eta_runtime
                    eta = eta_runtime.on_progress(trip, state, stops, route, cfg, decisions)
                    if eta is not None:
                        summ["eta"] = eta
                except Exception as exc:
                    log.warning("eta update %s failed: %s", trip.get("id"), str(exc)[:200])
                return summ
        trip_events.emit(trip, "progress_conflict", "stop progress not updated: concurrent updates kept winning",
                         {"fixes": len(fixes)})
    except Exception as exc:
        log.warning("progress apply %s failed: %s", trip.get("id"), str(exc)[:200])
        trip_events.emit(trip, "progress_error", f"stop progress error: {str(exc)[:200]}", {})
    return None


def finalize(trip: dict, at: datetime) -> None:
    """Driver ended the trip: close the stop it is at, mark the rest skipped."""
    if not available():
        return
    try:
        stops = load_stops(trip.get("route_id"))
        if not stops:
            return
        cfg = org_config(trip["org_id"])
        for _ in range(MAX_RETRIES):
            state, version = _load_state(trip["id"])
            state, decisions = sp.finalize(state, stops, at, cfg)
            if _save_state(trip["id"], state, version):
                _apply_visits(trip, [d for d in decisions if d["type"] == "visit"])
                trip_events.write(_events(trip, decisions, cfg))
                return
    except Exception as exc:
        log.warning("progress finalize %s failed: %s", trip.get("id"), str(exc)[:200])


def view(trip: dict, with_line: bool = False) -> dict:
    """Current progress summary for a trip (empty progression when unavailable).
    with_line: also the simplified route line the driver app prepares itself
    (route mode on the phone = the server's line, point for point)."""
    stops = load_stops(trip.get("route_id"))
    cfg = org_config(trip["org_id"])
    state = sp.new_state()
    if available():
        try:
            state, _ = _load_state(trip["id"])
        except Exception:
            pass
    route, coords = route_runtime.load(trip.get("route_id"), stops, cfg["arrive_radius_m"])
    out = {**sp.summary(state, stops, cfg, route), "stop_config": {k: cfg[k] for k in sp.BOUNDS}}
    if route is not None and not route.get("ok"):
        out["route"] = {"quality": route.get("quality"), "length_m": round(route.get("length_m") or 0.0, 1),
                        "along_m": None, "on_route": False, "offset_m": None, "wrong_way": False}
    if with_line and route is not None and route.get("ok") and coords:
        out["route_line"] = coords
    try:
        import eta_runtime
        eta = eta_runtime.current(trip)
        if eta is not None:
            out["eta"] = eta
    except Exception:
        pass
    return out
