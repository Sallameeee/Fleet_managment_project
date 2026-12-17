"""ROAD SPEED LIMITS (alerts Task 4) — the limit in force at every point of a trip.

Pure (no database, no network): the profile builder (speed_profile.py), the
ping path (routers/trips.py), the admin / driver APIs, the replay and the tests
all run these exact rules. Shared by both modules; nothing here knows School or
University.

WHERE A ROAD LIMIT COMES FROM (per point of the ROUTE LINE, best first)
  1. a stretch limit the organisation's admin drew on the map (`speed_zones`) —
     it REPLACES the map value there (lower for a school zone, or higher to
     correct wrong map data);
  2. the road's posted limit from map data: OpenStreetMap `maxspeed` tags and
     Mapbox `maxspeed` annotations, read along the route line. A bus-specific
     tag (maxspeed:bus / :coach) is used as is; a general posted limit is
     turned into the BUS limit by Egyptian law (below). Implausible tags (120 on
     a tertiary road) are ignored and recorded;
  3. inferred from the road's class and area (urban / rural) by Egyptian law
     for buses;
  4. nothing known (no map data): only the caps below apply.

CAPS (each is a promise that must hold everywhere; the STRICTEST wins)
  fleet maximum (Edit Logs speeding limit, default 80) · this route's limit ·
  this bus's limit · this driver's limit. A bus limit can never lift the fleet
  maximum: to let a bus go faster, raise the fleet maximum.

LIMIT IN FORCE = min(road limit, caps). Road limits switched off -> the caps
only (exactly the Task 1-3 behaviour).

EGYPTIAN LAW (Executive Regulations of Traffic Law 66/1973, Interior Minister
Decree 1613/2008, Article 49), passenger buses / cars:
  inside cities 60 / 60 · residential, industrial and tourist areas 40 / 40 ·
  highways between governorates 80 / 90 · the named desert roads 90 / 100 ·
  Cairo-Ismailia and Cairo-Suez desert roads 100 / 120.
The pairs give the rule used for a general posted sign: a road signed 90 is 80
for a bus, 100 -> 90, 110 -> 90, 120 -> 100, 80 -> 70; up to 60 is the same.

HARD CASES
  * The fix is matched to the ROUTE LINE (not to the nearest road) with its
    heading and continuity along the line (expected progress = speed x time),
    so a parallel / service road, a road under or over a bridge, or another
    part of the same line nearby (interchanges, out-and-back) is not picked by
    accident; a short GPS jump is ignored (dead reckoning along the line).
  * A fix that stays clearly closer to another road running alongside (>= 8 m
    closer, same direction, two fixes in a row) takes THAT road's limit.
  * Off the line: the roads of the corridor around the route (same heading),
    the admin's stretches, else the caps.
  * A lower limit starts after a fair grace distance: the distance a bus needs
    to slow down gently (1.0 m/s2, passengers standing), 30-300 m.
"""

from __future__ import annotations

import bisect
import math
import re
from typing import Optional

from alert_text import ar_num

# ── law ─────────────────────────────────────────────────────────────────────
LAW_REF_EN = ("Egyptian Traffic Law 66/1973, Executive Regulations (Decree 1613/2008) Article 49, "
              "as amended by Interior Ministry Decree 1437/2021")
LAW_REF_AR = ("قانون المرور ٦٦ لسنة ١٩٧٣، اللائحة التنفيذية (قرار وزير الداخلية ١٦١٣ لسنة ٢٠٠٨) المادة ٤٩، "
              "المعدّلة بقرار وزير الداخلية ١٤٣٧ لسنة ٢٠٢١")
# Article 49 as amended (checked 2026-12-16 against Masrawy 8 Dec 2026, Youm7
# 11 Dec 2026, Ahram Gate 18 Jun 2022). "bus" = passenger transport vehicles.
LAW_TABLE = [  # shown to the admin
    {"road_en": "Inside cities", "road_ar": "داخل المدن", "bus": 60, "car": 60},
    {"road_en": "Residential, industrial and tourist areas", "road_ar": "المناطق السكنية والصناعية والسياحية", "bus": 40, "car": 40},
    {"road_en": "Highways and main roads between governorates", "road_ar": "الطرق السريعة والرئيسية بين المحافظات", "bus": 80, "car": 90},
    {"road_en": "Desert roads", "road_ar": "الطرق الصحراوية", "bus": 90, "car": 100},
    {"road_en": "Alexandria–Matrouh road, km 21–153", "road_ar": "طريق الإسكندرية–مطروح من الكيلو ٢١ إلى ١٥٣", "bus": 70, "car": 80},
]
# The bus legal limit by road category (Article 49 as amended), applied ONLY
# when the org switches the bus rule on (speed_policy.bus_law), and always
# shown next to the posted road limit.
BUS_LAW = {"residential": 40, "city": 60, "highway": 80, "desert": 90}
LAW_SOURCES = [
    "https://www.masrawy.com/news/news_cases/details/2026/12/8/3090800/",
    "https://www.youm7.com/story/2026/12/11/7651175",
    "https://gate.ahram.org.eg/News/3554716.aspx",
]
# Legacy (POSTED_LIMITS=0 only): the old general-sign -> bus conversion. It is
# NOT in the law (the law gives a bus limit per road category, not per sign).
POSTED_TO_BUS = ((120, 100), (110, 90), (100, 90), (90, 80), (80, 70), (70, 60))


def posted_limits_on() -> bool:
    """POSTED_LIMITS (default on): the road limit is the posted sign, as the map
    gives it; the bus rule is an explicit, visible org choice; an unset fleet
    maximum is only a fallback where no road limit is known."""
    import os
    return os.getenv("POSTED_LIMITS", "1") != "0"


# A road with NO known sign: the legal limit for general traffic on this kind of
# road (Article 49: cities 60, residential areas 40, roads between governorates
# 90, desert roads 100). (urban, rural); "urban" = a residential class or a road
# NAMED a street. Never stricter than the law for the road's category: a wrong
# guess must not invent speeding.
_INFER_GENERAL = {
    "motorway": (90, 90), "trunk": (60, 90), "primary": (60, 90), "secondary": (60, 90),
    "tertiary": (60, 60), "unclassified": (60, 60), "road": (60, 60),
    "residential": (40, 40), "living_street": (40, 40), "service": (40, 40),
    # A ramp is part of the road it belongs to: Article 49 sets limits by road
    # type and has no separate value for links, so an unsigned link takes its
    # parent road's type (a motorway ramp is the motorway, 90).
    "motorway_link": (90, 90), "trunk_link": (60, 90), "primary_link": (60, 90),
    "secondary_link": (60, 90), "tertiary_link": (60, 60),
}
INFER = {"bus": _INFER_GENERAL, "car": _INFER_GENERAL}
DESERT_WORDS = ("صحراوي", "الصحراوى", "desert")
# A road NAMED a street is a city street (Article 49: inside cities), even in a
# new city whose big blocks have few side streets.
STREET_WORDS = ("شارع", "street", " st.", " st ")

# A posted value outside this range for the road class is a tagging mistake.
PLAUSIBLE = {
    "motorway": (60, 140), "trunk": (40, 130), "primary": (30, 120), "secondary": (30, 100),
    "tertiary": (20, 90), "unclassified": (10, 80), "road": (10, 90), "residential": (10, 60),
    "living_street": (5, 40), "service": (5, 60),
}
MINOR = {"residential", "living_street", "service", "unclassified"}
ROAD_CLASSES = set(INFER["bus"])

STEP_M = 15.0            # route line sampled every 15 m for matching
MATCH_R = 30.0           # an OSM road farther than this from the line is not the line's road
SIGMA_M = 6.0            # Mapbox-drawn lines sit on the OSM centre line within a few metres
URBAN_WINDOW_M = 250.0   # +-250 m of road
URBAN_MINOR = 6          # distinct minor streets touching 500 m of road -> built-up area
ON_LINE_M = 35.0         # a fix this close to the route line is ON the route
CORRIDOR_R = 25.0        # off the line: a corridor road this close (same heading) is the road
PARALLEL_GAIN_M = 8.0    # another road must be this much closer to take over
DECEL = 1.0              # m/s2 — slowing down without throwing standing passengers
GRACE_MIN_M, GRACE_MAX_M = 30.0, 300.0
OFFLINE_GRACE_S = 12.0
SHORT_SEG_M = 45.0       # junction noise
AREA_MIN_RUN_M = 400.0   # an urban / rural flip shorter than this is noise (a petrol station, a field)
GAP_FILL_M = 400.0       # an unsigned gap this short inside one signed limit takes that limit
SAME_ROAD_M = 3000.0     # an unsigned part of a signed road takes that road's sign within this distance

