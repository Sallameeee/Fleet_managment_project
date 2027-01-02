"""What goes into the engine, as plain typed structures, and the checks on it.

Every time is in minutes from 00:00 of the plan day: 540 is 9 in the morning,
1500 is 1 in the morning after, a negative number is the evening before.

`DayInput.from_json(obj)` reads a plain dict and rejects anything it cannot
understand with an InputError that lists every mistake and where it is. Nothing
is guessed. `to_json()` gives the same dict back.
"""

from __future__ import annotations

from dataclasses import asdict, dataclass, field, fields
from typing import Any, Optional

IN, OUT = "in", "out"


class InputError(ValueError):
    """The input cannot be planned. `errors` = [{"where", "message"}, …]."""

    def __init__(self, errors: list):
        self.errors = [e if isinstance(e, dict) else {"where": "", "message": str(e)} for e in errors]
        super().__init__("; ".join(f"{e['where']}: {e['message']}" if e["where"] else e["message"] for e in self.errors[:12])
                         + (f"; and {len(self.errors) - 12} more" if len(self.errors) > 12 else ""))


# ── the structures ──────────────────────────────────────────────────────────
@dataclass(frozen=True)
class Site:
    id: str
    name: str = ""
    lat: Optional[float] = None
    lng: Optional[float] = None


@dataclass(frozen=True)
class Zone:
    id: str
    name: str = ""
    lat: Optional[float] = None
    lng: Optional[float] = None
    far: bool = False                 # counts as two trips when work is shared
    reserved: bool = False            # belongs to one person outside this plan


@dataclass(frozen=True)
class Bus:
    id: str
    name: str = ""
    seats: Optional[int] = None       # None = the general limit
    out: tuple = ()                   # ((from, to), …) when it cannot be used; (None, None) = all day
    note: str = ""


@dataclass(frozen=True)
class Home:
    """Where the bus stays overnight."""
    lat: float
    lng: float
    name: str = ""


@dataclass(frozen=True)
class Running:
    """A duty that began before this plan."""
    free_from: float                  # when he can start his next trip, at `place`
    worked_min: float                 # how long he has been on duty at that moment
    place: Optional[str] = None       # a site or zone id …
    lat: Optional[float] = None       # … or a point; neither = not known
    lng: Optional[float] = None


@dataclass(frozen=True)
class Window:
    """One stretch of availability, in SHIFT hours (see the README of this package).

    A pair is "8 or 9": from_shift (480, 540) allows 8 and prefers 9."""
    from_shift: tuple
    to_shift: tuple
    end_exact: bool = False           # True: an arrival one hour after the end is not allowed either
    running: Optional[Running] = None
    goes_on: bool = False             # the duty continues after this plan ends (a night driver's evening)


@dataclass(frozen=True)
class Driver:
    id: str
    name: str = ""
    bus: Optional[str] = None
    car_only: bool = False
    home: Optional[Home] = None
    absent: bool = False
    away: tuple = ()                  # ((from, to), …) when he cannot drive; None = no limit on that side
    windows: tuple = ()
    last_duty_end: Optional[float] = None   # when his previous duty ended, if it is not one of the windows
    only_given: bool = False          # his hours are not known: he drives what a person gives him and nothing else


@dataclass(frozen=True)
class Trip:
    id: str
    site: str
    direction: str                    # "in" = to the site, "out" = from the site
    zones: tuple                      # one, or several that ride together
    shift_min: float                  # when the shift starts (in) or ends (out)
    riders: int
    duration_min: Optional[float] = None    # None = drive + time for the riders
    earliest_start: Optional[float] = None  # None = from the shift hour and the settings
    latest_start: Optional[float] = None
    name: str = ""
    other: bool = False               # work that is not part of this plan: it keeps its driver busy and is counted nowhere
    worth: float = 1.0                # how much it matters that one of our drivers has it, beside an ordinary trip


@dataclass(frozen=True)
class Lock:
    """What must stay. driver None = given to someone outside this plan, or with `open` to nobody for now."""
    trip: str
    driver: Optional[str] = None
    start_min: Optional[float] = None
    open: bool = False                # a person wants it to wait: nobody gets it, and it counts as not covered
    hand: bool = False                # a person decided this for this trip, it is not only what the day already had


