"""DEMO DRIVE — a believable bus drive along a stored route (pure, no I/O).

Used only by the demo simulator (demo_phone.py / demo_runner.py). It answers one
question: "if a real bus drove this route now, what would the phone's GPS say
every 5 seconds?" It knows NOTHING about events, visits or trips: those come out
of the real engine when the virtual phone uploads these fixes.

The drive
  * follows the route's own line; the speed wanted at each metre is the road's
    real limit in force (route_speed_profiles + the org's caps) times the
    driver's pace, lowered by bends, traffic waves and red lights;
  * accelerates ~0.9 m/s2 and brakes ~1.1 m/s2, so it slows BEFORE a bend, a
    stop or a lower limit like a bus with standing passengers;
  * at a stop it opens the doors and waits for the timetable, like the driver
    app asks;
  * GPS: correlated drift of a few metres, 4-12 m accuracy, rare bad fixes,
    jitter while parked.

Incidents change only what really happens on the road or to the phone:
  road   speeding (mild / serious / cap), detour, jam, breakdown, skipped stop,
         leaving a stop before its time
  phone  no network, app closed, location switched off, battery dying

A plan is plain JSON, so a run survives a server restart.
"""

from __future__ import annotations

import bisect
import math
import random
from typing import Optional

import speed_limits as SL

FIX_S = 5                # the driver app takes a fix every 5 s
GRID_M = 10.0
ACC = 0.9                # m/s2
DEC = 1.1
MIN_DWELL_S = 22
MAX_PLAN_S = 110 * 60
PATH_JOIN_M = 60.0

SCENARIOS = {
    # code: (incidents, minutes late at the start)
    "normal": ([], 0),
    "late_start": ([], 13),
    "speeding_mild": (["speed_mild"], 0),
    "speeding_serious": (["speed_serious"], 0),
    "speeding_cap": (["speed_cap"], 0),
    "detour": (["detour"], 0),
    "network_gap": (["offline"], 0),
    "app_closed": (["killed"], 0),
    "location_off": (["loc_off"], 0),
    "location_off_long": (["loc_off_long"], 0),
    "early_departure": (["early"], 0),
    "missed_stop": (["skip"], 0),
    "running_late": (["jam"], 0),
    "breakdown": (["breakdown"], 0),
    "mixed_day": (["offline", "speed_mild", "jam_small", "skip"], 4),
    "no_show": ([], None),      # the driver never starts the trip
}


class Path:
    """What the bus really drives: the route line, or the line with a detour
    spliced in. Keeps, for every driven metre, the route metre it stands for."""

    def __init__(self, coords: list, splice: Optional[dict] = None):
        line = SL.Line(coords)
        self.route = line
        if splice:
            a, b, via = splice["a"], splice["b"], splice["coords"]
            head, tail = line.slice(0, a), line.slice(b, line.length)
            pts = head + [list(c) for c in via] + tail
            clean = [pts[0]]
            for p in pts[1:]:
                if abs(p[0] - clean[-1][0]) > 1e-7 or abs(p[1] - clean[-1][1]) > 1e-7:
                    clean.append(p)
            self.line = SL.Line(clean)
            self.a, self.b = a, self.line.length - (line.length - b)
            self.back = b
        else:
            self.line, self.a, self.b, self.back = line, None, None, None

    def detour_at(self, s: float) -> bool:
        return self.a is not None and self.a <= s <= self.b

    def route_ch(self, s: float) -> Optional[float]:
        if self.a is None or s < self.a:
            return s
        if s > self.b:
            return self.back + (s - self.b)
        return None

    def from_route(self, ch: float) -> Optional[float]:
        if self.a is None or ch <= self.a:
            return ch
        if ch >= self.back:
            return self.b + (ch - self.back)
        return None


