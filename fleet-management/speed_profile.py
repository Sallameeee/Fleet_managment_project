"""Road speed-limit PROFILES per route (alerts Task 4) — fetched in the
background, stored, cached in memory. The ping path ONLY reads the in-memory
cache: no provider is ever called while GPS fixes are ingested, so a slow or
dead provider can never slow down or break tracking.

Build (one route, background thread, one at a time):
  1. OpenStreetMap via Overpass: the roads within 45 m of the route line (all
     classes, to read the line's own road) and the major roads within 250 m
     (for a bus that leaves the line), tags + geometry only. Mirrors are tried
     in order (OVERPASS_URLS, the last one that answered first); a piece every
     mirror refuses is split in half and asked again.
  2. Mapbox Map Matching on the line resampled every 150 m, 100 points per
     request (a 150 km route = 7 requests), counted in the SAME monthly budget
     as the ETA (mapbox_eta: MAPBOX_MONTHLY_CAP, half the free tier).
  3. speed_limits.build_profile -> segments along the line + coverage +
     corridor roads; stored in `route_speed_profiles` (migration 059).
  A provider that fails is skipped (the other one, then the law by road class,
  then the caps keep working). A refresh that fails never overwrites a good
  profile. Refresh: when the line changes (line hash), every 30 days (map data
  changes; Mapbox values are not kept longer), and failed / partial builds are
  retried with back-off.

Cost: Overpass is free; Mapbox ~1 request per 20 km of route per build, i.e. a
few hundred requests a month for a whole fleet — far inside the free tier.
Flag: ROAD_SPEED_LIMITS=0 switches road limits off everywhere (caps only).
"""

from __future__ import annotations

import hashlib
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

import speed_limits as SL

log = logging.getLogger("speed_profile")

TABLE = "route_speed_profiles"
ZONES = "speed_zones"
OVERPASS_URLS = [u.strip() for u in os.getenv(
    "OVERPASS_URLS",
    "https://overpass-api.de/api/interpreter,https://maps.mail.ru/osm/tools/overpass/api/interpreter,"
    "https://overpass.private.coffee/api/interpreter,https://overpass.kumi.systems/api/interpreter").split(",") if u.strip()]
OVERPASS_TIMEOUT_S = int(os.getenv("OVERPASS_TIMEOUT_S", "90"))   # per request; a piece that times out is split
OVERPASS_429_RETRIES = int(os.getenv("OVERPASS_429_RETRIES", "3"))  # rate-limited: wait and ask the same mirror again
NEAR_R, WIDE_R = 45, 250
HW_ALL = ("motorway|trunk|primary|secondary|tertiary|unclassified|residential|service|living_street|road|"
          "motorway_link|trunk_link|primary_link|secondary_link|tertiary_link")
HW_MAJOR = "motorway|trunk|primary|secondary|motorway_link|trunk_link|primary_link|secondary_link"
CHUNK_PTS = 40
_good_mirror: dict = {"url": None}  # the last mirror that answered is tried first
MAPBOX_URL = "https://api.mapbox.com/matching/v5/mapbox/driving/"
MAPBOX_STEP_M = 150.0
REFRESH_DAYS = 30
RETRY_MIN = (10, 60, 360, 1440)   # failed / partial builds: back-off
CACHE_TTL_S = 300
ZONE_TTL_S = 60
UA = "RouteMind-Fleet/1.0 (road speed limits)"

_executor = ThreadPoolExecutor(max_workers=1, thread_name_prefix="speed-profile")
_pending: set = set()
_lock = threading.Lock()
_prof_cache: dict = {}     # route_id -> (monotonic, row|None)
_compiled: dict = {}       # (route_id, built_at, line_hash) -> (Line, Corridor)
_eff_cache: dict = {}      # key -> eff list
_zone_cache: dict = {}     # org_id -> (monotonic, [zones])
_zone_iv_cache: dict = {}  # (line_hash, zones sig) -> intervals
_hash_cache: dict = {}     # (route_id, n, first, last) -> hash
status: dict = {"builds": 0, "last_build_at": None, "last_error": None, "maintenance_at": None}


def enabled() -> bool:
    return os.getenv("ROAD_SPEED_LIMITS", "1") != "0"


def _now() -> datetime:
    return datetime.now(timezone.utc)