@dataclass(frozen=True)
class Past:
    """Who did this trip in yesterday's plan."""
    site: str
    direction: str
    zones: tuple
    shift_min: float
    driver: str


@dataclass(frozen=True)
class History:
    """Work done over the last days, in trips (a far zone counts as two)."""
    driver: str
    points: float
    days: int = 1


@dataclass(frozen=True)
class Area:
    """How well a driver knows a zone, from the days before."""
    driver: str
    zone: str
    trips: int = 0                    # how often he has been there
    share: float = 0.0                # this part of all his trips, newer days counting a little more
    set: str = ""                     # what a person wrote: "own" = it is his, "never" = he does not go there


@dataclass(frozen=True)
class Usual:
    """A driver's normal day, from the days before: a preference, never a rule."""
    driver: str
    first_min: float                  # the shift hour of his first trip …
    last_min: float                   # … and of his last one
    points: float                     # how many trips he has (a far zone counts as two)
    sure_first: float = 1.0           # 0 to 1: how well the days known agree about the first one,
    sure_last: float = 1.0            # the last one
    sure_points: float = 1.0          # and the number of trips
    morning: tuple = ()               # ((shift hour, share of his days), …): the arrivals up to noon he usually brings
    days: int = 1


@dataclass(frozen=True)
class DriveTime:
    """One row of the travel table. Places are site ids, zone ids or "home:<driver id>"."""
    from_: str
    to: str
    minutes: float
    km: Optional[float] = None
    by_time: tuple = ()               # ((from, to, minutes), …) in minutes of the day


@dataclass(frozen=True)
class Weights:
    """What a plan is judged by, in points. Bigger = matters more."""
    uncovered_trip: float = 1000.0
    far_trip: float = 2.3             # an open trip to a far zone weighs this many times an ordinary one: it is that much more work
    busiest_hour: float = 250.0       # added to an open trip at the hour with the most trips for the drivers on duty, less at the hours around it
    morning_arrival: float = 1.2      # an open arrival of 7 to 11 AM weighs this many times another trip: the company keeps its own drivers for these hours
    empty_km: float = 4.0
    waiting_min: float = 1.0
    over_soft_min: float = 10.0       # each minute above the soft length: 100 minutes weigh as much as one trip
    home_km: float = 10.0             # from the overnight place to the first trip, and from the last trip back
    changed_from_yesterday: float = 150.0
    outside_preferred_hours: float = 80.0   # "8 or 9": a trip of the 8 o'clock shift
    unfair_trip: float = 25.0         # each trip above a driver's fair share
    unfamiliar_area: float = 450.0    # a trip as far as can be from the areas of a driver who always drives in the same one
    car_large_trip: float = 60.0      # a car driver with more riders than car_max_riders
    unusual_hour: float = 300.0       # a trip one hour before the hour a driver usually starts at, or after the one he usually ends at; twice as far, twice as much
    late_start: float = 300.0         # a day that begins one hour after the hour he usually starts at; counted up to two hours
    early_home: float = 150.0         # a departure of the night before, one hour before a day driver's first arrival: this much better for him, and each hour away from it weighs like `unusual_hour`
    morning_hour: float = 300.0       # an arrival up to noon: this much better for the driver who has one at that hour every day, this much worse for one who never has
    unusual_trip: float = 400.0       # the first trip above the number he usually has; the second one twice as much, and so on
    hour_apart: float = 400.0         # two trips of one driver with one hour between their shifts, far from each other; half of it when they are near, a quarter when it is the same hour


