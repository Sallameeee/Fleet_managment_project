"""ROUTE GUIDANCE — turn-by-turn data along the admin's PLANNED line.

The driver app guides the bus along the stored route line (routes.geometry,
which follows the real roads through the admin's stops and pass-through
points), never along a routing engine's own idea of the best way. This module
turns that line into what the app needs to guide:

  steps  every manoeuvre along the line ("turn right onto ... in 300 m"), at a
         distance ALONG the line (at, metres), with the road name / number,
         roundabout exit and lanes when known.
  stops  every stop placed on the line (route_match.prepare, the same rule the
         tracking uses): where along it, how far the pin is from it, the side
         of the road the pin is on, and the exact stopping point on the line.

Where the manoeuvres come from: Mapbox Map Matching (steps=true) run ONCE on
the stored line itself (one trace point every ~120 m plus every corner), so
the instructions describe exactly the planned path. Chunks of <= 100 points
overlap by 6; each manoeuvre is kept by the chunk whose half of the shared
stretch it falls in (no turn is lost or doubled at a chunk edge). A chunk that
cannot be matched (or whose manoeuvres fall off the line) is split in two;
what still fails gets its manoeuvres from the line's own shape (turn angle),
without road names. No token / budget reached / ROUTE_GUIDANCE_MAPBOX=0 ->
shape only.

Built in the background like speed_profile: when a route's line changes, by a
maintenance loop (missing / edited / due), and on the first request. The
request path never calls Mapbox: a route without a usable build gets the
shape-only guidance computed on the spot (pure CPU, cached) and a build is
queued. Stop positions are computed on request from route_stops (cached), so
moving a stop never needs a rebuild.

rejoin(): a driver who left the planned line gets a short way back to it
(Mapbox Directions from the bus to a point on the line AHEAD, never past the
next stop), rate-limited per driver.

Shared by both modules (routes are organisation-scoped). No School /
University branching.
"""

from __future__ import annotations

import bisect
import json
import logging
import math
import os
import threading
import time
import urllib.error
import urllib.parse
import urllib.request
from concurrent.futures import ThreadPoolExecutor
from datetime import datetime, timedelta, timezone
from typing import Optional

import route_match as RM
from speed_profile import line_hash, line_hash_cached

log = logging.getLogger(__name__)

TABLE = "route_guidance"
VERSION = 1             # bump after a format change: every stored row is rebuilt
MATCH_URL = "https://api.mapbox.com/matching/v5/mapbox/driving/"
DIRECTIONS_URL = "https://api.mapbox.com/directions/v5/mapbox/driving/"
SAMPLE_M = 120.0        # one trace point every ~120 m ...
CORNER_DEG = 25.0       # ... plus every corner of the line
CHUNK_PTS = 100         # Map Matching limit per request
OVERLAP_PTS = 6         # neighbouring chunks share ~700 m
NEAR_LINE_M = 40.0      # a manoeuvre farther than this is not on the planned path
REFRESH_DAYS = 60
RETRY_MIN = (10, 60, 360, 1440)
CACHE_TTL_S = 300
REJOIN_GAP_S = 15.0     # one way-back request per driver per 15 s
REJOIN_AHEAD_M = 120.0  # join the line this far ahead of the nearest point
REJOIN_SPAN_M = 6000.0  # look for the join point within this stretch
UA = "RouteMind-Fleet/1.0 (route guidance)"
INF = float("inf")

_executor = ThreadPoolExecutor(max_workers=1, thread_name_prefix="route-guidance")
_pending: set = set()
_lock = threading.Lock()
_row_cache: dict = {}     # route_id -> (monotonic, row|None)
_plane_cache: dict = {}   # line_hash -> prepared line
_shape_cache: dict = {}   # line_hash -> shape-only steps
_stops_cache: dict = {}   # (line_hash, stops signature) -> placed stops
_rejoin_last: dict = {}   # user id -> monotonic of the last way-back request
status: dict = {"builds": 0, "last_build_at": None, "last_error": None, "maintenance_at": None, "rejoins": 0}


class _Budget(Exception):
    pass


def enabled() -> bool:
    return os.getenv("ROUTE_GUIDANCE", "1") != "0"


def rejoin_enabled() -> bool:
    return enabled() and os.getenv("ROUTE_REJOIN", "1") != "0"


