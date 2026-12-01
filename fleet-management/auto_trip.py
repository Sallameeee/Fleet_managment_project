"""Automatic trip start / end (shared: School and University, no module branching).

Who decides what
  * Auto-END is decided HERE, on the server, from the shared stop progression
    (stop_progress.py state in trips.progress_state): after every ping batch
    (routers/trips.py post_pings) and in the 30 s lifecycle sweeper. The driver
    app learns it from end_reason = 'auto_completed' (/pings, /heartbeat,
    /status) and tells the driver "تم إنهاء الرحلة تلقائيًا".
  * Auto-START and "the bus moved without the trip being started" are decided by
    the driver app (no trip exists yet, so the server has no fixes). The app only
    checks the location inside the window around the scheduled start (privacy:
    never outside it) and feeds those fixes through the same vendored stop
    progression. This module VALIDATES its request (setting on, inside the window
    of THAT assignment) and writes the plain-language decision log.

Rules (pure, unit-tested in tests/test_auto_trip.py)
  END 1 "at the last stop"   the progression's pointer is AT the last stop (every
        earlier stop decided), the bus arrived there and is still inside its
        radius, and it has stayed `end_wait_min` (default 5).
  END 2 "parked after route" every stop is decided and the bus has stood still
        (within `parked_radius_m`, speed <= PARKED_MPS) for `end_parked_min`.
  END 3 "settled at the last stop"  every earlier stop is decided and the bus has
        stayed within FINAL_ZONE_M of the last stop, slow (<= SETTLE_MPS), and no
        longer getting closer, for `end_wait_min`. Independent of how the stop
        progression judged the arrival: on 2026-12-01 the bus stood 8 min at the
        final stop but the arrival was held back as "crossing the route" (the
        route line ends there and the bus turned in across it), so END 1 never
        fired and the trip ran on until the driver pressed End 30 min later.
        FINAL_ZONE_M tolerates GPS drift and parking a little away from the pin;
        "no longer getting closer" keeps a traffic jam right before the stop from
        ending the trip early (a bus creeping toward the stop is still arriving).
  END 4 "arrived, then went silent"  (sweeper only) the newest fix is at the
        last stop as in END 3 and nothing has arrived for SILENT_END_MIN: the
        phone was switched off / lost GPS at the destination. Ends at that fix.
  LOOP  a route whose last stop is within 2 x arrive radius of the first: END 1,
        3 and 4 also need at least one middle stop visited or passed, so a bus
        standing at the depot when the trip starts can never end it.
  FLAG  AUTO_END_ENABLED (env, default ON) switches automatic ending off for the
        whole server; organizations.log_settings.auto_trip.auto_end per org.
  The stay is measured up to the newest fix, and in the sweeper up to at most
  FRESH_S after it (a phone that stops sending fixes is not proof of staying).
  The trip's ended_at is the moment the rule became true (honest with a late
  offline backlog), never in the future.

Settings: organizations.log_settings.auto_trip (jsonb; no migration needed),
every number clamped to BOUNDS. Never raises into the caller.
"""
from __future__ import annotations

import logging
import os
import time
from datetime import datetime, timedelta, timezone
from typing import Optional

import stop_progress as sp

log = logging.getLogger("auto_trip")