@dataclass(frozen=True)
class Settings:
    arrive_before_min: float = 30.0   # the last rider is dropped this long before the shift …
    arrive_early_max: float = 20.0    # … and not more than this earlier than that
    leave_after_max: float = 30.0     # a departure leaves within this after the shift ends
    turnaround_min: float = 3.0
    margin_min: float = 0.0           # extra safety between two trips
    handover_min: float = 15.0        # between two drivers of one bus
    handover_far_km: float = 5.0      # a hand-over longer than this is pointed out
    soft_length_min: float = 840.0
    hard_length_min: Optional[float] = 960.0
    rest_min: float = 480.0
    slack_min: float = 10.0           # how much a trip may be moved when a person agrees
    car_max_riders: int = 2           # up to here a trip is one for a car
    car_driver_max_riders: int = 0    # a driver of our own with a car takes up to this many (0 = car_max_riders)
    vehicle_max_riders: int = 9
    arrival_after_end_min: float = 60.0     # an arrival this long after a day driver's end still belongs to him
    board_min: float = 4.0            # per rider, arrival
    drop_min: float = 3.0             # per rider, departure
    board_max_riders: int = 4
    break_min: float = 15.0
    notice_min: float = 15.0          # replan: nobody is sent to a new trip that starts sooner than this from now
    long_stretch_min: float = 360.0   # without a break: pointed out from here
    drive_factor: float = 1.0         # multiplies every drive time
    time_limit_s: float = 600.0       # a safety net for a very slow computer: the search ends by its work, in two or three minutes
    effort: float = 2.0               # how much searching; the same effort gives the same plan
    weights: Weights = field(default_factory=Weights)


@dataclass(frozen=True)
class DayInput:
    sites: tuple
    zones: tuple
    drivers: tuple
    buses: tuple
    trips: tuple
    locks: tuple = ()
    yesterday: tuple = ()
    history: tuple = ()
    areas: tuple = ()
    usual: tuple = ()
    travel: tuple = ()
    settings: Settings = field(default_factory=Settings)
    label: str = ""

    @staticmethod
    def from_json(obj: Any) -> "DayInput":
        return _read_day(obj)

    def to_json(self) -> dict:
        return _plain(self)


def _plain(x: Any) -> Any:
    out = asdict(x)

    def walk(v):
        if isinstance(v, dict):
            return {("from" if k == "from_" else k): walk(w) for k, w in v.items()}
        if isinstance(v, (list, tuple)):
            return [walk(w) for w in v]
        return v
    return walk(out)


# ── reading ─────────────────────────────────────────────────────────────────
class _Reader:
    def __init__(self):
        self.errors: list = []

    def bad(self, where: str, message: str) -> None:
        self.errors.append({"where": where, "message": message})

    def obj(self, v: Any, where: str, known: set) -> dict:
        if not isinstance(v, dict):
            self.bad(where, f"must be an object, got {type(v).__name__}")
            return {}
        for k in sorted(set(v) - known, key=str):
            self.bad(where, f"unknown field '{k}'")
        return v

    def rows(self, v: Any, where: str) -> list:
        if v is None:
            return []
        if not isinstance(v, (list, tuple)):
            self.bad(where, "must be a list")
            return []
        return list(v)

    def text(self, d: dict, k: str, where: str, need: bool = False) -> str:
        v = d.get(k)
        if v is None or v == "":
            if need:
                self.bad(f"{where}.{k}", "is missing")
            return ""
        if not isinstance(v, str):
            self.bad(f"{where}.{k}", f"must be text, got {type(v).__name__}")
            return ""
        return v

    def flag(self, d: dict, k: str, where: str) -> bool:
        v = d.get(k)
        if v is None:
            return False
        if not isinstance(v, bool):
            self.bad(f"{where}.{k}", "must be true or false")
            return False
        return v

    def num(self, d: dict, k: str, where: str, need: bool = False, low: float = -1e7, high: float = 1e7,
            whole: bool = False) -> Optional[float]:
        v = d.get(k)
        if v is None:
            if need:
                self.bad(f"{where}.{k}", "is missing")
            return None
        return self.number(v, f"{where}.{k}", low, high, whole)

    def number(self, v: Any, where: str, low: float = -1e7, high: float = 1e7, whole: bool = False) -> Optional[float]:
        if isinstance(v, bool) or not isinstance(v, (int, float)) or v != v:
            self.bad(where, f"must be a number, got {v!r}")
            return None
        if not low <= v <= high:
            self.bad(where, f"is {v:g}, expected {low:g} to {high:g}")
            return None
        if whole and v != int(v):
            self.bad(where, f"must be a whole number, got {v:g}")
            return None
        return int(v) if whole else v

    def pair(self, v: Any, where: str) -> Optional[tuple]:
        """540 or [480, 540]."""
        if isinstance(v, (list, tuple)):
            if len(v) != 2:
                self.bad(where, "must be one time or a pair of times")
                return None
            a, b = self.number(v[0], where + "[0]"), self.number(v[1], where + "[1]")
            if a is None or b is None:
                return None
            if b < a:
                self.bad(where, f"the pair is reversed: {a:g} is after {b:g}")
                return None
            return a, b
        if v is None:
            self.bad(where, "is missing")
            return None
        a = self.number(v, where)
        return None if a is None else (a, a)

    def spans(self, v: Any, where: str) -> tuple:
        """[[600, 720], [1200, null]]: when something cannot be used."""
        out = []
        for j, o in enumerate(self.rows(v, where)):
            if not isinstance(o, (list, tuple)) or len(o) != 2:
                self.bad(f"{where}[{j}]", "must be a pair [from, to]; null means no limit on that side")
                continue
            a, b = (None if x is None else self.number(x, f"{where}[{j}]") for x in o)
            if a is not None and b is not None and b <= a:
                self.bad(f"{where}[{j}]", "ends before it starts")
            out.append((a, b))
        return tuple(out)

    def unique(self, items: list, where: str) -> dict:
        seen: dict = {}
        for i, x in enumerate(items):
            if x.id and x.id in seen:
                self.bad(f"{where}[{i}].id", f"'{x.id}' is used twice")
            seen[x.id] = x
        return seen


