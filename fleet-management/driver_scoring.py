"""DRIVER EVALUATION — the rules (pure functions, no database).

Design: docs/driver-scoring-design.md. Three steps:

1. MEASURE — `extract_measures()` turns one finished trip (its stored fixes,
   stops, route line, alerts, app events, assignment) into a JSON-able record of
   what happened: stop verdicts from the SHARED stop rule, stretch times, a
   compact speed profile, loss-of-tracking episodes with their first
   attribution, discipline signals. Measured once; stored permanently
   (driver_trip_scores.measures), because the app event log is purged.
2. SCORE — `score_trips()` judges every measured trip of ONE organisation as of
   a moment: relative criteria against other drivers of the same organisation
   (stretch normals, traffic conditions, dead zones), absolute criteria against
   fixed, configurable thresholds. Each trip gets 0-100 per criterion (or "not
   measured"), facts and plain decisions.
3. AGGREGATE — `aggregate()` turns a window of trip scores into each person's
   score: recency weights, Bayesian shrinkage toward a neutral prior, minimum
   data, stars, rank, trend inputs, top factors.

Separation: every function receives the trips of ONE organisation (callers
filter by org_id); peers, normals and dead zones never cross organisations.
The only cross-organisation input is `outages` (our own server being down for
everybody), which judges our system, not drivers.
"""
from __future__ import annotations

import hashlib
import json
import math
from datetime import date, datetime, time, timedelta, timezone
from typing import Iterable, Optional

import eta_learn as el
import stop_progress as sp

RULES_VERSION = 3  # 2: off route, wrong way and speeding read from alert_events (the Alerts page's events)
# 3: data coverage (missing data is never judged) + fair silences (silence.py is the one
#    cause; a single short gap is never deducted — only repeated or long ones with evidence)

COVERAGE_FULL = 0.90      # at or above: GPS-based criteria count fully
COVERAGE_MIN = 0.50       # below: GPS-based criteria are not judged at all (missing data)
GPS_CRITERIA = ("stops", "speeding", "route", "running", "early_departure")
LONG_SILENCE_S = 120.0    # a silence with the phone's own evidence counts on its own from 2 minutes
# silence.py cause -> evaluation attribution (the ONE classifier, the same words the trip page says)
SILENCE_ATTRIBUTION = {
    "network_only": ("coverage", "network_only"),
    "user_closed": ("deliberate", "app_closed_by_driver"),
    "location_off": ("deliberate", "location_off"), "permission_removed": ("deliberate", "permission_removed"),
    "airplane": ("deliberate", "airplane"),
    "battery_saver": ("deliberate_saver", "power_saving_on"), "background_denied": ("deliberate_saver", "background_denied"),
    "battery_manager": ("fault", "closed_by_phone"), "low_memory": ("fault", "closed_by_phone"), "crash": ("fault", "app_crash"),
    "app_updated": ("fault", "app_update"), "phone_restarted": ("fault", "phone_restarted"), "app_stopped": ("fault", "app_stopped"),
}
LOCAL_TZ = el.LOCAL_TZ

CRITERIA = ("start", "running", "early_departure", "stops", "speeding", "route", "discipline", "tracking", "consistency")
GROUP = {"start": "punctuality", "running": "punctuality", "early_departure": "punctuality", "stops": "stop_service",
         "speeding": "safety", "route": "route", "discipline": "discipline", "tracking": "tracking",
         "consistency": "consistency"}
DRIVING = ("start", "running", "early_departure", "stops", "speeding", "route")
HANDLING = ("discipline", "tracking")

# Who is judged on what (design §1). University: one person does everything.
OWNERS = {
    "university": {"driver": DRIVING + HANDLING + ("consistency",)},
    "school": {"bus_driver": DRIVING + ("consistency",), "supervisor": HANDLING + ("consistency",)},
}

PRESETS = {
    "balanced": {"start": 10, "running": 10, "early_departure": 5, "stops": 18, "speeding": 25, "route": 10,
                 "discipline": 12, "tracking": 6, "consistency": 4},
    "safety_first": {"start": 7, "running": 6, "early_departure": 4, "stops": 16, "speeding": 35, "route": 14,
                     "discipline": 10, "tracking": 5, "consistency": 3},
    "punctuality_first": {"start": 16, "running": 15, "early_departure": 7, "stops": 22, "speeding": 18, "route": 8,
                          "discipline": 8, "tracking": 4, "consistency": 2},
}

DEFAULTS = {
    "preset": "balanced",
    "weights": None,                 # None = the preset's weights
    "speed_limit_kmh": None,         # None = Edit Logs speeding threshold, else 80
    "start_grace_min": 5.0,
    "start_zero_min": 30.0,
    "early_grace_min": 3.0,
    "stop_early_grace_min": 2.0,
    "running_tolerance": 0.15,
    "running_zero_excess": 0.6,
    "pass_weight": None,             # None = 1.0 School, 0.5 University
    "auto_end_deduction": 5.0,
    "count_missed": True,
    "min_trips": 5,
    "min_days": 2,
    "window_weeks": 8,
    "half_life_weeks": 3.0,
    "shrink_trips": 3.0,
    "prior": 85.0,
    "severe_cap": True,
    "severe_cap_count": 2,
    "severe_cap_days": 14,
    "severe_cap_score": 65.0,
    "driver_sees_score": True,
    "driver_sees_rank": False,
    "leaderboard_top3": False,
}

# Safe bounds for every number an admin may change (clamped, never rejected).
BOUNDS = {
    "speed_limit_kmh": (40.0, 140.0),
    "start_grace_min": (0.0, 20.0),
    "start_zero_min": (10.0, 90.0),
    "early_grace_min": (0.0, 15.0),
    "stop_early_grace_min": (0.0, 15.0),
    "running_tolerance": (0.0, 0.5),
    "running_zero_excess": (0.2, 2.0),
    "pass_weight": (0.0, 1.0),
    "auto_end_deduction": (0.0, 20.0),
    "min_trips": (3, 30),
    "min_days": (1, 10),
    "window_weeks": (4, 12),
    "half_life_weeks": (1.0, 8.0),
    "shrink_trips": (1.0, 10.0),
    "prior": (60.0, 95.0),
    "severe_cap_count": (1, 10),
    "severe_cap_days": (7, 56),
    "severe_cap_score": (40.0, 85.0),
}
WEIGHT_BOUNDS = (0.0, 50.0)
INT_KEYS = {"min_trips", "min_days", "window_weeks", "severe_cap_count", "severe_cap_days"}
BOOL_KEYS = {"count_missed", "severe_cap", "driver_sees_score", "driver_sees_rank", "leaderboard_top3"}

# Repeated problems must weigh: a criterion's score falls STRICTNESS points for
# every point its trip average loses (late on 1 trip in 5 -> about 80, not 92).
STRICTNESS = 2.0

STAR_BANDS = ((90, 5.0), (85, 4.5), (80, 4.0), (74, 3.5), (67, 3.0), (60, 2.5), (52, 2.0), (44, 1.5))

# Trips that judge nobody (design §3); the codes are eta_learn.assess_trip's.
EXCLUDE_ALL = {"marked_test", "qa_account", "not_completed", "emulator_location", "constant_speed", "constant_accuracy"}
GPS_POOR = {"poor_gps", "far_from_route"}

# Our own faults (design §2.6): app builds with a known tracking fault, and trips
# recorded before the tracking fixes when the build is unknown.
KNOWN_FAULT_BUILDS = {1: "zero-fix bug (24 Nov 2026)", 2: "pre-release build", 3: "debug-signed build"}
TRACKING_FIXES_AT = datetime(2026, 11, 29, 6, 0, tzinfo=timezone.utc)
FIRST_READINESS_BUILD = 4     # 1.3.0: the pre-trip readiness check exists

GAP_S = 120.0                 # no accepted fix for longer = a "no position" episode
LATE_S = 60.0                 # a fix that reached the server later = sent late
UNVERIFIABLE_GAP_S = 90.0
SPEED_FLOOR_KMH = BOUNDS["speed_limit_kmh"][0]
SPEED_MERGE_S = 20.0
DEAD_ZONE_M = 500.0
SAME_PLACE_M = 300.0
DETOUR_M = 300.0
COND_WINDOW_S = 90 * 60
COND_SAME_ROUTE_W = 3.0
COND_PRIOR = 2.0
COND_BOUNDS = (0.75, 2.0)
MIN_PEER_SAMPLES = 3