CONF_RANK = {"none": 0, "low": 1, "medium": 2, "high": 3}


# ── tags ────────────────────────────────────────────────────────────────────
_IMPLICIT = {"eg:urban": 60, "eg:rural": 90, "eg:motorway": 90, "eg:trunk": 90, "eg:living_street": 20}


def parse_speed(v) -> Optional[float]:
    """'90' / '90 km/h' / '50 mph' / 'EG:urban' / '60;80' -> km/h (lowest), or None."""
    if v is None:
        return None
    s = str(v).strip().lower()
    if not s or s in ("none", "signals", "variable", "walk", "unknown"):
        return None
    if s in _IMPLICIT:
        return float(_IMPLICIT[s])
    vals = []
    for part in re.split(r"[;|]", s):
        m = re.match(r"^\s*(\d+(?:\.\d+)?)\s*(mph|km/h|kmh|kph)?\s*$", part)
        if m:
            x = float(m.group(1)) * (1.609344 if m.group(2) == "mph" else 1.0)
            if 5 <= x <= 200:
                vals.append(x)
    return min(vals) if vals else None


def bus_from_posted(posted: float, vclass: str = "bus") -> int:
    """The legal limit for this vehicle class on a road signed `posted` (general traffic)."""
    p = int(round(posted))
    if vclass != "bus" or p <= 60:
        return p
    for sign, bus in POSTED_TO_BUS:
        if p >= sign:
            return bus
    return 60


def plausible(cls: Optional[str], kmh: Optional[float]) -> bool:
    if kmh is None:
        return False
    base = (cls or "").replace("_link", "")
    lo, hi = PLAUSIBLE.get(base, (5, 140)) if not (cls or "").endswith("_link") else (20, 120)
    return lo <= kmh <= hi


def inferred(cls: Optional[str], urban: bool, name: str = "", vclass: str = "bus") -> Optional[int]:
    """General-traffic legal limit for a road with no known sign."""
    t = INFER.get(vclass, INFER["bus"])
    if cls not in t:
        return None
    lim = t[cls][0 if urban else 1]
    if not urban and cls in ("motorway", "trunk") and any(w in (name or "").lower() for w in DESERT_WORDS):
        lim = 100  # Article 49: desert roads (general traffic)
    return lim


def category(cls: Optional[str], name: str = "", urban_named: bool = False) -> Optional[str]:
    """The Article 49 category of a road (for the bus rule)."""
    c = (cls or "")
    if c in ("residential", "living_street", "service"):
        return "residential"
    if urban_named:
        return "city"
    base = c.replace("_link", "")  # a ramp belongs to its parent road's type
    if base in ("tertiary", "unclassified", "road"):
        return "city"
    if base in ("motorway", "trunk") and any(w in (name or "").lower() for w in DESERT_WORDS):
        return "desert"
    if base in ("motorway", "trunk", "primary", "secondary"):
        return "highway"
    return None


def named_street(name: str) -> bool:
    nm = f" {name} ".lower()
    return any(w in nm for w in STREET_WORDS)


def tag_limits(tags: dict, forward: bool) -> tuple:
    """(bus_specific_kmh, posted_kmh) from a way's tags in the direction of travel."""
    d = "forward" if forward else "backward"
    bus = None
    for k in (f"maxspeed:bus:{d}", "maxspeed:bus", f"maxspeed:coach:{d}", "maxspeed:coach"):
        bus = parse_speed(tags.get(k))
        if bus is not None:
            break
    posted = parse_speed(tags.get(f"maxspeed:{d}")) or parse_speed(tags.get("maxspeed"))
    if posted is None and tags.get("maxspeed:type"):
        posted = parse_speed(tags.get("maxspeed:type"))
    return bus, posted


def road_name(tags: dict) -> tuple:
    """(Arabic, English) display names; either may be ''."""
    ar = tags.get("name:ar") or tags.get("name") or ""
    en = tags.get("name:en") or ""
    if not en:
        n = tags.get("name") or ""
        en = n if n and not re.search(r"[؀-ۿ]", n) else (tags.get("ref") or "")
    return ar.strip(), en.strip()


def is_oneway(tags: dict) -> int:
    """1 forward only, -1 backward only, 0 both."""
    ow = str(tags.get("oneway") or "").lower()
    if ow in ("yes", "true", "1"):
        return 1
    if ow == "-1":
        return -1
    if ow == "no":
        return 0
    if tags.get("junction") in ("roundabout", "circular") or tags.get("highway") in ("motorway",):
        return 1
    return 0


def angle_diff(a: float, b: float) -> float:
    d = abs((a - b + 180.0) % 360.0 - 180.0)
    return d


# ── geometry ────────────────────────────────────────────────────────────────
class Line:
    """A route line in a local metric frame with chainage (metres along the line)
    and a grid of its segments for fast nearest-segment queries."""

    CELL = 100.0

    def __init__(self, coords: list):
        self.coords = [(float(c[0]), float(c[1])) for c in coords]
        lat0 = sum(c[1] for c in self.coords) / max(1, len(self.coords))
        self.kx = 111_320.0 * math.cos(math.radians(lat0))
        self.ky = 110_574.0
        self.xy = [(x * self.kx, y * self.ky) for x, y in self.coords]
        self.cum = [0.0]
        for (ax, ay), (bx, by) in zip(self.xy, self.xy[1:]):
            self.cum.append(self.cum[-1] + math.hypot(bx - ax, by - ay))
        self.length = self.cum[-1]
        self.brg = []
        for (ax, ay), (bx, by) in zip(self.xy, self.xy[1:]):
            self.brg.append(math.degrees(math.atan2(bx - ax, by - ay)) % 360.0)
        self.grid: dict = {}
        c = self.CELL
        for i, ((ax, ay), (bx, by)) in enumerate(zip(self.xy, self.xy[1:])):
            for gx in range(int(math.floor(min(ax, bx) / c)), int(math.floor(max(ax, bx) / c)) + 1):
                for gy in range(int(math.floor(min(ay, by) / c)), int(math.floor(max(ay, by) / c)) + 1):
                    self.grid.setdefault((gx, gy), []).append(i)

    def to_xy(self, lng: float, lat: float) -> tuple:
        return lng * self.kx, lat * self.ky

    def candidates(self, lat: float, lng: float, radius: float) -> list:
        """[(distance_m, chainage_m, segment_bearing, seg_index)] within radius, best per
        separate pass of the line (several entries when the line comes back nearby)."""
        px, py = self.to_xy(lng, lat)
        c = self.CELL
        r = int(math.ceil(radius / c))
        gx, gy = int(math.floor(px / c)), int(math.floor(py / c))
        segs: set = set()
        for ix in range(gx - r, gx + r + 1):
            for iy in range(gy - r, gy + r + 1):
                segs.update(self.grid.get((ix, iy), ()))
        out = []
        for i in sorted(segs):
            (ax, ay), (bx, by) = self.xy[i], self.xy[i + 1]
            dx, dy = bx - ax, by - ay
            l2 = dx * dx + dy * dy
            t = 0.0 if l2 == 0 else max(0.0, min(1.0, ((px - ax) * dx + (py - ay) * dy) / l2))
            d = math.hypot(px - (ax + t * dx), py - (ay + t * dy))
            if d <= radius:
                out.append((d, self.cum[i] + t * math.sqrt(l2), self.brg[i], i))
        # keep the best of each pass (adjacent segments of one pass would crowd the list)
        out.sort(key=lambda x: x[1])
        passes: list = []
        for cand in out:
            if passes and cand[1] - passes[-1][-1][1] <= 2 * radius + 1:
                passes[-1].append(cand)
            else:
                passes.append([cand])
        return [min(p, key=lambda x: x[0]) for p in passes]

    def point_at(self, ch: float) -> tuple:
        """(lng, lat, bearing) at chainage."""
        ch = max(0.0, min(self.length, ch))
        i = max(0, min(len(self.cum) - 2, bisect.bisect_right(self.cum, ch) - 1))
        seg = self.cum[i + 1] - self.cum[i]
        t = 0.0 if seg <= 0 else (ch - self.cum[i]) / seg
        (ax, ay), (bx, by) = self.coords[i], self.coords[i + 1]
        return ax + t * (bx - ax), ay + t * (by - ay), self.brg[i] if self.brg else 0.0

    def slice(self, a: float, b: float) -> list:
        """Coordinates of the line between chainages a < b."""
        a, b = max(0.0, a), min(self.length, b)
        if b <= a:
            return []
        out = [list(self.point_at(a)[:2])]
        i = bisect.bisect_right(self.cum, a)
        while i < len(self.cum) and self.cum[i] < b:
            out.append(list(self.coords[i]))
            i += 1
        out.append(list(self.point_at(b)[:2]))
        return out