DEFAULTS: dict = {
    "reminders": True,            # notification at the scheduled start time
    "reminder_repeat_min": 5.0,   # one more reminder this long after it
    "watch_before_min": 10.0,     # location check window: from this long before the start ...
    "watch_after_min": 30.0,      # ... until this long after it
    "auto_start": False,          # start the trip when the bus clearly leaves stop 1
    "leave_m": 250.0,             # "clearly left": this far from stop 1, moving away
    "auto_end": True,
    "end_wait_min": 5.0,          # END 1: stayed at the last stop this long
    "end_parked_min": 5.0,        # END 2: all stops done, stood still this long
    "parked_radius_m": 60.0,
}
BOOLS = ("reminders", "auto_start", "auto_end")
BOUNDS: dict = {
    "reminder_repeat_min": (2.0, 30.0),
    "watch_before_min": (0.0, 15.0),   # never earlier than the School start gate (15 min)
    "watch_after_min": (5.0, 90.0),
    "leave_m": (120.0, 1000.0),
    "end_wait_min": (1.0, 30.0),
    "end_parked_min": (2.0, 60.0),
    "parked_radius_m": (25.0, 200.0),
}
PARKED_MPS = 1.0
FRESH_S = 120.0
LOOP_FACTOR = 2.0
FINAL_ZONE_M = 120.0       # END 3/4: "at the last stop" (GPS drift + parking slightly away)
SETTLE_MPS = 3.0           # END 3/4: slower than ~11 km/h = manoeuvring / parked, not driving
APPROACH_WINDOW_S = 120.0  # END 3: still getting closer over this window = still arriving ...
APPROACH_M = 25.0          # ... by more than this
SILENT_END_MIN = 10.0      # END 4: silence at the last stop before the trip is ended

AUTO_END_FLAG = os.getenv("AUTO_END_ENABLED", "1").strip().lower() not in ("0", "false", "off", "no")


def config(overrides: Optional[dict] = None) -> dict:
    cfg = dict(DEFAULTS)
    ov = overrides if isinstance(overrides, dict) else {}
    for k in BOOLS:
        if isinstance(ov.get(k), bool):
            cfg[k] = ov[k]
    for k, (lo, hi) in BOUNDS.items():
        v = ov.get(k)
        if isinstance(v, (int, float)) and not isinstance(v, bool) and v == v:
            cfg[k] = float(min(hi, max(lo, v)))
    return cfg


def validate_patch(current: Optional[dict], patch: dict) -> dict:
    """Merge a PATCH into the stored settings. Raises ValueError on bad input
    (unknown key, wrong type, out of range) so the manager sees why."""
    out = {k: v for k, v in (current or {}).items() if k in DEFAULTS}
    for k, v in (patch or {}).items():
        if k not in DEFAULTS:
            raise ValueError(f"'{k}' is not an automatic-trip setting.")
        if k in BOOLS:
            if not isinstance(v, bool):
                raise ValueError(f"'{k}' must be true or false.")
            out[k] = v
            continue
        if isinstance(v, bool) or not isinstance(v, (int, float)):
            raise ValueError(f"'{k}' must be a number.")
        lo, hi = BOUNDS[k]
        if not (lo <= float(v) <= hi):
            raise ValueError(f"'{k}' must be between {lo:g} and {hi:g}.")
        out[k] = float(v)
    return out


def _parse(t) -> Optional[datetime]:
    if t is None:
        return None
    try:
        return sp._parse(t)
    except Exception:
        return None


def _iso(d: datetime) -> str:
    return d.astimezone(timezone.utc).isoformat()


# ── pure rules ───────────────────────────────────────────────────────────────

def is_loop(stops: list, sp_cfg: Optional[dict] = None) -> bool:
    if len(stops) < 2:
        return False
    r = (sp_cfg or sp.config())["arrive_radius_m"]
    a, b = stops[0], stops[-1]
    return sp.haversine_m(float(a["lat"]), float(a["lng"]), float(b["lat"]), float(b["lng"])) <= LOOP_FACTOR * r


def _went_out(state: dict, stops: list) -> bool:
    """A middle stop was really served (visited or passed): the bus left the depot."""
    for s in stops[1:-1]:
        if (state.get("stops", {}).get(s["id"]) or {}).get("status") in ("visited", "passed"):
            return True
    return False