# ── configuration ───────────────────────────────────────────────────────────

def _num(v, lo, hi, as_int=False):
    try:
        f = float(v)
    except (TypeError, ValueError):
        return None
    if math.isnan(f):
        return None
    f = max(lo, min(hi, f))
    return int(round(f)) if as_int else f


def config(overrides: Optional[dict] = None, *, module: str = "university", edit_logs_speed: Optional[float] = None) -> dict:
    """Effective settings: defaults <- overrides, every value clamped to BOUNDS.
    Unknown keys are ignored; a bad value falls back to the default."""
    o = overrides if isinstance(overrides, dict) else {}
    cfg = dict(DEFAULTS)
    preset = o.get("preset") if o.get("preset") in PRESETS else DEFAULTS["preset"]
    cfg["preset"] = preset
    weights = dict(PRESETS[preset])
    if isinstance(o.get("weights"), dict):
        for c in CRITERIA:
            if c in o["weights"]:
                v = _num(o["weights"][c], *WEIGHT_BOUNDS)
                if v is not None:
                    weights[c] = v
        cfg["preset"] = "custom" if weights != PRESETS[preset] else preset
    if sum(weights.values()) <= 0:
        weights = dict(PRESETS["balanced"])
    cfg["weights"] = weights
    for k, (lo, hi) in BOUNDS.items():
        if k in o and o[k] is not None:
            v = _num(o[k], lo, hi, k in INT_KEYS)
            if v is not None:
                cfg[k] = v
    for k in BOOL_KEYS:
        if k in o and isinstance(o[k], bool):
            cfg[k] = o[k]
    if cfg["speed_limit_kmh"] is None:
        cfg["speed_limit_kmh"] = _num(edit_logs_speed, *BOUNDS["speed_limit_kmh"]) or 80.0
    if cfg["pass_weight"] is None:
        cfg["pass_weight"] = 1.0 if module == "school" else 0.5
    if cfg["start_zero_min"] <= cfg["start_grace_min"]:
        cfg["start_zero_min"] = cfg["start_grace_min"] + 10.0
    cfg["module"] = module
    return cfg


def fingerprint(cfg: dict) -> str:
    keep = {k: v for k, v in cfg.items() if k not in ("driver_sees_score", "driver_sees_rank", "leaderboard_top3")}
    return hashlib.sha1(json.dumps(keep, sort_keys=True, default=str).encode()).hexdigest()[:12]


def stars_for(score: Optional[float]) -> Optional[float]:
    if score is None:
        return None
    for lo, st in STAR_BANDS:
        if score >= lo:
            return st
    return 1.0


# ── helpers ─────────────────────────────────────────────────────────────────

def _p(t) -> Optional[datetime]:
    if t is None or t == "":
        return None
    try:
        return el._parse(t)
    except (TypeError, ValueError):
        return None


def _iso(d: Optional[datetime]) -> Optional[str]:
    return d.astimezone(timezone.utc).isoformat().replace("+00:00", "Z") if d else None


def _hav(a_lat, a_lng, b_lat, b_lng) -> float:
    return sp.haversine_m(float(a_lat), float(a_lng), float(b_lat), float(b_lng))


def local_date(t) -> Optional[str]:
    d = _p(t)
    return d.astimezone(LOCAL_TZ).date().isoformat() if d else None


def week_start(d) -> date:
    """Saturday that starts the Egyptian week containing local date d."""
    if isinstance(d, str):
        d = date.fromisoformat(d[:10])
    return d - timedelta(days=(d.weekday() - 5) % 7)


def week_end_utc(ws: date) -> datetime:
    """Exclusive end of the week starting Saturday `ws` (next Saturday 00:00 Cairo)."""
    nxt = ws + timedelta(days=7)
    return datetime.combine(nxt, time(0, 0), tzinfo=LOCAL_TZ).astimezone(timezone.utc)


def _hm(v) -> Optional[time]:
    if not v:
        return None
    s = str(v)
    for fmt in ("%H:%M:%S", "%H:%M"):
        try:
            return datetime.strptime(s[:8] if fmt == "%H:%M:%S" else s[:5], fmt).time()
        except ValueError:
            continue
    return None


def _at_local(day: str, hm: Optional[time]) -> Optional[datetime]:
    if not day or hm is None:
        return None
    return datetime.combine(date.fromisoformat(day), hm, tzinfo=LOCAL_TZ).astimezone(timezone.utc)


def _wmedian(vals: list, ws: list) -> float:
    return el.weighted_quantiles(vals, ws, (0.5,))[0]


def app_build_of(events: Iterable[dict]) -> Optional[int]:
    for e in events or []:
        if e.get("type") == "app.start":
            p = e.get("payload") or {}
            try:
                return int(p.get("build"))
            except (TypeError, ValueError):
                continue
    return None


# ── 1. measure ──────────────────────────────────────────────────────────────

def _speed_profile(accepted: list) -> list:
    """[[seconds from first fix, conservative km/h], ...] for fixes at or above
    SPEED_FLOOR_KMH. Conservative = the LOWER of the phone's speed reading and
    the speed implied by the positions since the previous fix; a fix without a
    phone reading uses the positions alone (only over >= 3 s)."""
    out = []
    if not accepted:
        return out
    t0 = _p(accepted[0]["recorded_at"])
    prev = None
    for f in accepted:
        t = _p(f["recorded_at"])
        dev = None if f.get("speed") is None else float(f["speed"]) * 3.6
        pos = None
        if prev is not None:
            dt = (t - prev[0]).total_seconds()
            if 0 < dt <= 30:
                pos = _hav(prev[1], prev[2], f["lat"], f["lng"]) / dt * 3.6
            if dev is None and dt < 3:
                pos = None
        prev = (t, f["lat"], f["lng"])
        if dev is not None and pos is not None:
            v = min(dev, pos / 0.9)      # positions may read up to 10 % low over a curve
        elif dev is None:
            v = pos
        else:
            v = None                     # a phone reading nothing confirms: not counted
        if v is not None and v >= SPEED_FLOOR_KMH:
            out.append([round((t - t0).total_seconds(), 1), round(v, 1)])
    return out


def _gaps(accepted: list, started: Optional[datetime], ended: Optional[datetime], end_reason: Optional[str]) -> list:
    out = []
    pts = [(_p(f["recorded_at"]), f) for f in accepted]
    if not pts:
        if started and ended and (ended - started).total_seconds() > GAP_S:
            out.append({"kind": "no_fix", "start": _iso(started), "end": _iso(ended),
                        "s": round((ended - started).total_seconds()), "lat": None, "lng": None, "where": "whole_trip"})
        return out
    if started and (pts[0][0] - started).total_seconds() > GAP_S:
        out.append({"kind": "no_fix", "start": _iso(started), "end": _iso(pts[0][0]),
                    "s": round((pts[0][0] - started).total_seconds()), "lat": pts[0][1]["lat"], "lng": pts[0][1]["lng"],
                    "where": "start"})
    for (ta, fa), (tb, fb) in zip(pts, pts[1:]):
        dt = (tb - ta).total_seconds()
        if dt > GAP_S:
            out.append({"kind": "no_fix", "start": _iso(ta), "end": _iso(tb), "s": round(dt),
                        "lat": fa["lat"], "lng": fa["lng"], "where": "mid"})
    # The silence before a system close is judged as "forgot to end" (discipline), not twice.
    if ended and end_reason not in ("uncertain", "app_closed", "device_power") and (ended - pts[-1][0]).total_seconds() > GAP_S:
        out.append({"kind": "no_fix", "start": _iso(pts[-1][0]), "end": _iso(ended),
                    "s": round((ended - pts[-1][0]).total_seconds()), "lat": pts[-1][1]["lat"], "lng": pts[-1][1]["lng"],
                    "where": "end"})
    return out