def _mapbox_wanted() -> bool:
    import mapbox_eta
    return bool(mapbox_eta.token()) and os.getenv("ROUTE_GUIDANCE_MAPBOX", "1") != "0"


def _now() -> datetime:
    return datetime.now(timezone.utc)


def _db():
    from database import supabase
    return supabase


# ── geometry on the prepared line (route_match's plane) ─────────────────────
def _plane(coords: list, h: str) -> Optional[dict]:
    p = _plane_cache.get(h)
    if p is None:
        p = RM.prepare(coords, [])
        if not p.get("xy") or len(p["xy"]) < 2:
            return None
        if len(_plane_cache) > 64:
            _plane_cache.clear()
        _plane_cache[h] = p
    return p


def _ll(p: dict, x: float, y: float) -> list:
    """Plane point -> [lng, lat] (exact inverse of route_match._project)."""
    return [p["lng0"] + x / p["kx"], p["lat0"] + y / RM.K]


def _at(p: dict, a: float) -> tuple:
    """(x, y, segment) of the point `a` metres along the line."""
    cum = p["cum"]
    a = 0.0 if a < 0 else (cum[-1] if a > cum[-1] else a)
    i = max(0, min(bisect.bisect_right(cum, a) - 1, len(cum) - 2))
    seg = cum[i + 1] - cum[i]
    t = 0.0 if seg <= 0 else (a - cum[i]) / seg
    ax, ay = p["xy"][i]
    bx, by = p["xy"][i + 1]
    return ax + t * (bx - ax), ay + t * (by - ay), i


def _bearing(dx: float, dy: float) -> float:
    return math.degrees(math.atan2(dx, dy)) % 360.0


def _delta(b0: float, b1: float) -> float:
    """Signed turn from bearing b0 to b1 in (-180, 180]; > 0 = to the right."""
    return (b1 - b0 + 540.0) % 360.0 - 180.0


def _heading(p: dict, a0: float, a1: float) -> float:
    x0, y0, _ = _at(p, a0)
    x1, y1, _ = _at(p, a1)
    return _bearing(x1 - x0, y1 - y0)


def _locate(p: dict, lng: float, lat: float, lo: float, hi: float, expect: Optional[float]) -> Optional[tuple]:
    """(along, offset) of a point on the line within [lo, hi]; the pass nearest
    to `expect` when the line runs past it more than once. None = off the line."""
    x, y = RM._project(p, lat, lng)
    passes, _ = RM._passes(p, x, y, lo, hi, 15.0)
    good = [q for q in passes if q[1] <= NEAR_LINE_M]
    if not good:
        return None
    q = good[0] if expect is None else min(good, key=lambda c: abs(c[0] - expect))
    return q[0], q[1]


# ── manoeuvres from Mapbox steps ────────────────────────────────────────────
_MODS = {"left": "left", "right": "right", "slight left": "slight_left", "slight right": "slight_right",
         "sharp left": "sharp_left", "sharp right": "sharp_right", "uturn": "uturn", "straight": "straight"}


def _kind(step: dict) -> Optional[str]:
    """Our manoeuvre kind for a Mapbox step, or None when the driver needs no
    instruction there (keep going, a bend, depart / arrive of a chunk)."""
    m = step.get("maneuver") or {}
    t = m.get("type") or ""
    mod = _MODS.get(m.get("modifier") or "")
    if t in ("depart", "arrive", "notification", "exit roundabout", "exit rotary", "use lane"):
        return None
    if t in ("roundabout", "rotary"):
        return "roundabout"
    if t in ("fork", "on ramp", "off ramp"):
        if mod in ("left", "slight_left", "sharp_left"):
            return "keep_left"
        if mod in ("right", "slight_right", "sharp_right"):
            return "keep_right"
        return None
    if t == "merge":
        return "merge"
    if t in ("continue", "new name"):
        return mod if mod in ("left", "right", "sharp_left", "sharp_right", "uturn") else None
    # turn, end of road, roundabout turn
    if mod is None or mod == "straight":
        return None
    return mod


