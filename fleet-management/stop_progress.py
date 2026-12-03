"""STOP PROGRESSION — "which stop is the bus heading to?" — ONE rule, shared.

Used by the backend (routers/trips.py: stop visits + trip decision log + the
driver's GET /trips/{id}/progress) and mirrored 1:1 by the driver app
(shared/dart/stop_progress.dart; both are checked against the SAME golden
vectors in tests/stop_progress_vectors.json). Module-agnostic: no School /
University branching anywhere; each org's stops and settings stay its own.

Pure functions over a JSON-serialisable state, fed with ACCEPTED fixes in time
order (gps_filter already removed impossible / duplicate fixes):

    state = new_state()
    state, decisions = step(state, stops, fix, cfg)      # per accepted fix
    state, decisions = finalize(state, stops, at, cfg)   # trip ended
    view = summary(state, stops, cfg)                    # next stop / ETA / progress

THE RULE
  * DONE when the bus comes within ARRIVE radius (default 60 m) of the stop —
    measured as the closest approach along the segment between consecutive fixes,
    so a bus at 100 km/h sampled every 5 s (139 m apart) cannot jump over it.
      - stayed >= stop_dwell_s inside, or slowed to <= stopped_mps -> VISITED
        ("arrived at X")
      - drove through without stopping                           -> PASSED
        ("passed ~25 m from X without stopping")
  * DONE when the bus clearly went BY the stop without entering the radius:
    it is moving away from stop N (distance growing, `away_m` beyond its closest
    approach, for `away_fixes` consecutive fixes) AND it is beyond N toward N+1
    (closer to N+1 than N itself is). Closest approach <= pass radius -> PASSED
    ("passed ~120 m from X"), otherwise SKIPPED ("skipped X: closest 820 m, bus
    moved on toward Y").
  * Entering the radius of one of the next `lookahead` stops first closes the
    stops in between (passed / skipped by their closest approach) — but only
    when the bus is not still closing in on stop N (a later stop that lies on the
    road BEFORE N never steals the pointer).
  * Hysteresis: leaving a stop needs `exit_fixes` consecutive fixes beyond
    radius + exit_hysteresis_m, and a decided stop is never undone, so GPS drift
    at a stop cannot flip the pointer back and forth. The only change to a
    decided stop is an UPGRADE when the bus later really reaches it
    (skipped -> passed -> visited: doubling back, a stop passed twice).
  * The last stop is never skipped by movement (only by reaching it, or at the
    trip end), and stops left at the end are SKIPPED ("trip ended before X").
  * Near-stop wait: a bus that never entered the radius but stood still for
    >= near_dwell_s within near_radius_m of the stop is VISITED ("arrived near X:
    waited 4 min ~170 m from the stop pin") — the pin is off, not the bus. Seen
    on the real 6th of October trip (MSA University, 26 slow fixes at 174 m).
"""

from __future__ import annotations

import math
from datetime import datetime, timedelta, timezone
from typing import Optional

import route_match as rmatch

VERSION = 1
INF = float("inf")

DEFAULTS = {
    "arrive_radius_m": 60.0,
    "exit_hysteresis_m": 40.0,
    "exit_fixes": 2,
    "pass_radius_m": 150.0,
    "away_m": 100.0,
    "away_fixes": 2,
    "stop_dwell_s": 20.0,     # speedless fixes only: inside this long = stopped (legacy rule)
    "stopped_mps": 1.5,       # legacy (kept for org overrides / old states; see stand_mps)
    # "Really stood still" (Part 5): consecutive fixes at <= stand_mps add up to
    # >= min_stand_s. A crawl past the stop in traffic (5 km/h = 1.4 m/s) never
    # qualifies — it used to count as a visit after 20 s inside the radius.
    "stand_mps": 0.8,
    "min_stand_s": 5.0,
    "long_inside_s": 45.0,    # no progress inside the radius over this long = stopped,
                              # whatever the phone says the speed is (bogus Doppler speed)
    "lookahead": 2,
    "max_interp_gap_s": 60.0,
    "road_factor": 1.25,
    "min_eta_speed_mps": 5.0,
    # Stop pin a bit off the real stopping place (campus gates, a stop drawn on
    # the wrong side of a divided road): the bus WAITED nearby without ever
    # entering the arrival radius. Applied only when the stop is decided, so it
    # can never move the pointer early.
    "near_radius_m": 300.0,
    "near_dwell_s": 60.0,
    "near_moving_mps": 3.0,
    # CAME ALONG (flag, on by default): a bus that already drove the route
    # forward into a stop's radius is AT that stop, whatever it does next - a
    # turnaround at the last stop, pulling into a bay or a terminal beside the
    # line. Its later sideways movement no longer blocks the arrival as
    # "crossing" (meant for a bus that never drove the route there: a flyover, a
    # crossing road). Org-switchable: log_settings.stop_progress.came_along = false.
    "came_along": True,
    # LAST STOP (flag, on by default): the end of the line is where buses turn
    # around and pull into terminals from side roads. A long stand (>=
    # long_inside_s) inside the LAST stop's radius is an arrival even when the
    # bus came in across the line. 1 Dec 2026 (test55): the bus looped round,
    # parked beside the final stop for 7 minutes and was never credited, so the
    # trip did not end by itself. Org-switchable: last_stop_stand = false.
    "last_stop_stand": True,
}


# Org-configurable thresholds (organizations.log_settings.stop_progress) and
# their safe ranges. Anything outside is clamped; unknown keys are ignored.
BOUNDS = {
    "arrive_radius_m": (25.0, 300.0),
    "exit_hysteresis_m": (10.0, 150.0),
    "exit_fixes": (1.0, 5.0),
    "pass_radius_m": (60.0, 600.0),
    "away_m": (30.0, 500.0),
    "away_fixes": (1.0, 5.0),
    "stop_dwell_s": (5.0, 300.0),
    "stand_mps": (0.3, 2.0),
    "min_stand_s": (3.0, 120.0),
    "long_inside_s": (20.0, 600.0),
    "lookahead": (1.0, 5.0),
    "max_interp_gap_s": (15.0, 300.0),
    "road_factor": (1.0, 2.0),
    "min_eta_speed_mps": (1.0, 20.0),
    "near_radius_m": (100.0, 600.0),
    "near_dwell_s": (20.0, 600.0),
    "near_moving_mps": (1.0, 6.0),
}