def parked_run(fixes: list) -> tuple[Optional[datetime], Optional[datetime]]:
    """(run start, newest fix time) of the stand-still run that ends at the
    newest fix: walking back while each fix stays within the radius of the
    newest one and is slow (or has no speed). Radius from DEFAULTS unless the
    fixes carry `_radius`. `fixes` = chronological accepted fixes."""
    if not fixes:
        return None, None
    radius = float(fixes[-1].get("_radius") or DEFAULTS["parked_radius_m"])
    last = fixes[-1]
    t_last = _parse(last.get("recorded_at") or last.get("t"))
    start = t_last
    for f in reversed(fixes):
        d = sp.haversine_m(float(f["lat"]), float(f["lng"]), float(last["lat"]), float(last["lng"]))
        spd = f.get("speed")
        if d > radius or (spd is not None and float(spd) > PARKED_MPS):
            break
        start = _parse(f.get("recorded_at") or f.get("t")) or start
    return start, t_last


def settled_run(fixes: list, stop: dict) -> tuple:
    """(run start, newest fix time, newest distance m) of the run that ends at the
    newest fix while every fix is within FINAL_ZONE_M of `stop` and slow (or has
    no speed). (None, None, None) when the newest fix is not at the stop."""
    if not fixes:
        return None, None, None
    slat, slng = float(stop["lat"]), float(stop["lng"])
    start = None
    for f in reversed(fixes):
        d = sp.haversine_m(float(f["lat"]), float(f["lng"]), slat, slng)
        spd = f.get("speed")
        if d > FINAL_ZONE_M or (spd is not None and float(spd) > SETTLE_MPS):
            break
        start = _parse(f.get("recorded_at") or f.get("t")) or start
    if start is None:
        return None, None, None
    last = fixes[-1]
    return (start, _parse(last.get("recorded_at") or last.get("t")),
            sp.haversine_m(float(last["lat"]), float(last["lng"]), slat, slng))


def _still_approaching(fixes: list, stop: dict, newest: datetime) -> bool:
    """The bus got more than APPROACH_M closer to the stop over the last
    APPROACH_WINDOW_S: it is still arriving (e.g. a jam just before the stop)."""
    slat, slng = float(stop["lat"]), float(stop["lng"])
    since = newest - timedelta(seconds=APPROACH_WINDOW_S)
    recent = [f for f in fixes if (_parse(f.get("recorded_at") or f.get("t")) or newest) >= since]
    if len(recent) < 2:
        return False
    d = [sp.haversine_m(float(f["lat"]), float(f["lng"]), slat, slng) for f in recent]
    return d[0] - d[-1] > APPROACH_M and d[-1] > 10.0