def _rec(step: dict, k: str, a: float, lng: float, lat: float) -> dict:
    m = step.get("maneuver") or {}
    r = {"at": round(a, 1), "k": k, "lat": round(lat, 7), "lng": round(lng, 7),
         "bi": int(round(float(m.get("bearing_before") or 0))) % 360,
         "bo": int(round(float(m.get("bearing_after") or 0))) % 360, "src": "mb"}
    if m.get("modifier"):
        r["mod"] = m["modifier"]
    name = (step.get("name") or "").strip()
    if name:
        r["name"] = name[:80]
    ref = (step.get("ref") or "").strip()
    if ref:
        r["ref"] = ref[:20]
    if m.get("exit"):
        try:
            r["exit"] = int(m["exit"])
        except (TypeError, ValueError):
            pass
    ints = step.get("intersections") or []
    lanes = (ints[0].get("lanes") if ints and isinstance(ints[0], dict) else None) or []
    if lanes and len(lanes) <= 8:
        r["lanes"] = [{"i": [str(x) for x in (ln.get("indications") or [])][:3], "v": bool(ln.get("valid"))} for ln in lanes]
    return r


def _from_matching(p: dict, d: dict, start_a: float, lo: float, hi: float) -> Optional[list]:
    """The manoeuvres of one Map Matching answer, placed on the line, keeping
    those in [lo, hi). None when the answer does not follow the line (a quarter
    or more of its manoeuvres are off it)."""
    out = []
    total = off = 0
    expect = start_a
    prev = start_a
    for mt in d.get("matchings") or []:
        for leg in mt.get("legs") or []:
            for st in leg.get("steps") or []:
                k = _kind(st)
                loc = (st.get("maneuver") or {}).get("location") or []
                if k is not None and len(loc) >= 2:
                    total += 1
                    hit = _locate(p, float(loc[0]), float(loc[1]), max(start_a - 50.0, prev - 30.0), expect + 600.0, expect)
                    if hit is None:
                        off += 1
                    else:
                        a = hit[0]
                        prev = max(prev, a)
                        if lo <= a < hi:
                            x, y, _ = _at(p, a)
                            lng, lat = _ll(p, x, y)
                            out.append(_rec(st, k, a, lng, lat))
                expect += float(st.get("distance") or 0.0)
    if total and off * 4 >= total and off >= 2:
        return None
    return out


# ── manoeuvres from the line's own shape ────────────────────────────────────
def _shape_steps(p: dict, lo: float = 0.0, hi: float = INF) -> list:
    """Where the line's heading turns by >= 40 degrees within ~80 m (a corner,
    not a long bend). No road names. Used where Mapbox could not help."""
    cum, xy = p["cum"], p["xy"]
    total = cum[-1]
    cands = []
    for i in range(1, len(xy) - 1):
        a = cum[i]
        if a < lo or a >= hi or a < 15.0 or a > total - 15.0:
            continue
        d = _delta(_heading(p, a - 40.0, a), _heading(p, a, a + 40.0))
        if abs(d) >= 40.0:
            cands.append((a, d))
    picked: list = []
    for a, d in cands:
        if picked and a - picked[-1][0] < 60.0:
            if abs(d) > abs(picked[-1][1]):
                picked[-1] = (a, d)
            continue
        picked.append((a, d))
    out = []
    for a, d in picked:
        side = "right" if d > 0 else "left"
        ad = abs(d)
        k = "uturn" if ad >= 150 else (f"sharp_{side}" if ad >= 120 else (side if ad >= 60 else f"slight_{side}"))
        x, y, _ = _at(p, a)
        lng, lat = _ll(p, x, y)
        out.append({"at": round(a, 1), "k": k, "lat": round(lat, 7), "lng": round(lng, 7),
                    "bi": int(round(_heading(p, a - 40.0, a))) % 360, "bo": int(round(_heading(p, a, a + 40.0))) % 360,
                    "src": "shape"})
    return out