def simplify(coords: list, tol_m: float) -> list:
    """Douglas-Peucker in a local metric frame (iterative)."""
    if len(coords) < 3:
        return list(coords)
    lat0 = sum(c[1] for c in coords) / len(coords)
    kx, ky = 111_320.0 * math.cos(math.radians(lat0)), 110_574.0
    xy = [(c[0] * kx, c[1] * ky) for c in coords]

    def perp(k, i, j):
        (ax, ay), (bx, by), (px, py) = xy[i], xy[j], xy[k]
        dx, dy = bx - ax, by - ay
        l2 = dx * dx + dy * dy
        t = 0.0 if l2 == 0 else max(0.0, min(1.0, ((px - ax) * dx + (py - ay) * dy) / l2))
        return math.hypot(px - ax - t * dx, py - ay - t * dy)

    keep = {0, len(coords) - 1}
    stack = [(0, len(coords) - 1)]
    while stack:
        i, j = stack.pop()
        best, bi = 0.0, None
        for k in range(i + 1, j):
            d = perp(k, i, j)
            if d > best:
                best, bi = d, k
        if bi is not None and best > tol_m:
            keep.add(bi)
            stack += [(i, bi), (bi, j)]
    return [coords[k] for k in sorted(keep)]


class _SegIndex:
    """OSM way segments in the line's metric frame, gridded."""

    CELL = 50.0

    def __init__(self, line: Line, ways: dict):
        self.line = line
        self.segs = []  # (way_id, ax, ay, bx, by, bearing)
        self.grid: dict = {}
        c = self.CELL
        for wid, w in ways.items():
            g = w.get("geometry") or []
            pts = [line.to_xy(p["lon"], p["lat"]) for p in g if p and "lon" in p]
            for (ax, ay), (bx, by) in zip(pts, pts[1:]):
                k = len(self.segs)
                self.segs.append((wid, ax, ay, bx, by, math.degrees(math.atan2(bx - ax, by - ay)) % 360.0))
                for gx in range(int(math.floor(min(ax, bx) / c)), int(math.floor(max(ax, bx) / c)) + 1):
                    for gy in range(int(math.floor(min(ay, by) / c)), int(math.floor(max(ay, by) / c)) + 1):
                        self.grid.setdefault((gx, gy), []).append(k)

    def near(self, px: float, py: float, radius: float) -> list:
        """[(way_id, distance, segment_bearing)] best per way within radius."""
        c = self.CELL
        r = int(math.ceil(radius / c))
        gx, gy = int(math.floor(px / c)), int(math.floor(py / c))
        seen: set = set()
        best: dict = {}
        for ix in range(gx - r, gx + r + 1):
            for iy in range(gy - r, gy + r + 1):
                for k in self.grid.get((ix, iy), ()):
                    if k in seen:
                        continue
                    seen.add(k)
                    wid, ax, ay, bx, by, b = self.segs[k]
                    dx, dy = bx - ax, by - ay
                    l2 = dx * dx + dy * dy
                    t = 0.0 if l2 == 0 else max(0.0, min(1.0, ((px - ax) * dx + (py - ay) * dy) / l2))
                    d = math.hypot(px - ax - t * dx, py - ay - t * dy)
                    if d <= radius and (wid not in best or d < best[wid][0]):
                        best[wid] = (d, b)
        return [(w, v[0], v[1]) for w, v in best.items()]


def _dir_ok(tags: dict, seg_brg: float, travel_brg: float, tol: float = 40.0) -> Optional[bool]:
    """True = travelling the way forward, False = backward, None = not this way's direction."""
    d = angle_diff(seg_brg, travel_brg)
    ow = is_oneway(tags)
    if d <= tol and ow >= 0:
        return True
    if d >= 180.0 - tol and ow <= 0:
        return False
    return None


