"""LEARNING ETA — what the history of real trips says (pure functions).

Three steps, all deterministic and side-effect free (eta_learning.py does the
database work, tests/eta_backtest.py replays weeks of trips through the same
functions):

1. CLEAN — `assess_trip()` decides whether a finished trip may teach the model.
   Only real trips do. Excluded (reason codes, see REASONS for the plain text):
     marked_test       an admin flagged it "رحلة تجريبية" (trips.is_test)
     qa_account        a qa_ organisation / driver / route / bus (test fixtures)
     not_completed     cancelled or still running
     mock_location     >= 10 % of its fixes came from a mock location provider
     emulator_location a fix at a known emulator default location (Mountain View,
                       Los Angeles, ...)
     far_from_route    the fixes are on average > 50 km from the route's stops
     constant_speed    unnaturally constant speed while moving (a simulator)
     constant_accuracy the same reported accuracy on >= 90 % of fixes (a simulator)
     poor_gps          too few fixes, poor accuracy, many rejected fixes or long gaps
     too_few_stops     fewer than two stops reached with times (nothing to learn)
     outlier_trip      most of its stretch times are statistical outliers
2. EXTRACT — `extract_samples()` replays the trip's accepted fixes through the
   SHARED stop rule (with the route line) and turns arrival / departure times into
   samples: travel time of every stretch between consecutive reached stops, and the
   dwell time at every intermediate stop where the bus really stopped.
3. LEARN — `build_model()` keeps robust statistics per stretch and stop, per
   time of day and type of day (Egypt: Friday and Saturday are the weekend):
   recency-weighted quantiles (median, p25, p75, p90; never a plain average),
   outliers removed by a robust z-score on log durations (median / MAD), and a
   stretch is only TRUSTED with >= MIN_SAMPLES samples. `lookup()` falls back from
   the exact bucket to the day type, then to all days, never to another route.

University / School separation: a model belongs to one route of one org; samples
are only ever grouped by route id (callers pass one route's samples).
"""
from __future__ import annotations

import math
from datetime import datetime, timezone
from typing import Optional
from zoneinfo import ZoneInfo

import stop_progress as sp

LOCAL_TZ = ZoneInfo("Africa/Cairo")
WEEKEND = (4, 5)            # Friday, Saturday (datetime.weekday(): Monday = 0)
HALF_LIFE_DAYS = 28.0       # a sample's weight halves every 4 weeks
MIN_SAMPLES = 5             # a bucket is trusted from 5 samples ...
MIN_N_EFF = 3.0             # ... carrying at least 3 "effective" (recency-weighted) samples
OUTLIER_Z = 3.5
MODEL_VERSION = 1

# Known emulator / simulator default locations (lat, lng): any fix within 5 km.
EMULATOR_SPOTS = [(37.4219983, -122.084), (37.3861, -122.0839), (33.9858, -118.2541), (37.7858, -122.4064)]

REASONS = {
    "marked_test": ("Marked as a test trip by an admin.", "حدّدها المسؤول كرحلة تجريبية."),
    "qa_account": ("Test (qa_) account, route or bus.", "حساب أو مسار أو حافلة اختبار (qa_)."),
    "not_completed": ("The trip did not finish normally.", "لم تكتمل الرحلة بشكل طبيعي."),
    "mock_location": ("The phone used a mock location.", "استخدم الهاتف موقعًا وهميًا."),
    "emulator_location": ("Positions from an emulator default location.", "مواقع من الموقع الافتراضي لمحاكي."),
    "far_from_route": ("Positions far from the route.", "المواقع بعيدة عن المسار."),
    "constant_speed": ("Unnaturally constant speed (simulated).", "سرعة ثابتة بشكل غير طبيعي (محاكاة)."),
    "constant_accuracy": ("Identical GPS accuracy on almost every fix (simulated).", "دقة موقع متطابقة في كل القراءات تقريبًا (محاكاة)."),
    "poor_gps": ("Poor GPS data.", "بيانات الموقع ضعيفة."),
    "too_few_stops": ("Fewer than two stops reached with times.", "لم تصل الحافلة إلى محطتين على الأقل بأوقات معروفة."),
    "outlier_trip": ("Most of its times are far from normal.", "معظم أوقاتها بعيدة عن المعتاد."),
}


# ── time buckets ────────────────────────────────────────────────────────────