# ── the build ───────────────────────────────────────────────────────────────
def _samples(p: dict) -> list:
    """Trace points for Map Matching: (along, lng, lat) — one every SAMPLE_M
    plus every corner of the line (so the match cannot cut a corner)."""
    cum, xy = p["cum"], p["xy"]
    total = cum[-1]
    along = [0.0]
    last = 0.0
    for i in range(1, len(xy) - 1):
        a = cum[i]
        while a - last > SAMPLE_M * 1.5:
            last += SAMPLE_M
            along.append(last)
        d = _delta(_bearing(xy[i][0] - xy[i - 1][0], xy[i][1] - xy[i - 1][1]),
                   _bearing(xy[i + 1][0] - xy[i][0], xy[i + 1][1] - xy[i][1]))
        if a - last >= SAMPLE_M or (abs(d) >= CORNER_DEG and a - last >= 25.0):
            along.append(a)
            last = a
    while total - last > SAMPLE_M * 1.5:
        last += SAMPLE_M
        along.append(last)
    if total - last > 5.0 or len(along) == 1:
        along.append(total)
    else:
        along[-1] = total
    out = []
    for a in along:
        x, y, _ = _at(p, a)
        lng, lat = _ll(p, x, y)
        out.append((a, lng, lat))
    return out


def _chunks(samples: list) -> list:
    """[(i0, i1, own_lo, own_hi)]: sample ranges of <= CHUNK_PTS points;
    neighbours share OVERLAP_PTS points and each keeps the manoeuvres in its
    own half of the shared stretch."""
    n = len(samples)
    rng = []
    i0 = 0
    while True:
        i1 = min(i0 + CHUNK_PTS, n)
        rng.append((i0, i1))
        if i1 >= n:
            break
        i0 = i1 - OVERLAP_PTS
    out = []
    for k, (i0, i1) in enumerate(rng):
        lo = 0.0 if k == 0 else (samples[i0][0] + samples[rng[k - 1][1] - 1][0]) / 2.0
        hi = INF if k == len(rng) - 1 else (samples[rng[k + 1][0]][0] + samples[i1 - 1][0]) / 2.0
        out.append((i0, i1, lo, hi))
    return out


def _get(url: str, timeout: float = 20.0) -> dict:
    req = urllib.request.Request(url, headers={"User-Agent": UA})
    try:
        with urllib.request.urlopen(req, timeout=timeout) as r:
            return json.loads(r.read().decode("utf-8"))
    except urllib.error.HTTPError as e:
        try:
            return json.loads(e.read().decode("utf-8"))
        except Exception:
            return {"code": f"HTTP {e.code}"}


def _mapbox_match(pts: list, lang: str = "ar") -> dict:
    """One Map Matching request over [(lng, lat)] (budget-counted). `lang`
    picks the language of the road names (Arabic first, English second)."""
    import mapbox_eta
    if not mapbox_eta._count_call():
        raise _Budget()
    q = urllib.parse.urlencode({"access_token": mapbox_eta.token(), "steps": "true", "overview": "false",
                                "tidy": "false", "waypoints": f"0;{len(pts) - 1}", "language": lang,
                                "radiuses": ";".join(["25"] * len(pts))})
    return _get(MATCH_URL + ";".join(f"{c[0]:.6f},{c[1]:.6f}" for c in pts) + "?" + q)


def _range_steps(p: dict, chunk: list, lo: float, hi: float, fn, src: dict, depth: int = 0) -> list:
    """Manoeuvres for one chunk owned over [lo, hi): Mapbox when it matches the
    line, else the chunk split in two, else the line's shape."""
    span = max(0.0, min(hi, p["cum"][-1]) - lo)
    if fn is not None and not src.get("budget"):
        d = None
        try:
            src["calls"] += 1
            d = fn([(c[1], c[2]) for c in chunk], "ar")
        except _Budget:
            src["budget"] = True
        except Exception as exc:
            d = {"code": "error", "message": str(exc)[:120]}
        if d is not None:
            if d.get("code") == "Ok":
                got = _from_matching(p, d, chunk[0][0], lo, hi)
                if got is not None:
                    src["mb_m"] += span
                    _english_names(p, chunk, lo, hi, got, fn, src)
                    return got
                d = {"code": "OffLine"}
            if len(src["errors"]) < 6:
                src["errors"].append(f"{d.get('code')} {str(d.get('message') or '')[:60]}".strip())
            if depth == 0 and len(chunk) >= 8:
                mid = len(chunk) // 2
                cut = (chunk[mid - 2][0] + chunk[mid + 1][0]) / 2.0
                if lo < cut < hi:
                    return (_range_steps(p, chunk[:mid + 2], lo, cut, fn, src, 1)
                            + _range_steps(p, chunk[mid - 2:], cut, hi, fn, src, 1))
    src["shape_m"] += span
    return _shape_steps(p, lo, hi)