def _late(accepted: list) -> list:
    """Runs of fixes that reached the server > LATE_S after they were recorded."""
    out, cur = [], None
    for f in accepted:
        rec, crt = _p(f.get("recorded_at")), _p(f.get("created_at"))
        late = bool(rec and crt and (crt - rec).total_seconds() > LATE_S)
        if late:
            if cur is None:
                cur = {"kind": "late", "start": _iso(rec), "end": _iso(rec), "lat": f["lat"], "lng": f["lng"], "n": 0}
            cur["end"] = _iso(rec)
            cur["n"] += 1
        elif cur is not None:
            out.append(cur)
            cur = None
    if cur is not None:
        out.append(cur)
    for c in out:
        c["s"] = round(max(5.0, (_p(c["end"]) - _p(c["start"])).total_seconds()))
    return [c for c in out if c["s"] >= LATE_S]


def _attribute_events(episodes: list, events: list, build: Optional[int], started: Optional[datetime]) -> None:
    """First attribution from the trip's own evidence (design §2.6):
    deliberate (location off / access removed / app closed / power saving) or
    our fault (known build, watchdog or GPS restart, server errors)."""
    marks = []
    for e in events or []:
        t, ty, p = _p(e.get("occurred_at")), e.get("type") or "", e.get("payload") or {}
        if t is None:
            continue
        if ty == "ready.trip_broken" and p.get("key") in ("location_on", "location_permission"):
            marks.append((t, "deliberate", "location_off" if p.get("key") == "location_on" else "permission_removed"))
        elif ty == "ready.trip_broken" and p.get("key") == "battery_saver":
            marks.append((t, "deliberate_saver", "power_saving_on"))
        elif ty == "lifecycle.app_closed":
            marks.append((t, "deliberate", "app_closed"))
        elif ty in ("svc.restarted", "gps.stall"):
            marks.append((t, "fault", "watchdog_restart" if ty == "svc.restarted" else "gps_restart"))
        elif ty == "queue.error" and int(p.get("status") or 0) >= 500:
            marks.append((t, "fault", "server_error"))
    known_fault = (build in KNOWN_FAULT_BUILDS) or (build is None and started is not None and started < TRACKING_FIXES_AT)
    for ep in episodes:
        a, b = _p(ep["start"]), _p(ep["end"])
        ep["attribution"], ep["why"] = None, None
        if known_fault:
            ep["attribution"], ep["why"] = "fault", ("known_build" if build in KNOWN_FAULT_BUILDS else "before_tracking_fixes")
            continue
        for t, kind, why in sorted(marks, key=lambda m: m[1] != "deliberate"):
            if a - timedelta(seconds=90) <= t <= b + timedelta(seconds=30):
                if kind == "fault" and ep["kind"] == "late" and why != "server_error":
                    continue
                ep["attribution"], ep["why"] = kind, why
                break


def _attribute_silences(episodes: list, silence_data: Optional[dict]) -> None:
    """Second attribution, from silence.py (the one silence classifier): only the
    phone's own report or Android's exit record makes a gap "deliberate"; a
    neutral "the phone stopped giving location" never does. An attribution from
    the trip's events is replaced only by stronger silence evidence."""
    if not silence_data:
        return
    try:
        import silence
    except Exception:
        return
    for ep in episodes:
        if ep.get("kind") != "no_fix" or ep.get("attribution") == "fault":
            continue
        try:
            v = silence.for_window(silence_data, ep["start"], ep["end"])
        except Exception:
            continue
        code = v.get("code")
        ep["cause"] = code
        att = SILENCE_ATTRIBUTION.get(code)
        if code == "location_off" and v.get("basis") != "phone_report":
            att = None  # never "switched off" without the phone's own report
        if att:
            ep["attribution"], ep["why"] = att
        elif ep.get("attribution") == "deliberate" and code:
            # the silence classifier knows better (e.g. the app was closed, cause unknown): no blame
            ep["attribution"], ep["why"] = None, None


def coverage_of(accepted: list, started: Optional[datetime], ended: Optional[datetime], gap_s: float = 60.0) -> Optional[float]:
    """Share (0-1) of the trip's time covered by fixes (no gap longer than gap_s)."""
    if not started or not ended or ended <= started:
        return None
    ts = sorted(t for t in (_p(f.get("recorded_at")) for f in accepted) if t and started <= t <= ended)
    span = (ended - started).total_seconds()
    if not ts:
        return 0.0
    covered = sum((b - a).total_seconds() for a, b in zip(ts, ts[1:]) if (b - a).total_seconds() <= gap_s)
    return max(0.0, min(1.0, covered / span))


def _stop_rows(stops: list, state: dict, times: list, accepted: list, started, ended, end_reason) -> tuple:
    """Per stop: status, times, closest, timetable; unverifiable skips (no GPS
    around them); stops left at an early end. Returns (rows, ended_early, unreached)."""
    ts = [_p(f["recorded_at"]) for f in accepted]

    def gap_between(a: Optional[datetime], b: Optional[datetime]) -> bool:
        a = a or started or (ts[0] if ts else None)
        b = b or ended or (ts[-1] if ts else None)
        if a is None or b is None:
            return True
        inside = [t for t in ts if a <= t <= b]
        seq = [a] + inside + [b]
        return any((y - x).total_seconds() > UNVERIFIABLE_GAP_S for x, y in zip(seq, seq[1:]))

    rows = []
    for i, s in enumerate(stops):
        stt, arr, dep = times[i]
        rec = (state.get("stops") or {}).get(s["id"]) or {}
        rows.append({"id": s["id"], "name": s.get("name"), "order": s.get("stop_order"), "status": stt,
                     "arrival": _iso(arr), "departure": _iso(dep),
                     "closest_m": None if rec.get("closest_m") is None else round(float(rec["closest_m"])),
                     "timetable": (str(s["arrival_time"])[:5] if s.get("arrival_time") else None),
                     "unverifiable": False, "after_end": False})
    reached = [i for i, r in enumerate(rows) if r["status"] in ("visited", "passed")]
    last = max(reached) if reached else -1
    for i, r in enumerate(rows):
        if r["status"] != "skipped":
            continue
        if i > last:
            r["after_end"] = True
            continue
        prev_t = next((_p(rows[j]["departure"] or rows[j]["arrival"]) for j in range(i - 1, -1, -1)
                       if rows[j]["status"] in ("visited", "passed")), None)
        next_t = next((_p(rows[j]["arrival"]) for j in range(i + 1, len(rows)) if rows[j]["status"] in ("visited", "passed")), None)
        if gap_between(prev_t, next_t):
            r["unverifiable"] = True
    if rows and rows[0]["status"] == "skipped" and reached:
        rows[0]["unverifiable"] = True        # tracking started after the first stop
        rows[0]["started_past"] = True
    unreached = [r for r in rows if r["after_end"]]
    ended_early = bool(unreached) and (end_reason in (None, "normal")) and last >= 0
    if ended_early and ts and ended and (ended - ts[-1]).total_seconds() > UNVERIFIABLE_GAP_S * 2:
        ended_early = False                   # no positions before the end: cannot say
    return rows, ended_early, unreached