def _db():
    from database import supabase
    return supabase


def line_hash(coords: list) -> str:
    s = json.dumps([[round(c[0], 6), round(c[1], 6)] for c in coords], separators=(",", ":"))
    return hashlib.md5(s.encode()).hexdigest()


def line_hash_cached(route_id: str, coords: list) -> str:
    key = (route_id, len(coords), tuple(coords[0]), tuple(coords[-1]), tuple(coords[len(coords) // 2]))
    h = _hash_cache.get(key)
    if h is None:
        if len(_hash_cache) > 512:
            _hash_cache.clear()
        h = _hash_cache[key] = line_hash(coords)
    return h


def policy(settings: Optional[dict]) -> dict:
    """The org's speed policy (organizations.log_settings.speed_policy), with defaults."""
    p = (settings or {}).get("_speed_policy") or {}
    return {"road_limits": bool(p.get("road_limits", True)), "driver_display": bool(p.get("driver_display", True)),
            "grace": bool(p.get("grace", True)), "bus_law": bool(p.get("bus_law", False))}


def rules_v(row: Optional[dict]) -> int:
    src = (row or {}).get("sources") or {}
    try:
        return int(src.get("rules_v") or 1) if isinstance(src, dict) else 1
    except (TypeError, ValueError):
        return 1


def segments_of(row: dict) -> list:
    """The road limits of a stored profile in today's terms. A rules-1 profile
    stored the sign already turned into a 'bus limit' (120 -> 100); until it is
    rebuilt, its signed pieces go back to the posted sign."""
    segs = row.get("segments") or []
    if rules_v(row) >= SL.RULES_V:
        return segs
    out = []
    for x in segs:
        if x.get("src") == "road" and x.get("posted"):
            x = {**x, "kmh": int(x["posted"])}
        out.append(x)
    return out


def driver_display(settings: Optional[dict]) -> bool:
    """Show the limit in the driver app: the org's switch AND the server switch
    (SPEED_LIMIT_DRIVER_UI=0 hides it for everyone)."""
    return policy(settings)["driver_display"] and os.getenv("SPEED_LIMIT_DRIVER_UI", "1") != "0"


# ── providers ───────────────────────────────────────────────────────────────
def _resample(coords: list, step_m: float) -> list:
    out = [coords[0]]
    acc = 0.0
    for a, b in zip(coords, coords[1:]):
        kx = 111_320.0 * math.cos(math.radians(a[1]))
        acc += math.hypot((b[0] - a[0]) * kx, (b[1] - a[1]) * 110_574.0)
        if acc >= step_m:
            out.append(b)
            acc = 0.0
    if out[-1] != coords[-1]:
        out.append(coords[-1])
    return out


def _overpass(query: str) -> dict:
    """One query, mirror by mirror (the last one that answered first). A 502 /
    429 / timeout moves on at once; all mirrors failing raises."""
    last = None
    urls = sorted(OVERPASS_URLS, key=lambda u: 0 if u == _good_mirror["url"] else 1)
    for url in urls:
        for attempt in range(OVERPASS_429_RETRIES + 1):
            req = urllib.request.Request(url, data=urllib.parse.urlencode({"data": query}).encode(),
                                         headers={"User-Agent": UA})
            try:
                with urllib.request.urlopen(req, timeout=OVERPASS_TIMEOUT_S) as r:
                    data = json.loads(r.read().decode("utf-8"))
                if "elements" in data and not str(data.get("remark") or "").lower().startswith("runtime error"):
                    _good_mirror["url"] = url
                    return data
                last = RuntimeError(f"{url}: {str(data.get('remark'))[:80]}")
                break
            except urllib.error.HTTPError as exc:
                last = exc
                # 429 = "you asked too often": waiting is the answer, not more
                # (smaller) queries elsewhere. Honour Retry-After when given.
                # A 502/503/504 is the same server busy for a moment.
                if exc.code in (429, 502, 503, 504) and attempt < OVERPASS_429_RETRIES:
                    try:
                        wait = float(exc.headers.get("Retry-After") or 0)
                    except (TypeError, ValueError):
                        wait = 0.0
                    time.sleep(min(120.0, wait or 20.0 * (attempt + 1)))
                    continue
                log.info("overpass %s failed: %s", url, str(exc)[:120])
                break
            except Exception as exc:  # next mirror
                last = exc
                log.info("overpass %s failed: %s", url, str(exc)[:120])
                break
    raise RuntimeError(f"all Overpass mirrors failed: {str(last)[:160]}")


def fetch_osm(coords: list, deadline_s: float = float(os.getenv("OVERPASS_DEADLINE_S", "1200"))) -> dict:
    """{way_id: element} for the roads along a route line. A piece that every
    mirror refuses (504 / timeout in a dense city) is split in half and asked
    again, down to a few hundred metres, so one heavy stretch never sinks the
    whole route. Raises only when a smallest piece still fails, or past the
    deadline: a profile is never built from half the map."""
    s = SL.simplify(coords, 15.0)
    ways: dict = {}
    t_end = time.monotonic() + deadline_s
    todo = [s[i:i + CHUNK_PTS] for i in range(0, max(1, len(s) - 1), CHUNK_PTS - 1)]
    todo = [c for c in todo if len(c) >= 2]
    head = f'[out:json][timeout:{OVERPASS_TIMEOUT_S - 10}];'
    while todo:
        ch = todo.pop(0)
        poly = ",".join(f"{c[1]:.6f},{c[0]:.6f}" for c in ch)
        try:
            got = []
            for q in (f'{head}way(around:{NEAR_R},{poly})["highway"~"^({HW_ALL})$"];out tags geom qt;',
                      f'{head}way(around:{WIDE_R},{poly})["highway"~"^({HW_MAJOR})$"];out tags geom qt;'):
                if time.monotonic() > t_end:
                    raise RuntimeError("OpenStreetMap fetch deadline reached")
                got.extend(_overpass(q).get("elements", []))
                time.sleep(1.0)  # polite to the free public servers
        except Exception:
            if len(ch) <= 4 or time.monotonic() > t_end:
                raise
            mid = len(ch) // 2
            todo[:0] = [ch[:mid + 1], ch[mid:]]
            continue
        for e in got:
            if e.get("type") == "way":
                ways[e["id"]] = {"tags": e.get("tags") or {}, "geometry": [g for g in (e.get("geometry") or []) if g]}
    return ways


def fetch_mapbox(coords: list) -> Optional[list]:
    """Map Matching results (with maxspeed annotations) or None (no token / budget / error)."""
    import mapbox_eta
    tok = mapbox_eta.token()
    if not tok or os.getenv("ROAD_LIMITS_MAPBOX", "1") == "0":
        return None
    pts = _resample(coords, MAPBOX_STEP_M)
    out = []
    for i in range(0, max(1, len(pts) - 1), 99):
        ch = pts[i:i + 100]
        if len(ch) < 2:
            break
        if not mapbox_eta._count_call():
            raise RuntimeError("Mapbox monthly budget reached")
        q = urllib.parse.urlencode({"access_token": tok, "annotations": "maxspeed,distance", "overview": "full",
                                    "geometries": "geojson", "tidy": "false", "radiuses": ";".join(["25"] * len(ch))})
        url = MAPBOX_URL + ";".join(f"{c[0]:.6f},{c[1]:.6f}" for c in ch) + "?" + q
        with urllib.request.urlopen(urllib.request.Request(url, headers={"User-Agent": UA}), timeout=20) as r:
            d = json.loads(r.read().decode("utf-8"))
        if d.get("code") != "Ok":
            raise RuntimeError(f"Mapbox: {d.get('code')} {str(d.get('message'))[:80]}")
        out.extend(d.get("matchings") or [])
    return out


# ── build / store ───────────────────────────────────────────────────────────
def _load_row(route_id: str, cols: str = "*") -> Optional[dict]:
    try:
        rows = _db().table(TABLE).select(cols).eq("route_id", route_id).limit(1).execute().data
        return rows[0] if rows else None
    except Exception:
        return None


def build(route_id: str, reason: str = "", fetch_osm_fn=None, fetch_mapbox_fn=None) -> dict:
    """Build and store one route's profile. Never raises."""
    t0 = time.time()
    try:
        rr = _db().table("routes").select("id, org_id, geometry").eq("id", route_id).limit(1).execute().data
        if not rr:
            return {"route_id": route_id, "status": "missing"}
        from gps_filter import route_line_coords
        coords = route_line_coords(rr[0].get("geometry"))
        old = _load_row(route_id)
        now = _now()
        base = {"route_id": route_id, "org_id": rr[0]["org_id"], "updated_at": now.isoformat()}
        if not coords:
            row = {**base, "status": "no_line", "line_hash": None, "segments": [], "corridor": [], "coverage": {},
                   "sources": {"reason": reason}, "built_at": now.isoformat(),
                   "next_refresh_at": (now + timedelta(days=REFRESH_DAYS)).isoformat(), "attempts": 0, "last_error": None}
            _store(row)
            return {"route_id": route_id, "status": "no_line"}
        h = line_hash(coords)
        sources: dict = {"reason": reason, "osm": None, "mapbox": None}
        ways = matchings = None
        try:
            ways = (fetch_osm_fn or fetch_osm)(coords)
            sources["osm"] = {"ok": True, "ways": len(ways)}
        except Exception as exc:
            sources["osm"] = {"ok": False, "error": str(exc)[:200]}
        try:
            matchings = (fetch_mapbox_fn or fetch_mapbox)(coords)
            sources["mapbox"] = {"ok": matchings is not None, "matchings": len(matchings or []),
                                 **({} if matchings is not None else {"error": "no token / disabled"})}
        except Exception as exc:
            sources["mapbox"] = {"ok": False, "error": str(exc)[:200]}
        import mapbox_eta
        mb_wanted = bool(mapbox_eta.token()) and os.getenv("ROAD_LIMITS_MAPBOX", "1") != "0" and fetch_mapbox_fn is not False
        osm_ok, mb_ok = ways is not None, matchings is not None
        st = "ready" if osm_ok and (mb_ok or not mb_wanted) else ("partial" if (osm_ok or matchings) else "failed")
        attempts = 0 if st == "ready" else int((old or {}).get("attempts") or 0) + 1
        retry = now + (timedelta(days=REFRESH_DAYS) if st == "ready"
                       else timedelta(minutes=RETRY_MIN[min(attempts, len(RETRY_MIN)) - 1]))
        if old and old.get("line_hash") == h and old.get("status") in ("ready", "partial") and \
                (st == "failed" or (st == "partial" and old.get("status") == "ready")):
            # a worse refresh never replaces a good profile of the same line,
            # also one built by older rules (still read through segments_of)
            # when the map servers are busy: it is tried again later
            _db().table(TABLE).update({"next_refresh_at": retry.isoformat(), "attempts": attempts,
                                       "last_error": json.dumps(sources)[:500], "updated_at": now.isoformat()}).eq("route_id", route_id).execute()
            _forget(route_id)
            return {"route_id": route_id, "status": old.get("status"), "kept_previous": True, "sources": sources}
        prof = SL.build_profile(coords, ways, matchings)
        sources["seconds"] = round(time.time() - t0, 1)
        sources["rules_v"] = SL.RULES_V
        row = {**base, "status": st, "line_hash": h, "segments": prof["segments"], "corridor": prof["corridor"],
               "coverage": prof["coverage"], "sources": sources, "built_at": now.isoformat(),
               "next_refresh_at": retry.isoformat(), "attempts": attempts,
               "last_error": None if st == "ready" else json.dumps(sources)[:500]}
        _store(row)
        status["builds"] += 1
        status["last_build_at"] = now.isoformat()
        log.info("speed profile %s: %s in %.1fs (%s)", route_id, st, time.time() - t0, prof["coverage"])
        return {"route_id": route_id, "status": st, "coverage": prof["coverage"], "sources": sources}
    except Exception as exc:
        status["last_error"] = f"{route_id}: {str(exc)[:200]}"
        log.warning("speed profile %s failed: %s", route_id, str(exc)[:200])
        return {"route_id": route_id, "status": "error", "error": str(exc)[:200]}
    finally:
        with _lock:
            _pending.discard(route_id)


def _store(row: dict) -> None:
    db = _db()
    if _load_row(row["route_id"], "route_id"):
        db.table(TABLE).update(row).eq("route_id", row["route_id"]).execute()
    else:
        db.table(TABLE).insert(row).execute()
    _forget(row["route_id"])


def _forget(route_id: str) -> None:
    _prof_cache.pop(route_id, None)


def schedule_build(route_id: Optional[str], reason: str = "") -> bool:
    """Queue a background build (deduplicated). Never blocks, never raises."""
    if not route_id or not enabled() or os.getenv("LIFECYCLE_SWEEP", "1") == "0":
        return False  # no background work in tests / replays (LIFECYCLE_SWEEP=0)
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


# ── read side (cache only) ──────────────────────────────────────────────────
def get_profile(route_id: str) -> Optional[dict]:
    """The stored profile, cached. Every CACHE_TTL_S only its build stamp is
    read (a few bytes); the full row (segments + corridor, up to ~1 MB for a
    150 km route) is read again only when it was rebuilt."""
    hit = _prof_cache.get(route_id)
    if hit and time.monotonic() - hit[0] < CACHE_TTL_S:
        return hit[1]
    if hit and hit[1] is not None:
        stamp = _load_row(route_id, "route_id, built_at, line_hash, status, next_refresh_at")
        # no answer (database hiccup): keep serving the profile we have
        if stamp is None or all(stamp.get(k) == hit[1].get(k) for k in ("built_at", "line_hash", "status")):
            row = hit[1] if stamp is None else {**hit[1], "next_refresh_at": stamp.get("next_refresh_at")}
            _prof_cache[route_id] = (time.monotonic(), row)
            return row
    row = _load_row(route_id)
    if len(_prof_cache) > 256:
        _prof_cache.clear()
    _prof_cache[route_id] = (time.monotonic(), row)
    return row


def zones_for(org_id: str) -> list:
    hit = _zone_cache.get(org_id)
    if hit and time.monotonic() - hit[0] < ZONE_TTL_S:
        return hit[1]
    try:
        rows = (_db().table(ZONES).select("id, org_id, route_id, name, limit_kmh, coords, is_active, updated_at")
                .eq("org_id", org_id).execute().data) or []
        rows = [z for z in rows if z.get("is_active", True)]
    except Exception:
        rows = hit[1] if hit else []
    _zone_cache[org_id] = (time.monotonic(), rows)
    return rows


def forget_zones(org_id: str) -> None:
    _zone_cache.pop(org_id, None)
    _eff_cache.clear()


def compiled(row: dict, coords: list) -> tuple:
    key = (row["route_id"], row.get("built_at"), row.get("line_hash"))
    hit = _compiled.get(key)
    if hit is None:
        if len(_compiled) > 64:
            _compiled.clear()
        line = SL.Line(coords)
        corr = SL.Corridor(line, row.get("corridor") or []) if row.get("corridor") else None
        hit = _compiled[key] = (line, corr)
    return hit


def zones_on_route(zones: list, route_id: str) -> list:
    return [z for z in zones if z.get("route_id") in (None, route_id)]


def zone_intervals(line: "SL.Line", h: str, zones: list) -> list:
    sig = (h, tuple(sorted((str(z.get("id")), str(z.get("updated_at")), z.get("limit_kmh")) for z in zones)))
    iv = _zone_iv_cache.get(sig)
    if iv is None:
        if len(_zone_iv_cache) > 256:
            _zone_iv_cache.clear()
        iv = _zone_iv_cache[sig] = SL.zone_intervals(line, zones)
    return iv


def effective(row: dict, coords: list, zones: list, cap: Optional[dict], grace: bool = True) -> tuple:
    """(Line, eff segments, Corridor) for a route + org zones + caps (cached)."""
    line, corr = compiled(row, coords)
    zs = zones_on_route(zones, row["route_id"])
    iv = zone_intervals(line, row.get("line_hash") or "", zs)
    key = (row["route_id"], row.get("built_at"), row.get("line_hash"),
           tuple((round(a, 1), round(b, 1), str(z.get("id")), z.get("limit_kmh")) for a, b, z in iv),
           tuple(sorted((cap or {}).items())), grace)
    eff = _eff_cache.get(key)
    if eff is None:
        if len(_eff_cache) > 256:
            _eff_cache.clear()
        eff = _eff_cache[key] = SL.compose(segments_of(row), line.length, iv, cap, grace=grace)
    return line, eff, corr


def usable(row: Optional[dict], h: str) -> bool:
    return bool(row) and row.get("line_hash") == h and row.get("status") in ("ready", "partial") and bool(row.get("segments"))


def needs_build(row: Optional[dict], h: str) -> bool:
    if row is None or row.get("line_hash") != h:
        if row and row.get("status") == "building":
            return False
        return True
    nxt = row.get("next_refresh_at")
    if rules_v(row) < SL.RULES_V and row.get("status") != "building":
        # built by older rules (e.g. the sign turned into a 'bus limit'): now,
        # or after the retry wait when a rebuild already failed
        if not row.get("attempts"):
            return True
    try:
        return bool(nxt) and datetime.fromisoformat(str(nxt).replace("Z", "+00:00")) <= _now()
    except ValueError:
        return False


def for_trip(trip: dict, rules: list, settings: dict, coords: Optional[list], route_cap: Optional[float]):
    """The TripLimiter for a trip's ping batch, or None (speeding switched off).
    Cache reads only; a missing / stale profile is queued and the caps apply
    meanwhile."""
    cap = SL.caps_for(trip, rules, settings, route_cap)
    if cap is None:
        return None
    pol = policy(settings)
    rid = trip.get("route_id")
    if not (pol["road_limits"] and enabled() and rid and coords and len(coords) >= 2):
        return SL.TripLimiter(cap)
    try:
        h = line_hash_cached(rid, coords)
        row = get_profile(rid)
        if needs_build(row, h):
            schedule_build(rid, "ping path: missing / changed / due")
        zones = zones_on_route(zones_for(trip["org_id"]), rid)
        if not usable(row, h):
            if not zones:
                return SL.TripLimiter(cap)
            # no map profile yet: the admin's stretches still apply (caps elsewhere)
            row = {"route_id": rid, "segments": [], "line_hash": h, "built_at": None}
        line, eff, corr = effective(row, coords, zones, cap, grace=pol["grace"])
        return SL.TripLimiter(cap, line, eff, corr, zones)
    except Exception as exc:
        log.warning("speed limiter %s: %s", trip.get("id"), str(exc)[:160])
        return SL.TripLimiter(cap)


# ── maintenance (background) ────────────────────────────────────────────────
def maintenance_tick(max_builds: int = 2) -> dict:
    """Queue builds for routes with a line and no / outdated / due profile."""
    out = {"queued": 0}
    if not enabled():
        return out
    try:
        # light scan first (no geometry): only routes with no profile, edited
        # since their profile, or due for a refresh have their line read
        routes = (_db().table("routes").select("id, is_active, updated_at").execute().data) or []
        profs = {r["route_id"]: r for r in (_db().table(TABLE).select("route_id, line_hash, status, next_refresh_at, updated_at, sources, attempts")
                                            .execute().data or [])}
        from gps_filter import route_line_coords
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
            p = profs.get(r["id"])
            if p is not None:
                due = _ts(p.get("next_refresh_at"))
                edited = _ts(r.get("updated_at")) and _ts(p.get("updated_at")) and _ts(r.get("updated_at")) > _ts(p.get("updated_at"))
                # built by older rules: rebuilt now, or after the retry wait when a rebuild failed
                stale_rules = rules_v(p) < SL.RULES_V and p.get("status") != "building" and \
                    (not p.get("attempts") or due is None or due <= now)
                if not edited and not stale_rules and (due is None or due > now):
                    continue
            rr = _db().table("routes").select("geometry").eq("id", r["id"]).limit(1).execute().data
            coords = route_line_coords(rr[0].get("geometry")) if rr else None
            if not coords:
                if p is None:  # stored as "no_line" (instant), so it is not read again every tick
                    schedule_build(r["id"], "maintenance: no line")
                continue
            if needs_build(p, line_hash(coords)) and schedule_build(r["id"], "maintenance"):
                out["queued"] += 1
    except Exception as exc:
        out["error"] = str(exc)[:160]
    status["maintenance_at"] = _now().isoformat()
    return out


_maint_started = False


def start_maintenance(interval_s: int = 600) -> None:
    """Background loop: missing / changed / due profiles get built (2 per 10 min)."""
    global _maint_started
    if _maint_started or not enabled() or os.getenv("LIFECYCLE_SWEEP", "1") == "0":
        return
    _maint_started = True

    def _loop():
        time.sleep(180)
        while True:
            try:
                maintenance_tick()
            except Exception as exc:
                log.warning("speed profile maintenance: %s", str(exc)[:160])
            time.sleep(interval_s)

    threading.Thread(target=_loop, name="speed-profile-maintenance", daemon=True).start()