def _english_names(p: dict, chunk: list, lo: float, hi: float, got: list, fn, src: dict) -> None:
    """The same chunk again with English road names (name_en) for the English
    screen. Best effort: no answer = the app shows the Arabic name."""
    if not any(s.get("name") for s in got) or src.get("budget"):
        return
    try:
        src["calls"] += 1
        d = fn([(c[1], c[2]) for c in chunk], "en")
    except _Budget:
        src["budget"] = True
        return
    except Exception:
        return
    if d.get("code") != "Ok":
        return
    en = _from_matching(p, d, chunk[0][0], lo, hi) or []
    for s in got:
        if not s.get("name"):
            continue
        best = min((e for e in en if e["k"] == s["k"] and abs(e["at"] - s["at"]) < 30.0),
                   key=lambda e: abs(e["at"] - s["at"]), default=None)
        if best is not None and best.get("name") and best["name"] != s["name"]:
            s["name_en"] = best["name"]


def _dedupe(steps: list) -> list:
    steps.sort(key=lambda s: s["at"])
    out = []
    for s in steps:
        if out and s["k"] == out[-1]["k"] and s["at"] - out[-1]["at"] < 12.0:
            continue
        out.append(s)
    return out


def guidance_steps(p: dict, match_fn=None) -> tuple:
    """(steps, sources) for a prepared line. match_fn(pts) -> Map Matching
    answer; default the real (budget-counted) Mapbox call when a token is set,
    else none (shape only)."""
    fn = match_fn if match_fn is not None else (_mapbox_match if _mapbox_wanted() else None)  # fn(pts, lang)
    samples = _samples(p)
    src: dict = {"calls": 0, "mb_m": 0.0, "shape_m": 0.0, "errors": [], "points": len(samples)}
    steps: list = []
    for i0, i1, lo, hi in _chunks(samples):
        steps.extend(_range_steps(p, samples[i0:i1], lo, hi, fn, src))
    if src["mb_m"] > 0:
        # safety net: a U-turn the line clearly makes that no instruction covers
        for g in _shape_steps(p):
            if g["k"] == "uturn" and not any(abs(s["at"] - g["at"]) < 80.0 for s in steps):
                steps.append(g)
    src["mb_m"] = round(src["mb_m"])
    src["shape_m"] = round(src["shape_m"])
    return _dedupe(steps), src


_RANK = {"ready": 3, "partial": 2, "shape": 1}


def _load_row(route_id: str, cols: str = "*") -> Optional[dict]:
    try:
        rows = _db().table(TABLE).select(cols).eq("route_id", route_id).limit(1).execute().data
        return rows[0] if rows else None
    except Exception:
        return None


def _store(row: dict) -> None:
    db = _db()
    if _load_row(row["route_id"], "route_id"):
        db.table(TABLE).update(row).eq("route_id", row["route_id"]).execute()
    else:
        db.table(TABLE).insert(row).execute()
    _row_cache.pop(row["route_id"], None)