# ── profile build (pure; speed_profile.py fetches the inputs) ───────────────
def match_line(line: Line, ways: dict) -> list:
    """The OSM way under every STEP_M sample of the route line, chosen by
    distance, direction (oneway, heading) and CONTINUITY (Viterbi: staying on a
    way or moving to a connected one is cheap, jumping to an unconnected
    parallel road is expensive). Returns [(chainage, way_id or None, forward)]."""
    idx = _SegIndex(line, ways)
    # connected = sharing a node; shared OSM nodes have identical coordinates, so
    # the vertex coordinates work with or without node ids in the download
    node_sets = {wid: {(round(g["lat"], 7), round(g["lon"], 7)) for g in (w.get("geometry") or []) if g and "lat" in g}
                 for wid, w in ways.items()}
    n = max(2, int(line.length // STEP_M) + 1)
    samples = []
    for k in range(n):
        ch = min(line.length, k * STEP_M)
        lng, lat, brg = line.point_at(ch)
        px, py = line.to_xy(lng, lat)
        cands = {}
        for wid, d, sb in idx.near(px, py, MATCH_R):
            tags = ways[wid].get("tags") or {}
            if tags.get("highway") not in ROAD_CLASSES:
                continue
            fwd = _dir_ok(tags, sb, brg)
            if fwd is None:
                continue
            cands[wid] = (d, fwd)
        samples.append((ch, cands))

    conn_cache: dict = {}

    def trans(a, b) -> float:
        if a == b:
            return 0.0
        if a is None or b is None:
            return 3.0
        key = (a, b) if a < b else (b, a)
        if key not in conn_cache:
            conn_cache[key] = bool(node_sets.get(a, set()) & node_sets.get(b, set()))
        return 1.5 if conn_cache[key] else 8.0

    NONE_COST = 12.0
    prev = {None: 0.0}
    back: list = []
    for ch, cands in samples:
        cur: dict = {}
        bp: dict = {}
        states = list(cands.keys()) + [None]
        for s in states:
            em = NONE_COST if s is None else (cands[s][0] / SIGMA_M) ** 2
            best, arg = math.inf, None
            for p, pc in prev.items():
                v = pc + trans(p, s)
                if v < best:
                    best, arg = v, p
            cur[s] = best + em
            bp[s] = arg
        back.append(bp)
        prev = cur
    state = min(prev, key=prev.get)
    path = [state]
    for bp in reversed(back[1:]):
        state = bp[state]
        path.append(state)
    path.reverse()
    out = []
    for (ch, cands), wid in zip(samples, path):
        out.append((ch, wid, cands[wid][1] if wid is not None and wid in cands else True))
    return out


def urban_flags(line: Line, ways: dict, n_samples: int) -> list:
    """Built-up area per sample: >= URBAN_MINOR distinct minor streets within
    the corridor along +-URBAN_WINDOW_M of road (OSM rarely tags town limits
    in Egypt; minor-street density is a reliable proxy)."""
    idx = _SegIndex(line, {k: w for k, w in ways.items() if (w.get("tags") or {}).get("highway") in MINOR})
    per = []
    for k in range(n_samples):
        lng, lat, _b = line.point_at(min(line.length, k * STEP_M))
        px, py = line.to_xy(lng, lat)
        per.append({w for w, _d, _b2 in idx.near(px, py, 45.0)})
    half = int(URBAN_WINDOW_M // STEP_M)
    out = []
    from collections import Counter
    cnt: Counter = Counter()
    lo = hi = 0
    for k in range(n_samples):
        while hi < n_samples and hi <= k + half:
            cnt.update(per[hi])
            hi += 1
        while lo < k - half:
            cnt.subtract(per[lo])
            lo += 1
        out.append(sum(1 for v in cnt.values() if v > 0) >= URBAN_MINOR)
    return _min_runs(out, int(AREA_MIN_RUN_M // STEP_M))


def _min_runs(flags: list, min_len: int) -> list:
    """Flip runs shorter than min_len samples to their neighbours' value (shortest first)."""
    out = list(flags)
    for _ in range(4):
        runs = []
        k = 0
        while k < len(out):
            j = k
            while j < len(out) and out[j] == out[k]:
                j += 1
            runs.append((k, j))
            k = j
        short = [(j - i, i, j) for i, j in runs if j - i < min_len and 0 < i and j < len(out)]
        if not short:
            break
        for _n, i, j in sorted(short):
            if i > 0 and j < len(out) and out[i - 1] == out[j]:
                for x in range(i, j):
                    out[x] = out[i - 1]
    return out


def mapbox_intervals(line: Line, matchings: list) -> list:
    """Mapbox Map Matching results -> [(a, b, posted_kmh or None)] on the line's chainage.
    Each annotation pair is placed at its mid-distance along the matched
    geometry and projected onto the route line (monotonic)."""
    out = []
    last_c = 0.0
    for m in matchings or []:
        geom = (m.get("geometry") or {}).get("coordinates") or []
        if len(geom) < 2:
            continue
        gl = Line(geom) if len(geom) >= 2 else None
        ann = []
        for leg in m.get("legs") or []:
            a = leg.get("annotation") or {}
            for sp, dist in zip(a.get("maxspeed") or [], a.get("distance") or []):
                kmh = None
                if isinstance(sp, dict) and sp.get("speed") is not None:
                    kmh = float(sp["speed"]) * (1.609344 if sp.get("unit") == "mph" else 1.0)
                ann.append((float(dist or 0.0), kmh))
        total = sum(d for d, _ in ann)
        if total <= 0 or gl is None:
            continue
        scale = gl.length / total
        acc = 0.0
        for dist, kmh in ann:
            mid = (acc + dist / 2.0) * scale
            acc += dist
            lng, lat, _b = gl.point_at(mid)
            cands = line.candidates(lat, lng, 40.0)
            if not cands:
                continue
            ahead = [c for c in cands if c[1] >= last_c - 50]
            c = min(ahead or cands, key=lambda x: (x[0] + 0.05 * abs(x[1] - last_c)))
            last_c = c[1]
            half = dist * scale / 2.0
            out.append((max(0.0, c[1] - half), min(line.length, c[1] + half), kmh))
    out.sort(key=lambda x: x[0])
    return out


def _value_at(intervals: list, starts: list, ch: float):
    i = bisect.bisect_right(starts, ch) - 1
    best = None
    for j in (i, i - 1, i + 1):
        if 0 <= j < len(intervals):
            a, b, v = intervals[j]
            if a - 1 <= ch <= b + 1:
                if v is not None:
                    return v
                best = best if best is not None else "unknown"
    return None


def decide(cls: Optional[str], tags: dict, forward: bool, urban: bool, mb_posted: Optional[float],
           vclass: str = "bus") -> dict:
    """One point's road limit from the sources, with where it came from and how sure we are."""
    name_ar, name_en = road_name(tags) if tags else ("", "")
    out = {"cls": cls, "area": "urban" if urban else "rural", "name": name_ar, "name_en": name_en,
           "osm": None, "mb": None, "posted": None, "note": None}
    if tags.get("bridge") not in (None, "no"):
        out["struct"] = "bridge"
    elif tags.get("tunnel") not in (None, "no"):
        out["struct"] = "tunnel"
    bus_tag, posted = tag_limits(tags, forward) if tags else (None, None)
    if posted is not None and cls and not plausible(cls, posted):
        out["note"] = f"ignored implausible OSM maxspeed {int(posted)} on a {cls} road"
        posted = None
    if mb_posted is not None and cls and not plausible(cls, mb_posted):
        out["note"] = (out["note"] + "; " if out["note"] else "") + f"ignored implausible Mapbox limit {int(mb_posted)}"
        mb_posted = None
    out["osm"] = int(round(posted)) if posted is not None else None
    out["mb"] = int(round(mb_posted)) if mb_posted is not None else None
    # The road limit IS the posted sign (what OSM / Mapbox / Masar say). A bus
    # sign (maxspeed:bus) is kept apart: the bus rule uses it when switched on.
    out["bus_sign"] = int(round(bus_tag)) if bus_tag is not None else None
    named = named_street(f"{name_ar} {name_en}")
    out["cat"] = category(cls, f"{name_ar} {name_en}", named)
    if posted is not None and mb_posted is not None:
        if abs(posted - mb_posted) < 1:
            return {**out, "kmh": int(round(posted)), "posted": int(round(posted)), "src": "road", "det": "osm+mapbox", "conf": "high"}
        lo = min(posted, mb_posted)
        return {**out, "kmh": int(round(lo)), "posted": int(round(lo)), "src": "road", "det": "lower_of", "conf": "medium"}
    if posted is not None:
        return {**out, "kmh": int(round(posted)), "posted": int(round(posted)), "src": "road", "det": "osm", "conf": "medium"}
    if mb_posted is not None:
        return {**out, "kmh": int(round(mb_posted)), "posted": int(round(mb_posted)), "src": "road", "det": "mapbox", "conf": "medium"}
    # No sign known: the law for this kind of road. "Urban" only for a road
    # NAMED a street (the side-street density flag also marked stretches of
    # motorways and village roads urban, and inferred 40 on roads signed 80).
    out["area"] = "urban" if named else out["area"]
    inf = inferred(cls, named, name_ar + " " + name_en, vclass) if cls else None
    if inf is not None:
        return {**out, "kmh": inf, "src": "road_inferred", "det": "law", "conf": "low"}
    return {**out, "kmh": None, "src": None, "det": None, "conf": "none"}


SEG_KEYS = ("kmh", "src", "det", "conf", "name", "name_en", "cls", "struct", "cat", "bus_sign")
RULES_V = 2          # profile rules version: 2 = posted limits (no bus conversion), no Mapbox junction bleed
MB_MIN_RUN_M = 100.0  # a Mapbox-only value on an untagged way shorter than this is junction bleed


def build_profile(coords: list, ways: Optional[dict], matchings: Optional[list], vclass: str = "bus") -> dict:
    """{segments, corridor, coverage} for a route line from OSM ways (Overpass
    `out body geom`, keyed by id) and Mapbox matchings (either may be None)."""
    line = Line(coords)
    ways = ways or {}
    matched = match_line(line, ways) if ways else [(min(line.length, k * STEP_M), None, True)
                                                  for k in range(max(2, int(line.length // STEP_M) + 1))]
    urban = urban_flags(line, ways, len(matched)) if ways else [False] * len(matched)
    mbi = mapbox_intervals(line, matchings) if matchings else []
    mb_starts = [a for a, _b, _v in mbi]
    raw = []
    for (ch, wid, fwd), urb in zip(matched, urban):
        tags = (ways.get(wid) or {}).get("tags") or {} if wid is not None else {}
        mbv = _value_at(mbi, mb_starts, ch) if mbi else None
        raw.append([ch, wid, fwd, urb, tags, mbv if isinstance(mbv, float) else None])
    _drop_mapbox_bleed(raw)
    pts = []
    for ch, wid, fwd, urb, tags, mbv in raw:
        cls = tags.get("highway") if tags else None
        d = decide(cls, tags, fwd, urb, mbv, vclass)
        d["way"] = wid
        pts.append((ch, d))
    _same_road(pts)
    segs: list = []
    for k, (ch, d) in enumerate(pts):
        a = 0.0 if k == 0 else (pts[k - 1][0] + ch) / 2.0
        b = line.length if k == len(pts) - 1 else (ch + pts[k + 1][0]) / 2.0
        key = tuple(d.get(x) for x in SEG_KEYS)
        if segs and segs[-1]["_key"] == key:
            segs[-1]["b"] = b
            segs[-1]["_ways"].add(d["way"])
            for f in ("osm", "mb", "posted", "note"):
                segs[-1][f] = segs[-1].get(f) or d.get(f)
        else:
            segs.append({**d, "a": a, "b": b, "_key": key, "_ways": {d["way"]}})
    segs = _smooth(_fill_gaps(segs))
    for s in segs:
        s.pop("_key", None)
        s["ways"] = sorted(w for w in s.pop("_ways", set()) if w is not None)[:20]
        s.pop("way", None)
        s["a"], s["b"] = round(s["a"], 1), round(s["b"], 1)
    return {"length_m": round(line.length, 1), "segments": segs, "coverage": coverage(segs, line.length),
            "corridor": corridor(ways, line, urban, vclass)}


def _drop_mapbox_bleed(raw: list) -> None:
    """Mapbox's matched intervals and OSM's ways do not end at exactly the same
    metre: at a junction the previous road's Mapbox value spills a point or two
    onto the next road. On a way OSM leaves UNSIGNED, a Mapbox value that covers
    only a sliver (< MB_MIN_RUN_M) of the way is that spill, not a sign (Abou
    Rawash Road, 12 Dec 2026: 15 m of '40' from the side road before it, then
    spread 3 km as 'the same road's sign'). In place on [ch, wid, fwd, urb, tags, mbv]."""
    k = 0
    n = len(raw)
    while k < n:
        j = k
        while j + 1 < n and raw[j + 1][1] == raw[k][1]:
            j += 1
        wid, tags = raw[k][1], raw[k][4]
        if wid is not None and tags is not None:
            _b, posted = tag_limits(tags, raw[k][2]) if tags else (None, None)
            if posted is None:
                with_mb = [i for i in range(k, j + 1) if raw[i][5] is not None]
                if with_mb and len(with_mb) < (j - k + 1) and len(with_mb) * STEP_M < MB_MIN_RUN_M:
                    for i in with_mb:
                        raw[i][5] = None
        k = j + 1


def _same_road(pts: list) -> None:
    """An unsigned part of a SIGNED road (same name and class) takes that road's
    sign seen within SAME_ROAD_M along the line (medium confidence): the
    agricultural road is not 60 in one village and 80 in the next field just
    because one piece of it carries no tag."""
    signed = [(ch, d) for ch, d in pts if d.get("src") == "road" and (d.get("name") or d.get("name_en"))]
    if not signed:
        return
    chs = [ch for ch, _d in signed]
    for k, (ch, d) in enumerate(pts):
        if d.get("src") != "road_inferred" or not (d.get("name") or d.get("name_en")):
            continue
        i = bisect.bisect_left(chs, ch)
        best = None
        for j in (i - 1, i, i + 1, i - 2, i + 2):
            if 0 <= j < len(signed):
                c2, d2 = signed[j]
                if abs(c2 - ch) <= SAME_ROAD_M and d2.get("cls") == d.get("cls") and                         (d2.get("name"), d2.get("name_en")) == (d.get("name"), d.get("name_en")):
                    if best is None or abs(c2 - ch) < abs(best[0] - ch):
                        best = (c2, d2)
        if best is None:
            # search further along the same road (one direction at a time)
            for step in (-1, 1):
                j = i - 1 if step < 0 else i
                while 0 <= j < len(signed) and abs(signed[j][0] - ch) <= SAME_ROAD_M:
                    c2, d2 = signed[j]
                    if d2.get("cls") == d.get("cls") and (d2.get("name"), d2.get("name_en")) == (d.get("name"), d.get("name_en")):
                        if best is None or abs(c2 - ch) < abs(best[0] - ch):
                            best = (c2, d2)
                        break
                    j += step
        if best is not None:
            b = best[1]
            pts[k] = (ch, {**d, "kmh": b["kmh"], "posted": b.get("posted"), "src": "road", "det": "same_road",
                           "conf": "medium"})


def _fill_gaps(segs: list) -> list:
    """A short unsigned / unmatched gap (a bridge joint, a map gap) between two
    pieces with the SAME signed limit takes that limit: no false 'lower limit'
    for 30 m in the middle of a motorway."""
    for k in range(1, len(segs) - 1):
        s, a, b = segs[k], segs[k - 1], segs[k + 1]
        if s.get("src") in ("road_inferred", None) and s["b"] - s["a"] < GAP_FILL_M and                 a.get("src") == "road" and b.get("src") == "road" and a.get("kmh") == b.get("kmh") and a.get("kmh") is not None:
            keep = {f: s.get(f) for f in ("a", "b", "_ways", "cls", "area", "struct")}
            segs[k] = {**a, **keep, "name": s.get("name") or a.get("name"), "name_en": s.get("name_en") or a.get("name_en"),
                       "det": "gap", "conf": "medium", "osm": None, "mb": None}
            segs[k]["_key"] = tuple(segs[k].get(x) for x in SEG_KEYS)
    return segs


def _smooth(segs: list) -> list:
    """A sliver under SHORT_SEG_M between two pieces with the same limit is junction noise."""
    for _ in range(2):
        out: list = []
        k = 0
        while k < len(segs):
            s = segs[k]
            if out and k + 1 < len(segs) and s["b"] - s["a"] < SHORT_SEG_M and out[-1]["kmh"] == segs[k + 1]["kmh"] \
                    and out[-1]["_key"] == segs[k + 1]["_key"]:
                out[-1]["b"] = segs[k + 1]["b"]
                out[-1]["_ways"] |= segs[k + 1]["_ways"]
                k += 2
                continue
            if out and out[-1]["_key"] == s["_key"]:
                out[-1]["b"] = s["b"]
                out[-1]["_ways"] |= s["_ways"]
            else:
                out.append(s)
            k += 1
        segs = out
    return segs


def coverage(segs: list, length: float) -> dict:
    by: dict = {"tagged": 0.0, "continued": 0.0, "inferred": 0.0, "none": 0.0, "admin": 0.0}
    det: dict = {}
    for s in segs:
        L = s["b"] - s["a"]
        if s.get("src") == "zone":
            by["admin"] += L
        elif s.get("src") == "road" and s.get("det") in ("same_road", "gap"):
            by["continued"] += L
        elif s.get("src") == "road":
            by["tagged"] += L
        elif s.get("src") == "road_inferred":
            by["inferred"] += L
        else:
            by["none"] += L
        det[s.get("det") or "none"] = det.get(s.get("det") or "none", 0.0) + L
    tot = max(1.0, length)
    return {"length_m": round(length, 1), **{f"{k}_m": round(v, 1) for k, v in by.items()},
            **{f"{k}_pct": round(100.0 * v / tot, 1) for k, v in by.items()},
            "by_detail_m": {k: round(v, 1) for k, v in det.items()}}


def corridor(ways: dict, line: Line, urban: list, vclass: str = "bus") -> list:
    """Compact roads around the route (for fixes OFF the line): limit per way."""
    out = []
    for wid, w in ways.items():
        tags = w.get("tags") or {}
        cls = tags.get("highway")
        g = w.get("geometry") or []
        if cls not in ROAD_CLASSES or len(g) < 2:
            continue
        coords = [[round(p["lon"], 6), round(p["lat"], 6)] for p in g if p and "lon" in p]
        bf, pf = tag_limits(tags, True)
        bb, pb = tag_limits(tags, False)
        busv = min([v for v in (bf, bb) if v is not None], default=None)
        posted = min([v for v in (pf, pb) if v is not None], default=None)
        if posted is not None and not plausible(cls, posted):
            posted = None
        name = " ".join(road_name(tags))
        named = named_street(name)
        if posted is not None:
            kmh, src, det, conf = int(round(posted)), "road", "osm", "medium"
        else:
            kmh, src, det, conf = inferred(cls, named, name, vclass), "road_inferred", "law", "low"
        if kmh is None:
            continue
        ar, en = road_name(tags)
        out.append({"id": wid, "cls": cls, "kmh": kmh, "src": src, "det": det, "conf": conf, "name": ar, "name_en": en,
                    "posted": int(round(posted)) if posted is not None else None,
                    "bus_sign": int(round(busv)) if busv is not None else None, "cat": category(cls, name, named),
                    "ow": is_oneway(tags), "c": simplify(coords, 4.0)})
    return out


# ── composing the limit in force along the line ──────────────────────────────
def grace_m(v1_kmh: float, v2_kmh: float) -> float:
    v1, v2 = v1_kmh / 3.6, v2_kmh / 3.6
    return max(GRACE_MIN_M, min(GRACE_MAX_M, (v1 * v1 - v2 * v2) / (2.0 * DECEL)))


def zone_intervals(line: Line, zones: list) -> list:
    """Admin stretches projected onto this line: [(a, b, zone)] where the stretch
    runs along the line (within 30 m, either direction)."""
    out = []
    for z in zones or []:
        coords = z.get("coords") or []
        if len(coords) < 2:
            continue
        zl = Line(coords)
        hits = []
        n = max(2, int(zl.length // 10.0) + 1)
        for k in range(n):
            lng, lat, zb = zl.point_at(min(zl.length, k * 10.0))
            cands = [c for c in line.candidates(lat, lng, 30.0) if angle_diff(c[2], zb) <= 40 or angle_diff(c[2], zb) >= 140]
            if cands:
                hits.append(min(cands)[1])
        if not hits:
            continue
        hits.sort()
        a = b = hits[0]
        for h in hits[1:]:
            if h - b <= 60.0:
                b = h
            else:
                if b - a >= 10:
                    out.append((a, b, z))
                a = b = h
        if b - a >= 10:
            out.append((a, b, z))
    return out


def bus_limit(road: dict) -> Optional[int]:
    """The legal bus limit for this road (a bus sign first, else Article 49 by category)."""
    if road.get("bus_sign"):
        return int(road["bus_sign"])
    return BUS_LAW.get(road.get("cat") or "")


def driver_sign_applied() -> bool:
    """DRIVER_SIGN_APPLIED (default on): the driver app gets the posted sign
    (road_kmh) next to the applied limit and the server's own over-margin for
    its "slow down" cue."""
    import os
    return os.getenv("DRIVER_SIGN_APPLIED", "1").strip().lower() not in ("0", "false", "off", "no")


def in_force(road: Optional[dict], cap: Optional[dict]) -> dict:
    """The ONE rule for the limit in force at a point, from the road there and
    the trip's caps:
      road limit   = the posted sign (or the admin's stretch, or the law for
                     this kind of road when no sign is known);
      bus rule     = only when the org switched it on (cap.bus_law): the legal
                     bus limit for this road's category, if LOWER than the road;
      hard caps    = a fleet maximum the admin SET, route / bus / driver limits;
      fallback     = the default fleet maximum, ONLY where no road limit is known.
    The lowest wins (a tie goes to the road). Returns {kmh, src, road_kmh, bus_kmh}."""
    road = road or {}
    cap = cap or {}
    r = road.get("kmh")
    rs = road.get("src")
    if r is not None and rs in ("road", "road_inferred") and not posted_limits_on():
        r = bus_from_posted(r) if rs == "road" else r  # legacy (POSTED_LIMITS=0)
    bus = None
    if r is not None and cap.get("bus_law") and rs != "zone":
        b = bus_limit(road)
        if b is not None and b < r:
            bus = b
    cands = []
    if r is not None:
        cands.append((float(r), 0, rs))
    if bus is not None:
        cands.append((float(bus), 1, "bus_law"))
    if cap.get("kmh") is not None:
        cands.append((float(cap["kmh"]), 2, cap.get("src")))
    if not cands and cap.get("fallback") is not None:
        cands.append((float(cap["fallback"]), 3, "default"))
    if not cands:
        return {"kmh": None, "src": None, "road_kmh": r, "bus_kmh": bus}
    kmh, _rank, src = min(cands)
    kmh = int(kmh) if float(kmh).is_integer() else kmh
    return {"kmh": kmh, "src": src, "road_kmh": r, "bus_kmh": bus}


def compose(segments: list, length: float, zones_on_line: list, cap: Optional[dict], grace: bool = True) -> list:
    """The limit IN FORCE along the line: road limit (admin stretch > map data >
    law), then min with the cap, then a grace distance after every drop.
    cap = {"kmh", "src", "fleet"} (fleet = the fleet maximum, for the 'above the
    fleet maximum' flag). Returns segments with kmh, src, conf, road, cap, grace."""
    bps = {0.0, length}
    for s in segments:
        bps.update((s["a"], s["b"]))
    for a, b, _z in zones_on_line:
        bps.update((a, b))
    bps = sorted(x for x in bps if 0.0 <= x <= length)
    seg_starts = [s["a"] for s in segments]
    out: list = []
    for a, b in zip(bps, bps[1:]):
        if b - a < 0.5:
            continue
        mid = (a + b) / 2.0
        i = bisect.bisect_right(seg_starts, mid) - 1
        base = segments[i] if 0 <= i < len(segments) and segments[i]["a"] <= mid <= segments[i]["b"] + 0.5 else None
        road = dict(base or {"kmh": None, "src": None, "conf": "none", "det": None})
        zs = [z for za, zb, z in zones_on_line if za <= mid <= zb]
        if zs:
            z = min(zs, key=lambda q: q["limit_kmh"])
            road = {**road, "map_kmh": road.get("kmh"), "kmh": int(z["limit_kmh"]), "src": "zone", "det": "admin",
                    "conf": "high", "zone_id": z.get("id"), "zone_name": z.get("name")}
        lim = in_force(road, cap)
        kmh, src, r_kmh = lim["kmh"], lim["src"], lim["road_kmh"]
        c_kmh = cap.get("kmh") if cap else None
        piece = {"a": a, "b": b, "kmh": kmh, "src": src, "road_kmh": r_kmh, "road_src": road.get("src"),
                 "conf": road.get("conf") if src == road.get("src") else "high",
                 "det": road.get("det"), "name": road.get("name") or "", "name_en": road.get("name_en") or "",
                 "cls": road.get("cls"), "posted": road.get("posted"), "osm": road.get("osm"), "mb": road.get("mb"),
                 "map_kmh": road.get("map_kmh"), "zone_id": road.get("zone_id"), "zone_name": road.get("zone_name"),
                 "struct": road.get("struct"), "note": road.get("note"), "area": road.get("area"),
                 "cat": road.get("cat"), "bus_kmh": lim["bus_kmh"],
                 "cap": c_kmh, "cap_src": cap.get("src") if cap else None, "grace": False,
                 "ways": list(road.get("ways") or [])}
        if out and all(out[-1].get(k) == piece.get(k) for k in ("kmh", "src", "road_kmh", "road_src", "name", "zone_id", "det", "conf", "bus_kmh")):
            out[-1]["b"] = b
            out[-1]["ways"] = sorted(set(out[-1]["ways"]) | set(piece["ways"]))[:40]
        else:
            out.append(piece)
    if grace:
        out = _apply_grace(out)
    return out


def _apply_grace(segs: list) -> list:
    res: list = []
    for s in segs:
        prev = res[-1] if res else None
        if prev and prev["kmh"] is not None and s["kmh"] is not None and s["kmh"] < prev["kmh"]:
            g = grace_m(prev["kmh"], s["kmh"])
            ga = s["a"]
            gb = min(s["b"], s["a"] + g)
            res.append({**s, "a": ga, "b": gb, "kmh": prev["kmh"], "src": prev["src"], "grace": True,
                        "grace_to": s["kmh"], "conf": prev.get("conf")})
            if gb < s["b"]:
                res.append({**s, "a": gb})
        else:
            res.append(dict(s))
    return res


def at(eff: list, starts: list, ch: float) -> Optional[dict]:
    i = bisect.bisect_right(starts, ch) - 1
    if 0 <= i < len(eff):
        return eff[i]
    return eff[0] if eff else None


# ── corridor index (fixes off the line) ─────────────────────────────────────
class Corridor:
    def __init__(self, line: Line, ways: list):
        self.ways = {w["id"]: w for w in ways}
        self.idx = _SegIndex(line, {w["id"]: {"geometry": [{"lon": c[0], "lat": c[1]} for c in w["c"]]} for w in ways})
        self.line = line

    def nearest(self, lat: float, lng: float, heading: Optional[float], radius: float = CORRIDOR_R) -> Optional[tuple]:
        px, py = self.line.to_xy(lng, lat)
        best = None
        for wid, d, sb in self.idx.near(px, py, radius):
            w = self.ways[wid]
            if heading is not None:
                dd = angle_diff(sb, heading)
                if not ((dd <= 45 and w["ow"] >= 0) or (dd >= 135 and w["ow"] <= 0)):
                    continue
            if best is None or d < best[1]:
                best = (w, d)
        return best


# ── per-trip limiter (ping path) ─────────────────────────────────────────────
class TripLimiter:
    """The limit in force at each fix of a trip window, called in time order
    (episodes.find_episodes does). Keeps continuity along the line between
    fixes. `info[t]` holds the full answer for every fix (source, road, ...)."""

    def __init__(self, cap: Optional[dict], line: Optional[Line] = None, eff: Optional[list] = None,
                 corridor_idx: Optional[Corridor] = None, zones: Optional[list] = None):
        self.cap = cap
        self.line = line
        self.eff = eff or []
        self.starts = [s["a"] for s in self.eff]
        self.corr = corridor_idx
        self.zone_lines = [(z, Line(z["coords"])) for z in (zones or []) if len(z.get("coords") or []) >= 2]
        self.prev: Optional[tuple] = None  # (t, chainage, speed m/s)
        self.alt_streak = 0
        self.alt_id = self.alt_name = None  # the road alongside counted by alt_streak (the SAME road, fix after fix)
        self.last_applied: Optional[tuple] = None  # (t, kmh, info) off-line grace
        self.info: dict = {}

    def reset(self) -> None:
        """Forget the continuity state (a new window of fixes starts)."""
        self.prev = None
        self.alt_streak = 0
        self.alt_id = self.alt_name = None
        self.last_applied = None

    def _cap_info(self, why: str) -> Optional[dict]:
        """No road known here: the hard caps, else the default fallback."""
        lim = in_force(None, self.cap)
        if lim["kmh"] is None:
            return None
        return {"kmh": lim["kmh"], "src": lim["src"], "conf": "high", "on": why, "name": "", "name_en": "",
                "road_kmh": None, "cap": (self.cap or {}).get("kmh"), "cap_src": (self.cap or {}).get("src")}

    def _with_cap(self, road: dict, on: str) -> dict:
        lim = in_force(road, self.cap)
        c = (self.cap or {}).get("kmh")
        out = {**road, "on": on, "kmh": lim["kmh"], "src": lim["src"], "road_kmh": lim["road_kmh"],
               "road_src": road.get("src"), "bus_kmh": lim["bus_kmh"], "cap": c, "cap_src": (self.cap or {}).get("src")}
        if lim["src"] != road.get("src"):
            out["conf"] = "high"
        return out

    def __call__(self, p: dict) -> Optional[float]:
        info = self.resolve(p)
        self.info[p["recorded_dt"]] = info
        return info.get("kmh") if info else None

    def resolve(self, p: dict) -> Optional[dict]:
        t = p["recorded_dt"]
        lat, lng = p.get("lat"), p.get("lng")
        try:
            spd = float(p.get("speed")) if p.get("speed") is not None else None
        except (TypeError, ValueError):
            spd = None
        hd = p.get("heading")
        try:
            hd = float(hd) if hd is not None and spd is not None and spd >= 3.0 else None
        except (TypeError, ValueError):
            hd = None
        if lat is None or lng is None:
            return self._cap_info("none")
        if self.line is None or not self.eff:
            return self._cap_info("no_profile")
        cands = self.line.candidates(lat, lng, 80.0)
        if hd is not None:
            cands = [c for c in cands if angle_diff(c[2], hd) <= 70.0]
        exp = None
        if self.prev is not None:
            dt = (t - self.prev[0]).total_seconds()
            if 0 <= dt <= 120:
                v = spd if spd is not None else (self.prev[2] or 0.0)
                exp = self.prev[1] + v * dt
        if cands:
            if exp is not None:
                best = min(cands, key=lambda c: c[0] + 0.3 * max(0.0, abs(c[1] - exp) - 60.0))
            else:
                best = min(cands)
        else:
            best = None
        if best is not None and best[0] <= ON_LINE_M:
            ch = best[1]
            if exp is not None and abs(ch - exp) > max(600.0, 5 * (spd or 10.0) * 5) and \
                    (t - self.prev[0]).total_seconds() <= 30:
                ch = exp  # a GPS jump along the line: keep the expected position
            self.prev = (t, ch, spd)
            seg = at(self.eff, self.starts, ch)
            res = {**seg, "on": "line", "c": round(ch, 1), "d": round(best[0], 1)}
            # a road running alongside, clearly closer and in the same direction
            if self.corr is not None and best[0] > 12.0:
                alt = self.corr.nearest(lat, lng, hd, radius=best[0] - PARALLEL_GAIN_M)
                if alt is not None and alt[0]["id"] not in (seg.get("ways") or []) and alt[0].get("name") != seg.get("name"):
                    # only the same road two fixes running takes over: a street
                    # crossing at a junction is nearest for one fix, then gone
                    same = alt[0]["id"] == self.alt_id or (alt[0].get("name") and alt[0].get("name") == self.alt_name)
                    self.alt_streak = self.alt_streak + 1 if same or self.alt_id is None else 1
                    self.alt_id, self.alt_name = alt[0]["id"], alt[0].get("name")
                    if self.alt_streak >= 2:
                        w = alt[0]
                        res = {**self._with_cap({"kmh": w["kmh"], "src": w["src"], "det": w["det"], "conf": w["conf"],
                                                 "name": w["name"], "name_en": w["name_en"], "cls": w["cls"],
                                                 "cat": w.get("cat"), "bus_sign": w.get("bus_sign"), "posted": w.get("posted")}, "parallel"),
                               "c": round(ch, 1), "d": round(best[0], 1)}
                else:
                    self.alt_streak, self.alt_id, self.alt_name = 0, None, None
            else:
                self.alt_streak, self.alt_id, self.alt_name = 0, None, None
            return self._grace_offline(t, res, on_line=True)
        # off the line: an admin stretch, a corridor road, else the caps
        for z, zl in self.zone_lines:
            zc = zl.candidates(lat, lng, CORRIDOR_R)
            if zc:
                return self._grace_offline(t, self._with_cap({"kmh": int(z["limit_kmh"]), "src": "zone", "det": "admin",
                                                              "conf": "high", "name": z.get("name") or "", "name_en": z.get("name") or "",
                                                              "zone_id": z.get("id")}, "zone"))
        if self.corr is not None:
            near = self.corr.nearest(lat, lng, hd)
            if near is not None:
                w = near[0]
                return self._grace_offline(t, self._with_cap({"kmh": w["kmh"], "src": w["src"], "det": w["det"], "conf": w["conf"],
                                                              "name": w["name"], "name_en": w["name_en"], "cls": w["cls"],
                                                 "cat": w.get("cat"), "bus_sign": w.get("bus_sign"), "posted": w.get("posted")}, "corridor"))
        return self._grace_offline(t, self._cap_info("off_route"))

    def _grace_offline(self, t, res: Optional[dict], on_line: bool = False) -> Optional[dict]:
        """Off the line there is no chainage: a lower limit starts OFFLINE_GRACE_S
        after it was first seen (on the line the grace is in the profile)."""
        if res is None:
            return None
        last = self.last_applied
        if not on_line and last is not None and res.get("kmh") is not None and last[1] is not None \
                and res["kmh"] < last[1] and (t - last[0]).total_seconds() <= OFFLINE_GRACE_S:
            out = {**last[2], "grace": True, "grace_to": res["kmh"]}
            return out
        if last is None or res.get("kmh") != last[1]:
            self.last_applied = (t, res.get("kmh"), res)
        return res


# ── plain-language explanation (admin) ──────────────────────────────────────
SRC_LABEL = {  # short labels for event texts: (en, ar)
    "road": ("road limit", "حد الطريق"),
    "road_inferred": ("legal limit for this road", "الحد القانوني لهذا الطريق"),
    "zone": ("limit set for this stretch", "الحد المحدد لهذا الجزء من الطريق"),
    "route": ("limit for this route", "حد هذا المسار"),
    "org": ("fleet maximum", "الحد الأقصى للأسطول"),
    "default": ("default limit, no road limit known here", "الحد الافتراضي، لا يُعرف حد لهذا الطريق"),
    "bus_law": ("bus legal limit, Article 49", "الحد القانوني للحافلات، المادة ٤٩"),
    "vehicle": ("limit for this bus", "حد هذه الحافلة"),
    "driver": ("limit for this driver", "حد هذا السائق"),
    "rule": ("fleet maximum", "الحد الأقصى للأسطول"),
}
DET_LABEL = {
    "osm+mapbox": ("two map sources agree", "مصدرا الخرائط متفقان"),
    "lower_of": ("map sources differ; the lower one is used", "مصادر الخرائط مختلفة، فيُستخدم الأقل"),
    "osm": ("OpenStreetMap", "خرائط OpenStreetMap"),
    "mapbox": ("Mapbox", "خرائط Mapbox"),
}
CONF_AR = {"high": "ثقة عالية", "medium": "ثقة متوسطة", "low": "ثقة منخفضة", "none": "لا توجد بيانات"}
CONF_EN = {"high": "high confidence", "medium": "medium confidence", "low": "low confidence", "none": "no data"}


def explain(s: dict) -> tuple:
    """One plain sentence: which limit applies here and why (EN, AR)."""
    def _i(v):
        return int(round(float(v))) if v is not None else None
    k = _i(s.get("kmh"))
    if k is None:
        return ("No limit applies here (speeding is not logged).", "لا يوجد حد هنا (لا يُسجَّل تجاوز السرعة).")
    s = {**s, "road_kmh": _i(s.get("road_kmh")), "cap": _i(s.get("cap")), "map_kmh": _i(s.get("map_kmh")),
         "grace_to": _i(s.get("grace_to")), "posted": _i(s.get("posted"))}
    kA = ar_num(int(k))
    src = s.get("src")
    road = s.get("road_kmh")
    cap = s.get("cap")
    if s.get("grace"):
        to = s.get("grace_to")
        return (f"Here the limit is still {k} km/h: the limit drops to {to} km/h just before, and the bus gets this distance to slow down gently.",
                f"الحد هنا ما زال {kA} كم/س: الحد ينخفض إلى {ar_num(int(to))} كم/س قبل هذه النقطة مباشرة، وتُعطى الحافلة هذه المسافة لتخفف سرعتها بهدوء.")
    if src == "bus_law":
        why_en = f"a bus sign of {k} km/h" if s.get("bus_sign") else "the legal limit for buses on this kind of road (Article 49, as amended by Decree 1437/2021)"
        why_ar = f"لافتة الحافلات {kA} كم/س" if s.get("bus_sign") else "الحد القانوني للحافلات على هذا النوع من الطرق (المادة ٤٩ المعدّلة بالقرار ١٤٣٧ لسنة ٢٠٢١)"
        return (f"Here the limit is {k} km/h: the road is signed {road} km/h, and your bus rule applies {why_en}.",
                f"الحد هنا {kA} كم/س: لافتة الطريق {ar_num(int(road))} كم/س، وقاعدة الحافلات المفعّلة عندك تطبّق {why_ar}.")
    if src == "default":
        return (f"Here the limit is {k} km/h: no speed limit is known for this road, so the default limit applies (set a fleet maximum to change it).",
                f"الحد هنا {kA} كم/س: لا يُعرف حد سرعة لهذا الطريق، فيُطبَّق الحد الافتراضي (يمكنك تحديد حد أقصى للأسطول لتغييره).")
    if src in ("org", "route", "vehicle", "driver", "rule"):
        en_l, ar_l = SRC_LABEL[src]
        if road is not None and road > k:
            return (f"Here the limit is {k} km/h: the {en_l}; the road itself allows {road} km/h.",
                    f"الحد هنا {kA} كم/س: {ar_l}، والطريق نفسه يسمح بـ{ar_num(int(road))} كم/س.")
        if road is None:
            return (f"Here the limit is {k} km/h: the {en_l} (no road limit is known here).",
                    f"الحد هنا {kA} كم/س: {ar_l} (لا يُعرف حد للطريق هنا).")
        return (f"Here the limit is {k} km/h: the {en_l}.", f"الحد هنا {kA} كم/س: {ar_l}.")
    tail_en = f" Your fleet maximum is {cap} km/h." if cap is not None and cap > k else ""
    tail_ar = f" والحد الأقصى للأسطول {ar_num(int(cap))} كم/س." if cap is not None and cap > k else ""
    if src == "zone":
        was = s.get("map_kmh")
        w_en = f" (map data said {was} km/h)" if was is not None and was != k else ""
        w_ar = f" (بيانات الخرائط كانت {ar_num(int(was))} كم/س)" if was is not None and was != k else ""
        return (f"Here the limit is {k} km/h: the limit you set for this stretch{w_en}.{tail_en}",
                f"الحد هنا {kA} كم/س: الحد الذي حددته لهذا الجزء من الطريق{w_ar}.{tail_ar}")
    if src == "road_inferred":
        return (f"Here the limit is {k} km/h: no speed sign is known for this road, so the legal limit for this type of road applies (Article 49).{tail_en}",
                f"الحد هنا {kA} كم/س: لا توجد لافتة سرعة معروفة لهذا الطريق، فيُطبَّق الحد القانوني لهذا النوع من الطرق (المادة ٤٩).{tail_ar}")
    det = s.get("det")
    if det in ("same_road", "gap"):
        p_en = f" ({s.get('posted')} km/h on the sign)" if s.get("posted") and s.get("posted") != k else ""
        p_ar = f" ({ar_num(int(s.get('posted')))} كم/س على اللافتة)" if s.get("posted") and s.get("posted") != k else ""
        return (f"Here the limit is {k} km/h: no speed sign is known exactly here, so the sign of this same road nearby applies{p_en}.{tail_en}",
                f"الحد هنا {kA} كم/س: لا توجد لافتة سرعة معروفة في هذه النقطة بالضبط، فيُطبَّق حد لافتة نفس الطريق القريبة{p_ar}.{tail_ar}")
    d_en, d_ar = DET_LABEL.get(det, ("map data", "بيانات الخرائط"))
    return (f"Here the limit is {k} km/h: the road's speed limit ({d_en}, {CONF_EN.get(s.get('conf'), '')}).{tail_en}",
            f"الحد هنا {kA} كم/س: حد سرعة الطريق ({d_ar}، {CONF_AR.get(s.get('conf'), '')}).{tail_ar}")


def caps_for(trip: dict, rules: list, settings: dict, route_cap: Optional[float]) -> Optional[dict]:
    """The strictest cap for this trip: fleet maximum (Edit Logs; legacy org rule;
    default), this route's limit, this bus's / driver's limits. None = speeding
    is switched off (nothing is logged). Returns {kmh, src, fleet, fleet_src}."""
    s = settings.get("speeding") or {}

    def _targeted(r):
        return r.get("target_kind") in ("vehicles", "drivers") and bool(r.get("target_ids"))
    typed = [r for r in rules or [] if r.get("type") == "speeding" and r.get("threshold") is not None]
    fleet = fleet_src = None
    if s.get("explicit"):
        if not s.get("enabled"):
            return None
        if s.get("threshold") is not None:
            fleet, fleet_src = float(s["threshold"]), "org"
    else:
        legacy = [r for r in typed if not _targeted(r)]
        if legacy:
            fleet, fleet_src = min(float(r["threshold"]) for r in legacy), "org"
        elif s.get("enabled", True) and s.get("threshold") is not None:
            fleet, fleet_src = float(s["threshold"]), "default"
    cands = []
    for r in typed:
        if not _targeted(r):
            continue
        kind = r.get("target_kind")
        ids = r.get("target_ids") or []
        if kind == "vehicles" and trip.get("vehicle_id") in ids:
            cands.append((float(r["threshold"]), 0, "vehicle"))
        elif kind == "drivers" and trip.get("driver_id") in ids:
            cands.append((float(r["threshold"]), 1, "driver"))
    if route_cap is not None:
        cands.append((float(route_cap), 2, "route"))
    if fleet is not None:
        cands.append((fleet, 3, fleet_src))
    if not cands:
        return None
    pol = settings.get("_speed_policy") or {}
    bus_law = bool(pol.get("bus_law", False))
    fallback = None
    if fleet_src == "default" and posted_limits_on():
        # An unset fleet maximum is not a cap: it applies only where no road
        # limit is known (12 Dec 2026: it silently turned 120 roads into 80).
        cands = [c for c in cands if c[2] != "default"]
        fallback, fleet = fleet, None
    if not cands:
        return {"kmh": None, "src": None, "fleet": None, "fleet_src": fleet_src, "fallback": fallback, "bus_law": bus_law}
    kmh, _rank, src = min(cands)
    return {"kmh": kmh, "src": src, "fleet": fleet, "fleet_src": fleet_src, "fallback": fallback, "bus_law": bus_law}