# On/off rule switches (bool, default on; org override in the same jsonb).
FLAGS = ("came_along", "last_stop_stand")


def config(overrides: Optional[dict] = None) -> dict:
    """Effective config. Every key in BOUNDS is org-configurable (clamped to its
    range). The pass radius follows the arrive radius (>= 2.5 x radius, never
    below 150 m) unless the org sets it explicitly (never below 1.5 x radius)."""
    cfg = dict(DEFAULTS)
    ov = overrides or {}
    for k, (lo, hi) in BOUNDS.items():
        v = ov.get(k)
        if isinstance(v, (int, float)) and not isinstance(v, bool) and v == v:
            cfg[k] = float(min(hi, max(lo, v)))
    auto_pass = max(DEFAULTS["pass_radius_m"], 2.5 * cfg["arrive_radius_m"])
    explicit = ov.get("pass_radius_m")
    if isinstance(explicit, (int, float)) and not isinstance(explicit, bool):
        cfg["pass_radius_m"] = max(cfg["pass_radius_m"], 1.5 * cfg["arrive_radius_m"])
    else:
        cfg["pass_radius_m"] = auto_pass
    for flag in FLAGS:
        if isinstance(ov.get(flag), bool):
            cfg[flag] = ov[flag]
    return cfg


def app_config(cfg: dict) -> dict:
    """The effective config as sent to the driver app (progress.stop_config):
    every org-configurable number plus the on/off rule flags."""
    return {**{k: cfg[k] for k in BOUNDS}, **{k: bool(cfg.get(k, True)) for k in FLAGS}}


# ── geometry ─────────────────────────────────────────────────────────────────

def haversine_m(lat1: float, lng1: float, lat2: float, lng2: float) -> float:
    r = 6_371_000.0
    p1, p2 = math.radians(lat1), math.radians(lat2)
    dp, dl = p2 - p1, math.radians(lng2 - lng1)
    a = math.sin(dp / 2) ** 2 + math.cos(p1) * math.cos(p2) * math.sin(dl / 2) ** 2
    return 2 * r * math.asin(min(1.0, math.sqrt(a)))


def closest_on_segment(a: dict, b: dict, s: dict) -> tuple:
    """(distance_m, fraction 0..1) of the closest point to stop `s` on segment
    a->b, local equirectangular projection (sub-metre error at these scales)."""
    k = 111_320.0
    c = math.cos(math.radians(s["lat"]))
    ax, ay = (a["lng"] - s["lng"]) * k * c, (a["lat"] - s["lat"]) * k
    bx, by = (b["lng"] - s["lng"]) * k * c, (b["lat"] - s["lat"]) * k
    dx, dy = bx - ax, by - ay
    l2 = dx * dx + dy * dy
    t = 0.0 if l2 == 0 else max(0.0, min(1.0, -(ax * dx + ay * dy) / l2))
    return math.hypot(ax + t * dx, ay + t * dy), t


def _parse(t) -> datetime:
    if isinstance(t, datetime):
        return t if t.tzinfo else t.replace(tzinfo=timezone.utc)
    d = datetime.fromisoformat(str(t).replace("Z", "+00:00"))
    return d if d.tzinfo else d.replace(tzinfo=timezone.utc)


def _iso(d: datetime) -> str:
    return d.astimezone(timezone.utc).isoformat().replace("+00:00", "Z")


def _r1(x):
    return None if x is None else round(float(x), 1)


# ── state ────────────────────────────────────────────────────────────────────

def new_state() -> dict:
    return {"v": VERSION, "k": 0, "stops": {}, "inside": None, "exit_count": 0,
            "away": {"count": 0, "last_d": None}, "revisit": None, "last_fix": None,
            "speed_ema": None, "fixes": 0}


def _rec(state: dict, stop: dict) -> dict:
    return state["stops"].setdefault(stop["id"], {
        "status": None, "closest_m": None, "closest_at": None, "entered_at": None,
        "last_inside_at": None, "min_speed": None, "arrived": False, "decided_at": None,
        "near_since": None, "near_dwell_s": 0.0, "near_m": None, "near_stand_since": None, "near_stand_s": 0.0, "near_stand_m": None,
        "stand_s": 0.0, "stand_run": 0.0, "stand_n": 0, "speedless": False, "max_speed": None, "how": None, "win": None, "still_s": 0.0})


def _name(stop: dict) -> str:
    return stop.get("name") or f"stop {stop.get('stop_order')}"


def _decision(type_: str, stop: Optional[dict], at: datetime, message: str, **payload) -> dict:
    d = {"type": type_, "at": _iso(at), "message": message, "payload": payload}
    if stop is not None:
        d["stop_id"] = stop["id"]
        d["stop_order"] = stop.get("stop_order")
        d["stop_name"] = stop.get("name")
    return d


def _visit(stop: dict, status: str, rec: dict, arrival: Optional[str], departure: Optional[str] = None) -> dict:
    return {"type": "visit", "stop_id": stop["id"], "stop_order": stop.get("stop_order"), "status": status,
            "arrival_time": arrival, "departure_time": departure, "closest_m": _r1(rec.get("closest_m"))}


def _next_changed(stops: list, state: dict, at: datetime, why: str) -> dict:
    k = state["k"]
    nxt = stops[k] if k < len(stops) else None
    msg = (f"next stop is now {_name(nxt)} (#{nxt.get('stop_order')})" if nxt else "all stops done") + f" — {why}"
    return _decision("next_stop_changed", nxt, at, msg, next_index=k, reason=why)


