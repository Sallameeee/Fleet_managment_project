"""The day as numbers: who may do which trip, what lies between two trips, and what
a duty costs. Everything that builds or changes a plan (solver, replan,
candidates, external buses) asks this one place. The checker does not: it works
everything out again on its own.

A `slot` is one duty that can be filled: a driver in one of his windows.
A `chain` is a list of trip numbers in driving order.
"""

from __future__ import annotations

import math
from dataclasses import dataclass, field
from typing import Optional

from .model import IN, OUT, DayInput, Driver, Trip, Window
from .travel import Travel, known, trip_times

EPS = 1e-6
NEAR_KM = 10.0                        # areas this far apart are neighbours, twice as far they are hardly
FAR_KM = 20.0                         # empty kilometres between two trips from which they are not near each other at all
RUSH_H = 4.0                          # a busy hour is busy beside the hours around it: a full morning counts, whatever the evening is like
NOON = 720
MORNING = (420, 660)                  # the arrivals of 7 to 11
DAWN = 60                             # a day driver whose first arrival is at 8 may take home those who finish at 7: he is there with the first group before they leave
UNKNOWN_HOME_KM = 10.0                # a neutral distance: an unknown home neither helps nor hurts


def up(x: float) -> int:
    return math.ceil(x - EPS)


def down(x: float) -> int:
    return math.floor(x + EPS)


@dataclass
class Slot:
    i: int
    driver: Driver
    w: int                            # which of his windows
    window: Window
    bus: Optional[str]
    ready: float = -math.inf          # he cannot start before this
    worked: float = 0.0               # already on duty for this long at `ready` (running duties)
    place: Optional[str] = None       # where he is at `ready`
    home: Optional[str] = None
    shut: list = field(default_factory=list)     # [(from, to, "away" | "bus_out" | "bus_shared")] when he or the bus cannot drive
    before: list = field(default_factory=list)   # [(slot, gap, same_driver)] that must be over first
    after: list = field(default_factory=list)

    @property
    def running(self) -> bool:
        return self.window.running is not None


@dataclass
class Run:
    """One duty with its times worked out."""
    starts: list
    first: float                      # when the duty begins (for a running one: when he is free)
    end: int
    wait: int
    drive: int                        # empty minutes, turnarounds included
    length: float