def _names(cls) -> set:
    return {"from" if f.name == "from_" else f.name for f in fields(cls)}


def _point(r: _Reader, d: dict, w: str) -> tuple:
    lat, lng = r.num(d, "lat", w, low=-90, high=90), r.num(d, "lng", w, low=-180, high=180)
    if (d.get("lat") is None) != (d.get("lng") is None):
        r.bad(w, "has only one of lat and lng")
    return lat, lng


def _read_settings(r: _Reader, v: Any) -> Settings:
    d = r.obj(v or {}, "settings", _names(Settings))
    base = Settings()
    kw: dict = {}
    for f in fields(Settings):
        if f.name == "weights" or f.name not in d:
            continue
        if f.name == "hard_length_min" and d[f.name] is None:
            kw[f.name] = None
            continue
        whole = isinstance(getattr(base, f.name), int)
        low = {"drive_factor": 0.1, "time_limit_s": 0.5, "effort": 0.01, "vehicle_max_riders": 1}.get(f.name, 0)
        n = r.num(d, f.name, "settings", need=True, low=low, whole=whole)
        if n is not None:
            kw[f.name] = n
    if d.get("weights") is not None:
        wd = r.obj(d["weights"], "settings.weights", _names(Weights))
        wk = {f.name: r.num(wd, f.name, "settings.weights", need=True, low=0) for f in fields(Weights) if f.name in wd}
        if None not in wk.values():
            kw["weights"] = Weights(**wk)
    s = Settings(**kw)
    if s.hard_length_min is not None and s.hard_length_min < s.soft_length_min:
        r.bad("settings.hard_length_min", f"is {s.hard_length_min:g}, shorter than the soft length {s.soft_length_min:g}")
    return s