def build(route_id: str, reason: str = "", match_fn=None) -> dict:
    """Build and store one route's guidance. Never raises."""
    t0 = time.time()
    try:
        rr = _db().table("routes").select("id, org_id, geometry").eq("id", route_id).limit(1).execute().data
        if not rr:
            return {"route_id": route_id, "status": "missing"}
        coords = RM.line_coords(rr[0].get("geometry"))
        now = _now()
        base = {"route_id": route_id, "org_id": rr[0]["org_id"], "version": VERSION, "updated_at": now.isoformat()}
        h = line_hash(coords) if coords else None
        p = _plane(coords, h) if coords else None
        if p is None:
            _store({**base, "status": "no_line", "line_hash": None, "length_m": 0, "steps": [],
                    "sources": {"reason": reason}, "attempts": 0, "last_error": None, "built_at": now.isoformat(),
                    "next_refresh_at": (now + timedelta(days=REFRESH_DAYS)).isoformat()})
            return {"route_id": route_id, "status": "no_line"}
        steps, src = guidance_steps(p, match_fn)
        src["reason"] = reason
        src["seconds"] = round(time.time() - t0, 1)
        st = "ready" if src["mb_m"] > 0 and src["shape_m"] < 1 else ("partial" if src["mb_m"] > 0 else "shape")
        wanted = match_fn is not None or _mapbox_wanted()
        old = _load_row(route_id)
        attempts = 0 if (st == "ready" or not wanted) else int((old or {}).get("attempts") or 0) + 1
        if st == "ready":
            nxt = now + timedelta(days=REFRESH_DAYS)
        elif not wanted:
            nxt = now + timedelta(days=1)  # no Mapbox: look again tomorrow (CPU only)
        else:
            nxt = now + timedelta(minutes=RETRY_MIN[min(attempts, len(RETRY_MIN)) - 1])
        if old and old.get("line_hash") == h and int(old.get("version") or 0) == VERSION and \
                _RANK.get(old.get("status"), 0) > _RANK.get(st, 0):
            # a worse rebuild never replaces better guidance for the same line
            _db().table(TABLE).update({"next_refresh_at": nxt.isoformat(), "attempts": attempts,
                                       "last_error": json.dumps(src)[:500], "updated_at": now.isoformat()}
                                      ).eq("route_id", route_id).execute()
            _row_cache.pop(route_id, None)
            return {"route_id": route_id, "status": old.get("status"), "kept_previous": True, "sources": src}
        _store({**base, "status": st, "line_hash": h, "length_m": round(p["cum"][-1], 1), "steps": steps,
                "sources": src, "attempts": attempts, "built_at": now.isoformat(), "next_refresh_at": nxt.isoformat(),
                "last_error": None if st == "ready" else json.dumps(src)[:500]})
        status["builds"] += 1
        status["last_build_at"] = now.isoformat()
        log.info("route guidance %s: %s, %d steps in %.1fs", route_id, st, len(steps), time.time() - t0)
        return {"route_id": route_id, "status": st, "steps": len(steps), "sources": src}
    except Exception as exc:
        status["last_error"] = f"{route_id}: {str(exc)[:200]}"
        log.warning("route guidance %s failed: %s", route_id, str(exc)[:200])
        return {"route_id": route_id, "status": "error", "error": str(exc)[:200]}
    finally:
        with _lock:
            _pending.discard(route_id)


def schedule_build(route_id: Optional[str], reason: str = "") -> bool:
    """Queue a background build (deduplicated). Never blocks, never raises."""
    if not route_id or not enabled() or os.getenv("LIFECYCLE_SWEEP", "1") == "0":
        return False
    with _lock:
        if route_id in _pending:
            return False
        _pending.add(route_id)
    try:
        _executor.submit(build, route_id, reason)
        return True
    except Exception:
        with _lock:
            _pending.discard(route_id)
        return False


def _usable(row: Optional[dict], h: str) -> bool:
    return bool(row) and row.get("line_hash") == h and int(row.get("version") or 0) == VERSION \
        and row.get("status") in _RANK


# ── read side ───────────────────────────────────────────────────────────────
def get_row(route_id: str) -> Optional[dict]:
    hit = _row_cache.get(route_id)
    if hit and time.monotonic() - hit[0] < CACHE_TTL_S:
        return hit[1]
    row = _load_row(route_id, "route_id, status, version, line_hash, length_m, steps, built_at, next_refresh_at")
    if len(_row_cache) > 256:
        _row_cache.clear()
    _row_cache[route_id] = (time.monotonic(), row)
    return row


def place_stops(coords: list, h: str, stops: list) -> list:
    """Every stop on the line (route_match's placement, the tracking's own
    rule): along, offset, the side of the road the pin is on (None when the
    pin sits on the line itself) and the stopping point on the line."""
    usable = [s for s in stops if s.get("id") and s.get("lat") is not None and s.get("lng") is not None]
    key = (h, tuple((s["id"], float(s["lat"]), float(s["lng"])) for s in usable))
    hit = _stops_cache.get(key)
    if hit is not None:
        return hit
    r = RM.prepare(coords, usable)
    out = []
    for s in usable:
        pl = (r.get("stops") or {}).get(s["id"])
        if not pl:
            continue
        a, off = float(pl["along"]), float(pl["offset"])
        x, y, _ = _at(r, a)
        x0, y0, _ = _at(r, a - 15.0)
        x1, y1, _ = _at(r, a + 15.0)
        sx, sy = RM._project(r, float(s["lat"]), float(s["lng"]))
        cross = (x1 - x0) * (sy - y) - (y1 - y0) * (sx - x)
        side = None if off < 4.0 else ("left" if cross > 0 else "right")
        lng, lat = _ll(r, x, y)
        out.append({"id": s["id"], "order": s.get("stop_order"), "at": round(a, 1), "off": round(off, 1),
                    "side": side, "lat": round(lat, 7), "lng": round(lng, 7),
                    "far": bool(pl.get("far")), "order_ok": bool(pl.get("order_ok", True))})
    if len(_stops_cache) > 256:
        _stops_cache.clear()
    _stops_cache[key] = out
    return out