def end_decision(state: dict, stops: list, recent: Optional[list], cfg: dict, sp_cfg: Optional[dict] = None,
                 now: Optional[datetime] = None) -> Optional[dict]:
    """The auto-end verdict for an ACTIVE trip, or None. Pure.

    state   the shared progression state (trips.progress_state)
    recent  chronological accepted fixes of the last few minutes (END 2 only)
    now     the sweeper's clock; None in the ping path (measure to the newest fix)

    Returns {"rule", "ended_at", "stop_name", "stayed_s", "waiting_until"?} when the
    trip must end; {"rule": "waiting", ...} / {"rule": "held_loop", ...} are
    returned as NOT-yet verdicts (the caller logs them once, never ends)."""
    if not cfg.get("auto_end") or not stops or not isinstance(state, dict):
        return None
    lf = state.get("last_fix")
    if not lf:
        return None
    t_last = _parse(lf.get("t"))
    if t_last is None:
        return None
    ref = t_last
    if now is not None:
        ref = min(now, t_last + timedelta(seconds=FRESH_S))
        if ref < t_last:
            ref = t_last
    n = len(stops)
    k = int(state.get("k") or 0)
    last = stops[-1]
    rec = (state.get("stops") or {}).get(last["id"]) or {}

    # END 1 — at the last stop, still inside it, stayed long enough.
    if k == n - 1 and state.get("inside") == last["id"] and rec.get("arrived") and rec.get("entered_at"):
        if n >= 2 and is_loop(stops, sp_cfg) and not _went_out(state, stops):
            return {"rule": "held_loop", "stop_name": last.get("name"), "entered_at": rec.get("entered_at")}
        entered = _parse(rec["entered_at"])
        wait = timedelta(minutes=cfg["end_wait_min"])
        if entered is None:
            return None
        if ref - entered >= wait:
            return {"rule": "at_last_stop", "ended_at": _iso(entered + wait), "stop_name": last.get("name"),
                    "stayed_s": round((ref - entered).total_seconds()), "entered_at": rec["entered_at"]}
        return {"rule": "waiting", "stop_name": last.get("name"), "entered_at": rec["entered_at"],
                "waiting_until": _iso(entered + wait)}

    # END 3 / END 4 — settled at (or near) the last stop, whatever the arrival
    # gate said; END 4 = the phone went silent there (sweeper clock only).
    if n >= 2 and k == n - 1 and recent:
        if is_loop(stops, sp_cfg) and not _went_out(state, stops):
            return None
        start, newest, dist = settled_run(recent, last)
        if start is not None and newest is not None:
            if now is not None and (now - newest).total_seconds() >= SILENT_END_MIN * 60:
                return {"rule": "silent_at_last_stop", "ended_at": _iso(newest), "stop_name": last.get("name"),
                        "stayed_s": round((newest - start).total_seconds()), "settled_since": _iso(start),
                        "distance_m": round(dist or 0), "silent_s": round((now - newest).total_seconds())}
            ref3 = newest if now is None else max(newest, min(now, newest + timedelta(seconds=FRESH_S)))
            wait = timedelta(minutes=cfg["end_wait_min"])
            if ref3 - start >= wait and not _still_approaching(recent, last, newest):
                return {"rule": "settled_at_last_stop", "ended_at": _iso(start + wait), "stop_name": last.get("name"),
                        "stayed_s": round((ref3 - start).total_seconds()), "settled_since": _iso(start),
                        "distance_m": round(dist or 0)}
            return {"rule": "waiting", "stop_name": last.get("name"), "entered_at": _iso(start),
                    "waiting_until": _iso(start + wait)}

    # END 2 — every stop decided, bus parked.
    if k >= n and recent:
        fx = [dict(f, _radius=cfg["parked_radius_m"]) for f in recent]
        start, newest = parked_run(fx)
        if start is None or newest is None:
            return None
        if now is not None:
            newest = max(newest, min(now, newest + timedelta(seconds=FRESH_S)))
        need = timedelta(minutes=cfg["end_parked_min"])
        if newest - start >= need:
            return {"rule": "parked_after_route", "ended_at": _iso(start + need), "stop_name": None,
                    "stayed_s": round((newest - start).total_seconds()), "parked_since": _iso(start)}
    return None


def start_window(start_local: datetime, cfg: dict) -> tuple[datetime, datetime]:
    return (start_local - timedelta(minutes=cfg["watch_before_min"]),
            start_local + timedelta(minutes=cfg["watch_after_min"]))


def check_auto_start(now: datetime, start_local: Optional[datetime], cfg: dict,
                     requested_started_at: Optional[datetime]) -> tuple[bool, str, Optional[datetime]]:
    """(allowed, reason, started_at) for an app's AUTOMATIC start request.
    started_at = the first fix of the departure watch, clamped into the window
    and never in the future; None means 'now'."""
    if not cfg.get("auto_start"):
        return False, "Automatic start is switched off for this organization.", None
    if start_local is None:
        return False, "This trip has no scheduled start time, so it cannot start automatically.", None
    w_from, w_until = start_window(start_local, cfg)
    if not (w_from <= now <= w_until):
        return False, "Outside the automatic start window of this trip.", None
    st = requested_started_at
    if st is None:
        return True, "ok", None
    if st.tzinfo is None:
        st = st.replace(tzinfo=timezone.utc)
    st = max(w_from, min(st, now))
    return True, "ok", st