def _read_day(obj: Any) -> DayInput:
    r = _Reader()
    top = r.obj(obj, "input", _names(DayInput))
    st = _read_settings(r, top.get("settings"))

    sites, zones, buses, drivers, trips = [], [], [], [], []
    for i, v in enumerate(r.rows(top.get("sites"), "sites")):
        w = f"sites[{i}]"
        d = r.obj(v, w, _names(Site))
        lat, lng = _point(r, d, w)
        sites.append(Site(r.text(d, "id", w, True), r.text(d, "name", w), lat, lng))
    for i, v in enumerate(r.rows(top.get("zones"), "zones")):
        w = f"zones[{i}]"
        d = r.obj(v, w, _names(Zone))
        lat, lng = _point(r, d, w)
        zones.append(Zone(r.text(d, "id", w, True), r.text(d, "name", w), lat, lng, r.flag(d, "far", w), r.flag(d, "reserved", w)))
    for i, v in enumerate(r.rows(top.get("buses"), "buses")):
        w = f"buses[{i}]"
        d = r.obj(v, w, _names(Bus))
        buses.append(Bus(r.text(d, "id", w, True), r.text(d, "name", w), r.num(d, "seats", w, low=1, high=100, whole=True),
                         r.spans(d.get("out"), w + ".out"), r.text(d, "note", w)))
    for i, v in enumerate(r.rows(top.get("drivers"), "drivers")):
        drivers.append(_read_driver(r, v, f"drivers[{i}]"))
    for i, v in enumerate(r.rows(top.get("trips"), "trips")):
        w = f"trips[{i}]"
        d = r.obj(v, w, _names(Trip))
        direction = r.text(d, "direction", w, True)
        if direction and direction not in (IN, OUT):
            r.bad(f"{w}.direction", f"must be 'in' or 'out', got '{direction}'")
        zs = [z for z in r.rows(d.get("zones"), f"{w}.zones")]
        if not zs:
            r.bad(f"{w}.zones", "needs at least one zone")
        a, b = r.num(d, "earliest_start", w), r.num(d, "latest_start", w)
        if (a is None) != (b is None):
            r.bad(w, "give both earliest_start and latest_start, or neither")
        elif a is not None and b < a:
            r.bad(w, f"latest_start {b:g} is before earliest_start {a:g}")
        riders = r.num(d, "riders", w, need=True, low=1, high=1000, whole=True)
        if riders is not None and riders > st.vehicle_max_riders:
            r.bad(f"{w}.riders", f"is {riders}, one vehicle takes at most {st.vehicle_max_riders}: split the trip first")
        trips.append(Trip(r.text(d, "id", w, True), r.text(d, "site", w, True), direction, tuple(zs),
                          r.num(d, "shift_min", w, need=True, low=-1440, high=4320) or 0, riders or 1,
                          r.num(d, "duration_min", w, low=1, high=600), a, b, r.text(d, "name", w), r.flag(d, "other", w),
                          1.0 if d.get("worth") is None else r.num(d, "worth", w, low=0.01, high=10) or 1.0))

    site_of, zone_of, bus_of = r.unique(sites, "sites"), r.unique(zones, "zones"), r.unique(buses, "buses")
    driver_of, trip_of = r.unique(drivers, "drivers"), r.unique(trips, "trips")
    for z in zones:
        if z.id and z.id in site_of:
            r.bad("zones", f"'{z.id}' is also the id of a site; places need different ids")
    for i, d in enumerate(drivers):
        if d.bus and d.bus not in bus_of:
            r.bad(f"drivers[{i}].bus", f"there is no bus '{d.bus}'")
        for j, w in enumerate(d.windows):
            p = w.running.place if w.running else None
            if p and p not in site_of and p not in zone_of:
                r.bad(f"drivers[{i}].windows[{j}].running.place", f"there is no site or zone '{p}'")
    for i, t in enumerate(trips):
        if t.site and t.site not in site_of:
            r.bad(f"trips[{i}].site", f"there is no site '{t.site}'")
        for z in t.zones:
            if not isinstance(z, str) or z not in zone_of:
                r.bad(f"trips[{i}].zones", f"there is no zone {z!r}")

    locks, past, hist, travel = [], [], [], []
    seen: set = set()
    for i, v in enumerate(r.rows(top.get("locks"), "locks")):
        w = f"locks[{i}]"
        d = r.obj(v, w, _names(Lock))
        k = Lock(r.text(d, "trip", w, True), r.text(d, "driver", w) or None, r.num(d, "start_min", w), r.flag(d, "open", w), r.flag(d, "hand", w))
        if k.open and k.driver:
            r.bad(w, "has a driver and is open; it can only be one of them")
        if k.trip and k.trip not in trip_of:
            r.bad(f"{w}.trip", f"there is no trip '{k.trip}'")
        if k.driver and k.driver not in driver_of:
            r.bad(f"{w}.driver", f"there is no driver '{k.driver}'")
        if k.trip in seen:
            r.bad(f"{w}.trip", f"'{k.trip}' is locked twice")
        seen.add(k.trip)
        locks.append(k)
    for i, v in enumerate(r.rows(top.get("yesterday"), "yesterday")):
        w = f"yesterday[{i}]"
        d = r.obj(v, w, _names(Past))
        past.append(Past(r.text(d, "site", w, True), r.text(d, "direction", w, True), tuple(r.rows(d.get("zones"), f"{w}.zones")),
                         r.num(d, "shift_min", w, need=True) or 0, r.text(d, "driver", w, True)))
    for i, v in enumerate(r.rows(top.get("history"), "history")):
        w = f"history[{i}]"
        d = r.obj(v, w, _names(History))
        h = History(r.text(d, "driver", w, True), r.num(d, "points", w, need=True, low=0) or 0,
                    r.num(d, "days", w, low=1, high=366, whole=True) or 1)
        if h.driver and h.driver not in driver_of:
            r.bad(f"{w}.driver", f"there is no driver '{h.driver}'")
        hist.append(h)
    areas = []
    for i, v in enumerate(r.rows(top.get("areas"), "areas")):
        w = f"areas[{i}]"
        d = r.obj(v, w, _names(Area))
        a = Area(r.text(d, "driver", w, True), r.text(d, "zone", w, True), r.num(d, "trips", w, low=0, whole=True) or 0, r.num(d, "share", w, low=0, high=1) or 0.0, r.text(d, "set", w))
        if a.set not in ("", "own", "never"):
            r.bad(f"{w}.set", f"must be 'own' or 'never', got '{a.set}'")
        areas.append(a)                                     # a zone or a driver that is not in this day does no harm
    usual: list = []
    for i, v in enumerate(r.rows(top.get("usual"), "usual")):
        w = f"usual[{i}]"
        d = r.obj(v, w, _names(Usual))
        one = lambda k: 1.0 if d.get(k) is None else r.num(d, k, w, low=0, high=1) or 0.0                            # noqa: E731, B023
        u = Usual(r.text(d, "driver", w, True), r.num(d, "first_min", w, need=True) or 0, r.num(d, "last_min", w, need=True) or 0, r.num(d, "points", w, need=True, low=0) or 0,
                  one("sure_first"), one("sure_last"), one("sure_points"), _hours(r, d.get("morning"), f"{w}.morning"), r.num(d, "days", w, low=1, whole=True) or 1)
        if any(x.driver == u.driver for x in usual):
            r.bad(w, f"the usual day of '{u.driver}' is given twice")
        usual.append(u)
    places = set(site_of) | set(zone_of) | {f"home:{d}" for d in driver_of}
    pairs: set = set()
    for i, v in enumerate(r.rows(top.get("travel"), "travel")):
        w = f"travel[{i}]"
        d = r.obj(v, w, _names(DriveTime))
        a, b = r.text(d, "from", w, True), r.text(d, "to", w, True)
        for k, p in (("from", a), ("to", b)):
            if p and p not in places:
                r.bad(f"{w}.{k}", f"there is no place '{p}'")
        if (a, b) in pairs:
            r.bad(w, f"the drive from '{a}' to '{b}' is given twice")
        pairs.add((a, b))
        bands = []
        for j, x in enumerate(r.rows(d.get("by_time"), f"{w}.by_time")):
            if not isinstance(x, (list, tuple)) or len(x) != 3:
                r.bad(f"{w}.by_time[{j}]", "must be [from, to, minutes]")
                continue
            f, t, m = (r.number(q, f"{w}.by_time[{j}]", 0, 1440) for q in x)
            if None not in (f, t, m):
                if t <= f:
                    r.bad(f"{w}.by_time[{j}]", "ends before it starts; split a band that crosses midnight")
                bands.append((f, t, m))
        travel.append(DriveTime(a, b, r.num(d, "minutes", w, need=True, low=0, high=1440) or 0, r.num(d, "km", w, low=0, high=5000), tuple(bands)))
    if r.errors:
        raise InputError(r.errors)
    return DayInput(tuple(sites), tuple(zones), tuple(drivers), tuple(buses), tuple(trips), tuple(locks), tuple(past), tuple(hist),
                    tuple(areas), tuple(usual), tuple(travel), st, r.text(top, "label", "input"))