def _close_stop(state: dict, stops: list, i: int, at: datetime, cfg: dict, why: str) -> list:
    """Decide stop i (not yet decided) from what we observed, advance pointer."""
    s = stops[i]
    rec = _rec(state, s)
    out = []
    closest = rec.get("closest_m")
    if rec.get("arrived"):
        rec["status"] = "visited"
        conf = _confidence(rec, rec.get("how"), cfg)
        rec["confidence"] = conf
        out.append(_decision("stop_departed", s, at,
                             f"left {_name(s)} after {round(_dwell(rec) or 0)} s (stood {round(rec.get('stand_s') or 0)} s, {conf} confidence)",
                             arrival=rec.get("entered_at"), departure=rec.get("last_inside_at"),
                             dwell_s=_dwell(rec), stand_s=_r1(rec.get("stand_s")), how=rec.get("how"), confidence=conf))
        out.append(_visit(s, "visited", rec, rec.get("entered_at"), rec.get("last_inside_at")))
    elif (closest is None or closest > cfg["arrive_radius_m"]) and (rec.get("near_dwell_s") or 0) >= cfg["near_dwell_s"]:
        rec["status"] = "visited"
        mins = rec["near_dwell_s"] / 60.0
        rec["how"] = "near"
        rec["confidence"] = "low"
        out.append(_decision("stop_arrived", s, at,
                             f"arrived near {_name(s)}: waited {mins:.1f} min about {round(rec['near_m'] or closest or 0)} m "
                             f"from the stop pin (pin may be misplaced; low confidence)",
                             near=True, near_dwell_s=_r1(rec["near_dwell_s"]), near_m=_r1(rec.get("near_m")),
                             closest_m=_r1(closest), reason=why, how="near", confidence="low"))
        out.append(_visit(s, "visited", rec, rec.get("closest_at") or _iso(at)))
    elif (rec.get("near_stand_s") or 0) >= cfg["near_dwell_s"]:
        rec["status"] = "visited"
        rec["how"] = "near"
        rec["confidence"] = "low"
        out.append(_decision("stop_arrived", s, at,
                             f"arrived near {_name(s)}: stood {round(rec['near_stand_s'])} s about "
                             f"{round(rec.get('near_stand_m') or 0)} m from the pin, then drove past it (low confidence)",
                             near=True, near_stand_s=_r1(rec["near_stand_s"]), near_m=_r1(rec.get("near_stand_m")),
                             closest_m=_r1(closest), reason=why, how="near", confidence="low"))
        out.append(_visit(s, "visited", rec, rec.get("closest_at") or _iso(at)))
    elif closest is not None and closest <= cfg["pass_radius_m"]:
        rec["status"] = "passed"
        top = rec.get("max_speed")
        out.append(_decision("stop_passed", s, at,
                             f"passed ~{round(closest)} m from {_name(s)} without stopping"
                             + (f" (fastest {round(top * 3.6)} km/h, stood {round(rec.get('stand_s') or 0)} s)" if top is not None else ""),
                             closest_m=_r1(closest), closest_at=rec.get("closest_at"), reason=why,
                             min_speed_mps=_r1(rec.get("min_speed")), max_speed_mps=_r1(top)))
        out.append(_visit(s, "passed", rec, rec.get("closest_at") or _iso(at)))
    else:
        rec["status"] = "skipped"
        far = f"closest approach {round(closest)} m" if closest is not None else "never approached"
        out.append(_decision("stop_skipped", s, at, f"skipped {_name(s)}: {far}, {why}",
                             closest_m=_r1(closest), closest_at=rec.get("closest_at"), reason=why))
        out.append(_visit(s, "skipped", rec, rec.get("closest_at") or _iso(at)))
    rec["decided_at"] = _iso(at)
    if state["inside"] == s["id"]:
        state["inside"] = None
    state["exit_count"] = 0
    state["away"] = {"count": 0, "last_d": None}
    if state["k"] == i:
        state["k"] = i + 1
    return out


def _dwell(rec: dict) -> Optional[float]:
    if rec.get("entered_at") and rec.get("last_inside_at"):
        return _r1((_parse(rec["last_inside_at"]) - _parse(rec["entered_at"])).total_seconds())
    return None


def _stopped(rec: dict, cfg: dict) -> Optional[str]:
    """Why the bus counts as having STOPPED at this stop, or None.
    'stood'  — consecutive slow fixes add up to min_stand_s (device speed known)
    'long'   — inside the radius for long_inside_s and still within half a radius
               of where it entered (parked, but the phone's speed is unusable)
    'dwell'  — legacy rule, only when some fix had no device speed"""
    if (rec.get("stand_s") or 0.0) >= cfg["min_stand_s"]:
        return "stood"
    if (rec.get("still_s") or 0.0) >= cfg["long_inside_s"]:
        return "long"
    d = _dwell(rec)
    if rec.get("speedless") and d is not None and d >= cfg["stop_dwell_s"]:
        return "dwell"
    return None


def _confidence(rec: dict, how: Optional[str], cfg: dict) -> str:
    """How sure a VISITED verdict is (shown in Trip debug, never changes the verdict)."""
    if how == "near":
        return "low"
    closest = rec.get("closest_m")
    stand = rec.get("stand_s") or 0.0
    if how == "stood" and stand >= 4 * cfg["min_stand_s"] and closest is not None and closest <= cfg["arrive_radius_m"] / 2 \
            and not rec.get("pin_far"):
        return "high"
    if how in ("stood", "long"):
        return "medium"
    return "low"


_EPOCH = datetime(1970, 1, 1, tzinfo=timezone.utc)


def _us(at: datetime) -> int:
    return (at - _EPOCH) // timedelta(microseconds=1)


def _track_still(rec: dict, p: dict, at: datetime, cfg: dict) -> None:
    win = list(rec.get("win") or [])
    now = _us(at)
    win_us = int(cfg["long_inside_s"] * 1e6)
    win.append([p["lat"], p["lng"], now])
    while len(win) > 2 and now - win[1][2] >= win_us:
        win.pop(0)
    rec["win"] = win
    rec["still_s"] = 0.0
    span = now - win[0][2]
    if span >= win_us and len(win) >= 6:
        mid = win[0][2] + span // 2
        a = [x for x in win if x[2] < mid]
        b = [x for x in win if x[2] >= mid]
        if a and b:
            ca = (sum(x[0] for x in a) / len(a), sum(x[1] for x in a) / len(a))
            cb = (sum(x[0] for x in b) / len(b), sum(x[1] for x in b) / len(b))
            if haversine_m(ca[0], ca[1], cb[0], cb[1]) <= cfg["arrive_radius_m"] / 3:
                rec["still_s"] = _r1(span / 1e6)