def in_watch_window(now: datetime, start_local: Optional[datetime], cfg: dict) -> bool:
    if start_local is None:
        return False
    w_from, w_until = start_window(start_local, cfg)
    return w_from <= now <= w_until


# ── plain-language text (formal English + simplified MSA) ────────────────────

def end_messages(dec: dict, *, time_en: str, time_ar: str) -> tuple[str, str]:
    from trip_lifecycle import ar_minutes, en_minutes
    mins = max(1, int(round((dec.get("stayed_s") or 0) / 60)))
    if dec.get("rule") == "at_last_stop":
        stop = dec.get("stop_name") or "the last stop"
        stop_ar = dec.get("stop_name") or "المحطة الأخيرة"
        return (f"Trip ended automatically at {time_en}: the bus arrived at the last stop ({stop}) and stayed there {en_minutes(mins)}.",
                f"انتهت الرحلة تلقائيًا الساعة {time_ar}: وصلت الحافلة إلى المحطة الأخيرة ({stop_ar}) وبقيت فيها {ar_minutes(mins)}.")
    if dec.get("rule") == "settled_at_last_stop":
        stop = dec.get("stop_name") or "the last stop"
        stop_ar = dec.get("stop_name") or "المحطة الأخيرة"
        return (f"Trip ended automatically at {time_en}: the bus reached the last stop ({stop}) and stayed there {en_minutes(mins)}.",
                f"انتهت الرحلة تلقائيًا الساعة {time_ar}: وصلت الحافلة إلى المحطة الأخيرة ({stop_ar}) وبقيت فيها {ar_minutes(mins)}.")
    if dec.get("rule") == "silent_at_last_stop":
        stop = dec.get("stop_name") or "the last stop"
        stop_ar = dec.get("stop_name") or "المحطة الأخيرة"
        return (f"Trip ended automatically at {time_en}: the bus was at the last stop ({stop}), then the phone stopped sending its location.",
                f"انتهت الرحلة تلقائيًا الساعة {time_ar}: كانت الحافلة في المحطة الأخيرة ({stop_ar}) ثم توقف الهاتف عن إرسال الموقع.")
    return (f"Trip ended automatically at {time_en}: all stops were completed and the bus stood still for {en_minutes(mins)}.",
            f"انتهت الرحلة تلقائيًا الساعة {time_ar}: اكتملت جميع المحطات وتوقفت الحافلة {ar_minutes(mins)}.")


# ── glue (database) ──────────────────────────────────────────────────────────

def org_config(org_id: str) -> dict:
    try:
        from database import supabase
        rows = supabase.table("organizations").select("log_settings").eq("id", org_id).limit(1).execute().data
        ls = (rows[0].get("log_settings") or {}) if rows else {}
        return config(ls.get("auto_trip") if isinstance(ls, dict) else None)
    except Exception:
        return config()


def _recent_fixes(trip_id: str, since: datetime) -> list:
    from database import supabase
    try:
        rows = (supabase.table("location_pings").select("lat, lng, speed, recorded_at, is_outlier")
                .eq("trip_id", trip_id).gte("recorded_at", since.isoformat())
                .order("recorded_at", desc=False).limit(2000).execute().data) or []
    except Exception:
        return []
    return [r for r in rows if not r.get("is_outlier")]


_noted: dict = {}


def _note_once(key: str) -> bool:
    """True the first time `key` is seen in this process (bounded)."""
    if key in _noted:
        return False
    if len(_noted) > 5000:
        _noted.clear()
    _noted[key] = time.time()
    return True


