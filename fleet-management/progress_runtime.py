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
(trips.progress_version); the loser reloads and re-applies.

Late / out-of-order fixes (a buffered backlog uploaded after newer live fixes,
11 fixes on the 2026-12-01 trip): the progression is REBUILT from the trip's
stored clean fixes in recorded order, so a late fix counts exactly where it
belongs. Only the decisions at or after the earliest late fix are new and are
logged / alerted; stop visits are upserted without ever downgrading a stop.

Module-agnostic: the same code for School and University; config comes from the
trip's own org (organizations.log_settings.stop_progress.arrive_radius_m).
"""

from __future__ import annotations

import logging
import os
import time as _time
from datetime import datetime, timedelta, timezone
from typing import Optional

import route_runtime
import stop_progress as sp
import trip_events
import trip_lifecycle as lifecycle
from database import is_transient, retry_transient, supabase

log = logging.getLogger("progress_runtime")

RANK = {"skipped": 1, "passed": 2, "visited": 3}
SEEN_RING = 120  # recorded times (ms) of the last fixes used: ~10 min at the app's 5 s cadence
_RANK = RANK
MAX_RETRIES = 3
CATCH_UP_GAP_S = 20.0
UNSEEN_DEPARTURE_S = 90.0   # the stop was closed by a fix this long after the last one inside it   # a batch starting this long after the last fix used: look for stored fixes in between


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
        if st.get("name") and lifecycle.has_col("stop_visits", "stop_name"):
            row["stop_name"] = st["name"]  # history keeps the name even if the stop is later removed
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


def _stored_fixes(trip_id: str) -> list:
    """Every stored CLEAN fix of the trip in recorded order (paged: PostgREST
    returns at most 1000 rows per request)."""
    import gps_filter
    rows, off = [], 0
    while True:
        page = gps_filter.select_pings_tolerant(
            lambda cols: supabase.table("location_pings").select(cols).eq("trip_id", trip_id)
            .order("recorded_at", desc=False).range(off, off + 999))
        rows += page
        if len(page) < 1000 or off > 50000:
            break
        off += 1000
    clean = gps_filter.clean_pings([r for r in rows if r.get("lat") is not None and r.get("lng") is not None])
    # Stop arrival is a decision: only GOOD fixes drive it (medium / poor / stale
    # fixes are drawn on the map but never decide "arrived" or "passed").
    return [{"lat": r["lat"], "lng": r["lng"], "speed": r.get("speed"), "recorded_at": str(r["recorded_at"])}
            for r in clean if gps_filter.usable(r, "arrival")]


def _stored_between(trip_id: str, after: str, before) -> list:
    """Stored CLEAN fixes recorded strictly between two moments (same shape as
    _stored_fixes): what earlier requests saved but stop progress never used."""
    import gps_filter
    def z(t) -> str:   # UTC with Z: no '+' in the filter
        return sp._parse(t if isinstance(t, str) else t.isoformat()).astimezone(timezone.utc).strftime("%Y-%m-%dT%H:%M:%S.%fZ")
    rows = gps_filter.select_pings_tolerant(
        lambda cols: supabase.table("location_pings").select(cols).eq("trip_id", trip_id)
        .gt("recorded_at", z(after)).lt("recorded_at", z(before)).order("recorded_at", desc=False).limit(2000))
    clean = gps_filter.clean_pings([r for r in rows if r.get("lat") is not None and r.get("lng") is not None])
    return [{"lat": r["lat"], "lng": r["lng"], "speed": r.get("speed"), "recorded_at": str(r["recorded_at"])}
            for r in clean if gps_filter.usable(r, "arrival")]


def departure_unseen(d: dict) -> bool:
    """A stop_departed decision whose departure nobody saw: the last fix inside
    the stop and the fix that closed it are more than 90 s apart (location or
    the app was off while the bus stood there). The bus may have stood much
    longer, so "short stop" / "left early" cannot be judged from it (seen live
    on 2026-12-10: demo TR-1011, "stopped 0.3 min" as location went off)."""
    if d.get("type") != "stop_departed":
        return False
    dep = (d.get("payload") or {}).get("departure")
    try:
        return dep is not None and (sp._parse(d["at"]) - sp._parse(dep)).total_seconds() > UNSEEN_DEPARTURE_S
    except Exception:  # noqa: BLE001
        return False


def pass_unseen(trip_id: str, d: dict) -> bool:
    """A stop_passed decision made across a hole in the data: between the bus's
    closest approach and the fix that decided "passed" there is a gap of more
    than 90 s with no stored fix (location / the app was off near the stop).
    Nobody saw whether it stopped (seen live on 2026-12-10: demo TR-1017,
    "did not stop at الحي الأول" as location went off on the way in)."""
    if d.get("type") != "stop_passed":
        return False
    p = d.get("payload") or {}
    try:
        a, b = sp._parse(p.get("closest_at") or d["at"]), sp._parse(d["at"])
    except Exception:  # noqa: BLE001
        return False
    if (b - a).total_seconds() <= UNSEEN_DEPARTURE_S:
        return False
    try:
        between = _stored_between(trip_id, a, b + timedelta(seconds=1))
    except Exception:  # noqa: BLE001 — unread: not unseen (the ordinary rule)
        return False
    times = [a] + [sp._parse(f["recorded_at"]) for f in between] + [b]
    return any((y - x).total_seconds() > UNSEEN_DEPARTURE_S for x, y in zip(times, times[1:]))


def _ms(t) -> int:
    return int(sp._parse(t).timestamp() * 1000)


def _remember(state: dict, fixes: list) -> None:
    """Keep the recorded times of the last SEEN_RING fixes used, so a fix that
    reaches the server twice (two requests racing with the same backlog — the
    11 "ignored" fixes of 2026-12-01) is told apart from a genuinely LATE one."""
    seen = list(state.get("seen") or []) + [_ms(f["recorded_at"]) for f in fixes]
    state["seen"] = seen[-SEEN_RING:]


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
        res = supabase.table("alerts").insert(row).execute().data
        _stop_event(trip, type_, stop, at, en, ar, meta, (res[0].get("id") if res else None))
        return True
    except Exception as exc:
        log.warning("stop alert %s/%s failed: %s", trip.get("id"), type_, str(exc)[:160])
        return False


def _stop_event(trip: dict, type_: str, stop: dict, at: str, en: str, ar: str, meta: dict, alert_id=None) -> None:
    """The stop alert as an EVENT (event_engine): a short stop is judged by the
    share of the required wait that was skipped, a missed stop by the speed the
    bus passed it at."""
    import event_engine
    t = sp._parse(at)
    if type_ == "short_stop":
        req, dwell = float(meta.get("required_s") or 0), float(meta.get("dwell_s") or 0)
        value = (req - dwell) / req * 100.0 if req > 0 else None
        event_engine.instant(trip, "short_stop", at=t, key=f"short_stop:{trip['id']}:{stop['id']}:{sp._iso(t)}",
                             lat=stop.get("lat"), lng=stop.get("lng"), value=value, messages=(en, ar),
                             metrics={**meta, "skipped_pct": round(value, 1) if value is not None else None},
                             start=t - timedelta(seconds=dwell), end=t, alert_id=alert_id)
    else:
        event_engine.instant(trip, "stop_missed", at=t, key=f"stop_missed:{trip['id']}:{stop['id']}",
                             lat=stop.get("lat"), lng=stop.get("lng"), value=float(meta.get("max_speed_kmh") or 0.0),
                             messages=(en, ar), metrics=meta, alert_id=alert_id)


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
        # The LAST stop is where everyone gets off: a required wait there has no
        # one to wait for (12 Dec 2026: "Stopped 0.6 min at the last stop,
        # required 4 min"). LAST_STOP_NO_DWELL=0 restores the old rule.
        last_order = max((int(x.get("stop_order") or 0) for x in stops), default=None) \
            if os.getenv("LAST_STOP_NO_DWELL", "1") != "0" and len(stops) > 1 else None
        try:  # every rider expected at a stop said they won't ride today: no wait is required there
            import rider_absence
            empty = rider_absence.skip_stops(trip, stops)
        except Exception:
            empty = set()
        for d in decisions:
            s = by_id.get(d.get("stop_id"))
            if not s:
                continue
            req_min = 0.0 if s["id"] in empty else float(s.get("dwell_minutes") or 0)
            if d["type"] == "stop_departed" and last_order is not None and int(s.get("stop_order") or 0) == last_order:
                req_min = 0.0
            p = d.get("payload") or {}
            name = s.get("name") or f"stop {s.get('stop_order')}"
            if d["type"] == "stop_departed" and short_on and req_min > 0 and not departure_unseen(d):
                dwell = p.get("dwell_s")
                if dwell is not None and float(dwell) < req_min * 60:
                    en = f"Stopped {float(dwell) / 60.0:.1f} min at {name}, required {int(req_min) if req_min == int(req_min) else req_min} min"
                    ar = alert_message_ar("short_stop", en) or en
                    if _stop_alert(trip, "short_stop", s, p.get("departure") or d["at"], en, ar,
                                   {"stop_id": s["id"], "stop_order": s.get("stop_order"), "dwell_s": dwell,
                                    "required_s": req_min * 60, "stand_s": p.get("stand_s"), "how": p.get("how")}):
                        out["short_stop"] += 1
            elif d["type"] == "stop_passed" and missed_on and req_min > 0 and not pass_unseen(trip["id"], d):
                top = p.get("max_speed_mps")
                top_kmh = float(top) * 3.6 if top is not None else None
                en, ar = stop_missed_messages(name, req_min, top_kmh)
                if _stop_alert(trip, "stop_missed", s, p.get("closest_at") or d["at"], en, ar,
                               {"stop_id": s["id"], "stop_order": s.get("stop_order"), "closest_m": p.get("closest_m"),
                                "max_speed_kmh": round(top_kmh, 1) if top_kmh is not None else None,
                                "required_s": req_min * 60}):
                    out["stop_missed"] += 1
            elif d["type"] == "stop_upgraded" and "now visited" in (d.get("message") or ""):
                import event_engine
                event_engine.delete_where(trip["id"], "stop_missed",
                                          lambda r, sid=s["id"]: (r.get("metrics") or {}).get("stop_id") == sid)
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
        import gps_filter
        fixes = [{"lat": a["lat"], "lng": a["lng"], "speed": a.get("speed"),
                  "recorded_at": a["recorded_dt"].isoformat() if a.get("recorded_dt") else a["recorded_at"]}
                 for a in accepted if gps_filter.usable(a, "arrival")]
        if not fixes:
            return None
        for attempt in range(MAX_RETRIES):
            try:
                state, version = _load_state(trip["id"])
                decisions: list = []
                last = state.get("last_fix")
                seen = set(state.get("seen") or [])
                older = [f for f in fixes if last is not None and sp._parse(f["recorded_at"]) <= sp._parse(last["t"])]
                late = [f for f in older if _ms(f["recorded_at"]) not in seen]  # new data, recorded earlier
                dupes = len(older) - len(late)
                fixes_now = [f for f in fixes if f not in older]
                rebuilt = None
                caught = None
                if late:
                    # Out-of-order delivery: replay the whole trip in RECORDED order
                    # (the batch is already stored), so late fixes count where they
                    # belong instead of being ignored.
                    cut = min(sp._parse(f["recorded_at"]) for f in late)
                    all_fixes = _stored_fixes(trip["id"])
                    state = sp.new_state()
                    every: list = []
                    for f in all_fixes:
                        state, ds = sp.step(state, stops, f, cfg, route)
                        every += ds
                    decisions = [d for d in every if d["type"] == "visit" or (d.get("at") and sp._parse(d["at"]) >= cut)]
                    _remember(state, all_fixes)
                    rebuilt = {"late_fixes": len(late), "replayed": len(all_fixes), "from": sp._iso(cut)}
                else:
                    # Catch up: fixes an earlier request STORED but whose stop
                    # progress failed (the database dropped its update) are not
                    # in this batch; without this they never count. Seen live on
                    # 2026-12-10: 4 min of TR-1004 lost, its stop departure never
                    # decided. Only looked up when there is a gap in time.
                    if last is not None and fixes_now:
                        first = min(sp._parse(f["recorded_at"]) for f in fixes_now)
                        if (first - sp._parse(last["t"])).total_seconds() > CATCH_UP_GAP_S:
                            missed = [f for f in _stored_between(trip["id"], last["t"], first) if _ms(f["recorded_at"]) not in seen]
                            if missed:
                                caught = {"fixes": len(missed), "from": missed[0]["recorded_at"], "to": missed[-1]["recorded_at"]}
                                fixes_now = missed + fixes_now
                    for f in fixes_now:
                        state, ds = sp.step(state, stops, f, cfg, route)
                        decisions += ds
                    _remember(state, fixes_now)
                saved = _save_state(trip["id"], state, version)
            except Exception as exc:
                # Nothing is saved yet: a dropped connection must not lose these
                # fixes (the next batch would not bring them again). Try again.
                if not is_transient(exc) or attempt == MAX_RETRIES - 1:
                    raise
                _time.sleep(0.3 * (attempt + 1))
                continue
            if saved:
                # Saved: these decisions exist nowhere else now, so their writes
                # retry a dropped connection (upserts and keyed events: idempotent).
                retry_transient(lambda: _apply_visits(trip, [d for d in decisions if d["type"] == "visit"]))
                rows = _events(trip, [d for d in decisions if d["type"] != "fix_out_of_order"], cfg)
                if dupes and not rebuilt:
                    rows.append(trip_events.make(trip, "progress_fixes_ignored",
                                                 f"{dupes} fix(es) already used for stop progress arrived again (a re-sent batch) — not counted twice",
                                                 {"count": dupes, "duplicates": True}))
                if caught:
                    rows.append(trip_events.make(trip, "progress_caught_up",
                                                 f"{caught['fixes']} stored fix(es) never used for stop progress (an earlier "
                                                 f"update failed) were used now, in recorded order", caught))
                if rebuilt:
                    rows.append(trip_events.make(trip, "progress_rebuilt",
                                                 f"{rebuilt['late_fixes']} late fix(es) arrived out of order: stop progress rebuilt "
                                                 f"from {rebuilt['replayed']} stored fixes in recorded order", rebuilt))
                trip_events.write(rows)
                retry_transient(lambda: stop_alerts(trip, decisions, stops))
                for d in decisions:
                    if d["type"] == "route_wrong_way":
                        try:
                            import anomalies
                            anomalies.wrong_way_detected(trip, d, state.get("last_fix"))
                        except Exception as exc:
                            log.warning("wrong-way alert %s failed: %s", trip.get("id"), str(exc)[:160])
                summ = {**sp.summary(state, stops, cfg, route), "stop_config": sp.app_config(cfg)}
                eta = None
                try:
                    import eta_runtime
                    eta = eta_runtime.on_progress(trip, state, stops, route, cfg, decisions)
                    if eta is not None:
                        summ["eta"] = eta
                except Exception as exc:
                    log.warning("eta update %s failed: %s", trip.get("id"), str(exc)[:200])
                # Task 3: arrival / departure vs the trip's schedule + "running late".
                import schedule
                retry_transient(lambda: schedule.on_progress(trip, state, stops, decisions, summ, eta, route))
                # Riders app: approaching / at my stop / running late (never raises, deduped).
                import rider_notify
                rider_notify.on_progress(trip, stops, decisions, eta)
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
                try:  # the stop the trip ended at is judged against the schedule too
                    import schedule
                    sched = schedule.for_trip(trip, stops)
                    if sched:
                        win = {**schedule.window(trip.get("org_id")), "on": schedule.types_on(trip.get("org_id"))}
                        by_id = {s["id"]: s for s in stops}
                        for d in decisions:
                            if d["type"] == "visit" and d.get("stop_id") in by_id:
                                schedule._visit_events(trip, sched, by_id[d["stop_id"]], d, win,
                                                       first=d["stop_id"] == stops[0]["id"],
                                                       rec=(state.get("stops") or {}).get(d["stop_id"]))
                except Exception as exc:
                    log.warning("schedule finalize %s failed: %s", trip.get("id"), str(exc)[:160])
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
    out = {**sp.summary(state, stops, cfg, route), "stop_config": sp.app_config(cfg)}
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