def place_stops(coords: list, stops: list) -> list:
    """Chainage of every stop on the line, in order (a line may pass twice)."""
    line = SL.Line(coords)
    out, lo = [], 0.0
    n = len(stops)
    for k, s in enumerate(stops):
        cands = []
        for r in (60.0, 200.0, 600.0):
            cands = [c for c in line.candidates(float(s["lat"]), float(s["lng"]), r) if c[1] >= lo - 5.0]
            if cands:
                break
        if k == 0:
            ch = min(cands, key=lambda c: c[1])[1] if cands else 0.0
        elif k == n - 1:
            ch = max(cands, key=lambda c: c[1])[1] if cands else line.length
        else:
            ch = min(cands, key=lambda c: (c[0] > 60.0, c[1]))[1] if cands else lo
        lo = ch
        out.append(ch)
    return out


def _limits(path: Path, eff: list, cap: float) -> list:
    """Limit (km/h) in force on every 10 m of the driven path."""
    starts = [s["a"] for s in eff or []]
    out = []
    n = int(path.line.length // GRID_M) + 2
    for i in range(n):
        ch = path.route_ch(i * GRID_M)
        kmh = None
        if ch is not None and eff:
            seg = SL.at(eff, starts, ch)
            kmh = seg.get("kmh") if seg else None
        if ch is None:
            kmh = 50.0
        out.append(min(float(kmh or 60.0), cap))
    return out


def _bend_caps(line: SL.Line) -> list:
    """Comfortable speed (m/s) through the line's bends, on the 10 m grid."""
    n = int(line.length // GRID_M) + 2
    out = [99.0] * n
    for i in range(n):
        s = i * GRID_M
        b0 = line.point_at(max(0.0, s - 18.0))[2]
        b1 = line.point_at(min(line.length, s + 18.0))[2]
        turn = math.radians(SL.angle_diff(b0, b1))
        if turn > 0.12:
            radius = max(9.0, 36.0 / turn)
            out[i] = max(3.2, math.sqrt(1.5 * radius))
    return out


def drive(coords: list, stops: list, eff: list, *, seed: int, start_rel: float = 0.0, incidents: Optional[list] = None,
          meta: Optional[dict] = None, cap_kmh: float = 80.0, pace: Optional[float] = None, tail_s: float = 420.0,
          timetable: bool = True) -> dict:
    """One drive. Seconds are relative to the timetable start (the first stop's
    departure time); `start_rel` = when the driver pressed Start (usually a few
    minutes before, so negative).

    stops: [{id, name, lat, lng, at (s after the start, or None), dwell_s}]
    meta:  {detour: {a, b, coords}, fast: [a, b]} — route facts (demo_settings)
    Returns {fixes: [[t, lat, lng, speed, heading, accuracy, speed_acc]], phone:
    [{kind, from, to}], visits (what the drive intended), end_s, length_s}."""
    rnd = random.Random(seed)
    inc = list(incidents or [])
    meta = meta or {}
    splice = meta.get("detour") if "detour" in inc else None
    path = Path(coords, splice)
    line = path.line
    route_ch = place_stops(coords, stops)
    stop_s = [path.from_route(c) for c in route_ch]
    limits = _limits(path, eff, cap_kmh)
    bends = _bend_caps(line)
    pace = pace or rnd.uniform(0.86, 0.95)
    n = len(limits)

    # ── what each stop does ──
    skip = set()
    early = set()
    mid = [k for k in range(1, len(stops) - 1) if stop_s[k] is not None]
    for k in range(1, len(stops) - 1):
        if stop_s[k] is None:
            skip.add(k)          # the detour goes round this stop
    if "skip" in inc and mid:
        skip.add(mid[len(mid) // 2])
    if "early" in inc:
        cand = [k for k in mid if k not in skip and stops[k].get("at") is not None]
        early.update(cand[: max(1, len(cand) - 1)][:2])
        early.add(0)

    # ── speeding stretch ──
    over = {}
    want = {"speed_mild": (13.0, 17.0), "speed_serious": (25.0, 31.0), "speed_cap": None}
    for code, band in want.items():
        if code not in inc:
            continue
        a, b = _fast_stretch(path, limits, stop_s, meta.get("fast"), 1500.0 if code == "speed_mild" else 2600.0)
        for i in range(int(a // GRID_M), min(n, int(b // GRID_M) + 1)):
            target = 115.0 if band is None else limits[i] + (band[0] + band[1]) / 2.0
            over[i] = target / 3.6

    # ── jams and breakdown ──
    free = [s for s in stop_s if s is not None]
    jam = None
    if "jam" in inc or "jam_small" in inc:
        jam_s = rnd.uniform(1010, 1110) if "jam" in inc else rnd.uniform(300, 380)
        a = _middle_gap(free, line.length, 0.34 if "jam" in inc else 0.6)
        jam = {"a": a, "b": a + (950.0 if "jam" in inc else 420.0), "left": jam_s}
    stand = None
    if "breakdown" in inc:
        stand = {"s": _middle_gap(free, line.length, 0.5) + 250.0, "left": rnd.uniform(720, 800), "t0": None}

    # ── red lights: short, never beside a stop ──
    lights = []
    for i in range(3, n - 3):
        s = i * GRID_M
        if bends[i] < 7.0 and (not lights or s - lights[-1][0] > 700) and all(abs(s - x) > 220 for x in free) \
                and not path.detour_at(s) and rnd.random() < 0.35:
            lights.append([s - 25.0, rnd.uniform(8, 38)])
    if jam:
        lights = [x for x in lights if not (jam["a"] - 200 <= x[0] <= jam["b"] + 200)]

    # ── wanted speed on the grid ──
    vmax = []
    for i in range(n):
        v = over.get(i)
        if v is None:
            v = limits[i] / 3.6 * pace
            v = min(v, bends[i])
        else:
            v = min(v, max(bends[i], 24.0)) if bends[i] > 12 else bends[i]
        if k_pass := next((k for k in skip if stop_s[k] is not None and abs(i * GRID_M - stop_s[k]) < 120), None):
            v = min(v, 10.0) if k_pass else v
        if jam and jam["a"] <= i * GRID_M <= jam["b"]:
            v = min(v, (jam["b"] - jam["a"]) / jam["left"])
        vmax.append(max(1.2 if jam else 2.5, v) if not (jam and jam["a"] <= i * GRID_M <= jam["b"]) else max(0.6, v))

    halts = []                    # (s, kind, index)
    for k, s in enumerate(stop_s):
        if s is not None and k not in skip:
            halts.append((min(s, line.length), "stop", k))
    for i, (s, _w) in enumerate(lights):
        halts.append((s, "light", i))
    if stand:
        halts.append((stand["s"], "stand", 0))
    halts.sort()

    # ── run it, 1 s at a time ──
    t = float(start_rel)
    s = max(0.0, min(stop_s[0] or 0.0, line.length))
    v = 0.0
    fixes, visits = [], []
    hi = 0
    wait_until = None
    wave = 1.0
    drift = [rnd.gauss(0, 2.5), rnd.gauss(0, 2.5)]
    lane = rnd.uniform(1.0, 3.5)
    bad_until = -1e9
    finished_at = None
    next_fix = t
    end_t = None
    jam_pulse = 0.0
    while t - start_rel < MAX_PLAN_S:
        # position now -> a fix every 5 s
        if t >= next_fix - 1e-6:
            fixes.append(_fix(line, s, v, t, drift, lane, rnd, t < bad_until))
            if t >= bad_until and rnd.random() < 0.004:
                bad_until = t + rnd.uniform(5, 20)
            drift[0] = drift[0] * 0.93 + rnd.gauss(0, 1.1 if v > 1 else 0.45)
            drift[1] = drift[1] * 0.93 + rnd.gauss(0, 1.1 if v > 1 else 0.45)
            next_fix += FIX_S
        if end_t is not None and t >= end_t:
            break
        # at a halt?
        if hi < len(halts) and s >= halts[hi][0] - 1.5 and v < 1.6:
            _s, kind, k = halts[hi]
            v = 0.0
            if wait_until is None:
                if kind == "light":
                    wait_until = t + lights[k][1]
                elif kind == "stand":
                    wait_until = t + stand["left"]
                else:
                    visits.append({"k": k, "id": stops[k].get("id"), "name": stops[k].get("name"), "arrive": round(t)})
                    if k == len(stops) - 1:
                        finished_at = t
                        end_t = t + tail_s
                        wait_until = float("inf")
                    else:
                        riders = rnd.uniform(MIN_DWELL_S, 55)
                        leave = t + riders
                        at = stops[k].get("at")
                        if at is not None and timetable:
                            planned = float(at) + (0.0 if k == 0 else float(stops[k].get("dwell_s") or 0))
                            if k in early:
                                leave = max(t + 18.0, min(leave, planned - rnd.uniform(140, 220))) if k == 0 else t + rnd.uniform(16, 24)
                            else:
                                leave = max(leave, planned + rnd.uniform(4, 22))
                        wait_until = leave
            if t < wait_until:
                t += 1.0
                continue
            if kind == "stop":
                visits[-1]["leave"] = round(t)
            wait_until = None
            hi += 1
        # traffic wave (slow, smooth)
        wave += (rnd.uniform(0.82, 1.03) - wave) * 0.02 + rnd.gauss(0, 0.006)
        wave = max(0.72, min(1.04, wave))
        i = min(n - 1, int(s // GRID_M))
        fast = i in over
        target = vmax[i] * (1.0 if fast else wave) + (rnd.gauss(0, 0.25) if fast else 0.0)
        if jam and jam["a"] <= s <= jam["b"]:
            jam_pulse = jam_pulse * 0.97 + rnd.gauss(0, 0.12)
            target = max(0.45, target + jam_pulse)
        # brake for what is ahead
        look = v * v / (2 * DEC) + 40.0
        j = i + 1
        while j < n and j * GRID_M - s <= look:
            d = max(0.0, j * GRID_M - s)
            target = min(target, math.sqrt(vmax[j] ** 2 * (1.0 if j in over else wave ** 2) + 2 * DEC * d))
            j += 1
        if hi < len(halts):
            d = halts[hi][0] - s
            target = min(target, math.sqrt(max(0.0, 2 * DEC * max(0.0, d - 0.5))) + (0.35 if d > 1.0 else 0.0))
        acc = ACC * (1.15 if fast else 1.0) * (1.0 if v < 14 else 0.75)
        v = min(target, v + acc) if target >= v else max(target, v - 1.6)
        v = max(0.0, v)
        s = min(line.length, s + v)
        t += 1.0
    end_s = finished_at if finished_at is not None else t
    return {"fixes": fixes, "visits": visits, "end_s": round(end_s), "length_s": round(end_s - start_rel), "start_rel": start_rel,
            "phone": _phone_windows(inc, rnd, visits, end_s, start_rel), "incidents": inc, "seed": seed}


def _fix(line, s, v, t, drift, lane, rnd, bad) -> list:
    lng, lat, brg = line.point_at(s)
    k = 1.0 if v > 1.0 else 0.6
    dx, dy = drift[0] * k, drift[1] * k
    right = math.radians(brg + 90.0)
    dx += lane * math.sin(right)
    dy += lane * math.cos(right)
    acc = rnd.uniform(4.0, 11.5)
    if bad:
        acc = rnd.uniform(28, 55)
        dx += rnd.gauss(0, 11)
        dy += rnd.gauss(0, 11)
    speed = max(0.0, v + rnd.gauss(0, 0.18)) if v > 0.4 else max(0.0, rnd.gauss(0.0, 0.12))
    head = (brg + rnd.gauss(0, 2.5)) % 360.0 if v > 1.0 else brg
    return [round(t, 1), round(lat + dy / line.ky, 7), round(lng + dx / line.kx, 7), round(speed, 2), round(head, 1),
            round(acc, 1), round(rnd.uniform(0.2, 0.9) if not bad else rnd.uniform(1.0, 2.2), 2)]


def _middle_gap(stops_s: list, length: float, where: float) -> float:
    """A place between two stops, near `where` of the way, 300 m clear of both."""
    best = None
    for a, b in zip(stops_s, stops_s[1:]):
        if b - a < 1300:
            continue
        s = a + 320.0
        d = abs((a + b) / 2 / max(1.0, length) - where)
        if best is None or d < best[0]:
            best = (d, s)
    return best[1] if best else length * where


def _fast_stretch(path: Path, limits: list, stop_s: list, hint: Optional[list], want_m: float) -> tuple:
    """Where speeding is believable: the fastest long stretch without a stop."""
    if hint:
        a, b = path.from_route(hint[0]), path.from_route(hint[1])
        if a is not None and b is not None and b - a > 600:
            return a, min(b, a + want_m)
    marks = [0.0] + [s for s in stop_s if s is not None] + [path.line.length]

    def best_window(min_kmh: float, want_m: float):
        best = None
        for a, b in zip(marks, marks[1:]):
            a, b = a + 250.0, b - 300.0
            if b - a < 700:
                continue
            seg = limits[int(a // GRID_M): int(b // GRID_M)]
            w = max(1, int(min(want_m, b - a) // GRID_M))
            for i in range(0, max(1, len(seg) - w), 10):
                part = seg[i:i + w]
                if not part or min(part) < min_kmh:
                    continue
                score = sum(part) / len(part) + min(w * GRID_M, want_m) / 500.0
                if best is None or score > best[0]:
                    best = (score, a + i * GRID_M, a + i * GRID_M + w * GRID_M)
        return best
    # a road at 70 km/h or more all along, shorter if it must be; any road only if there is none
    best = (best_window(70.0, want_m) or best_window(70.0, want_m * 0.7) or best_window(70.0, max(900.0, want_m * 0.45))
            or best_window(0.0, want_m))
    return (best[1], best[2]) if best else (path.line.length * 0.4, path.line.length * 0.5)


def has_fast_road(coords: list, stops: list, eff: list, cap_kmh: float = 80.0) -> bool:
    """A stretch of at least 900 m between two stops where the road allows
    70 km/h or more all along: only there is serious speeding believable."""
    path = Path(coords)
    limits = _limits(path, eff, cap_kmh)
    stop_s = [path.from_route(c) for c in place_stops(coords, stops)]
    a, b = _fast_stretch(path, limits, stop_s, None, 900.0)
    part = limits[int(a // GRID_M): int(b // GRID_M)]
    return bool(part) and min(part) >= 70.0


def _phone_windows(inc: list, rnd, visits: list, end_s: float, start_rel: float) -> list:
    """When the phone is in trouble (seconds on the plan's clock)."""
    depart = next((v.get("leave") for v in visits if v.get("leave") is not None), 0) or 0
    run = max(600.0, end_s - depart)
    out = []
    if "offline" in inc:
        a = depart + run * rnd.uniform(0.24, 0.3)
        out.append({"kind": "offline", "from": round(a), "to": round(a + rnd.uniform(430, 500))})
    if "killed" in inc:
        a = depart + run * rnd.uniform(0.25, 0.32)
        out.append({"kind": "killed", "from": round(a), "to": round(a + rnd.uniform(450, 520)), "cause": "user_closed"})
    if "loc_off" in inc:
        a = depart + run * rnd.uniform(0.28, 0.34)
        out.append({"kind": "loc_off", "from": round(a), "to": round(a + rnd.uniform(370, 420))})
    if "loc_off_long" in inc:
        a = depart + 150
        out.append({"kind": "loc_off", "from": round(a), "to": round(min(a + 1330, end_s - 60))})
    return out