def maybe_auto_end(trip: dict, *, now: Optional[datetime] = None, source: str = "pings") -> Optional[dict]:
    """Decide and, when due, END the trip automatically. `trip` needs id, org_id,
    driver_id, route_id, status. Returns the decision when the trip was ended.
    Never raises."""
    try:
        if trip.get("status") != "active" or not AUTO_END_FLAG:
            return None
        cfg = org_config(trip["org_id"])
        if not cfg["auto_end"]:
            return None
        import progress_runtime
        import trip_events
        if not progress_runtime.available():
            return None
        stops = progress_runtime.load_stops(trip.get("route_id"))
        if not stops:
            return None
        state, _v = progress_runtime._load_state(trip["id"])
        sp_cfg = progress_runtime.org_config(trip["org_id"])
        recent = None
        lf = state.get("last_fix") if isinstance(state, dict) else None
        if lf and int(state.get("k") or 0) >= len(stops) - 1:
            t_last = _parse(lf.get("t"))
            if t_last is not None:
                span = max(cfg["end_parked_min"], cfg["end_wait_min"]) + 3
                recent = _recent_fixes(trip["id"], t_last - timedelta(minutes=span))
        dec = end_decision(state, stops, recent, cfg, sp_cfg, now=now)
        if not dec:
            return None
        if dec["rule"] in ("waiting", "held_loop"):
            key = f"{trip['id']}:{dec['rule']}:{dec.get('entered_at')}"
            if _note_once(key):
                if dec["rule"] == "waiting":
                    from trip_lifecycle import fmt_time_en
                    until = _parse(dec["waiting_until"])
                    trip_events.emit(trip, "auto_end_waiting",
                                     f"The bus reached the last stop ({dec.get('stop_name') or 'last stop'}). The trip will end "
                                     f"automatically at {fmt_time_en(until)} if the bus is still there.",
                                     {"waiting_until": dec["waiting_until"], "end_wait_min": cfg["end_wait_min"], "source": source})
                else:
                    trip_events.emit(trip, "auto_end_held",
                                     "The bus is at the last stop, which is also the first stop of this loop route, but no middle stop "
                                     "has been served yet, so the trip is not ended automatically.",
                                     {"stop": dec.get("stop_name"), "source": source})
            return None
        return _end(trip, dec, cfg, now or datetime.now(timezone.utc), source)
    except Exception as exc:
        log.warning("auto-end %s failed: %s", trip.get("id"), str(exc)[:160])
        return None


def _end(trip: dict, dec: dict, cfg: dict, now: datetime, source: str) -> Optional[dict]:
    from database import supabase
    import progress_runtime
    import trip_events
    import trip_lifecycle as lc
    ended_at = min(_parse(dec["ended_at"]) or now, now)
    started = _parse(trip.get("started_at"))
    if started and ended_at < started:
        ended_at = now
    upd = (supabase.table("trips").update({"status": "completed", "ended_at": ended_at.isoformat()})
           .eq("id", trip["id"]).eq("status", "active").execute()).data
    if not upd:
        return None  # ended meanwhile (driver, manager or the other path)
    row = {**trip, **upd[0]}
    progress_runtime.finalize(row, ended_at)
    try:
        from routers.trips import _compute_trip_performance
        _compute_trip_performance(row)
    except Exception:
        pass
    en, ar = end_messages(dec, time_en=lc.fmt_time_en(ended_at), time_ar=lc.fmt_time_ar(ended_at))
    detail = {"rule": dec["rule"], "stayed_s": dec.get("stayed_s"), "stop": dec.get("stop_name"), "source": source,
              "decided_at": now.isoformat(), "end_wait_min": cfg["end_wait_min"], "end_parked_min": cfg["end_parked_min"],
              "message_en": en, "message_ar": ar}
    lc.on_trip_ended(row, "auto_completed", at=ended_at, detail=detail)
    trip_events.emit(row, "auto_end", en, {**detail, "ended_at": ended_at.isoformat()}, occurred_at=ended_at)
    log.info("auto-ended trip %s (%s)", trip["id"], dec["rule"])
    return {**dec, "ended_at": ended_at.isoformat(), "message_en": en, "message_ar": ar}