def _track_stand(rec: dict, prev_speed, speed, dt, device_speed: bool, cfg: dict, p: Optional[dict] = None,
                 at: Optional[datetime] = None) -> None:
    """Accumulate standing time inside the radius (call for every inside fix).
    `p`/`at` = this fix. STATIONARY CHECK (speed-independent): the inside fixes
    of the last long_inside_s are split in two halves by time; when the centres
    of the halves are within a third of the radius, the bus has not progressed
    (parked, whatever speed the phone claims): still_s = the window length. A
    5 km/h crawl moves ~40 m between the half centres over 60 s; GPS noise on a
    parked bus averages out."""
    if p is not None and at is not None:
        _track_still(rec, p, at, cfg)
    if not device_speed:
        rec["speedless"] = True
    if speed is not None:
        rec["max_speed"] = speed if rec.get("max_speed") is None else max(rec["max_speed"], speed)
    if dt is not None and speed is not None and prev_speed is not None:
        # CONTINUOUS standing: speed is taken as linear between two fixes and the
        # time spent at <= stand_mps is added to the current run; a fix above it
        # ends the run. A run only counts once it holds >= 2 slow fixes in a row,
        # so one noisy dip in a crawl, or a one-fix brake in stop-and-go traffic,
        # is never "stood still". stand_s = the longest counted run.
        thr = cfg["stand_mps"]
        span = min(dt, cfg["max_interp_gap_s"])
        lo, hi = min(prev_speed, speed), max(prev_speed, speed)
        slow = span if hi <= thr else (0.0 if lo > thr else span * (thr - lo) / (hi - lo))
        run = (rec.get("stand_run") or 0.0) + slow
        if speed <= thr:
            rec["stand_n"] = (rec.get("stand_n") or 0) + 1
            rec["stand_run"] = run
        else:
            rec["stand_run"] = 0.0
        if (rec.get("stand_n") or 0) >= 2:
            rec["stand_s"] = max(rec.get("stand_s") or 0.0, run)
        if speed > thr:
            rec["stand_n"] = 0


# ── the step ─────────────────────────────────────────────────────────────────