def for_route(route: dict, stops: list) -> dict:
    """The driver app's navigation data for one route (`route`: id, geometry,
    updated_at; `stops`: ordered by stop_order). Never calls Mapbox."""
    rid = route["id"]
    coords = RM.line_coords(route.get("geometry"))
    base = {"route_id": rid, "version": VERSION, "updated_at": route.get("updated_at")}
    h = line_hash_cached(rid, coords) if coords else None
    p = _plane(coords, h) if coords else None
    if p is None:
        return {**base, "status": "no_line", "line_hash": None, "length_m": 0, "line": None, "steps": [], "stops": []}
    row = get_row(rid)
    if _usable(row, h):
        steps, st = row.get("steps") or [], row["status"]
    else:
        steps = _shape_cache.get(h)
        if steps is None:
            steps = _shape_steps(p)
            if len(_shape_cache) > 64:
                _shape_cache.clear()
            _shape_cache[h] = steps
        queued = schedule_build(rid, "requested")
        st = "pending" if (queued or rid in _pending) else "shape"
    return {**base, "status": st, "line_hash": h, "length_m": round(p["cum"][-1], 1),
            "line": [[round(float(c[0]), 6), round(float(c[1]), 6)] for c in coords],
            "steps": steps, "stops": place_stops(coords, h, stops)}


# ── the way back to the line ────────────────────────────────────────────────
class RejoinError(Exception):
    def __init__(self, code: int, detail: str):
        super().__init__(detail)
        self.code = code
        self.detail = detail


def rejoin(route: dict, user_id: str, lat: float, lng: float, heading: Optional[float],
           from_m: Optional[float], to_m: Optional[float], fetch=None) -> dict:
    """A short way from the bus back onto the planned line: to the point on the
    line nearest the bus within [from_m - 100, to_m] (to_m = the next stop, so
    no stop is skipped), moved REJOIN_AHEAD_M forward so the bus joins it going
    the right way. Mapbox Directions (budget-counted), one per driver per 15 s."""
    import mapbox_eta
    if not rejoin_enabled():
        raise RejoinError(404, "off")
    coords = RM.line_coords(route.get("geometry"))
    h = line_hash_cached(route["id"], coords) if coords else None
    p = _plane(coords, h) if coords else None
    if p is None:
        raise RejoinError(404, "no line")
    now = time.monotonic()
    last = _rejoin_last.get(user_id)
    if last is not None and now - last < REJOIN_GAP_S:
        raise RejoinError(429, f"wait {int(REJOIN_GAP_S - (now - last)) + 1}")
    if fetch is None and not mapbox_eta.token():
        raise RejoinError(503, "no directions service")
    total = p["cum"][-1]
    start = max(0.0, (from_m or 0.0) - 100.0)
    stop_at = min(total, to_m if to_m is not None and to_m > start else start + REJOIN_SPAN_M)
    x, y = RM._project(p, lat, lng)
    passes, _ = RM._passes(p, x, y, start, stop_at, 25.0)
    near = min(passes, key=lambda q: q[1])[0] if passes else start
    target = min(stop_at, max(near, from_m or 0.0) + REJOIN_AHEAD_M)
    tx, ty, _ = _at(p, target)
    tlng, tlat = _ll(p, tx, ty)
    tb = _heading(p, target - 15.0, target + 15.0)
    if len(_rejoin_last) > 2000:
        _rejoin_last.clear()
    _rejoin_last[user_id] = now
    if fetch is None:
        if not mapbox_eta._count_call():
            raise RejoinError(503, "directions budget reached")
        bearings = (f"{int(heading) % 360},60" if heading is not None else "") + f";{int(tb) % 360},45"
        q = urllib.parse.urlencode({"access_token": mapbox_eta.token(), "steps": "true", "geometries": "geojson",
                                    "overview": "full", "alternatives": "false", "bearings": bearings})
        d = _get(DIRECTIONS_URL + f"{lng:.6f},{lat:.6f};{tlng:.6f},{tlat:.6f}?{q}", timeout=10.0)
    else:
        d = fetch(lng, lat, tlng, tlat)
    routes = d.get("routes") or []
    if d.get("code") != "Ok" or not routes:
        raise RejoinError(502, f"directions: {d.get('code')}")
    r0 = routes[0]
    steps = []
    acc = 0.0
    for leg in r0.get("legs") or []:
        for st in leg.get("steps") or []:
            k = _kind(st)
            loc = (st.get("maneuver") or {}).get("location") or []
            if k is not None and len(loc) >= 2:
                steps.append(_rec(st, k, acc, float(loc[0]), float(loc[1])))
            acc += float(st.get("distance") or 0.0)
    status["rejoins"] += 1
    return {"route_id": route["id"], "to_m": round(target, 1), "to": [round(tlng, 7), round(tlat, 7)],
            "line": (r0.get("geometry") or {}).get("coordinates") or [], "distance_m": round(float(r0.get("distance") or 0.0)),
            "duration_s": round(float(r0.get("duration") or 0.0)), "steps": steps}


