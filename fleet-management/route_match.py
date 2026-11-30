"""ROUTE MATCHING — WHERE ON THE ROUTE is the bus? ONE rule, shared.

Mirrored 1:1 by the driver app (shared/dart/lib/route_match.dart, vendored into
RouteMind-app/lib/tracking_core/) and checked against the same golden vectors
(tests/make_vectors.py: sections `route_prepare` and `pipeline_route`).

    route = prepare(coords, stops, far_m)   # once per route: line + stop places
    flags = update(route, rm, lat, lng, dt, speed)   # per accepted fix (mutates rm)

prepare() projects the route line (routes.geometry, [[lng, lat], ...]) onto a
local metric plane, measures the distance ALONG it, and puts every stop on the
line. A road the route uses twice (out and back, a figure of eight, the same
corridor served twice) has several candidate "passes" next to a stop; the stop
goes on the first pass at or after the previous stop, so stop order decides,
never the nearest pass. A pin far from the line keeps working (it is placed on
the line) but is flagged for the admin ("the stop pin is 174 m from the route").

update() follows the bus along the line. It only searches a window around the
last known position (behind by ~150 m, ahead by the distance the bus could have
driven since the last fix), so a section driven twice can never snap to the
wrong pass. Out of the window -> off the route; three consistent fixes on
another part of the line -> rejoined there (a detour, a GPS gap). Heading is
judged from real movement (>= 20 m at >= 2 m/s), never from a standing bus's
noise: along the line (fwd), against it (back) or across it (cross: a flyover or
a crossing road). Backward travel >= 80 m on the line = wrong way.

Pure functions over JSON-serialisable dicts. No School / University branching.
Floating point: only + - * / sqrt cos, written the same way in Dart.
"""

from __future__ import annotations

import math
from typing import Optional

K = 111_320.0          # metres per degree of latitude (same as stop_progress)
MAX_OFFSET_M = 100.0   # farther than this from the line = not on the route
BACK_M = 150.0         # search window behind the last position
AHEAD_M = 250.0        # search window ahead (+ MAX_MPS x dt)
BACK_MPS = 15.0
MAX_MPS = 45.0
MAX_DT_S = 900.0
PASS_TOL_M = 15.0      # passes within best + tol are "equally near"
REACQUIRE_FIXES = 3
LEFT_FIXES = 3
HEAD_MIN_M = 40.0
HEAD_MIN_M_SPEEDLESS = 80.0  # no device speed: standing noise alone can look like 8 m/s
HEAD_MIN_MPS = 2.0
WRONG_WAY_M = 80.0
MIN_LENGTH_M = 200.0
POOR_STOP_M = 300.0    # a stop farther than this from the line = the line does not go there

INF = float("inf")


def _sqrt(v: float) -> float:
    return math.sqrt(v)


def _rad(deg: float) -> float:
    return deg * (math.pi / 180.0)


def line_coords(geometry) -> Optional[list]:
    """[[lng, lat], ...] from a routes.geometry value (LineString, or a Feature
    wrapping one). None when there is no usable line."""
    g = geometry
    if isinstance(g, dict) and g.get("type") == "Feature":
        g = g.get("geometry")
    if isinstance(g, dict) and g.get("type") == "LineString":
        coords = g.get("coordinates") or []
        return coords if len(coords) >= 2 else None
    return None


def _project(route: dict, lat: float, lng: float) -> tuple:
    return ((lng - route["lng0"]) * route["kx"], (lat - route["lat0"]) * K)


def _proj_seg(route: dict, i: int, x: float, y: float) -> tuple:
    """(along, offset, t) of the closest point to (x, y) on segment i."""
    ax, ay = route["xy"][i]
    bx, by = route["xy"][i + 1]
    dx, dy = bx - ax, by - ay
    l2 = dx * dx + dy * dy
    t = 0.0
    if l2 > 0:
        t = ((x - ax) * dx + (y - ay) * dy) / l2
        t = 0.0 if t < 0 else (1.0 if t > 1 else t)
    cx, cy = ax + t * dx, ay + t * dy
    ex, ey = x - cx, y - cy
    c0, c1 = route["cum"][i], route["cum"][i + 1]
    return c0 + t * (c1 - c0), _sqrt(ex * ex + ey * ey), t