def step(state: dict, stops: list, fix: dict, cfg: Optional[dict] = None, route: Optional[dict] = None) -> tuple:
    """Feed one ACCEPTED fix {lat, lng, recorded_at, speed?}. `stops` ordered by
    stop_order, each {id, stop_order, name, lat, lng}. Returns (state, decisions);
    decisions of type 'visit' are stop_visits upserts, the rest are log events.

    ROUTE MODE (`route` = route_match.prepare(...) with ok=True): every distance
    to a stop is measured ON THE ROUTE - hypot(distance along the line between
    the bus and the stop's place, the bus's offset from the line) - while the bus
    is matched to the line (2D to the pin otherwise). So a stop on a section the
    route drives twice is only reached on its own pass, a pin drawn off the road
    is reached at its place on the road, a parallel road is not the stop, and a
    first arrival needs the bus going the right way (not backwards along the
    line, not crossing it on a flyover). Without a usable route: the 2D rule."""
    cfg = cfg or config()
    if route is not None and not route.get("ok"):
        route = None
    out: list = []
    if not stops:
        return state, out
    t = _parse(fix["recorded_at"])
    p = {"lat": float(fix["lat"]), "lng": float(fix["lng"])}
    prev = state.get("last_fix")
    if prev is not None and t <= _parse(prev["t"]):
        return state, [_decision("fix_out_of_order", None, t, "fix older than the last one used — ignored for stop progress",
                                 fix_at=_iso(t), last_at=prev["t"])]
    dt = (t - _parse(prev["t"])).total_seconds() if prev else None
    seg_a = {"lat": prev["lat"], "lng": prev["lng"]} if prev and dt is not None and dt <= cfg["max_interp_gap_s"] else p
    speed = fix.get("speed")
    device_speed = not (speed is None or (isinstance(speed, float) and speed != speed) or speed < 0)
    prev_speed = prev.get("speed") if prev else None
    if not device_speed:
        speed = haversine_m(prev["lat"], prev["lng"], p["lat"], p["lng"]) / dt if prev and dt else None
    # STALE FIX: the exact same coordinates as the previous fix = a cached or
    # stuck position re-stamped by the phone. It says nothing about standing
    # still, so it never adds stand time or triggers an arrival. When fresh fixes
    # resume, the run is judged: little movement over the run -> the bus really
    # stood (credit the time); a jump -> it was moving (log stale_fix_ignored).
    stale = prev is not None and prev["lat"] == p["lat"] and prev["lng"] == p["lng"]
    credit = None
    run = state.get("stale_run")
    if stale:
        prev_speed = None
        if run is None:
            state["stale_run"] = {"since": prev["t"], "lat": p["lat"], "lng": p["lng"]}
    elif run is not None:
        state["stale_run"] = None
        # The repeats cover [since, last repeat]; the bus may have pulled away
        # only in the last interval (up to ~15 m/s), so: still during the run
        # (<= 2 x stand_mps on average) plus a normal departure since.
        run_s = (_parse(prev["t"]) - _parse(run["since"])).total_seconds()
        moved = haversine_m(run["lat"], run["lng"], p["lat"], p["lng"])
        if run_s > 0 and moved <= 2 * cfg["stand_mps"] * run_s + 15.0 * min(dt, cfg["max_interp_gap_s"]):
            credit = run_s
        else:
            k0 = state["k"]
            at_stop = stops[k0] if k0 < len(stops) and state.get("inside") == stops[k0]["id"] else None
            out.append(_decision("stale_fix_ignored", at_stop, t,
                                 f"GPS repeated one position for {round(run_s)} s while the bus moved {round(moved)} m "
                                 f"(~{round(moved / max(run_s, 1.0) * 3.6)} km/h): not counted as standing still",
                                 repeat_s=_r1(run_s), moved_m=_r1(moved)))
    stand = (prev_speed, dt, device_speed, stale, credit)
    rm = None
    if route is not None:
        rm = state.get("rm") or rmatch.new_state()
        state["rm"] = rm
        out += _route_events(rmatch.update(route, rm, p["lat"], p["lng"], dt, speed if device_speed else None), rm, t)
    if speed is not None:
        ema = state.get("speed_ema")
        state["speed_ema"] = speed if ema is None else 0.7 * ema + 0.3 * speed
    state["last_fix"] = {"lat": p["lat"], "lng": p["lng"], "t": _iso(t), "speed": _r1(speed)}
    state["fixes"] = state.get("fixes", 0) + 1

    n = len(stops)
    k = state["k"]
    R = cfg["arrive_radius_m"]
    t_prev = _parse(prev["t"]) if prev else t

    def place(i):
        if rm is None or not rm["on"]:
            return None
        return route["stops"].get(stops[i]["id"])

    def end_dist(i):
        pl = place(i)
        if pl is not None:
            g = rm["a"] - pl["along"]
            return math.sqrt(g * g + rm["off"] * rm["off"])
        return haversine_m(p["lat"], p["lng"], stops[i]["lat"], stops[i]["lng"])

    def seg_closest(i):
        pl = place(i)
        if pl is not None:
            if rm["pon"] and seg_a is not p and not rm["jump"] and rm["pa"] is not None:
                a0, a1, o0, o1 = rm["pa"], rm["a"], rm["poff"], rm["off"]
                frac = 1.0 if a1 == a0 else (pl["along"] - a0) / (a1 - a0)
                frac = 0.0 if frac < 0 else (1.0 if frac > 1 else frac)
                g = a0 + frac * (a1 - a0) - pl["along"]
                o = o0 + frac * (o1 - o0)
                return math.sqrt(g * g + o * o), t_prev + (t - t_prev) * frac
            return end_dist(i), t
        d, frac = closest_on_segment(seg_a, p, stops[i])
        at = t_prev + (t - t_prev) * frac if seg_a is not p else t
        return d, at

    def near_dist(i, d_end):
        pl = place(i)
        if pl is None:
            return d_end
        rec_i = _rec(state, stops[i])
        if rm["off"] > R / 2 or _blocked(rm, pl, rec_i, cfg) or (rec_i.get("blocked") and not _came(rec_i, cfg)):
            return INF
        g = rm["a"] - pl["along"]
        return -g if g < 0 else g

    # Track closest approach for the current + lookahead stops.
    seg_d, end_d = {}, {}
    for i in range(k, min(n, k + 1 + int(cfg["lookahead"]))):
        d, at = seg_closest(i)
        seg_d[i] = (d, at)
        end_d[i] = end_dist(i)
        rec = _rec(state, stops[i])
        if rec["closest_m"] is None or d < rec["closest_m"]:
            rec["closest_m"], rec["closest_at"] = d, _iso(at)
        pl = place(i)
        if pl is not None and pl["far"]:
            rec["pin_far"] = True
        if pl is not None and rm.get("head") == "fwd" and end_d[i] <= R and not rec.get("came_along"):
            rec["came_along"] = True  # drove the route forward into this stop's radius
        _track_near(rec, near_dist(i, end_d[i]), t, speed, cfg)

    def blocked(i):
        pl = place(i)
        return _blocked(rm, pl, _rec(state, stops[i]), cfg) if pl is not None else None

    def gate(i, rec):
        """Why a FIRST arrival at stop i must not count now (route mode), or None.
        A stand blocked as CROSSING stays blocked until the bus leaves along the
        route (it turned onto the route at the stop: credited then); a bus that
        carries on across (a flyover) is never credited."""
        if rm is None:
            return None
        pl = place(i)
        why = rec.get("blocked") or (_blocked(rm, pl, rec, cfg) if pl is not None else None)
        if why == "crossing" and _came(rec, cfg):
            rec["blocked"] = None
            return None
        if why == "crossing" and i == n - 1 and cfg.get("last_stop_stand", True) and end_d.get(i, INF) <= R \
                and max(rec.get("stand_s") or 0.0, rec.get("still_s") or 0.0) >= cfg["long_inside_s"]:
            rec["blocked"] = None
            rec["terminus"] = True
            return None
        if why == "crossing" and rec.get("blocked") and pl is not None and rm.get("moved") \
                and rm.get("hlast") in ("fwd", "back"):
            rec["blocked"] = None
            rec["turned_in"] = True
            return None
        return why

    if k >= n:
        out += _revisits(state, stops, p, t, speed, cfg, stand, end_dist)
        return state, out

    inside = state.get("inside")
    if inside is not None and inside == stops[k]["id"]:
        rec = _rec(state, stops[k])
        if credit and not rec["arrived"]:
            rec["stand_run"] = (rec.get("stand_run") or 0.0) + credit
            rec["stand_n"] = (rec.get("stand_n") or 0) + 2
            rec["stand_s"] = max(rec.get("stand_s") or 0.0, rec["stand_run"])
            how = _stopped(rec, cfg)
            why = gate(k, rec) if how else None
            if why:
                out += _block(stops[k], rec, why, t)
            elif how:  # decided now, even if this fresh fix is already leaving the radius
                out += _arrive(stops[k], rec, t, end_d[k], how, cfg)
        # Stops close together: already inside the NEXT stop's radius and nearer
        # to it — and MOVING (a standing bus whose GPS noise leans toward the next
        # pin is still at this stop).
        if k + 1 < n and end_d.get(k + 1, 1e18) <= R and end_d[k + 1] < end_d[k] \
                and (speed is None or speed > cfg["stand_mps"]):
            out += _close_stop(state, stops, k, t, cfg, f"reached the next stop {_name(stops[k + 1])} right after it")
            out.append(_next_changed(stops, state, t, "stops close together"))
            out += _enter(state, stops, k + 1, t, end_d[k + 1], speed, cfg, stand, blocked(k + 1), rm)
            return state, out
        if end_d[k] <= R + cfg["exit_hysteresis_m"]:
            state["exit_count"] = 0
            if end_d[k] <= R and not stale:
                rec["last_inside_at"] = _iso(t)
                if speed is not None:
                    rec["min_speed"] = speed if rec["min_speed"] is None else min(rec["min_speed"], speed)
                _track_stand(rec, prev_speed, speed, dt, device_speed, cfg, p, t)
            how = None if rec["arrived"] or stale else _stopped(rec, cfg)
            why = gate(k, rec) if how else None
            if why:
                out += _block(stops[k], rec, why, t)
            elif how:
                out += _arrive(stops[k], rec, t, end_d[k], how, cfg)
            return state, out
        state["exit_count"] = state.get("exit_count", 0) + 1
        if state["exit_count"] < int(cfg["exit_fixes"]):
            return state, out
        # A stand blocked as CROSSING, and the bus now leaves ALONG the route:
        # it had turned onto the route at the stop (credited, not a flyover).
        how = _stopped(rec, cfg) if rm is not None and rec.get("blocked") == "crossing" and not rec["arrived"] else None
        if how and rm["on"] and rm.get("hlast") in ("fwd", "back"):
            rec["blocked"] = None
            rec["turned_in"] = True
            out += _arrive(stops[k], rec, t, end_d[k], how, cfg)
        out += _close_stop(state, stops, k, t, cfg, "left the stop radius")
        out.append(_next_changed(stops, state, t, f"left {_name(stops[k])}"))
        return state, out

    # Not inside the current stop. Entering it, or one of the next stops? A later
    # stop only takes over when the bus already went by stop k or is moving away
    # from it — never while it is still closing in on k.
    target = None
    if seg_d[k][0] <= R:
        target = k
    else:
        moving_away = state["away"]["last_d"] is not None and end_d[k] > state["away"]["last_d"] + 5.0
        ck = _rec(state, stops[k])["closest_m"]
        went_by = ck is not None and ck <= cfg["pass_radius_m"]
        # Route mode: never on a BACKWARD approach (driving the route in reverse
        # reaches the later stops first; that is not "went by stop k").
        backward = rm is not None and rm["on"] and rm.get("head") == "back"
        for j in range(k + 1, min(n, k + 1 + int(cfg["lookahead"]))):
            if seg_d[j][0] <= R and (went_by or moving_away) and end_d[j] < end_d[k] and not backward:
                target = j
                break
        # GPS GAP (merged from the driver app's original forward scan): after
        # more than max_interp_gap_s with no fix, during which the bus really
        # travelled (>= pass_radius_m), it may reappear at ANY later stop, beyond
        # the lookahead. Jump there; the stops in between are closed by what was
        # seen of them (usually skipped: "never approached"). Both guards are
        # needed: without the gap a later stop near the road (a loop route, a
        # depot that is also the last stop) could steal the pointer.
        if target is None and dt is not None and dt > cfg["max_interp_gap_s"] and                 haversine_m(prev["lat"], prev["lng"], p["lat"], p["lng"]) >= cfg["pass_radius_m"]:
            for j in range(min(n, k + 1 + int(cfg["lookahead"])), n):
                dj = end_dist(j)
                if dj <= R and dj < end_d[k]:
                    seg_d[j] = (dj, t)
                    end_d[j] = dj
                    _rec(state, stops[j])["closest_m"] = dj
                    _rec(state, stops[j])["closest_at"] = _iso(t)
                    target = j
                    out.append(_decision("gps_gap_jump", stops[j], t,
                                         f"after a {round(dt)} s GPS gap the bus is at {_name(stops[j])}",
                                         gap_s=_r1(dt), skipped_from=k))
                    break
    if target is not None:
        for i in range(k, target):
            out += _close_stop(state, stops, i, t, cfg, f"bus reached {_name(stops[target])} first")
        if target > k:
            out.append(_next_changed(stops, state, t, f"reached {_name(stops[target])}"))
        state["k"] = target
        d_at = seg_d[target][1]
        out += _enter(state, stops, target, d_at, end_d[target], speed, cfg, stand, blocked(target), rm)
        # Jumped through the whole radius within one segment (highway).
        if state.get("inside") == stops[target]["id"] and end_d[target] > R + cfg["exit_hysteresis_m"]:
            out += _close_stop(state, stops, target, t, cfg, "drove through the stop radius between two fixes")
            out.append(_next_changed(stops, state, t, f"passed {_name(stops[target])}"))
        return state, out

    # Movement-based advance: moving away from stop k AND beyond it toward k+1.
    away = state["away"]
    if k + 1 < n:
        rec = _rec(state, stops[k])
        pk = place(k)
        if pk is not None and place(k + 1) is not None:
            beyond = rm["a"] > pk["along"]
        else:
            beyond = end_d.get(k + 1, end_dist(k + 1)) < \
                haversine_m(stops[k]["lat"], stops[k]["lng"], stops[k + 1]["lat"], stops[k + 1]["lng"])
        farther = away["last_d"] is None or end_d[k] >= away["last_d"] - 10.0
        if beyond and farther and rec["closest_m"] is not None and end_d[k] >= rec["closest_m"] + cfg["away_m"]:
            away["count"] += 1
        else:
            away["count"] = 0
        away["last_d"] = end_d[k]
        if away["count"] >= int(cfg["away_fixes"]):
            out += _close_stop(state, stops, k, t, cfg, f"bus moved on toward {_name(stops[k + 1])}")
            out.append(_next_changed(stops, state, t, f"moved past {_name(stops[k])}"))
            return state, out
    else:
        away["last_d"] = end_d[k]
    out += _revisits(state, stops, p, t, speed, cfg, stand, end_dist)
    return state, out