def _hours(r: _Reader, v: Any, w: str) -> tuple:
    out = []
    for j, x in enumerate(r.rows(v, w)):
        if not isinstance(x, (list, tuple)) or len(x) != 2:
            r.bad(f"{w}[{j}]", "must be [shift hour in minutes, share]")
            continue
        out.append((r.number(x[0], f"{w}[{j}][0]") or 0, r.number(x[1], f"{w}[{j}][1]", 0, 1) or 0.0))
    return tuple(out)


def _read_driver(r: _Reader, v: Any, w: str) -> Driver:
    d = r.obj(v, w, _names(Driver))
    home = None
    if d.get("home") is not None:
        h = r.obj(d["home"], w + ".home", _names(Home))
        lat, lng = _point(r, h, w + ".home")
        if lat is None or lng is None:
            r.bad(w + ".home", "needs lat and lng; leave the home out when it is not known")
        else:
            home = Home(lat, lng, r.text(h, "name", w + ".home"))
    wins = []
    for j, x in enumerate(r.rows(d.get("windows"), w + ".windows")):
        q = f"{w}.windows[{j}]"
        o = r.obj(x, q, _names(Window))
        a, b = r.pair(o.get("from_shift"), q + ".from_shift"), r.pair(o.get("to_shift"), q + ".to_shift")
        run = None
        if o.get("running") is not None:
            c = r.obj(o["running"], q + ".running", _names(Running))
            lat, lng = _point(r, c, q + ".running")
            run = Running(r.num(c, "free_from", q + ".running", need=True) or 0, r.num(c, "worked_min", q + ".running", need=True, low=0) or 0,
                          r.text(c, "place", q + ".running") or None, lat, lng)
        if a and b:
            if b[1] < a[0]:
                r.bad(q, f"ends at {b[1]:g}, before it starts at {a[0]:g}; an end after midnight is above 1440")
            wins.append(Window(a, b, r.flag(o, "end_exact", q), run, r.flag(o, "goes_on", q)))
    for j in range(1, len(wins)):
        if wins[j].from_shift[0] < wins[j - 1].to_shift[0]:
            r.bad(f"{w}.windows[{j}]", "starts before the previous window ends; give the windows in order")
    for j, x in enumerate(wins):
        if x.running and j:
            r.bad(f"{w}.windows[{j}].running", "only the first window can be a duty that is already running")
    return Driver(r.text(d, "id", w, True), r.text(d, "name", w), r.text(d, "bus", w) or None, r.flag(d, "car_only", w), home,
                  r.flag(d, "absent", w), r.spans(d.get("away"), w + ".away"), tuple(wins), r.num(d, "last_duty_end", w), r.flag(d, "only_given", w))