# ── maintenance (background) ────────────────────────────────────────────────
def maintenance_tick(max_builds: int = 2) -> dict:
    """Queue builds for routes with no / outdated / due guidance."""
    out = {"queued": 0}
    if not enabled():
        return out
    try:
        routes = _db().table("routes").select("id, is_active, updated_at").execute().data or []
        rows = {r["route_id"]: r for r in (_db().table(TABLE).select("route_id, line_hash, version, status, next_refresh_at, updated_at")
                                           .execute().data or [])}
        now = _now()

        def _ts(v):
            try:
                return datetime.fromisoformat(str(v).replace("Z", "+00:00"))
            except (TypeError, ValueError):
                return None
        for r in routes:
            if out["queued"] >= max_builds:
                break
            if r.get("is_active") is False:
                continue
            g = rows.get(r["id"])
            if g is not None and int(g.get("version") or 0) == VERSION:
                due = _ts(g.get("next_refresh_at"))
                edited = _ts(r.get("updated_at")) and _ts(g.get("updated_at")) and _ts(r.get("updated_at")) > _ts(g.get("updated_at"))
                if not edited and (due is None or due > now):
                    continue
            rr = _db().table("routes").select("geometry").eq("id", r["id"]).limit(1).execute().data
            coords = RM.line_coords(rr[0].get("geometry")) if rr else None
            if not coords:
                if g is None:
                    schedule_build(r["id"], "maintenance: no line")
                continue
            due = _ts((g or {}).get("next_refresh_at"))
            if not _usable(g, line_hash(coords)) or (due is not None and due <= now):
                if schedule_build(r["id"], "maintenance"):
                    out["queued"] += 1
            elif g is not None:
                # edited, but not its line (a name, a colour): note it so the line
                # is not read again every tick
                _db().table(TABLE).update({"updated_at": now.isoformat()}).eq("route_id", r["id"]).execute()
    except Exception as exc:
        out["error"] = str(exc)[:160]
    status["maintenance_at"] = _now().isoformat()
    return out


_maint_started = False


def start_maintenance(interval_s: int = 600) -> None:
    """Background loop: missing / changed / due guidance gets built (2 per 10
    min; first pass 4 minutes after start, after the speed profiles')."""
    global _maint_started
    if _maint_started or not enabled() or os.getenv("LIFECYCLE_SWEEP", "1") == "0":
        return
    _maint_started = True

    def _loop():
        time.sleep(240)
        while True:
            try:
                maintenance_tick()
            except Exception as exc:
                log.warning("route guidance maintenance: %s", str(exc)[:160])
            time.sleep(interval_s)

    threading.Thread(target=_loop, name="route-guidance-maintenance", daemon=True).start()