def _track_near(rec: dict, d: float, t: datetime, speed, cfg: dict) -> None:
    """Accumulate the longest stand-still within near_radius_m of a stop."""
    slow = speed is not None and speed <= cfg["near_moving_mps"]
    if d <= cfg["near_radius_m"] and slow:
        if rec.get("near_since") is None:
            rec["near_since"] = _iso(t)
            rec["near_m"] = d
        else:
            rec["near_m"] = min(rec.get("near_m") or d, d)
        dwell = (t - _parse(rec["near_since"])).total_seconds()
        rec["near_dwell_s"] = max(rec.get("near_dwell_s") or 0.0, dwell)
    else:
        rec["near_since"] = None
    # STOOD NEAR (Part 5): a real stand (<= stand_mps) within two radii of the
    # pin. A bus that waited just before the pin and then rolled through it is
    # still a visit (low confidence); a crawl past never stands.
    R = cfg["arrive_radius_m"]
    if d <= 2 * R and speed is not None and speed <= cfg["stand_mps"]:
        if rec.get("near_stand_since") is None:
            rec["near_stand_since"] = _iso(t)
            rec["near_stand_m"] = d
        else:
            rec["near_stand_m"] = min(rec.get("near_stand_m") or d, d)
        rec["near_stand_s"] = max(rec.get("near_stand_s") or 0.0, (t - _parse(rec["near_stand_since"])).total_seconds())
    else:
        rec["near_stand_since"] = None


