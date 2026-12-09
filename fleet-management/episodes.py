"""Threshold EPISODES over a trip's fixes — one real-world event = one episode.

Shared by both modules (no module branching) and pure (no database), so the
detectors in routers/trips.py, the replay scripts and the tests all run the
very same rule.

Why: the old detectors wrote an alert at the moment a value first crossed its
limit and never touched it again. A bus that drove at 124 km/h was reported as
"81 km/h" (the speed at the crossing) — once per dip below the limit — and a
25-minute detour as "344 m for 62 s". An EPISODE has a start, an end, a peak and
a duration, and is updated while it grows.

The rule (all times are the fixes' ORIGINAL recorded times, so a buffered
backlog is judged exactly like live fixes):
  * a fix is OVER when value(p) >= limit(p) + margin (margin keeps "80 km/h over
    an 80 km/h limit" from ever being reported);
  * consecutive OVER fixes belong to one episode while the time spent back under
    the limit stays <= merge_gap_s (a short dip is the same event) and no data
    gap between two fixes exceeds max_gap_s (nothing is invented across a
    signal loss);
  * an episode counts once it has >= min_points OVER fixes AND lasted
    >= min_duration_s (speeding: 10 s — a 5 s blip at 83 km/h is not an event);
  * it is CLOSED once the fixes show merge_gap_s back under the limit after its
    last OVER fix, or a data gap; otherwise it is still OPEN (it may grow).

The limit is a per-fix function on purpose: today it is one number per trip
(the organisation's limit or a rule for this bus/driver); later it can be the
road's own speed limit at that fix without changing this module.
"""

from __future__ import annotations

from datetime import datetime
from typing import Callable, Iterable, Optional

MPS_TO_KMH = 3.6

# Speeding: GPS (Doppler) speed is accurate to ~1 km/h; one fix above the limit
# can still be a glitch, two (>= 5 s at the app's cadence) is driving.
SPEED_MARGIN_KMH = 1.0
SPEED_MIN_POINTS = 2
SPEED_MIN_DURATION_S = 10.0   # >= 3 fixes at the app's 5 s cadence: a blip is not an event
SPEED_MERGE_GAP_S = 30.0
SPEED_MAX_GAP_S = 90.0

# Off route: the configured duration (Edit Logs) is the minimum; a short return
# to the line (passing a stop that sits on it) does not split one detour.
OFF_ROUTE_MERGE_GAP_S = 45.0
OFF_ROUTE_MAX_GAP_S = 120.0


def _t(p: dict) -> datetime:
    return p["recorded_dt"]