class Board:
    def __init__(self, day: DayInput, travel: Optional[Travel] = None, pins: Optional[dict] = None, anyone: bool = False):
        """pins: trip id -> start, for trips whose time has been announced and should not move.
        anyone: a vehicle from outside, which needs no bus of the company."""
        self.anyone = anyone
        self.day, self.st = day, day.settings
        self.tr = tr = travel or Travel(day)
        pins = pins or {}
        st = self.st
        zone = {z.id: z for z in day.zones}
        self.driver = {d.id: d for d in day.drivers}
        self.bus = {b.id: b for b in day.buses}
        lock = {k.trip: k for k in day.locks}
        self.reserved = [t.id for t in day.trips if any(zone[z].reserved for z in t.zones)]
        gone = set(self.reserved)
        self.outside = [t.id for t in day.trips if t.id not in gone and t.id in lock and lock[t.id].driver is None and not lock[t.id].open]
        gone |= set(self.outside)
        self.trips = [t for t in day.trips if t.id not in gone]
        self.at = {t.id: i for i, t in enumerate(self.trips)}
        self.lock = {self.at[k]: v for k, v in lock.items() if k in self.at and not v.open}
        self.waiting = {self.at[k] for k, v in lock.items() if k in self.at and v.open}      # a person left them without a driver
        n = self.n = len(self.trips)

        self.places, self.dur, self.e, self.l = [], [], [], []
        self.window = []                             # what the rules allow, before a pin or a lock
        for i, t in enumerate(self.trips):
            places, dur, a, b = trip_times(tr, st, t)
            self.window.append((min(up(a), down(b)), down(b)))
            k = self.lock.get(i)
            if k and k.start_min is not None:
                a = b = k.start_min
            elif t.id in pins:
                a = b = pins[t.id]
            lo, hi = up(a), down(b)
            self.places.append(places)
            self.dur.append(dur)
            self.e.append(min(lo, hi))
            self.l.append(hi)
        self.o = [p[0] for p in self.places]
        self.d = [p[-1] for p in self.places]
        self.busy = [up(x) for x in self.dur]
        self.trip_km = [sum(tr.km(a, b) for a, b in zip(p, p[1:])) for p in self.places]
        self.small = [t.riders <= st.car_max_riders for t in self.trips]
        self.car_top = max(st.car_max_riders, st.car_driver_max_riders)
        hour: dict = {}                              # one person cannot take two groups of the same shift hour
        for i, t in enumerate(self.trips):
            hour.setdefault((t.site, t.direction, t.shift_min), []).append(i)
        self.twin = [0] * n
        for ids in hour.values():
            for i in ids:
                self.twin[i] = sum(1 << j for j in ids if j != i and not (i in self.lock and j in self.lock))    # a person gave him both: it is said, not undone
        self.points = [2 if any(zone[z].far for z in t.zones) else 1 for t in self.trips]
        self.load = [p if t.worth >= 1 else 0 for p, t in zip(self.points, self.trips)]     # what it is in a driver's day: last night's late departures are not in the number he usually has, so they cost him no later trip

        self.never = {(a.driver, a.zone) for a in day.areas if a.set == "never"}
        self.starts = sorted(set(self.o))
        self.T, self.K, self.D = [[]] * n, [], [[]] * n      # from trip to trip: whole minutes, empty km, empty minutes
        for i in range(n):
            km = {p: tr.km(self.d[i], p) for p in self.starts}
            self.K.append([km[p] for p in self.o])
            self.allow(i, self.e[i], self.l[i])

        # the empty kilometres between two trips, and what it costs that they follow each other so closely. The company's drivers do go
        # from one shift hour to the next, mostly when the second trip starts where the first one ends, but every second hour is their normal day.
        w = st.weights
        self.step = [[w.empty_km * k for k in row] for row in self.K]
        if w.hour_apart and not anyone:
            for i, a in enumerate(self.trips):
                for j, t in enumerate(self.trips):
                    if i != j and abs(t.shift_min - a.shift_min) <= 60 and not (a.direction == IN and t.worth < 1 and a.shift_min - t.shift_min == DAWN):
                        self.step[i][j] += w.hour_apart * (0.25 if t.shift_min == a.shift_min else 0.5 + 0.5 * min(1.0, self.K[i][j] / FAR_KM))

        self.link()
        self._slots()
        self._yesterday()
        self._worth()

    def allow(self, i: int, e: int, l: int) -> None:
        """Trip i may start from e to l. The roads after it are taken at their slowest within that time."""
        self.e[i], self.l[i] = e, l
        a, b = e + self.dur[i], l + self.dur[i]
        go = {p: self.tr.worst(self.d[i], p, a, b) for p in self.starts}
        need = {p: up(self.dur[i] + x + self.st.turnaround_min + self.st.margin_min) for p, x in go.items()}
        self.T[i], self.D[i] = [need[p] for p in self.o], [go[p] for p in self.o]

    def link(self) -> None:
        """Which trip can come after which, as bit masks, for a quick "does it fit here"."""
        n = self.n
        self.can_follow, self.can_precede = [0] * n, [0] * n
        for i in range(n):
            e, row, l, bit, m, twin = self.e[i], self.T[i], self.l, 1 << i, 0, self.twin[i]
            for j in range(n):
                if e + row[j] <= l[j] and i != j and not twin >> j & 1:
                    m |= 1 << j
                    self.can_precede[j] |= bit
            self.can_follow[i] = m

    # ── who may do what ─────────────────────────────────────────────────────
    def _slots(self) -> None:
        st, day = self.st, self.day
        self.slots: list = []
        self.no_duty: dict = {}                      # driver -> why he gets nothing
        for d in day.drivers:
            bus = self.bus.get(d.bus) if d.bus else None
            if d.absent:
                self.no_duty[d.id] = "absent"
            elif bus is None and not d.car_only and not self.anyone:
                self.no_duty[d.id] = "no_bus"
            elif bus is not None and any(a is None and b is None for a, b in bus.out):
                self.no_duty[d.id] = "bus_out"
            elif any(a is None and b is None for a, b in d.away):
                self.no_duty[d.id] = "absent"
            elif not d.windows:
                self.no_duty[d.id] = "no_hours"
            else:
                for w, win in enumerate(d.windows):
                    s = Slot(len(self.slots), d, w, win, d.bus, home=f"home:{d.id}" if d.home or known(self.tr, f"home:{d.id}") else None)
                    s.shut = sorted((-10**6 if a is None else a, 10**6 if z is None else z, why)
                                    for why, spans in (("away", d.away), ("bus_out", bus.out if bus else ())) for a, z in spans)
                    if win.running:
                        r = win.running
                        s.ready, s.worked = r.free_from, r.worked_min
                        s.place = r.place or (f"now:{d.id}:{w}" if r.lat is not None else None)
                    elif d.last_duty_end is not None:
                        s.ready = d.last_duty_end + st.rest_min
                    self.slots.append(s)
        self.slots_of: dict = {}
        by_bus: dict = {}
        for s in self.slots:
            self.slots_of.setdefault(s.driver.id, []).append(s)
            if s.bus:
                by_bus.setdefault(s.bus, []).append(s)
        for ss in self.slots_of.values():
            for i, a in enumerate(ss):
                for b in ss[i + 1:]:
                    a.after.append((b.i, st.rest_min, True))
                    b.before.append((a.i, st.rest_min, True))
        self.shared = {}
        for bid, ss in by_bus.items():
            if len({s.driver.id for s in ss}) > 1:
                ss.sort(key=lambda s: (s.window.from_shift[0], s.window.to_shift[1], s.driver.id))
                self.shared[bid] = ss
                for i, a in enumerate(ss):
                    for b in ss[i + 1:]:
                        if a.driver.id != b.driver.id:
                            a.after.append((b.i, st.handover_min, False))
                            b.before.append((a.i, st.handover_min, False))
        self.why_not: list = [[self._refuse(s, i) for i in range(self.n)] for s in self.slots]
        for i, k in self.lock.items():
            mine = self.slots_of.get(k.driver, [])
            if mine:                                 # a person decided: his hours and his seats do not stand in the way, and the check says so
                sh = self.trips[i].shift_min
                best = min(mine, key=lambda s: (self.why_not[s.i][i] is not None,
                                                max(s.window.from_shift[0] - sh, sh - s.window.to_shift[1], 0), s.i))
                for s in self.slots:
                    self.why_not[s.i][i] = None if s is best else "locked"
                shut = self._shut(best, i)
                if shut:
                    self.why_not[best.i][i] = shut
            else:
                for s in self.slots:
                    self.why_not[s.i][i] = "locked"
        for i in self.waiting:
            for s in self.slots:
                self.why_not[s.i][i] = "locked"
        self.may = [[w is None for w in row] for row in self.why_not]
        self.sk, self.ek, self.sd = [], [], []       # start km, end km, first possible start
        for s in self.slots:
            first, last, reach = [], [], []
            for i in range(self.n):
                if s.running:
                    first.append(self.tr.km(s.place, self.o[i]) if s.place else 0.0)
                    go = self.tr.minutes(s.place, self.o[i], s.ready) + st.margin_min if s.place and s.place != self.o[i] else 0.0
                    reach.append(up(s.ready + go))
                else:
                    first.append(self.tr.km(s.home, self.o[i]) if s.home else UNKNOWN_HOME_KM)
                    reach.append(up(s.ready) if s.ready > -math.inf else -10**6)
                last.append(0.0 if s.window.goes_on else self.tr.km(self.d[i], s.home) if s.home else UNKNOWN_HOME_KM)
            self.sk.append(first)
            self.ek.append(last)
            self.sd.append(reach)

    def close(self, s: Slot, a: float, z: float, why: str) -> None:
        """This slot cannot drive between a and z."""
        s.shut = sorted([*s.shut, (a, z, why)])
        for i in range(self.n):
            if self.may[s.i][i] and self.e[i] + self.busy[i] > a and self.l[i] < z:
                self.may[s.i][i], self.why_not[s.i][i] = False, why

    def _shut(self, s: Slot, i: int) -> Optional[str]:
        return next((why for a, z, why in s.shut if self.e[i] + self.busy[i] > a and self.l[i] < z), None)

    def _refuse(self, s: Slot, i: int) -> Optional[str]:
        t, st, w = self.trips[i], self.st, s.window
        if s.driver.only_given:
            return "only_given"
        if s.driver.car_only and t.riders > self.car_top:
            return "needs_bus"
        if any((s.driver.id, z) in self.never for z in t.zones):
            return "not_his_area"
        bus = self.bus.get(s.bus) if s.bus else None
        if bus and bus.seats is not None and t.riders > bus.seats:
            return "seats"
        if t.shift_min < w.from_shift[0] - (DAWN if self.early_home(s, t) else 0):
            return "before_hours"
        if t.shift_min > self.last_shift(w, t.direction, wide=True):
            return "after_hours"
        return self._shut(s, i)

    def last_shift(self, w: Window, direction: str, wide: bool) -> float:
        end = w.to_shift[1] if wide else w.to_shift[0]
        return end + (0 if w.end_exact or direction != IN else self.st.arrival_after_end_min)

    def edge_hours(self, s: Slot, i: int) -> bool:
        """The company wrote "8 or 9" and this trip needs the 8."""
        t, w = self.trips[i], s.window
        return t.shift_min < w.from_shift[1] - (DAWN if self.early_home(s, t) else 0) or t.shift_min > self.last_shift(w, t.direction, wide=False)

    @staticmethod
    def early_home(s: Slot, t: Trip) -> bool:
        """A departure left over from the night before, for somebody whose day begins now. His first hour is the one of his first arrival, and the departure one
        hour before it is his too."""
        return t.worth < 1 and t.direction == OUT and t.shift_min < NOON and not s.running

    def _worth(self) -> None:
        """What leaving each trip open costs. The number of outside vehicles is decided by the hour with the most open trips,
        so a trip there is worth a little more than one in a quiet hour. So is an arrival of the morning, whose people wait to begin their work."""
        w = self.st.weights
        each = [t.worth * (w.morning_arrival if t.direction == IN and MORNING[0] <= t.shift_min <= MORNING[1] else 1.0) for t in self.trips]
        self.worth = [w.uncovered_trip * x * (w.far_trip if p > 1 else 1.0) for x, p in zip(each, self.points)]
        if not w.busiest_hour or not self.n:
            return
        at = [((self.e[i] + self.l[i]) / 2, (self.e[i] + self.l[i]) / 2 + self.dur[i]) for i in range(self.n)]
        duty = [(s.window.from_shift[0] - 60, s.window.to_shift[1] + 60) for s in self.slots]

        def crowd(m: float) -> int:
            return sum(a <= m < b for a, b in at) - sum(a <= m <= b for a, b in duty)
        mid = [(a + b) / 2 for a, b in at]
        load = [crowd(m) for m in mid]
        for i in range(self.n):
            top = max(x for x, m in zip(load, mid) if abs(m - mid[i]) <= RUSH_H * 60)
            if top > 0:
                self.worth[i] += w.busiest_hour * each[i] * max(0.0, 2 * load[i] / top - 1)

    def _yesterday(self) -> None:
        w = self.st.weights
        was: dict = {}
        for p in self.day.yesterday:
            was.setdefault((p.site, p.direction, frozenset(p.zones), p.shift_min), set()).add(p.driver)
        here = {s.driver.id for s in self.slots}
        self.was = [was.get((t.site, t.direction, frozenset(t.zones), t.shift_min), set()) & here for t in self.trips]
        self._areas()
        # another driver than yesterday, and an area that is not his, are often one and the same thing: the larger of the two counts, not both
        self.strange = [[0.0 if s.driver.id in self.was[i] else max(w.unfamiliar_area * self.miss[s.driver.id][i], w.changed_from_yesterday if self.was[i] else 0.0)
                         for i in range(self.n)] for s in self.slots]
        self.usual = {u.driver: u for u in self.day.usual}
        self.begin = [[self._late(s, i) for i in range(self.n)] for s in self.slots]
        self.extra = [[self.strange[s.i][i] + self._unusual(s, i) + (w.outside_preferred_hours if self.edge_hours(s, i) else 0.0)
                       + (w.car_large_trip if s.driver.car_only and not self.small[i] else 0.0)
                       for i in range(self.n)] for s in self.slots]

    def _unusual(self, s: Slot, i: int) -> float:
        """A day driver's trip before the hour he usually starts at, or after the one he usually ends at. A night driver's hours say it already.
        A trip left over from the night before (`worth` below 1) is his when it ends one hour before his first arrival, and less so the further it is from that."""
        w, u, t = self.st.weights, self.usual.get(s.driver.id), self.trips[i].shift_min
        if u is None or self.trips[i].other:
            return 0.0
        mine = 0.0
        if u.morning and self.trips[i].direction == IN and t <= NOON:
            mine = w.morning_hour * u.sure_first * (1 - 2 * next((x for h, x in u.morning if h == t), 0.0))
        if s.running or s.window.goes_on:
            return mine
        if self.early_home(s, self.trips[i]):
            if t >= u.first_min + DAWN:                       # between two of his arrivals: he is at the site anyway
                return 0.0
            off = abs(t - (u.first_min - DAWN)) / 60
            return u.sure_first * (w.unusual_hour * off - w.early_home * max(0.0, 1 - off))
        return mine + w.unusual_hour * max(0.0, u.sure_first * (u.first_min - t), u.sure_last * (t - u.last_min)) / 60

    def _late(self, s: Slot, i: int) -> float:
        """His day begins with this trip, later than it usually does. Up to two hours count: on a day with little work nobody is held back by it."""
        u = self.usual.get(s.driver.id)
        if u is None or s.window.goes_on or self.trips[i].other:
            return 0.0
        return self.st.weights.late_start * u.sure_first * min(120.0, max(0.0, self.trips[i].shift_min - u.first_min)) / 60

    def _areas(self) -> None:
        """How strange each trip is to each driver, 0 to 1: how far its zone is from the ones he drives in, times how clear his habit is.
        Somebody who always drives in one area counts fully, somebody who drives everywhere hardly, somebody we know nothing about not at all."""
        of: dict = {}
        for a in self.day.areas:
            of.setdefault(a.driver, []).append(a)
        self.been = {(a.driver, a.zone): a for a in self.day.areas}
        zones = {z.id for z in self.day.zones}
        near: dict = {}

        def close(a: str, b: str) -> float:
            if (a, b) not in near:
                near[a, b] = 1.0 if a == b else math.exp(-self.tr.km(a, b) / NEAR_KM)
            return near[a, b]
        self.miss = {}
        for d in {s.driver.id for s in self.slots}:
            mine = of.get(d, [])
            own = [a.zone for a in mine if a.set == "own"]
            share = {a.zone: a.share * (0.2 if own else 1.0) for a in mine if a.set != "never" and a.share}
            for z in own:
                share[z] = share.get(z, 0.0) + 0.8 / len(own)
            times = sum(a.trips for a in mine)
            clear = sum(x * x for x in share.values()) ** 0.5 * (1.0 if own else times / (times + 3.0))
            share = {z: x for z, x in share.items() if z in zones}       # a zone that no trip of this day needs has no place here
            if not share:
                self.miss[d] = [0.0] * self.n
                continue
            fit = {z: sum(x * close(z, y) for y, x in share.items()) for z in {*share, *(z for t in self.trips for z in t.zones)}}
            top = max(fit[z] for z in share)
            self.miss[d] = [clear * (1.0 - min(1.0, max(fit[z] for z in t.zones) / top)) for t in self.trips]

    # ── the times of one duty ───────────────────────────────────────────────
    def run(self, s: Slot, chain: list, floor: float = -math.inf) -> Optional[Run]:
        """Start times for a chain, or None when it cannot be driven. The duty is made as short as
        possible, then every trip leaves as early as it can, which leaves the most room for a delay."""
        if not chain:
            return None
        e, l, T, reach, seen = self.e, self.l, self.T, self.sd[s.i], 0
        for c in chain:
            if self.twin[c] & seen:
                return None
            seen |= 1 << c

        def drive(t: float) -> Optional[list]:
            starts, last = [], None
            if not s.shut:                            # almost always, and by far the most often used lines of the whole search
                for c in chain:
                    if last is not None:
                        t += T[last][c]
                    if t < e[c]:
                        t = e[c]
                    if t > l[c]:
                        return None
                    starts.append(t)
                    last = c
                return starts
            for c in chain:
                t = max(e[c], t if last is None else t + T[last][c])
                for a, z, _why in s.shut:
                    if t < z and t + self.busy[c] > a:
                        t = up(z)
                if t > l[c]:
                    return None
                starts.append(t)
                last = c
            return starts
        starts = drive(max(reach[chain[0]], up(floor) if floor > -math.inf else -10**6))
        if starts is None:
            return None
        end = starts[-1] + self.busy[chain[-1]]
        first = s.ready
        if not s.running:
            back = starts[-1]                         # the latest first start that still ends at the same time
            for a, b in zip(reversed(chain[:-1]), reversed(chain[1:])):
                back = min(l[a], back - T[a][b])
            if back > starts[0]:
                later = drive(back)
                if later and later[-1] == starts[-1]:
                    starts = later
            first = starts[0]
        length = end - first + s.worked
        if self.st.hard_length_min is not None and length > self.st.hard_length_min + EPS:
            return None
        moving = sum(T[a][b] for a, b in zip(chain, chain[1:])) + self.busy[chain[-1]]
        if s.running:
            moving += reach[chain[0]] - up(s.ready)
        return Run(starts, first, end, int(max(0, end - up(first) - moving)), int(moving - sum(self.busy[c] for c in chain)), length)

    def price(self, s: Slot, chain: list, r: Run) -> float:
        """What a duty costs, without the sharing of work (that is about a driver, not a duty)."""
        w, step = self.st.weights, self.step
        between = sum(step[a][b] for a, b in zip(chain, chain[1:]))
        home = self.ek[s.i][chain[-1]]
        if s.running:
            between += w.empty_km * self.sk[s.i][chain[0]]
        else:
            home += self.sk[s.i][chain[0]]
        x = self.extra[s.i]
        return (between + self.begin[s.i][chain[0]] + w.home_km * home + w.waiting_min * r.wait + w.over_soft_min * max(0.0, r.length - self.st.soft_length_min)
                + sum(x[c] for c in chain))

    def places_for(self, chain: list, i: int) -> list:
        """Where trip i can go in a chain, looking only at its two neighbours."""
        e, l, T, m = self.e, self.l, self.T, 0
        for c in chain:
            m |= 1 << c
        before, after = self.can_precede[i] & m, self.can_follow[i] & m
        if before | after != m:
            return []
        if not before & after:
            return [before.bit_count()]
        out = []
        for p in range(len(chain) + 1):
            if (p == 0 or e[chain[p - 1]] + T[chain[p - 1]][i] <= l[i]) and (p == len(chain) or e[i] + T[i][chain[p]] <= l[chain[p]]):
                out.append(p)
        return out

    def order(self, ids: list) -> list:
        return sorted(ids, key=lambda i: (self.e[i] + self.l[i], self.e[i], i))