def _came(rec: Optional[dict], cfg: Optional[dict]) -> bool:
    """The bus already drove the route forward into this stop's radius."""
    return bool(rec and rec.get("came_along") and (cfg or DEFAULTS).get("came_along", True))


def _blocked(rm: dict, pl: dict, rec: Optional[dict] = None, cfg: Optional[dict] = None) -> Optional[str]:
    """Why a FIRST arrival at a stop's place must not count (route mode): the bus
    is driving the wrong way along the line (>= 40 m backwards), or it crossed
    the line (a flyover or a crossing road) right at a stop that sits ON the line.
    A side-street stop (pin off the line) may be reached across the line, and so
    may a stop the bus already reached driving the route forward (a turnaround
    or a bay beside the line - see DEFAULTS["came_along"])."""
    head = rm.get("head")
    if head == "back" and (rm.get("back_m") or 0.0) >= 40.0:
        return "wrong_way"
    if head == "cross" and pl["offset"] <= 25.0 and rm["off"] <= 30.0 and not _came(rec, cfg):
        return "crossing"
    return None


def _block(s: dict, rec: dict, why: Optional[str], at: datetime) -> list:
    rec["blocked"] = why
    if rec.get("block_logged"):
        return []
    rec["block_logged"] = True
    text = ("was driving the wrong way along the route" if why == "wrong_way"
            else "was crossing the route (a flyover or a crossing road)")
    return [_decision("stop_arrival_blocked", s, at,
                      f"stood {round(rec.get('stand_s') or 0)} s at {_name(s)}'s place on the route but {text} - not counted as an arrival",
                      reason=why or "crossing", stand_s=_r1(rec.get("stand_s")))]


def _route_events(flags: dict, rm: dict, at: datetime) -> list:
    out = []
    if "left" in flags:
        off = flags["left"]
        conf = "high" if off >= 2 * rmatch.MAX_OFFSET_M else "medium"
        out.append(_decision("route_left", None, at, f"left the route: {round(off)} m from the route line ({conf} confidence)",
                             offset_m=_r1(off), confidence=conf))
    if "rejoined" in flags:
        jump = flags["rejoined"]
        extra = f", {round(abs(jump))} m {'further along' if jump > 0 else 'back'}" if abs(jump) >= 200 else ""
        out.append(_decision("route_rejoined", None, at, f"back on the route{extra}", jump_m=_r1(jump), along_m=_r1(rm["a"])))
    if "ww_start" in flags:
        conf = "high" if rm["off"] <= 30.0 else "medium"
        out.append(_decision("route_wrong_way", None, at,
                             f"driving the wrong way along the route ({round(flags['ww_start'])} m backwards, {conf} confidence)",
                             back_m=_r1(flags["ww_start"]), along_m=_r1(rm["a"]), confidence=conf))
    if "ww_end" in flags:
        out.append(_decision("route_direction_ok", None, at, "driving the right way along the route again", along_m=_r1(rm["a"])))
    return out


def _arrive(s: dict, rec: dict, at: datetime, d: float, how: str, cfg: dict) -> list:
    rec["arrived"] = True
    rec["status"] = "visited"
    rec["how"] = how
    conf = _confidence(rec, how, cfg)
    rec["confidence"] = conf
    why = {"stood": f"stood still {round(rec.get('stand_s') or 0)} s",
           "long": f"did not move on for {round(rec.get('still_s') or 0)} s (phone speed unreliable)",
           "dwell": f"inside the radius {round(_dwell(rec) or 0)} s (no device speed)"}[how]
    if rec.get("turned_in"):
        why += ", turned onto the route there"
    elif rec.get("terminus"):
        why += " at the last stop (came in across the route line)"
    return [_decision("stop_arrived", s, at, f"arrived at {_name(s)}: {why} ({conf} confidence)",
                      arrival=rec["entered_at"], distance_m=_r1(d), dwell_s=_dwell(rec),
                      stand_s=_r1(rec.get("stand_s")), min_speed_mps=_r1(rec.get("min_speed")),
                      how=how, confidence=conf),
            _visit(s, "visited", rec, rec["entered_at"])]


def _enter(state: dict, stops: list, i: int, at: datetime, d: float, speed, cfg: dict, stand=(None, None, True),
           blocked: Optional[str] = None, rm: Optional[dict] = None) -> list:
    s = stops[i]
    rec = _rec(state, s)
    state["inside"] = s["id"]
    state["exit_count"] = 0
    rec["entered_at"] = _iso(at)
    rec["last_inside_at"] = _iso(at)
    rec["min_speed"] = speed
    rec["stand_s"] = 0.0
    rec["stand_run"] = 0.0
    rec["stand_n"] = 0
    rec["win"] = None
    rec["still_s"] = 0.0
    if rm is not None:
        rec["blocked"] = None
        rec["block_logged"] = False
    out = [_decision("stop_entered", s, at, f"entered {_name(s)} radius ({round(d)} m)",
                     distance_m=_r1(d), radius_m=cfg["arrive_radius_m"], speed_mps=_r1(speed))]
    prev_speed, dt, device_speed = stand[:3]
    _track_stand(rec, prev_speed, speed, dt, device_speed, cfg, state.get("last_fix"), at)
    how = _stopped(rec, cfg)
    if how and blocked:
        out += _block(s, rec, blocked, at)
    elif how:
        out += _arrive(s, rec, at, d, how, cfg)
    return out