def _passes(route: dict, x: float, y: float, lo: float, hi: float, tol: float) -> tuple:
    """Candidate positions of (x, y) on the line within along [lo, hi]: one per
    PASS (a run of consecutive segments nearly as close as the best one), each
    the closest point of its run. Returns (passes [(along, off, seg)], best_off)."""
    cum = route["cum"]
    n = len(cum) - 1
    proj = []
    best = INF
    for i in range(n):
        if cum[i + 1] < lo or cum[i] > hi:
            proj.append(None)
            continue
        a, o, _ = _proj_seg(route, i, x, y)
        proj.append((a, o))
        if o < best:
            best = o
    out = []
    cur = None
    lim = best + tol
    for i in range(n):
        pr = proj[i]
        if pr is None or pr[1] > lim:
            if cur is not None:
                out.append(cur)
                cur = None
            continue
        if cur is None or pr[1] < cur[1]:
            cur = (pr[0], pr[1], i)
    if cur is not None:
        out.append(cur)
    return out, best


def prepare(coords, stops: list, far_m: float = 60.0) -> dict:
    """Prepare a route line for matching. `coords` = [[lng, lat], ...] (or None),
    `stops` ordered by stop_order, each {id, lat, lng, ...}. Returns a
    JSON-serialisable dict; route["ok"] says whether it is good enough to use."""
    pts = []
    for c in coords or []:
        if not isinstance(c, (list, tuple)) or len(c) < 2:
            continue
        try:
            lng, lat = float(c[0]), float(c[1])
        except (TypeError, ValueError):
            continue
        if lat != lat or lng != lng:
            continue
        if pts and pts[-1][0] == lat and pts[-1][1] == lng:
            continue
        pts.append([lat, lng])
    if len(pts) < 2:
        return {"ok": False, "quality": "missing", "issues": [{"code": "no_line"}], "stops": {}, "length_m": 0.0}
    lat0, lng0 = pts[0]
    route = {"lat0": lat0, "lng0": lng0, "kx": K * math.cos(_rad(lat0)), "xy": [], "cum": [0.0]}
    for lat, lng in pts:
        route["xy"].append(list(_project(route, lat, lng)))
    for i in range(1, len(pts)):
        dx = route["xy"][i][0] - route["xy"][i - 1][0]
        dy = route["xy"][i][1] - route["xy"][i - 1][1]
        route["cum"].append(route["cum"][-1] + _sqrt(dx * dx + dy * dy))
    total = route["cum"][-1]
    route["length_m"] = total
    issues = []
    placed = {}
    prev = -INF
    for s in stops:
        if s.get("lat") is None or s.get("lng") is None:
            continue
        x, y = _project(route, float(s["lat"]), float(s["lng"]))
        passes, best = _passes(route, x, y, -INF, INF, 25.0 + 0.25 * _best_off(route, x, y))
        pick = None
        for p in passes:
            if p[0] >= prev - 20.0:
                pick = p
                break
        order_ok = pick is not None
        if pick is None:
            pick = min(passes, key=lambda q: q[1]) if passes else (0.0, best, 0)
            issues.append({"code": "stop_order", "stop_id": s["id"]})
        far = pick[1] > far_m
        placed[s["id"]] = {"along": pick[0], "offset": pick[1], "far": far, "order_ok": order_ok}
        if far:
            issues.append({"code": "stop_far", "stop_id": s["id"], "offset_m": round(pick[1], 1)})
        if pick[1] > POOR_STOP_M:
            issues.append({"code": "stop_off_line", "stop_id": s["id"], "offset_m": round(pick[1], 1)})
        prev = pick[0] if order_ok else prev
    route["stops"] = placed
    quality = "good"
    if any(i["code"] == "stop_far" for i in issues):
        quality = "fair"
    if total < MIN_LENGTH_M:
        issues.append({"code": "too_short", "length_m": round(total, 1)})
        quality = "poor"
    if any(i["code"] in ("stop_order", "stop_off_line") for i in issues):
        quality = "poor"
    route["quality"] = quality
    route["issues"] = issues
    route["ok"] = quality in ("good", "fair")
    return route