class Plan:
    """Chains for every slot, with what each costs. The limits between duties (rest, a shared bus) are kept."""

    def __init__(self, b: Board, chains: Optional[list] = None, share: Optional[dict] = None):
        self.b = b
        self.chain = [[] for _ in b.slots]
        self.runs: list = [None] * len(b.slots)
        self.cost = [0.0] * len(b.slots)
        self.share = share or {}                      # driver -> fair number of trips
        self.pts = {d: 0.0 for d in b.slots_of}
        self.where = [None] * b.n
        for s in b.slots:
            if chains and chains[s.i]:
                self.put(s.i, chains[s.i])

    def gap(self, k: int, gap: float, same: bool, last: int, end: float, first: int) -> float:
        """The earliest start a later duty may have after this one: rest, or the bus handed over and driven there."""
        if same:
            return end + gap
        b = self.b
        return end + gap + b.tr.worst(b.d[last], b.o[first], end, end + gap + 60)

    def floor(self, s: Slot, first: int) -> float:
        """The earliest start that the duties before this one leave it."""
        lo = -math.inf
        for o, gap, same in s.before:
            r = self.runs[o]
            if r:
                lo = max(lo, self.gap(o, gap, same, self.chain[o][-1], r.end, first))
        return lo

    def attempt(self, k: int, chain: list) -> Optional[tuple]:
        """(cost, run) of giving this chain to slot k, or None."""
        if not chain:
            return 0.0, None
        s = self.b.slots[k]
        r = self.b.run(s, chain, self.floor(s, chain[0]) if s.before else -math.inf)
        if r is None:
            return None
        for o, gap, same in s.after:
            x = self.runs[o]
            if x and x.starts[0] < self.gap(k, gap, same, chain[-1], r.end, self.chain[o][0]) - EPS:
                return None
        return self.b.price(s, chain, r), r

    def put(self, k: int, chain: list) -> bool:
        got = self.attempt(k, chain)
        if got is None:
            return False
        d = self.b.slots[k].driver.id
        for i in self.chain[k]:
            self.where[i] = None
            self.pts[d] -= self.b.load[i]
        for i in chain:
            self.where[i] = k
            self.pts[d] += self.b.load[i]
        self.chain[k], (self.cost[k], self.runs[k]) = list(chain), got
        return True

    def unfair(self, d: str, extra: float = 0.0) -> float:
        """Every further trip above the fair number weighs more than the one before it, and much more above the number he usually has."""
        w, n, u = self.b.st.weights, self.pts[d] + extra, self.b.usual.get(d)
        x = n - self.share.get(d, math.inf)
        cost = w.unfair_trip * x * (x + 1) / 2 if x > 0 else 0.0
        x = n - u.points if u else 0.0
        return cost + w.unusual_trip * u.sure_points * x * (x + 1) / 2 if x > 0 else cost

    def best_place(self, k: int, i: int) -> Optional[tuple]:
        """(added cost, new chain) of the cheapest way to add trip i to slot k."""
        if not self.b.may[k][i]:
            return None
        c, best = self.chain[k], None
        for p in self.b.places_for(c, i):
            new = c[:p] + [i] + c[p:]
            got = self.attempt(k, new)
            if got and (best is None or got[0] < best[0] - EPS):
                best = (got[0], new)
        if best is None:
            return None
        d = self.b.slots[k].driver.id
        return best[0] - self.cost[k] + self.unfair(d, self.b.load[i]) - self.unfair(d), best[1]

    def open(self) -> list:
        return [i for i in range(self.b.n) if self.where[i] is None]

    def total(self) -> float:
        return sum(self.cost) + sum(self.unfair(d) for d in self.pts) + sum(self.b.worth[i] for i in self.open())

    def copy(self) -> "Plan":
        p = Plan.__new__(Plan)
        p.b, p.share = self.b, self.share
        p.chain, p.runs, p.cost = [list(c) for c in self.chain], list(self.runs), list(self.cost)
        p.pts, p.where = dict(self.pts), list(self.where)
        return p