def _revisits(state: dict, stops: list, p: dict, t: datetime, speed, cfg: dict, stand=(None, None, True), dist=None) -> list:
    """Earlier (decided) stops the bus is at again: upgrade skipped -> passed ->
    visited, log a re-entry once per visit. Never moves the pointer back."""
    out = []
    R = cfg["arrive_radius_m"]
    by_id = {s["id"]: s for s in stops}
    rv = state.get("revisit")
    if rv and rv["stop_id"] in by_id:
        # Still at the stop we came back to? (exit hysteresis, like a normal stop)
        s = by_id[rv["stop_id"]]
        rec = _rec(state, s)
        d = dist(stops.index(s)) if dist else haversine_m(p["lat"], p["lng"], s["lat"], s["lng"])
        if d <= R + cfg["exit_hysteresis_m"]:
            if speed is not None:
                rv["min_speed"] = speed if rv.get("min_speed") is None else min(rv["min_speed"], speed)
            prev_speed, dt, device_speed = stand[:3]
            stale = len(stand) > 3 and stand[3]
            credit = stand[4] if len(stand) > 4 else None
            if d <= R and not stale:
                _track_stand(rv, prev_speed, speed, dt, device_speed, cfg, p, t)
            if credit:
                rv["stand_run"] = (rv.get("stand_run") or 0.0) + credit
                rv["stand_n"] = (rv.get("stand_n") or 0) + 2
                rv["stand_s"] = max(rv.get("stand_s") or 0.0, rv["stand_run"])
            dwell = (t - _parse(rv["entered_at"])).total_seconds()
            how = None if stale else _stopped({**rv, "entered_at": rv["entered_at"], "last_inside_at": _iso(t)}, cfg)
            if rec["status"] == "passed" and how:
                rec["status"] = "visited"
                out.append(_decision("stop_upgraded", s, t, f"stopped at {_name(s)} on a later pass — now visited",
                                     distance_m=_r1(d), was="passed", now="visited", dwell_s=_r1(dwell),
                                     stand_s=_r1(rv.get("stand_s")), how=how))
                out.append(_visit(s, "visited", rec, rv["entered_at"], _iso(t)))
            return out
        state["revisit"] = None
    for i in range(min(state["k"], len(stops))):
        s = stops[i]
        rec = _rec(state, s)
        if rec["status"] is None:
            continue
        d = dist(i) if dist else haversine_m(p["lat"], p["lng"], s["lat"], s["lng"])
        if d > R:
            continue
        state["revisit"] = {"stop_id": s["id"], "entered_at": _iso(t), "min_speed": speed,
                            "stand_s": 0.0, "stand_run": 0.0, "stand_n": 0, "speedless": False, "max_speed": None,
                            "win": None, "still_s": 0.0}
        if rec["status"] == "skipped":
            rec["status"] = "passed"
            rec["closest_m"] = d if rec["closest_m"] is None else min(rec["closest_m"], d)
            out.append(_decision("stop_upgraded", s, t, f"reached {_name(s)} after it was skipped — now passed",
                                 distance_m=_r1(d), was="skipped", now="passed"))
            out.append(_visit(s, "passed", rec, _iso(t)))
        else:
            out.append(_decision("stop_reentered", s, t, f"back at {_name(s)} (already {rec['status']})",
                                 distance_m=_r1(d)))
        return out
    return out


def finalize(state: dict, stops: list, at, cfg: Optional[dict] = None) -> tuple:
    """Trip ended: close the stop the bus is at; every stop never reached is
    SKIPPED with its closest approach. Idempotent."""
    cfg = cfg or config()
    at = _parse(at)
    out = []
    while state["k"] < len(stops):
        i = state["k"]
        at_stop = state.get("inside") == stops[i]["id"]
        rec = _rec(state, stops[i])
        # The trip ENDED where the bus was standing: a stand that was held back
        # as "crossing the route" (a flyover / crossing road) is a real arrival —
        # the bus never carried on. Typical at the LAST stop, where the route
        # line ends and the bus turns into a side street or a car park.
        if at_stop and not rec.get("arrived") and rec.get("blocked") == "crossing" and _stopped(rec, cfg):
            rec["blocked"] = None
            rec["turned_in"] = True
            out += _arrive(stops[i], rec, at, rec.get("closest_m") or 0.0, _stopped(rec, cfg), cfg)
        out += _close_stop(state, stops, i, at, cfg, "trip ended at this stop" if at_stop else "trip ended before reaching it")
    state["inside"] = None
    return state, out


def summary(state: dict, stops: list, cfg: Optional[dict] = None, route: Optional[dict] = None) -> dict:
    """Next stop, ETA and progress for the app / dashboard. With a usable route
    the distance to the next stop is the distance ALONG the route."""
    cfg = cfg or config()
    if route is not None and not route.get("ok"):
        route = None
    rm = state.get("rm") if route is not None else None
    n = len(stops)
    k = min(state.get("k", 0), n)
    rows = []
    done = skipped = 0
    for s in stops:
        rec = state.get("stops", {}).get(s["id"], {})
        st = rec.get("status")
        if st in ("visited", "passed"):
            done += 1
        elif st == "skipped":
            skipped += 1
        rows.append({"stop_id": s["id"], "stop_order": s.get("stop_order"), "name": s.get("name"),
                     "status": st, "closest_m": _r1(rec.get("closest_m"))})
    nxt = None
    lf = state.get("last_fix")
    if k < n:
        s = stops[k]
        dist = haversine_m(lf["lat"], lf["lng"], s["lat"], s["lng"]) if lf else None
        factor = cfg["road_factor"]
        pl = route["stops"].get(s["id"]) if rm is not None and rm.get("on") else None
        if pl is not None and lf:
            g = pl["along"] - rm["a"]
            dist = -g if g < 0 else g
            factor = 1.0
        sp = state.get("speed_ema")
        eta = None
        if dist is not None:
            eta = round(dist * factor / max(sp or 0.0, cfg["min_eta_speed_mps"]))
        nxt = {"stop_id": s["id"], "stop_order": s.get("stop_order"), "name": s.get("name"),
               "distance_m": _r1(dist), "eta_s": eta, "at_stop": state.get("inside") == s["id"]}
    out = {"next_stop": nxt, "next_index": k, "total": n, "done": done, "skipped": skipped,
           "progress_pct": round(100.0 * (done + skipped) / n, 1) if n else 0.0,
           "stops": rows, "last_fix_at": lf["t"] if lf else None,
           "arrive_radius_m": cfg["arrive_radius_m"]}
    if route is not None:
        out["route"] = {"quality": route.get("quality"), "length_m": _r1(route.get("length_m")),
                        "along_m": _r1(rm.get("prog")) if rm else None, "on_route": bool(rm and rm.get("on")),
                        "offset_m": _r1(rm.get("off")) if rm and rm.get("off") is not None and rm.get("off") != INF else None,
                        "wrong_way": bool(rm and rm.get("ww"))}
    return out