def _best_off(route: dict, x: float, y: float) -> float:
    best = INF
    for i in range(len(route["cum"]) - 1):
        o = _proj_seg(route, i, x, y)[1]
        if o < best:
            best = o
    return best


def placement(route: Optional[dict], stop_id) -> Optional[dict]:
    if not route or not route.get("ok"):
        return None
    return route["stops"].get(stop_id)


def new_state() -> dict:
    return {"a": None, "off": None, "on": False, "seg": 0, "pa": None, "poff": None, "pon": False,
            "lx": None, "ly": None, "la": None, "mx": None, "my": None, "head": None, "hc": None, "hc_n": 0, "hlast": None, "moved": False, "back_m": 0.0, "ww": False,
            "out_n": 0, "left": False, "cand": None, "cand_n": 0, "prog": None, "jump": False}


def _closest_pass(passes: list, a: float) -> tuple:
    best = None
    for p in passes:
        g = p[0] - a
        g = -g if g < 0 else g
        if best is None or g < best[0]:
            best = (g, p)
    return best[1]


def update(route: dict, rm: dict, lat: float, lng: float, dt: Optional[float], speed: Optional[float]) -> dict:
    """Advance the matcher by one accepted fix. Mutates `rm`; returns flags:
    {"left": offset_m} when the bus is confirmed off the route, {"rejoined":
    jump_m} when it is back, {"ww_start": back_m} / {"ww_end": True} for wrong way."""
    flags: dict = {}
    x, y = _project(route, lat, lng)
    rm["pa"], rm["poff"], rm["pon"] = rm.get("a"), rm.get("off"), bool(rm.get("on"))
    rm["jump"] = False
    rm["moved"] = False
    a = rm.get("a")
    d = 0.0 if dt is None else (dt if dt < MAX_DT_S else MAX_DT_S)
    if a is None:
        passes, best = _passes(route, x, y, -INF, INF, PASS_TOL_M)
        if passes and best <= MAX_OFFSET_M:
            p = passes[0]
            rm["a"], rm["off"], rm["seg"], rm["on"] = p[0], p[1], p[2], True
        else:
            rm["on"], rm["off"] = False, best
    else:
        passes, best = _passes(route, x, y, a - BACK_M - BACK_MPS * d, a + AHEAD_M + MAX_MPS * d, PASS_TOL_M)
        if passes and best <= MAX_OFFSET_M:
            p = _closest_pass(passes, a)
            rm["a"], rm["off"], rm["seg"], rm["on"] = p[0], p[1], p[2], True
            rm["cand"], rm["cand_n"] = None, 0
        else:
            gp, gbest = _passes(route, x, y, -INF, INF, PASS_TOL_M)
            if gp and gbest <= MAX_OFFSET_M:
                p = _closest_pass(gp, a)
                c = rm.get("cand")
                gap = 0.0 if c is None else (p[0] - c if p[0] >= c else c - p[0])
                rm["cand_n"] = rm.get("cand_n", 0) + 1 if c is not None and gap <= AHEAD_M + MAX_MPS * d else 1
                rm["cand"] = p[0]
                # One clear place on the line (no other pass nearby) is taken at
                # once; a section the route drives twice needs 3 agreeing fixes.
                if rm["cand_n"] >= REACQUIRE_FIXES or (len(gp) == 1 and gbest <= MAX_OFFSET_M / 2):
                    flags["rejoined"] = p[0] - a
                    rm["a"], rm["off"], rm["seg"], rm["on"], rm["jump"] = p[0], p[1], p[2], True, True
                    rm["cand"], rm["cand_n"] = None, 0
                    rm["prog"] = p[0]
                else:
                    rm["on"], rm["off"] = False, gbest
            else:
                rm["on"], rm["off"] = False, gbest
                rm["cand"], rm["cand_n"] = None, 0
    _heading(route, rm, x, y, d, speed, flags)
    if rm["on"]:
        rm["out_n"] = 0
        if rm.get("left"):
            rm["left"] = False
            flags.setdefault("rejoined", 0.0)
        prog = rm.get("prog")
        rm["prog"] = rm["a"] if prog is None or rm["ww"] or rm["a"] > prog else prog
    else:
        rm["out_n"] = rm.get("out_n", 0) + 1
        if rm["out_n"] >= LEFT_FIXES and not rm.get("left"):
            rm["left"] = True
            flags["left"] = rm["off"]
    return flags