def find_episodes(points: Iterable[dict], value: Callable[[dict], Optional[float]],
                  limit: Callable[[dict], Optional[float]], *, margin: float = 0.0,
                  min_points: int = 1, min_duration_s: float = 0.0,
                  merge_gap_s: float = 30.0, max_gap_s: float = 90.0,
                  rank: Optional[Callable[[float, float], float]] = None) -> list:
    """Episodes over chronologically ordered fixes (dicts with recorded_dt,
    lat, lng). Returns a list of dicts:
        start, end (datetime of the first / last OVER fix), duration_s,
        peak, peak_at, peak_lat, peak_lng, limit (at the peak), excess (peak - limit),
        start_value, start_lat, start_lng, points (OVER fixes), closed (bool)
    Episodes below min_points / min_duration_s are left out.

    Each episode also carries `samples`: every fix from its first to its last
    OVER fix (short dips under the limit included) as (t, value, limit, lat,
    lng) — what the event engine (event_engine.py) reads to judge severity on
    SUSTAINED values and to find the exact moment and place a level was reached.

    `rank(value, limit)` picks the PEAK (default: the highest value). Speeding
    with a limit that changes along the road ranks by the share over the limit
    in force, so 82 km/h in a 60 zone beats 95 km/h in a 90 zone; the highest
    raw value is kept as `top` / `top_at` / `top_limit`."""
    pts = sorted(points, key=_t)
    score = rank or (lambda v, _lim: v)
    out: list = []
    cur: Optional[dict] = None
    last_over_t: Optional[datetime] = None
    prev_t: Optional[datetime] = None
    pending: list = []  # fixes under the limit since the last OVER fix (a dip)

    def _finish(ep: dict, closed: bool) -> None:
        ep["closed"] = closed
        ep["duration_s"] = round((ep["end"] - ep["start"]).total_seconds(), 1)
        if ep["points"] >= min_points and ep["duration_s"] >= min_duration_s:
            out.append(ep)

    for p in pts:
        t = _t(p)
        if cur is not None and prev_t is not None and (t - prev_t).total_seconds() > max_gap_s:
            _finish(cur, True)  # a data gap: never bridge what nobody saw
            cur, last_over_t, pending = None, None, []
        v, lim = value(p), limit(p)
        over = v is not None and lim is not None and v >= lim + margin
        sample = (t, v, lim, p.get("lat"), p.get("lng"))
        if over:
            if cur is not None and last_over_t is not None and (t - last_over_t).total_seconds() > merge_gap_s:
                _finish(cur, True)
                cur, pending = None, []
            if cur is None:
                cur = {"start": t, "end": t, "peak": v, "peak_at": t, "peak_lat": p.get("lat"), "peak_lng": p.get("lng"),
                       "limit": lim, "excess": v - lim, "start_value": v, "start_lat": p.get("lat"),
                       "start_lng": p.get("lng"), "points": 0, "samples": [],
                       "top": v, "top_at": t, "top_limit": lim, "_rank": score(v, lim)}
            cur["points"] += 1
            cur["end"] = t
            cur["end_lat"], cur["end_lng"] = p.get("lat"), p.get("lng")
            cur["samples"] += pending + [sample]
            pending = []
            sc = score(v, lim)
            if sc > cur["_rank"]:
                cur.update(peak=v, peak_at=t, peak_lat=p.get("lat"), peak_lng=p.get("lng"), limit=lim, excess=v - lim, _rank=sc)
            if v > cur["top"]:
                cur.update(top=v, top_at=t, top_limit=lim)
            last_over_t = t
        elif cur is not None and last_over_t is not None and (t - last_over_t).total_seconds() > merge_gap_s:
            _finish(cur, True)
            cur, last_over_t, pending = None, None, []
        elif cur is not None:
            pending.append(sample)
        prev_t = t
    if cur is not None:
        cur["last_seen"] = prev_t  # newest fix judged (an open episode may be in a dip)
        _finish(cur, False)
    return out


def speeding_episodes(points: Iterable[dict], limit_kmh: Callable[[dict], Optional[float]]) -> list:
    """Speeding episodes; fix speed is in METRES/SECOND (Geolocator), limits in km/h."""
    import gps_filter

    def kmh(p):
        if not gps_filter.usable(p, "speed"):
            return None  # unknown speed, or a fix not good enough to judge speed on
        s = p.get("speed")
        try:
            return None if s is None else float(s) * MPS_TO_KMH
        except (TypeError, ValueError):
            return None
    return find_episodes(points, kmh, limit_kmh, margin=SPEED_MARGIN_KMH, min_points=SPEED_MIN_POINTS,
                         min_duration_s=SPEED_MIN_DURATION_S, merge_gap_s=SPEED_MERGE_GAP_S,
                         max_gap_s=SPEED_MAX_GAP_S, rank=lambda v, lim: (v - lim) / lim if lim else v)


# Plausibility guard: a fix tens of km from the planned line is corrupt data (an
# emulator teleport, a cached fix from another city), never a detour.
OFF_ROUTE_PLAUSIBLE_M = 50_000.0