def extract_measures(trip: dict, *, module: str, fixes: list, stops: list, route: Optional[dict], stop_cfg: dict,
                     assignment: Optional[dict] = None, route_start_time=None, alerts: Optional[list] = None,
                     events: Optional[list] = None, org_slug: str = "", names: tuple = (),
                     speed_events: Optional[list] = None, silence_data: Optional[dict] = None,
                     coverage: Optional[float] = None) -> dict:
    """What happened on one finished trip, ready to be judged. Pure; the inputs
    are the stored rows (fixes = location_pings incl. rejected ones).

    alerts        the trip's off_route / wrong_way events (alert_events, one per episode)
    speed_events  the trip's speeding events (alert_events): the SAME episodes the
                  Alerts page and the trip page show, so the evaluation never
                  counts a different number of speeding episodes than they do."""
    alerts = alerts or []
    events = events or []
    started, ended = _p(trip.get("started_at")), _p(trip.get("ended_at"))
    fixes = sorted(fixes or [], key=lambda f: str(f.get("recorded_at")))
    accepted = [f for f in fixes if not f.get("is_outlier")]
    verdict = el.assess_trip(trip, org_slug=org_slug, names=names, fixes=fixes, stops=stops, accepted=accepted)
    reasons = list(verdict["reasons"])
    simulated = any(r in EXCLUDE_ALL for r in reasons)
    mocked = (verdict.get("stats") or {}).get("mocked") or 0
    mock = "mock_location" in reasons and not simulated
    gps_ok = not simulated and not mock and not any(r in GPS_POOR for r in reasons) and len(accepted) >= 20
    build = app_build_of(events)
    asg = assignment or {}
    day = local_date(started) or local_date(trip.get("created_at"))
    m = {
        "v": RULES_VERSION, "trip_id": trip["id"], "org_id": trip.get("org_id"), "module": module,
        "driver_id": trip.get("driver_id"), "bus_driver_id": asg.get("bus_driver_id"), "route_id": trip.get("route_id"),
        "assignment_id": trip.get("assignment_id"), "status": trip.get("status"), "end_reason": trip.get("end_reason"),
        "start_mode": trip.get("start_mode") or "manual", "started_at": _iso(started), "ended_at": _iso(ended),
        "date": day, "trip_s": round((ended - started).total_seconds()) if started and ended else None,
        "eta_reasons": reasons, "simulated": simulated, "mock": mock, "mocked_fixes": mocked, "gps_ok": gps_ok,
        "fixes": len(fixes), "accepted": len(accepted), "app_build": build,
        "scheduled_start": None, "first_departure": None, "first_stop": None,
        "stops": [], "stretches": [], "ended_early": False, "unreached": 0,
        "speed": [], "off_route": [], "wrong_way": [], "route_ok": bool(route and route.get("ok")),
        "readiness": {"measured": build is not None and build >= FIRST_READINESS_BUILD, "override": False, "skip": False},
        "episodes": [],
    }
    # schedule
    hm = _hm(asg.get("start_time")) or _hm(route_start_time)
    sched = _at_local(asg.get("trip_date") or day, hm)
    m["scheduled_start"] = _iso(sched)
    # stops (the shared rule, with the route line — what the live system decides)
    if stops and accepted and not simulated and not mock:
        state = el.replay(stops, accepted, stop_cfg, route if route and route.get("ok") else None, ended)
        times = el.stop_times(state, stops)
        rows, early, unreached = _stop_rows(stops, state, times, accepted, started, ended, trip.get("end_reason"))
        m["stops"], m["ended_early"], m["unreached"] = rows, early, len(unreached)
        first = rows[0]
        m["first_stop"] = first["status"]
        if first["status"] in ("visited", "passed"):
            m["first_departure"] = first["departure"] or first["arrival"]
        if gps_ok:
            for s in el.extract_samples(stops, times, route if route and route.get("ok") else None):
                if s["kind"] != "travel":
                    continue
                a = next(x for x in stops if x["id"] == s["from_stop_id"])
                b = next(x for x in stops if x["id"] == s["to_stop_id"])
                ta, tb = _hm(a.get("arrival_time")), _hm(b.get("arrival_time"))
                tt = None
                if ta and tb:
                    tt = (datetime.combine(date(2000, 1, 1), tb) - datetime.combine(date(2000, 1, 1), ta)).total_seconds()
                    tt = tt if tt > 0 else None
                m["stretches"].append({"from": s["from_stop_id"], "to": s["to_stop_id"], "start": _iso(s["started_at"]),
                                       "s": round(s["duration_s"], 1), "day_type": s["day_type"], "tod": s["tod"],
                                       "timetable_s": tt})
    if m["first_departure"] is None:
        m["first_departure"] = _iso(started)
    # speed profile (judged later with the org's current limit)
    if gps_ok:
        m["speed"] = _speed_profile(accepted)
        m["speed_t0"] = accepted[0]["recorded_at"] if accepted else None
    if speed_events is not None:
        m["speed_events"] = [
            {"at": _iso(_p(e.get("started_at"))), "peak": round(float(e["peak_value"]), 1),
             "limit": round(float(e["limit_value"]), 1), "s": round(float(e.get("duration_s") or 0))}
            for e in speed_events
            if e.get("peak_value") is not None and e.get("limit_value") is not None
            and float(e.get("duration_s") or 0) >= SPEED_EVENT_MIN_S]
    # route adherence (the alert engine's episodes)
    for a in alerts:
        ty = a.get("type")
        if ty in ("off_route", "wrong_way"):
            row = {"at": _iso(_p(a.get("occurred_at"))), "lat": a.get("lat"), "lng": a.get("lng")}
            m["off_route" if ty == "off_route" else "wrong_way"].append(row)
    # discipline signals from the app
    for e in events:
        ty = e.get("type")
        if ty == "ready.override":
            m["readiness"]["override"] = True
        elif ty == "ready.skip":
            m["readiness"]["skip"] = True
        elif ty == "ready.check":
            m["readiness"]["measured"] = True
    # tracking episodes + first attribution
    eps = _gaps(accepted, started, ended, trip.get("end_reason")) + _late(accepted)
    _attribute_events(eps, events, build, started)
    _attribute_silences(eps, silence_data)
    m["episodes"] = eps
    # data coverage: the share of the trip's time with GPS points (trips.summary
    # when known; else measured here) — GPS-based criteria are weighted by it
    m["coverage"] = round(coverage if coverage is not None else (coverage_of(accepted, started, ended) or 0.0), 3) \
        if (coverage is not None or (started and ended)) else None
    return m


# ── 2. score ────────────────────────────────────────────────────────────────

def _fact(code: str, crit: str, impact: float, **params) -> dict:
    return {"code": code, "crit": crit, "impact": round(impact, 1), **params}


def _decision(code: str, **params) -> dict:
    return {"code": code, **params}


SPEED_EVENT_MIN_S = 10.0  # a speeding event shorter than this is a brief reading, not an episode