# ── a helper for the caller ─────────────────────────────────────────────────
def windows_for_day(from_shift: tuple, to_shift: tuple, *, day_start: float = 180.0, last_night: bool = True, tonight: bool = True,
                    place: Optional[str] = None, free_from: Optional[float] = None, worked_min: Optional[float] = None) -> list:
    """The company writes "7 PM to 10 AM"; one plan day (03:00 to 03:00) sees that as two duties.

    from_shift / to_shift: minutes, a number or a pair, an end after midnight above 1440.
    Gives the `windows` of one driver as plain dicts:
      a day driver    one window, as written
      a night driver  the rest of last night's duty (already running), then the start of tonight's.
    place / free_from / worked_min describe where last night's duty will stand when this plan begins;
    without them he is free at day_start and has worked since his usual start."""
    a, b = (tuple(x) if isinstance(x, (list, tuple)) else (x, x) for x in (from_shift, to_shift))
    if a[0] < day_start:                                    # "midnight to 4": the night that begins this evening
        a, b = (a[0] + 1440, a[1] + 1440), (b[0] + 1440, b[1] + 1440)
    if b[1] < day_start + 1440:
        return [{"from_shift": list(a), "to_shift": list(b)}]
    out = []
    if last_night:
        free = day_start if free_from is None else free_from
        run: dict = {"free_from": free, "worked_min": max(0.0, free - (a[0] - 1440)) if worked_min is None else worked_min}
        if place:
            run["place"] = place
        out.append({"from_shift": day_start, "to_shift": [b[0] - 1440, b[1] - 1440], "end_exact": True, "running": run})
    if tonight:
        out.append({"from_shift": list(a), "to_shift": list(b), "end_exact": True, "goes_on": True})
    return out