def _heading(route: dict, rm: dict, x: float, y: float, dt: float, speed: Optional[float], flags: dict) -> None:
    """Direction of travel relative to the line. The movement vector comes from
    real movement only (>= HEAD_MIN_M at >= HEAD_MIN_MPS since the anchor), so a
    standing bus's GPS noise never flips it; it is kept while off the line, so a
    bus that comes onto the line across a flyover is known to be crossing it."""
    on = rm["on"]
    if rm.get("lx") is None:
        rm["lx"], rm["ly"], rm["la"] = x, y, (rm["a"] if on else None)
        return
    ex, ey = x - rm["lx"], y - rm["ly"]
    disp = _sqrt(ex * ex + ey * ey)
    moved = False
    if disp >= (HEAD_MIN_M if speed is not None else HEAD_MIN_M_SPEEDLESS):
        v = speed
        if v is None:
            v = disp / dt if dt > 0 else 0.0
        if v >= HEAD_MIN_MPS:
            rm["mx"], rm["my"] = ex / disp, ey / disp
            moved = True
    la = rm.get("la")
    rm["moved"] = moved
    if moved:
        rm["lx"], rm["ly"], rm["la"] = x, y, (rm["a"] if on else None)
    if not on or rm.get("mx") is None or not (moved or rm["jump"] or not rm["pon"]):
        return
    i = rm["seg"]
    ax, ay = route["xy"][i]
    bx, by = route["xy"][i + 1]
    sx, sy = bx - ax, by - ay
    sl = _sqrt(sx * sx + sy * sy)
    if sl <= 0:
        return
    cos = (rm["mx"] * sx + rm["my"] * sy) / sl
    cand = "fwd" if cos >= 0.5 else ("back" if cos <= -0.5 else "cross")
    if moved:
        rm["hlast"] = cand
    if cand == "back" and moved and la is not None and rm["a"] < la:
        rm["back_m"] = rm.get("back_m", 0.0) + (la - rm["a"])
    # A new heading needs two agreeing readings in a row (one noisy fix never
    # flips it); coming onto the line takes the approach direction at once.
    if rm["jump"] or not rm["pon"] or cand == rm.get("head"):
        rm["head"], rm["hc"], rm["hc_n"] = cand, None, 0
    elif cand == rm.get("hc"):
        rm["hc_n"] = rm.get("hc_n", 0) + 1
        if rm["hc_n"] >= 2:
            rm["head"], rm["hc"], rm["hc_n"] = cand, None, 0
    else:
        rm["hc"], rm["hc_n"] = cand, 1
    if rm["head"] == "fwd":
        rm["back_m"] = 0.0
        if rm["ww"]:
            rm["ww"] = False
            flags["ww_end"] = True
    elif rm["head"] == "back" and not rm["ww"] and rm["back_m"] >= WRONG_WAY_M:
        rm["ww"] = True
        flags["ww_start"] = rm["back_m"]


def stop_far_text(offset_m: float) -> dict:
    """Plain admin text for a stop pin far from the route line (EN + AR)."""
    m = int(round(offset_m))
    return {"en": f"The stop pin is {m} m from the route line.",
            "ar": f"موقع المحطة بعيد عن المسار بمقدار {m} مترًا."}