def _parse(t) -> datetime:
    if isinstance(t, datetime):
        return t if t.tzinfo else t.replace(tzinfo=timezone.utc)
    d = datetime.fromisoformat(str(t).replace("Z", "+00:00"))
    return d if d.tzinfo else d.replace(tzinfo=timezone.utc)


def day_type(t) -> str:
    return "weekend" if _parse(t).astimezone(LOCAL_TZ).weekday() in WEEKEND else "work"


def tod(t) -> str:
    """Time of day bucket in Cairo time: night <05:00, early <07:00, am_peak
    <09:30, midday <13:30, pm_peak <17:00, evening <21:00, night."""
    loc = _parse(t).astimezone(LOCAL_TZ)
    m = loc.hour * 60 + loc.minute
    if m < 300:
        return "night"
    if m < 420:
        return "early"
    if m < 570:
        return "am_peak"
    if m < 810:
        return "midday"
    if m < 1020:
        return "pm_peak"
    if m < 1260:
        return "evening"
    return "night"


# ── 1. clean ────────────────────────────────────────────────────────────────

def _is_qa(*names) -> bool:
    for n in names:
        s = (n or "").strip().lower()
        if s.startswith("qa_") or s.startswith("qa-") or s.startswith("qa ") or "qa_e2e" in s:
            return True
    return False