def _sev_points(over: float, dur: float) -> tuple:
    sev = "minor" if over <= 10 else ("serious" if over <= 25 else "severe")
    return sev, {"minor": 1, "serious": 3, "severe": 6}[sev] + int(max(0.0, dur - 60) // 60)


def event_episodes(speed_events: list) -> list:
    """Scored episodes from the alert engine's speeding events (measures v2)."""
    out = []
    for e in speed_events or []:
        over = float(e["peak"]) - float(e["limit"])
        if over <= 0:
            continue
        sev, pts = _sev_points(over, float(e.get("s") or 0))
        out.append({"max_kmh": round(e["peak"]), "s": round(e.get("s") or 0), "severity": sev, "points": pts,
                    "at": e.get("at"), "limit": round(e["limit"])})
    return out


def speeding_episodes(profile: list, limit: float, t0: Optional[str] = None) -> list:
    """Confirmed episodes: profile points above the limit, at least 2 points or
    8 s. A short dip below the limit (under SPEED_MERGE_S) does not split an
    episode: one continuous fast stretch counts once. Severity by the highest
    confirmed speed."""
    eps, cur = [], []
    for t, v in profile or []:
        if v <= limit:
            continue
        if cur and t - cur[-1][0] > SPEED_MERGE_S:
            eps.append(cur)
            cur = []
        cur.append((t, v))
    if cur:
        eps.append(cur)
    out = []
    base = _p(t0)
    for e in eps:
        dur = e[-1][0] - e[0][0]
        if len(e) < 2 and dur < 8:
            continue
        top = max(v for _, v in e)
        over = top - limit
        sev = "minor" if over <= 10 else ("serious" if over <= 25 else "severe")
        pts = {"minor": 1, "serious": 3, "severe": 6}[sev] + int(max(0.0, dur - 60) // 60)
        out.append({"max_kmh": round(top), "s": round(dur), "severity": sev, "points": pts,
                    "at": _iso(base + timedelta(seconds=e[0][0])) if base else None})
    return out


def _driver_key(m: dict) -> Optional[str]:
    """Who drives the bus (relative running time compares DRIVERS)."""
    if m.get("module") == "school":
        return m.get("bus_driver_id") or (f"trip:{m['trip_id']}")
    return m.get("driver_id") or (f"trip:{m['trip_id']}")


def _holder(m: dict) -> Optional[str]:
    """Who holds the phone (tracking / dead zones compare PHONES)."""
    return m.get("driver_id") or f"trip:{m['trip_id']}"


class _Org:
    """Pre-computed organisation context as of a moment: stretch samples,
    normals, traffic conditions, loss episodes, typical loss."""

    def __init__(self, measures: list, cfg: dict, as_of: datetime, outages: list):
        self.cfg = cfg
        self.as_of = as_of
        self.ms = measures
        self.outages = [(_p(a), _p(b)) for a, b in (outages or [])]
        self.samples = []
        for m in measures:
            if not m.get("gps_ok"):
                continue
            for s in m.get("stretches") or []:
                self.samples.append({"trip": m["trip_id"], "route": m.get("route_id"), "from": s["from"], "to": s["to"],
                                     "start": _p(s["start"]), "duration_s": s["s"], "day_type": s["day_type"],
                                     "tod": s["tod"], "driver": _driver_key(m), "date": local_date(s["start"]),
                                     "kind": "travel", "from_stop_id": s["from"], "to_stop_id": s["to"],
                                     "started_at": _p(s["start"]), "distance_m": None})
        el.mark_outliers(self.samples)
        self.by_stretch: dict = {}
        for s in self.samples:
            self.by_stretch.setdefault((s["route"], s["from"], s["to"]), []).append(s)
        self._normal: dict = {}
        self.episodes = []
        for m in measures:
            for e in m.get("episodes") or []:
                self.episodes.append({**e, "trip": m["trip_id"], "holder": _holder(m)})

    def normal(self, s: dict) -> Optional[tuple]:
        """(seconds, level, n) the OTHER drivers needed on this stretch, in the
        most specific bucket with >= MIN_PEER_SAMPLES samples."""
        key = (s["trip"], s["from"], s["to"])
        if key in self._normal:
            return self._normal[key]
        peers = [p for p in self.by_stretch.get((s["route"], s["from"], s["to"]), [])
                 if p["driver"] != s["driver"] and p["trip"] != s["trip"] and not p["outlier"]]
        res = None
        for level, ok in (("bucket", lambda p: p["day_type"] == s["day_type"] and p["tod"] == s["tod"]),
                          ("day_type", lambda p: p["day_type"] == s["day_type"]), ("all", lambda p: True)):
            grp = [p for p in peers if ok(p)]
            if len(grp) >= MIN_PEER_SAMPLES and len({p["trip"] for p in grp}) >= 2:
                ws = [el.recency_weight(p["start"], s["start"]) if p["start"] <= s["start"]
                      else el.recency_weight(s["start"], p["start"]) for p in grp]
                res = (_wmedian([p["duration_s"] for p in grp], ws), level, len(grp))
                break
        self._normal[key] = res
        return res

    def conditions(self, s: dict) -> tuple:
        """(factor, n peers, same-route peers): how much slower than their own
        normal the OTHER drivers were around this time of the same day."""
        num, den, n, same = 0.0, 0.0, 0, 0
        for p in self.samples:
            if p["date"] != s["date"] or p["driver"] == s["driver"] or p["outlier"]:
                continue
            if abs((p["start"] - s["start"]).total_seconds()) > COND_WINDOW_S:
                continue
            nm = self.normal(p)
            if not nm or nm[0] <= 0:
                continue
            w = COND_SAME_ROUTE_W if p["route"] == s["route"] else 1.0
            num += w * math.log(max(0.2, min(5.0, p["duration_s"] / nm[0])))
            den += w
            n += 1
            same += p["route"] == s["route"]
        lf = num / (den + COND_PRIOR) if den else 0.0
        lf = max(math.log(COND_BOUNDS[0]), min(math.log(COND_BOUNDS[1]), lf))
        return math.exp(lf), n, same

    def in_outage(self, ep: dict) -> bool:
        a, b = _p(ep["start"]), _p(ep["end"])
        return any(x and y and a < y and b > x for x, y in self.outages)

    def dead_zone(self, ep: dict, holder: str) -> Optional[dict]:
        if ep.get("lat") is None:
            return None
        others, mine = 0, set()
        for o in self.episodes:
            if o["kind"] != ep["kind"] or o.get("lat") is None or o["trip"] == ep.get("trip"):
                continue
            if o.get("attribution") in ("deliberate", "deliberate_saver"):
                continue
            d = _hav(ep["lat"], ep["lng"], o["lat"], o["lng"])
            if o["holder"] != holder and d <= DEAD_ZONE_M:
                others += 1
            elif o["holder"] == holder and d <= SAME_PLACE_M:
                mine.add(o["trip"])
        if others >= 2:
            return {"why": "dead_zone", "others": others}
        if len(mine) >= 2:
            return {"why": "same_place", "trips": len(mine) + 1}
        return None


def _detour_excused(m: dict, ep: dict, all_ms: list) -> bool:
    if ep.get("lat") is None:
        return False
    for o in all_ms:
        if o["trip_id"] == m["trip_id"] or o.get("date") != m.get("date") or _driver_key(o) == _driver_key(m):
            continue
        for x in o.get("off_route") or []:
            if x.get("lat") is not None and _hav(ep["lat"], ep["lng"], x["lat"], x["lng"]) <= DETOUR_M:
                return True
    return False


def score_trip(m: dict, org: "_Org", excluded: Optional[dict] = None) -> dict:
    """Criterion scores (0-100 or None), facts and decisions for one trip."""
    cfg = org.cfg
    res = {"trip_id": m["trip_id"], "status": "scored", "excluded": [], "criteria": {}, "facts": [], "decisions": []}
    crit, facts, dec = res["criteria"], res["facts"], res["decisions"]
    if excluded:
        res["status"], res["excluded"] = "excluded", ["admin_excluded"]
        dec.append(_decision("excluded_by_admin", reason=excluded.get("reason")))
        return res
    if m.get("simulated"):
        res["status"] = "excluded"
        res["excluded"] = [r for r in m.get("eta_reasons") or [] if r in EXCLUDE_ALL]
        dec.append(_decision("excluded_trip", reasons=res["excluded"]))
        return res
    if not m.get("gps_ok"):
        why = "mock" if m.get("mock") else ("poor_gps" if "poor_gps" in (m.get("eta_reasons") or []) else
                                             ("far_from_route" if "far_from_route" in (m.get("eta_reasons") or []) else "few_fixes"))
        dec.append(_decision("gps_criteria_not_used", why=why))

    # a. starting on time
    sched, actual = _p(m.get("scheduled_start")), _p(m.get("first_departure"))
    if sched and actual:
        delay = (actual - sched).total_seconds() / 60.0
        if abs(delay) > 180:
            dec.append(_decision("start_far_from_schedule", minutes=round(delay)))
        else:
            inherited = m.get("_inherited_min") or 0.0
            eff = delay
            if delay > 0 and inherited > 0:
                eff = max(0.0, delay - inherited)
                dec.append(_decision("start_delay_inherited", minutes=round(min(delay, inherited))))
            if eff > cfg["start_grace_min"]:
                frac = (eff - cfg["start_grace_min"]) / (cfg["start_zero_min"] - cfg["start_grace_min"])
                sc = max(0.0, 100.0 * (1 - frac))
                facts.append(_fact("late_start", "start", sc - 100, minutes=round(eff)))
            elif -eff > cfg["early_grace_min"]:
                sc = max(0.0, 100.0 - 10.0 * (-eff - cfg["early_grace_min"]))
                facts.append(_fact("early_start", "start", sc - 100, minutes=round(-eff)))
            else:
                sc = 100.0
                facts.append(_fact("on_time_start", "start", 0, minutes=round(eff)))
            crit["start"] = {"score": round(sc, 1), "conf": 1.0}
    else:
        dec.append(_decision("start_not_measured", why="no_schedule" if not sched else "no_start"))

    stops = m.get("stops") or []
    if m.get("gps_ok") and stops:
        # b. running time (relative)
        exp_sum = excess = 0.0
        jam_ok, measured = 0, 0
        cond = None
        for st in m.get("stretches") or []:
            s = {"trip": m["trip_id"], "route": m.get("route_id"), "from": st["from"], "to": st["to"], "start": _p(st["start"]),
                 "duration_s": st["s"], "day_type": st["day_type"], "tod": st["tod"], "driver": _driver_key(m),
                 "date": local_date(st["start"])}
            nm = org.normal(s)
            if not nm:
                continue
            fac, npeer, _same = org.conditions(s)
            exp = nm[0] * fac
            measured += 1
            exp_sum += exp
            over = max(0.0, st["s"] - exp * (1 + cfg["running_tolerance"]))
            excess += over
            if fac >= 1.2 and st["s"] <= exp * (1 + cfg["running_tolerance"]):
                jam_ok += 1
            if (fac >= 1.15 or fac <= 0.87) and (cond is None or abs(math.log(fac)) > abs(math.log(cond[0]))):
                cond = (fac, npeer)
        if cond:
            dec.append(_decision("traffic_conditions", factor=round(cond[0], 2), peers=cond[1]))
        if measured:
            ratio = excess / exp_sum if exp_sum else 0.0
            sc = 100.0 * (1 - min(1.0, ratio / cfg["running_zero_excess"]))
            crit["running"] = {"score": round(sc, 1), "conf": 1.0}
            if excess >= 60:
                facts.append(_fact("slow_running", "running", sc - 100, minutes=round(excess / 60.0), pct=round(100 * ratio)))
            elif jam_ok:
                facts.append(_fact("on_time_despite_traffic", "running", 0, stretches=jam_ok))
        else:
            dec.append(_decision("running_not_measured", why="no_peers"))

        # c. leaving timed stops early
        timed = [r for r in stops[1:-1] if r.get("timetable") and r["status"] == "visited" and r.get("departure")]
        applicable = True
        first_t = next((r for r in stops if r.get("timetable") and r.get("arrival")), None)
        if first_t:
            sch = _at_local(m.get("date"), _hm(first_t["timetable"]))
            if sch is None or abs((_p(first_t["arrival"]) - sch).total_seconds()) > 120 * 60:
                applicable = False
                dec.append(_decision("timetable_not_applicable"))
        if timed and applicable:
            early = []
            for r in timed:
                sch = _at_local(m.get("date"), _hm(r["timetable"]))
                mins = (sch - _p(r["departure"])).total_seconds() / 60.0 if sch else 0
                if mins > cfg["stop_early_grace_min"]:
                    early.append((r["name"], round(mins)))
            sc = max(0.0, 100.0 - 25.0 * len(early))
            crit["early_departure"] = {"score": sc, "conf": 1.0}
            for name, mins in early:
                facts.append(_fact("left_stop_early", "early_departure", -25, stop=name, minutes=mins))

        # stop service
        elig = [r for r in stops if not r.get("unverifiable") and not r.get("after_end")]
        for r in stops:
            if r.get("unverifiable"):
                dec.append(_decision("stop_unverifiable", stop=r["name"], started_past=bool(r.get("started_past"))))
        if elig:
            miss = 0.0
            for r in elig:
                if r["status"] == "skipped":
                    miss += 1.0
                    facts.append(_fact("stop_skipped", "stops", 0, stop=r["name"]))
                elif r["status"] == "passed":
                    miss += cfg["pass_weight"]
                    if cfg["pass_weight"] > 0:
                        facts.append(_fact("stop_passed", "stops", 0, stop=r["name"]))
            sc = 100.0 * (1 - miss / len(elig))
            crit["stops"] = {"score": round(sc, 1), "conf": 1.0}
            for f in facts:
                if f["crit"] == "stops":
                    f["impact"] = round(-100.0 * (1.0 if f["code"] == "stop_skipped" else cfg["pass_weight"]) / len(elig), 1)
            if miss == 0:
                facts.append(_fact("all_stops_served", "stops", 0, stops=len(elig)))

    # speeding (absolute)
    if m.get("gps_ok") and m.get("accepted", 0) >= 20:
        if isinstance(m.get("speed_events"), list):
            eps = event_episodes(m["speed_events"])
        else:  # measured before v2: the trip's own speed profile against the evaluation's limit
            eps = speeding_episodes(m.get("speed") or [], cfg["speed_limit_kmh"], m.get("speed_t0"))
        pts = sum(e["points"] for e in eps)
        sc = max(0.0, 100.0 - 12.0 * pts)
        crit["speeding"] = {"score": sc, "conf": 1.0}
        for e in eps:
            facts.append(_fact("speeding", "speeding", -12.0 * e["points"], max_kmh=e["max_kmh"], s=e["s"],
                               severity=e["severity"], limit=e.get("limit") or round(cfg["speed_limit_kmh"]), at=e["at"]))
        if not eps:
            facts.append(_fact("no_speeding", "speeding", 0, limit=round(cfg["speed_limit_kmh"])))

    # route adherence (absolute, detours shared with others excused)
    if m.get("gps_ok") and m.get("route_ok"):
        n_off = n_ww = 0
        for ep in m.get("off_route") or []:
            if _detour_excused(m, ep, org.ms):
                dec.append(_decision("detour_excused", at=ep.get("at")))
                continue
            n_off += 1
            facts.append(_fact("off_route", "route", -25, at=ep.get("at")))
        for ep in m.get("wrong_way") or []:
            n_ww += 1
            facts.append(_fact("wrong_way", "route", -15, at=ep.get("at")))
        crit["route"] = {"score": max(0.0, 100.0 - 25.0 * n_off - 15.0 * n_ww), "conf": 1.0}
    elif m.get("gps_ok"):
        dec.append(_decision("route_not_measured", why="no_route_line"))

    # trip discipline (absolute)
    ded = 0.0
    if m.get("ended_early") and m.get("gps_ok"):
        ded += 60
        facts.append(_fact("ended_early", "discipline", -60, stops=m.get("unreached")))
    er = m.get("end_reason")
    if er in ("uncertain", "app_closed"):
        ded += 40
        facts.append(_fact("not_ended", "discipline", -40, reason=er))
    elif er == "device_power":
        ded += 20
        facts.append(_fact("phone_died", "discipline", -20))
    elif er == "auto_completed" and cfg["auto_end_deduction"] > 0:
        ded += cfg["auto_end_deduction"]
        facts.append(_fact("auto_ended", "discipline", -cfg["auto_end_deduction"]))
    rd = m.get("readiness") or {}
    if rd.get("measured"):
        if rd.get("override"):
            ded += 30
            facts.append(_fact("started_not_ready", "discipline", -30))
        elif rd.get("skip"):
            ded += 10
            facts.append(_fact("started_with_warnings", "discipline", -10))
    if m.get("_moved_without_start"):
        ded += 30
        facts.append(_fact("moved_without_start", "discipline", -30))
    crit["discipline"] = {"score": max(0.0, 100.0 - ded), "conf": 1.0}
    if ded == 0:
        facts.append(_fact("proper_trip", "discipline", 0))

    # phone and tracking reliability
    if m.get("mock"):
        crit["tracking"] = {"score": 0.0, "conf": 1.0}
        facts.append(_fact("mock_location", "tracking", -100))
    else:
        ded, unexplained = 0.0, 0.0
        # Fair silences: a single short gap is never deducted, even with evidence;
        # a long one (>= LONG_SILENCE_S) with evidence is, and so is a pattern
        # (two or more deliberate gaps in one trip).
        n_delib = sum(1 for e in m.get("episodes") or [] if e.get("attribution") == "deliberate")
        for ep in m.get("episodes") or []:
            att, why = ep.get("attribution"), ep.get("why")
            ep2 = {**ep, "trip": m["trip_id"]}
            if att is None and ep["kind"] == "late" and org.in_outage(ep):
                att, why = "fault", "server_outage"
            if att is None:
                dz = org.dead_zone(ep2, _holder(m))
                if dz:
                    att, why = "coverage", dz["why"]
            if att == "deliberate" and ep["s"] < LONG_SILENCE_S and n_delib < 2:
                dec.append(_decision("short_gap_not_counted", why=why, minutes=round(ep["s"] / 60.0, 1), at=ep["start"]))
            elif att == "deliberate":
                pts = 30.0 if ep["s"] >= LONG_SILENCE_S else 15.0
                ded += pts
                facts.append(_fact("tracking_off", "tracking", -pts, why=why, minutes=round(ep["s"] / 60.0, 1), at=ep["start"],
                                   repeated=n_delib >= 2))
            elif att == "deliberate_saver":
                ded += 15
                facts.append(_fact("power_saving", "tracking", -15, minutes=round(ep["s"] / 60.0, 1), at=ep["start"]))
            elif att in ("fault", "coverage"):
                dec.append(_decision("loss_excused", kind=ep["kind"], why=why, minutes=round(ep["s"] / 60.0, 1), at=ep["start"]))
            else:
                unexplained += ep["s"]
                dec.append(_decision("loss_unexplained", kind=ep["kind"], minutes=round(ep["s"] / 60.0, 1), at=ep["start"]))
        res["_unexplained_s"] = unexplained
        res["_tracking_ded"] = ded
        crit["tracking"] = {"score": max(0.0, 100.0 - ded), "conf": 1.0}     # relative part added in score_trips
    # Data coverage: nobody is judged on data we do not have.
    cov = m.get("coverage")
    if cov is not None and cov < COVERAGE_FULL:
        for c in GPS_CRITERIA:
            if c not in crit:
                continue
            if cov < COVERAGE_MIN:
                crit.pop(c)
                dec.append(_decision("not_judged_low_coverage", crit=c, pct=round(cov * 100)))
            else:
                crit[c]["conf"] = round(float(crit[c].get("conf", 1.0)) * cov, 3)
        if cov >= COVERAGE_MIN:
            dec.append(_decision("weighted_by_coverage", pct=round(cov * 100)))
    return res


def missed_assignments(assignments: list, trips: list, exclusions: dict, as_of: datetime, cfg: dict) -> list:
    """Assignments whose time passed with no trip at all (design §2.5)."""
    if not cfg.get("count_missed"):
        return []
    ran_asg = {t.get("assignment_id") for t in trips if t.get("assignment_id")}
    ran_day = {(t.get("driver_id"), t.get("route_id"), local_date(t.get("started_at"))) for t in trips}
    out = []
    for a in assignments:
        if a["id"] in ran_asg or a["id"] in exclusions:
            continue
        start = _at_local(a.get("trip_date"), _hm(a.get("start_time")))
        if start is None:
            continue
        end = _at_local(a.get("trip_date"), _hm(a.get("end_time"))) or start + timedelta(hours=3)
        if end <= start:
            end = start + timedelta(hours=3)
        created = _p(a.get("created_at"))
        if end > as_of or (created and created >= start):
            continue
        if (a.get("driver_id"), a.get("route_id"), a.get("trip_date")) in ran_day:
            continue
        out.append({"assignment_id": a["id"], "driver_id": a.get("driver_id"), "bus_driver_id": a.get("bus_driver_id"),
                    "route_id": a.get("route_id"), "date": a.get("trip_date"), "at": _iso(start)})
    return out


def score_trips(measures: list, *, cfg: dict, as_of: datetime, exclusions: Optional[dict] = None,
                outages: Optional[list] = None, moved: Optional[set] = None) -> dict:
    """Judge every trip of ONE organisation that started before `as_of`.
    `exclusions`: {trip_id or assignment_id: {reason, ...}} (admin, active).
    `moved`: assignment ids with a "moved without starting" log point."""
    exclusions = exclusions or {}
    moved = moved or set()
    ms = [m for m in measures if _p(m.get("started_at")) and _p(m["started_at"]) < as_of]
    ms.sort(key=lambda m: m["started_at"])
    # inherited delay: the same driver's previous trip ended late
    last_end: dict = {}
    for m in ms:
        key = _driver_key(m)
        sched = _p(m.get("scheduled_start"))
        prev = last_end.get(key)
        m["_inherited_min"] = 0.0
        if sched and prev and prev > sched - timedelta(minutes=10):
            m["_inherited_min"] = (prev + timedelta(minutes=10) - sched).total_seconds() / 60.0
        m["_moved_without_start"] = bool(m.get("assignment_id") and m["assignment_id"] in moved)
        if _p(m.get("ended_at")):
            last_end[key] = _p(m["ended_at"])
    usable = [m for m in ms if not m.get("simulated") and m["trip_id"] not in exclusions]
    org = _Org(usable, cfg, as_of, outages or [])
    out = {}
    for m in ms:
        out[m["trip_id"]] = score_trip(m, org, exclusions.get(m["trip_id"]))
    # relative part of tracking: unexplained loss vs the organisation's typical share
    shares = []
    for m in ms:
        r = out[m["trip_id"]]
        if r["status"] == "scored" and "_unexplained_s" in r and m.get("trip_s"):
            shares.append(r["_unexplained_s"] / max(60.0, m["trip_s"]))
    typical = sorted(shares)[len(shares) // 2] if shares else 0.0
    thr = max(1.5 * typical, 0.05)
    for m in ms:
        r = out[m["trip_id"]]
        if r["status"] != "scored" or "_unexplained_s" not in r:
            continue
        u = r["_unexplained_s"] / max(60.0, m.get("trip_s") or 60.0)
        pen = min(30.0, 120.0 * max(0.0, u - thr))
        if pen > 0:
            r["facts"].append(_fact("tracking_unstable", "tracking", -pen, pct=round(100 * u), typical=round(100 * typical)))
            r["criteria"]["tracking"]["score"] = round(max(0.0, r["criteria"]["tracking"]["score"] - pen), 1)
        elif r["_tracking_ded"] == 0:
            r["facts"].append(_fact("tracking_stable", "tracking", 0))
        r.pop("_unexplained_s", None)
        r.pop("_tracking_ded", None)
        r["typical_loss_pct"] = round(100 * typical, 1)
    for m in ms:
        m.pop("_inherited_min", None)
        m.pop("_moved_without_start", None)
    return out


# ── 3. aggregate ────────────────────────────────────────────────────────────

def subjects_of(m: dict) -> list:
    """[(kind, id), ...] judged by this trip (design §1)."""
    if m.get("module") == "school":
        out = []
        if m.get("bus_driver_id"):
            out.append(("bus_driver", m["bus_driver_id"]))
        if m.get("driver_id"):
            out.append(("supervisor", m["driver_id"]))
        return out
    return [("driver", m["driver_id"])] if m.get("driver_id") else []


def trip_total(criteria: dict, kind: str, module: str, weights: dict) -> Optional[float]:
    own = OWNERS[module][kind]
    num = den = 0.0
    for c in own:
        if c == "consistency" or c not in criteria:
            continue
        w = weights.get(c, 0)
        num += w * criteria[c]["score"]
        den += w
    return round(num / den, 1) if den else None


def aggregate(records: list, *, kind: str, module: str, cfg: dict, end: datetime) -> dict:
    """One person's evaluation as of `end` from their trip records:
    [{trip_id, started_at, date, criteria, facts, missed?}, ...] (only this
    person's, excluded trips already removed)."""
    weights = cfg["weights"]
    own = OWNERS[module][kind]
    start = end - timedelta(weeks=cfg["window_weeks"])
    hl = cfg["half_life_weeks"] * 7.0
    win = [r for r in records if _p(r["started_at"]) and start <= _p(r["started_at"]) < end]
    days = {r["date"] for r in win}
    per: dict = {}
    for r in win:
        age = (end - _p(r["started_at"])).total_seconds() / 86400.0
        w = 0.5 ** (age / hl)
        r["_w"] = w
        for c, v in r["criteria"].items():
            if c in own:
                per.setdefault(c, []).append((v["score"], w * v.get("conf", 1.0)))
    k, prior = cfg["shrink_trips"], cfg["prior"]
    prior_raw = 100.0 - (100.0 - prior) / STRICTNESS
    crits = {}
    for c in own:
        if c == "consistency":
            continue
        vals = per.get(c) or []
        n = sum(w for _, w in vals)
        if not vals or n <= 0:
            crits[c] = {"score": None, "raw": None, "n": 0, "trips": 0}
            continue
        raw = sum(s * w for s, w in vals) / n
        shrunk = (n * raw + k * prior_raw) / (n + k)
        crits[c] = {"score": round(max(0.0, 100.0 - STRICTNESS * (100.0 - shrunk)), 1), "raw": round(raw, 1),
                    "n": round(n, 2), "trips": len(vals)}
    totals = [(trip_total(r["criteria"], kind, module, weights), r["_w"]) for r in win]
    totals = [(t, w) for t, w in totals if t is not None]
    if "consistency" in own:
        if len(totals) >= 5:
            med = _wmedian([t for t, _ in totals], [w for _, w in totals])
            mad = _wmedian([abs(t - med) for t, _ in totals], [w for _, w in totals]) * 1.4826
            crits["consistency"] = {"score": round(max(0.0, 100.0 - 2.0 * mad), 1), "raw": round(mad, 1),
                                    "n": len(totals), "trips": len(totals)}
        else:
            crits["consistency"] = {"score": None, "raw": None, "n": 0, "trips": 0}
    num = den = 0.0
    for c, v in crits.items():
        if v["score"] is None:
            continue
        num += weights.get(c, 0) * v["score"]
        den += weights.get(c, 0)
    total = round(num / den, 1) if den else None
    n_trips = len(win)
    rated = total is not None and n_trips >= cfg["min_trips"] and len(days) >= cfg["min_days"]
    for c, v in crits.items():
        v["weight"] = weights.get(c, 0)
        v["impact"] = round(weights.get(c, 0) / den * (v["score"] - prior), 2) if (den and v["score"] is not None) else 0.0
    cap = None
    if total is not None and cfg.get("severe_cap") and "speeding" in own:
        since = end - timedelta(days=cfg["severe_cap_days"])
        # TRIPS with severe speeding (one disastrous trip alone never caps)
        severe = sum(1 for r in win if _p(r["started_at"]) >= since
                     and any(f["code"] == "speeding" and f.get("severity") == "severe" for f in r["facts"]))
        if severe >= cfg["severe_cap_count"] and total > cfg["severe_cap_score"]:
            total, cap = cfg["severe_cap_score"], {"severe": severe, "days": cfg["severe_cap_days"],
                                                   "score": cfg["severe_cap_score"]}
    stars = stars_for(total) if rated else None
    scored = [(trip_total(r["criteria"], kind, module, weights), r) for r in win if not r.get("missed")]
    scored = [(t, r) for t, r in scored if t is not None]
    scored.sort(key=lambda x: (x[0], x[1]["started_at"]))
    for r in win:
        r.pop("_w", None)
    return {
        "status": "rated" if rated else "pending", "score": total if rated else None, "provisional": total,
        "stars": stars, "cap": cap, "trips": n_trips, "days": len(days), "criteria": crits,
        "min_trips": cfg["min_trips"], "min_days": cfg["min_days"],
        "best": [r["trip_id"] for _, r in sorted(scored, key=lambda x: (-x[0], x[1]["started_at"]))[:3]],
        "worst": [r["trip_id"] for t, r in scored[:3] if t < 95],
    }


def rank(rows: list) -> None:
    """Sets rank / rank_of on rated rows (same org, same kind): score desc, then
    more trips first."""
    rated = sorted([r for r in rows if r.get("status") == "rated"],
                   key=lambda r: (-(r.get("score") or 0), -(r.get("trips") or 0), str(r.get("name") or "")))
    for i, r in enumerate(rated):
        r["rank"], r["rank_of"] = i + 1, len(rated)
    for r in rows:
        if r.get("status") != "rated":
            r["rank"], r["rank_of"] = None, len(rated)


def trend(now_score: Optional[float], before: Optional[float]) -> tuple:
    if now_score is None or before is None:
        return None, None
    d = round(now_score - before, 1)
    return ("up" if d >= 2 else ("down" if d <= -2 else "steady")), d


def outage_windows(intervals: list, episodes: list, *, min_trips: int = 3, share: float = 0.6, step_s: int = 60) -> list:
    """Our own outages: minutes when at least `min_trips` trips were running
    (all organisations) and >= `share` of them had a loss episode at the same
    time. `intervals` = [(start, end)] of running trips; `episodes` = [(start, end)]
    (one per trip-episode). Returns merged [(start_iso, end_iso)]."""
    iv = [(_p(a), _p(b)) for a, b in intervals if _p(a) and _p(b)]
    ep = [(_p(a), _p(b)) for a, b in episodes if _p(a) and _p(b)]
    if not iv or not ep:
        return []
    lo = min(a for a, _ in ep)
    hi = max(b for _, b in ep)
    out, cur = [], None
    t = lo
    while t <= hi:
        running = sum(1 for a, b in iv if a <= t <= b)
        hit = sum(1 for a, b in ep if a <= t <= b)
        bad = running >= min_trips and hit >= share * running
        if bad:
            cur = [t, t] if cur is None else [cur[0], t]
        elif cur:
            out.append(cur)
            cur = None
        t += timedelta(seconds=step_s)
    if cur:
        out.append(cur)
    return [(_iso(a), _iso(b + timedelta(seconds=step_s))) for a, b in out]


# ── 4. one organisation, one moment ─────────────────────────────────────────

def _records_for(kind: str, sid: str, module: str, measures: list, results: dict, missed: list) -> list:
    own = OWNERS[module][kind]
    out = []
    for m in measures:
        if (kind, sid) not in subjects_of(m):
            continue
        r = results.get(m["trip_id"])
        if not r or r["status"] != "scored":
            continue
        crit = {c: v for c, v in r["criteria"].items() if c in own}
        if not crit:
            continue
        out.append({"trip_id": m["trip_id"], "started_at": m["started_at"], "date": m.get("date"),
                    "criteria": crit, "facts": [f for f in r["facts"] if f["crit"] in own]})
    if "discipline" in own:
        holder_kind = "supervisor" if module == "school" else "driver"
        if kind == holder_kind:
            for x in missed:
                if x.get("driver_id") == sid:
                    out.append({"trip_id": f"missed:{x['assignment_id']}", "assignment_id": x["assignment_id"],
                                "started_at": x["at"], "date": x["date"], "missed": True,
                                "criteria": {"discipline": {"score": 0.0, "conf": 1.0}},
                                "facts": [_fact("missed_trip", "discipline", -100, route_id=x.get("route_id"))]})
    return out


def evaluate(measures: list, *, module: str, cfg: dict, as_of: datetime, exclusions: Optional[dict] = None,
             outages: Optional[list] = None, moved: Optional[set] = None, assignments: Optional[list] = None,
             trips: Optional[list] = None) -> dict:
    """Everything the evaluation says about ONE organisation as of `as_of`:
    per-trip results and one row per person (rated or pending) with score,
    stars, criteria, factors, headline, tips and rank."""
    import driver_scoring_text as tx
    exclusions = exclusions or {}
    results = score_trips(measures, cfg=cfg, as_of=as_of, exclusions=exclusions, outages=outages, moved=moved)
    missed = missed_assignments(assignments or [], trips or [], exclusions, as_of, cfg)
    window_start = as_of - timedelta(weeks=cfg["window_weeks"])
    missed = [x for x in missed if _p(x["at"]) >= window_start]
    subjects = set()
    for m in measures:
        r = results.get(m["trip_id"])
        if r and r["status"] == "scored" and _p(m["started_at"]) >= window_start:
            subjects.update(subjects_of(m))
    holder_kind = "supervisor" if module == "school" else "driver"
    for x in missed:
        if x.get("driver_id"):
            subjects.add((holder_kind, x["driver_id"]))
    rows = []
    for kind, sid in sorted(subjects):
        recs = _records_for(kind, sid, module, measures, results, missed)
        agg = aggregate(recs, kind=kind, module=module, cfg=cfg, end=as_of)
        win = [r for r in recs if window_start <= _p(r["started_at"]) < as_of]
        summ = tx.summarize(win, as_of)
        fac = tx.factors(agg["criteria"], summ, cfg["window_weeks"], cfg["prior"])
        rows.append({"kind": kind, "id": sid, **agg, "factors": fac,
                     "headline": tx.headline(agg["status"], agg["stars"], fac, agg["trips"], cfg["min_trips"], agg["cap"]),
                     "tips": tx.tips(fac["negative"], summ), "summary": {k: v for k, v in summ.items() if k != "late_min"},
                     "missed": [r["assignment_id"] for r in win if r.get("missed")]})
    for kind in {r["kind"] for r in rows}:
        rank([r for r in rows if r["kind"] == kind])
    totals = {}
    for m in measures:
        r = results.get(m["trip_id"])
        if r and r["status"] == "scored":
            totals[m["trip_id"]] = {k: trip_total(r["criteria"], k, module, cfg["weights"]) for k, _ in subjects_of(m)}
    return {"as_of": _iso(as_of), "trips": results, "totals": totals, "subjects": rows, "missed": missed}
