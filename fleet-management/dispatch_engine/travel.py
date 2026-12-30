"""How long a drive takes.

The caller can give a table (DayInput.travel): one row per pair of places, with
minutes, km and, when known, other minutes for some hours of the day. A pair that
is not in the table is estimated from the coordinates. The solver never looks at
where a number came from, so the table can be replaced at any time.
"""

from __future__ import annotations

import math
from typing import Optional

from .model import DayInput, InputError

ROAD, KM_LAT, KM_LNG = 1.35, 111.0, 96.0
SLOW, NORMAL, NIGHT = 36.0, 46.0, 58.0
EDGES = (0, 360, 450, 630, 870, 1170, 1380)         # where the estimate changes speed


def speed(minute: float) -> float:
    m = minute % 1440
    if 450 <= m < 630 or 870 <= m < 1170:
        return SLOW
    return NORMAL if 360 <= m < 1380 else NIGHT


class Travel:
    def __init__(self, day: DayInput):
        self.factor = day.settings.drive_factor
        self.points: dict = {}
        self.table: dict = {}
        self.estimated: set = set()                 # pairs that were not in the table
        self.has_table = bool(day.travel)
        for p in (*day.sites, *day.zones):
            if p.lat is not None:
                self.points[p.id] = (p.lat, p.lng)
        for d in day.drivers:
            if d.home:
                self.points[f"home:{d.id}"] = (d.home.lat, d.home.lng)
            for i, w in enumerate(d.windows):
                if w.running and w.running.lat is not None:
                    self.points[f"now:{d.id}:{i}"] = (w.running.lat, w.running.lng)
        for t in day.travel:
            self.table[(t.from_, t.to)] = t
        self._edges: dict = {}
        self._km: dict = {}

    def km(self, a: str, b: str) -> float:
        k = self._km.get((a, b))
        if k is None:
            row = self.table.get((a, b))
            if a == b:
                k = 0.0
            elif row is not None and row.km is not None:
                k = row.km
            elif a in self.points and b in self.points:
                (y1, x1), (y2, x2) = self.points[a], self.points[b]
                k = ROAD * math.hypot((y2 - y1) * KM_LAT, (x2 - x1) * KM_LNG)
            elif row is not None:
                k = row.minutes * NORMAL / 60.0
            else:
                missing = a if a not in self.points else b
                raise InputError([{"where": "travel", "message": f"no drive time from '{a}' to '{b}', and '{missing}' has no coordinates"}])
            self._km[(a, b)] = k
        return k

    def minutes(self, a: str, b: str, at: float) -> float:
        """The drive when setting off at minute `at`."""
        if a == b:
            return 0.0
        row = self.table.get((a, b))
        if row is None:
            self.estimated.add((a, b))
            return self.km(a, b) / speed(at) * 60.0 * self.factor
        m = at % 1440
        for f, t, v in row.by_time:
            if f <= m < t:
                return v * self.factor
        return row.minutes * self.factor

    def edges(self, a: str, b: str) -> tuple:
        """The minutes of the day at which this drive changes."""
        row = self.table.get((a, b))
        if row is None:
            return EDGES
        e = self._edges.get((a, b))
        if e is None:
            e = self._edges[(a, b)] = tuple(sorted({0.0, *(x for f, t, _v in row.by_time for x in (f, t % 1440))}))
        return e

    def worst(self, a: str, b: str, t0: float, t1: float) -> float:
        """The longest this drive can take when setting off anywhere between t0 and t1."""
        return max(self.minutes(a, b, t) for t in moments(self.edges(a, b), t0, t1))


def moments(edges: tuple, t0: float, t1: float) -> list:
    """t0, and every change of speed after it up to t1."""
    out = [t0]
    for d in range(math.floor(t0 / 1440), math.floor(t1 / 1440) + 1):
        out += [d * 1440 + e for e in edges if t0 < d * 1440 + e <= t1]
    return out


def route(tr: Travel, site: str, zones: tuple, direction: str) -> tuple:
    """The places of a trip in driving order: the farthest zone first on the way in, last on the way out."""
    far = sorted(zones, key=lambda z: (-tr.km(z, site), z))
    return (*far, site) if direction == "in" else (site, *reversed(far))


def along(tr: Travel, places: tuple, at: float) -> float:
    return sum(tr.minutes(a, b, at) for a, b in zip(places, places[1:]))


def trip_times(tr: Travel, st, t) -> tuple:
    """(places, duration, earliest start, latest start) of a trip.

    A drive depends on when it starts, and for an arrival the start depends on the
    drive. The duration used is the shortest one that is still true for every start
    in the window it gives, so a trip never takes longer than planned because it
    was started at another moment of its window."""
    places = route(tr, t.site, t.zones, t.direction)
    dwell = (st.board_min if t.direction == "in" else st.drop_min) * min(t.riders, st.board_max_riders)

    def window(dur: float) -> tuple:
        if t.earliest_start is not None:
            return t.earliest_start, t.latest_start
        if t.direction == "out":
            return t.shift_min, t.shift_min + st.leave_after_max
        last = t.shift_min - st.arrive_before_min - dur
        return last - st.arrive_early_max, last
    if t.duration_min is not None:
        return places, float(t.duration_min), *window(float(t.duration_min))
    edges = tuple(sorted({e for a, b in zip(places, places[1:]) for e in tr.edges(a, b)})) or (0,)
    options = sorted({along(tr, places, e) for e in edges})
    for m in options:
        a, b = window(m + dwell)
        if max(along(tr, places, x) for x in moments(edges, a, b)) <= m + 1e-9:
            break
    return places, m + dwell, a, b


def known(tr: Travel, place: Optional[str]) -> bool:
    return bool(place) and (place in tr.points or any(place in k for k in tr.table))