def assess_trip(trip: dict, *, org_slug: str = "", names: tuple = (), fixes: list, stops: list,
                accepted: Optional[list] = None) -> dict:
    """Is this finished trip real evidence? `fixes` = its stored pings (dicts with
    lat, lng, speed, accuracy, recorded_at, is_outlier, mocked), `accepted` = the
    ones the GPS gate accepted (defaults to the non-outliers). Returns
    {"eligible": bool, "reasons": [codes], "stats": {...}} — the stats explain it."""
    reasons = []
    if trip.get("is_test"):
        reasons.append("marked_test")
    if _is_qa(org_slug, *names):
        reasons.append("qa_account")
    if (trip.get("status") or "completed") != "completed":
        reasons.append("not_completed")
    acc = accepted if accepted is not None else [f for f in fixes if not f.get("is_outlier")]
    n_all, n_acc = len(fixes), len(acc)
    stats = {"fixes": n_all, "accepted": n_acc}
    if n_all:
        mocked = sum(1 for f in fixes if f.get("mocked"))
        stats["mocked"] = mocked
        if mocked >= max(1, 0.10 * n_all):
            reasons.append("mock_location")
        for f in acc:
            if any(rmatch_haversine(f["lat"], f["lng"], a, b) <= 5000 for a, b in EMULATOR_SPOTS):
                reasons.append("emulator_location")
                break
        if stops and acc:
            ds = sorted(min(rmatch_haversine(f["lat"], f["lng"], s["lat"], s["lng"]) for s in stops) for f in acc[:: max(1, n_acc // 50)])
            med = ds[len(ds) // 2]
            stats["median_to_stops_m"] = round(med)
            if med > 50_000:
                reasons.append("far_from_route")
        moving = [float(f["speed"]) for f in acc if f.get("speed") is not None and float(f["speed"]) >= 2.0]
        if len(moving) >= 20:
            mean = sum(moving) / len(moving)
            sd = math.sqrt(sum((v - mean) ** 2 for v in moving) / len(moving))
            common = max(_counts([round(v, 2) for v in moving]).values())
            stats["speed_cv"] = round(sd / mean, 3) if mean else None
            if (mean and sd / mean < 0.02) or common >= 0.5 * len(moving):
                reasons.append("constant_speed")
        accs = [round(float(f["accuracy"]), 1) for f in fixes if f.get("accuracy") is not None]
        if len(accs) >= 20 and max(_counts(accs).values()) >= 0.9 * len(accs):
            reasons.append("constant_accuracy")
        # GPS quality
        poor = []
        if n_acc < 20:
            poor.append("few_fixes")
        if accs:
            sa = sorted(accs)
            stats["median_accuracy_m"] = sa[len(sa) // 2]
            if sa[len(sa) // 2] > 50:
                poor.append("accuracy")
        if n_all and (n_all - n_acc) / n_all > 0.30:
            poor.append("rejected")
        if n_acc >= 2:
            ts = [_parse(f["recorded_at"]) for f in acc]
            span = (ts[-1] - ts[0]).total_seconds()
            gaps = sum(max(0.0, (b - a).total_seconds()) for a, b in zip(ts, ts[1:]) if (b - a).total_seconds() > 120)
            if span > 0 and gaps / span > 0.40:
                poor.append("gaps")
        if poor:
            stats["poor_gps"] = poor
            reasons.append("poor_gps")
    else:
        reasons.append("poor_gps")
        stats["poor_gps"] = ["no_fixes"]
    return {"eligible": not reasons, "reasons": reasons, "stats": stats}


def rmatch_haversine(lat1, lng1, lat2, lng2) -> float:
    return sp.haversine_m(float(lat1), float(lng1), float(lat2), float(lng2))


def _counts(xs) -> dict:
    out: dict = {}
    for x in xs:
        out[x] = out.get(x, 0) + 1
    return out or {None: 0}


# ── 2. extract ──────────────────────────────────────────────────────────────

def replay(stops: list, accepted: list, cfg: dict, route: Optional[dict], ended_at=None) -> dict:
    """Run the shared stop rule over a trip's accepted fixes; returns the final
    state (per-stop status / times) — exactly what the live server decided, or
    would decide today with the route line."""
    st = sp.new_state()
    for f in accepted:
        st, _ = sp.step(st, stops, f, cfg, route)
    if accepted:
        st, _ = sp.finalize(st, stops, ended_at or accepted[-1]["recorded_at"], cfg)
    return st


def stop_times(state: dict, stops: list) -> list:
    """Per stop: (status, arrival, departure) from a replayed state. A passed
    stop has arrival = departure = the closest approach time."""
    out = []
    for s in stops:
        rec = (state.get("stops") or {}).get(s["id"]) or {}
        stt = rec.get("status")
        if stt == "visited" and rec.get("entered_at"):
            out.append((stt, _parse(rec["entered_at"]), _parse(rec.get("last_inside_at") or rec["entered_at"])))
        elif stt in ("visited", "passed") and rec.get("closest_at"):
            t = _parse(rec["closest_at"])
            out.append((stt, t, t))
        else:
            out.append((stt, None, None))
    return out


def stretch_distance(route: Optional[dict], a: dict, b: dict) -> float:
    """Road distance between two stops: along the route line when usable, else
    the straight line x 1.3."""
    if route and route.get("ok"):
        pa, pb = route["stops"].get(a["id"]), route["stops"].get(b["id"])
        if pa and pb and pb["along"] > pa["along"]:
            return pb["along"] - pa["along"]
    return sp.haversine_m(a["lat"], a["lng"], b["lat"], b["lng"]) * 1.3


def extract_samples(stops: list, times: list, route: Optional[dict]) -> list:
    """Stretch travel times between CONSECUTIVE reached stops, and the dwell at
    every intermediate stop the bus really stopped at (visited; not the first or
    last stop: the first one waits for the schedule, the last one ends the trip)."""
    out = []
    n = len(stops)
    for i in range(n):
        stt, arr, dep = times[i]
        if 0 < i < n - 1 and stt == "visited" and arr and dep and dep > arr:
            out.append({"kind": "dwell", "from_stop_id": stops[i]["id"], "to_stop_id": stops[i]["id"], "started_at": arr,
                        "duration_s": (dep - arr).total_seconds(), "distance_m": None})
        if i + 1 < n:
            nst, narr, _ = times[i + 1]
            if dep and narr and stt in ("visited", "passed") and nst in ("visited", "passed") and narr > dep:
                out.append({"kind": "travel", "from_stop_id": stops[i]["id"], "to_stop_id": stops[i + 1]["id"],
                            "started_at": dep, "duration_s": (narr - dep).total_seconds(),
                            "distance_m": stretch_distance(route, stops[i], stops[i + 1])})
    for s in out:
        s["day_type"] = day_type(s["started_at"])
        s["tod"] = tod(s["started_at"])
    return out


# ── 3. learn ────────────────────────────────────────────────────────────────

def plausible(s: dict) -> bool:
    d = s["duration_s"]
    if d <= 0:
        return False
    if s["kind"] == "dwell":
        return d <= 20 * 60
    if d > 3 * 3600:
        return False
    dist = s.get("distance_m")
    if dist:
        v = dist / d
        if v > 100 / 3.6:
            return False
        if dist > 200 and v < 2 / 3.6:
            return False
    return True


def mark_outliers(samples: list) -> list:
    """Sets s["outlier"] on every sample: implausible, or a robust z-score
    (0.6745 |log x - median| / MAD) above OUTLIER_Z within its stretch/stop
    (needs >= 5 samples; identical values never flag)."""
    groups: dict = {}
    for s in samples:
        s["outlier"] = not plausible(s)
        groups.setdefault((s["kind"], s["from_stop_id"], s["to_stop_id"]), []).append(s)
    for g in groups.values():
        ok = [s for s in g if not s["outlier"]]
        if len(ok) < 5:
            continue
        logs = sorted(math.log(s["duration_s"]) for s in ok)
        med = _median(logs)
        mad = _median(sorted(abs(x - med) for x in logs))
        if mad <= 1e-9:
            continue
        for s in ok:
            if 0.6745 * abs(math.log(s["duration_s"]) - med) / mad > OUTLIER_Z:
                s["outlier"] = True
    return samples


def _median(xs: list) -> float:
    n = len(xs)
    if n == 0:
        return 0.0
    return xs[n // 2] if n % 2 else 0.5 * (xs[n // 2 - 1] + xs[n // 2])


def weighted_quantiles(values: list, weights: list, qs: tuple) -> list:
    """Quantiles of a weighted sample: the smallest value whose cumulative
    weight reaches q of the total. Robust: no averaging of extremes."""
    pairs = sorted(zip(values, weights))
    tot = sum(w for _, w in pairs)
    out = []
    for q in qs:
        target = q * tot
        acc = 0.0
        val = pairs[-1][0]
        for v, w in pairs:
            acc += w
            if acc >= target - 1e-12:
                val = v
                break
        out.append(val)
    return out


def recency_weight(started_at, now: datetime) -> float:
    age = max(0.0, (now - _parse(started_at)).total_seconds() / 86400.0)
    return 0.5 ** (age / HALF_LIFE_DAYS)


def _stats(group: list, now: datetime) -> dict:
    vals = [s["duration_s"] for s in group]
    ws = [recency_weight(s["started_at"], now) for s in group]
    tw = sum(ws)
    p25, p50, p75, p90 = weighted_quantiles(vals, ws, (0.25, 0.5, 0.75, 0.9))
    dist = [s["distance_m"] for s in group if s.get("distance_m")]
    return {"n": len(group), "n_eff": round(tw * tw / sum(w * w for w in ws), 2) if tw else 0.0,
            "median": round(p50, 1), "p25": round(p25, 1), "p75": round(p75, 1), "p90": round(p90, 1),
            "trips": len({s.get("trip_id") for s in group}),
            "distance_m": round(_median(sorted(dist)), 1) if dist else None}


def build_model(samples: list, now: Optional[datetime] = None) -> dict:
    """Robust statistics of ONE route's samples (outliers already marked)."""
    now = now or datetime.now(timezone.utc)
    use = [s for s in samples if not s.get("outlier")]
    groups: dict = {}
    for s in use:
        base = f"{s['kind']}|{s['from_stop_id']}|{s['to_stop_id']}"
        for key in (f"{base}|{s['day_type']}|{s['tod']}", f"{base}|{s['day_type']}|*", f"{base}|*|*"):
            groups.setdefault(key, []).append(s)
    return {"v": MODEL_VERSION, "computed_at": now.isoformat(), "half_life_days": HALF_LIFE_DAYS,
            "min_samples": MIN_SAMPLES, "groups": {k: _stats(g, now) for k, g in groups.items()},
            "trips": len({s.get("trip_id") for s in use}), "samples": len(use),
            "outliers": sum(1 for s in samples if s.get("outlier"))}


def trusted(st: Optional[dict]) -> bool:
    return bool(st) and st["n"] >= MIN_SAMPLES and st["n_eff"] >= MIN_N_EFF


def lookup(model: Optional[dict], kind: str, a: str, b: str, when) -> Optional[dict]:
    """Most specific TRUSTED statistics for a stretch (kind travel, a -> b) or a
    stop's dwell (kind dwell, a == b) at time `when`; None when not trusted yet.
    The result carries "level": bucket | day_type | all."""
    if not model:
        return None
    g = model.get("groups") or {}
    base = f"{kind}|{a}|{b}"
    dt_, td = day_type(when), tod(when)
    for key, level in ((f"{base}|{dt_}|{td}", "bucket"), (f"{base}|{dt_}|*", "day_type"), (f"{base}|*|*", "all")):
        st = g.get(key)
        if trusted(st):
            return {**st, "level": level}
    return None