def off_route_episodes(points: Iterable[dict], distance_m: Callable[[dict], Optional[float]],
                       limit_m: float, min_duration_s: float) -> list:
    """Off-route episodes over fixes usable for the PATH (good / medium accuracy,
    gps_filter.usable); impossible distances are left out (corrupt data)."""
    import gps_filter

    def dist(p):
        if not gps_filter.usable(p, "path"):
            return None
        d = distance_m(p)
        return None if d is None or d > OFF_ROUTE_PLAUSIBLE_M else d
    return find_episodes(points, dist, lambda _p: limit_m, margin=0.0, min_points=2,
                         min_duration_s=min_duration_s, merge_gap_s=OFF_ROUTE_MERGE_GAP_S,
                         max_gap_s=OFF_ROUTE_MAX_GAP_S)


class LineDistance:
    """Distance (m) from many fixes to ONE route line, fast: the line is projected
    once (local equirectangular at its mean latitude, < 1 % error at route scale)
    and its segments are bucketed in a CELL_M grid. A segment closer than CELL_M
    to a fix must cross one of the 3x3 cells around it, so that answer is exact;
    a fix farther than that from every nearby segment falls back to the full
    line. Results are cached per coordinate (a window is re-read every batch)."""

    CELL_M = 1000.0

    def __init__(self, coords: list):
        import math
        self._math = math
        lat0 = sum(c[1] for c in coords) / len(coords)
        self.kx = 111_320.0 * math.cos(math.radians(lat0))
        self.ky = 111_320.0
        pts = [(c[0] * self.kx, c[1] * self.ky) for c in coords]
        self.segs = list(zip(pts, pts[1:]))
        self.grid: dict = {}
        c = self.CELL_M
        for i, ((ax, ay), (bx, by)) in enumerate(self.segs):
            for gx in range(int(math.floor(min(ax, bx) / c)), int(math.floor(max(ax, bx) / c)) + 1):
                for gy in range(int(math.floor(min(ay, by) / c)), int(math.floor(max(ay, by) / c)) + 1):
                    self.grid.setdefault((gx, gy), []).append(i)
        self.cache: dict = {}

    def _seg_d(self, i: int, px: float, py: float) -> float:
        (ax, ay), (bx, by) = self.segs[i]
        dx, dy = bx - ax, by - ay
        l2 = dx * dx + dy * dy
        t = 0.0 if l2 == 0 else max(0.0, min(1.0, ((px - ax) * dx + (py - ay) * dy) / l2))
        return self._math.hypot(px - (ax + t * dx), py - (ay + t * dy))

    def __call__(self, lat: float, lng: float) -> Optional[float]:
        if not self.segs:
            return None
        key = (round(lat, 7), round(lng, 7))
        if key in self.cache:
            return self.cache[key]
        px, py = lng * self.kx, lat * self.ky
        gx, gy = int(self._math.floor(px / self.CELL_M)), int(self._math.floor(py / self.CELL_M))
        cand: set = set()
        for ix in (gx - 1, gx, gx + 1):
            for iy in (gy - 1, gy, gy + 1):
                cand.update(self.grid.get((ix, iy), ()))
        best = min((self._seg_d(i, px, py) for i in cand), default=float("inf"))
        if best > self.CELL_M:
            best = min(self._seg_d(i, px, py) for i in range(len(self.segs)))
        if len(self.cache) > 20000:
            self.cache.clear()
        self.cache[key] = best
        return best


def as_meta(ep: dict) -> dict:
    """JSON-safe episode block for alerts.meta (the future event engine reads it)."""
    def iso(d):
        return d.isoformat() if isinstance(d, datetime) else d
    return {"start": iso(ep["start"]), "end": iso(ep["end"]), "duration_s": ep["duration_s"],
            "peak": round(float(ep["peak"]), 1), "peak_at": iso(ep["peak_at"]),
            "peak_lat": ep.get("peak_lat"), "peak_lng": ep.get("peak_lng"),
            "limit": round(float(ep["limit"]), 1), "excess": round(float(ep["excess"]), 1),
            "start_value": round(float(ep["start_value"]), 1), "points": ep["points"],
            "open": not ep["closed"]}
