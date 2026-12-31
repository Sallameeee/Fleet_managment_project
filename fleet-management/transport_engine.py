"""TRANSPORT MODULE — one engine for every running trip, whatever sees the bus.

  a GPS device on the bus (primary)  ─┐
  the driver's phone (fallback)      ─┴→  feed() → stops, speed, off route, stand-stills, end of trip

The two are never added together: while the device is fresh the phone's points
are acknowledged and dropped; when the device has been silent for
`device_silent_min` the phone's points carry the trip until it comes back.

Stop logic, speed limits, episodes and event grading are the platform's own
(stop_progress, speed_profile, episodes, event_engine). What is different is
the cost: the state of a running trip lives in memory and is flushed in bulk
every few seconds, and its track is kept packed (transport_track.py), so 200
buses do not mean 40 database writes a second. A restart rebuilds the state by
replaying the packed track. University and School trips never pass here
(trips.tracking_source is set only for transport trips).
"""

from __future__ import annotations

import logging
import math
import os
import threading
import time
from datetime import date, datetime, timedelta, timezone
from typing import Optional

import episodes
import stop_progress as sp
import transport_core as tc
import transport_plan as tp
import transport_track as tt
from database import supabase

log = logging.getLogger("transport_engine")

TICK_S = 5
TRACK_EVERY_S = 60
MAX_MPS = 50.0                       # faster than this between two points = a wrong point
AT_STOP_M = 130.0
STAND_MPS = 0.8
MOVED_M = 150.0
START_EARLY_MIN, START_LATE_MIN = 25, 120
LOST_MIN = 5


def _dt(v) -> Optional[datetime]:
    return v if isinstance(v, datetime) else datetime.fromisoformat(v.replace("Z", "+00:00")) if v else None


def dist_m(a_lat, a_lng, b_lat, b_lng) -> float:
    k = math.cos(math.radians((a_lat + b_lat) / 2))
    return math.hypot((a_lat - b_lat) * 111_320.0, (a_lng - b_lng) * 111_320.0 * k)


# ── what the engine holds ───────────────────────────────────────────────────
_lock = threading.RLock()
_live: dict = {}                     # trip_id -> Live
_pos: dict = {}                      # vehicle_id -> {lat, lng, speed, heading, at, source, still_since, org}
_dev_at: dict = {}                   # vehicle_id -> when its DEVICE was last heard (recorded time)
_near: dict = {}                     # vehicle_id -> {row_id: when it was last at that trip's first stop}
_changed: set = set()                # vehicles whose place must be saved
_visits: list = []
_loaded: set = set()                 # orgs whose running trips were read after a start
_driver_pos: dict = {}               # driver_id -> (lat, lng, at)


_org_rules: dict = {}
_roads: dict = {}                    # route_id -> (when, everything about a road that never changes while buses drive it)


def road_of(org_id: str, route_id: Optional[str]) -> tuple:
    import gps_filter
    import progress_runtime
    import route_runtime
    hit = _roads.get(route_id)
    if hit and time.monotonic() - hit[0] < 3600:
        return hit[1]
    r = tc.rows(supabase.table("routes").select("id, name, geometry, start_time, updated_at, speed_limit_kmh").eq("id", route_id).limit(1))
    row = r[0] if r else {}
    stops = [x for x in tc.rows(supabase.table("route_stops").select("id, stop_order, name, lat, lng, dwell_minutes, arrival_time").eq("route_id", route_id)
                                .order("stop_order")) if x.get("lat") is not None and x.get("lng") is not None]
    cfg = progress_runtime.org_config(org_id)
    coords = gps_filter.route_line_coords(row.get("geometry")) if r else None
    route = route_runtime.load(route_id, stops, cfg["arrive_radius_m"])[0] if stops else None
    line = episodes.LineDistance(coords) if coords and len(coords) > 1 else None
    if len(_roads) > 700:
        _roads.clear()
    _roads[route_id] = (time.monotonic(), (row, stops, cfg, coords, route, line))
    return _roads[route_id][1]


_profiles: dict = {}                 # route_id -> [when, profile row, Line, {limits in force}]


def _limits_of(org_id: str, trip: dict, rules: list, settings: dict, coords: Optional[list], route_cap):
    """The road limits along this trip's line. The same profile, zones and caps as
    everywhere else, but without the map of the streets around the line: that is
    ~15 MB a route, and this module keeps 200 routes on the road at once. Away
    from its line a bus is judged by the company's caps."""
    import speed_limits as SL
    import speed_profile as spf
    cap = SL.caps_for(trip, rules, settings, route_cap)
    if cap is None:
        return None
    pol, rid = spf.policy(settings), trip.get("route_id")
    if not (pol["road_limits"] and spf.enabled() and rid and coords and len(coords) >= 2):
        return SL.TripLimiter(cap)
    h = spf.line_hash_cached(rid, coords)
    hit = _profiles.get(rid)
    if not hit or time.monotonic() - hit[0] > 1800 or not spf.usable(hit[1], h) and time.monotonic() - hit[0] > 60:
        row = spf._load_row(rid, "route_id, built_at, line_hash, status, next_refresh_at, attempts, sources, segments")
        if spf.needs_build(row, h):
            spf.schedule_build(rid, "transport trip: missing / changed / due")
        if len(_profiles) > 900:
            _profiles.clear()
        hit = _profiles[rid] = [time.monotonic(), row or {}, hit[2] if hit and len(hit[2].coords) == len(coords) else SL.Line(coords), {}]
    zones = spf.zones_on_route(spf.zones_for(org_id), rid)
    row = hit[1]
    if not spf.usable(row, h):
        if not zones:
            return SL.TripLimiter(cap)
        row = {"route_id": rid, "segments": [], "line_hash": h, "built_at": None}
    line = hit[2]
    key = (h, row.get("built_at"), pol["grace"], tuple(sorted((str(k), str(v)) for k, v in cap.items())), tuple((str(z.get("id")), str(z.get("updated_at")), z.get("limit_kmh")) for z in zones))
    eff = hit[3].get(key)
    if eff is None:
        if len(hit[3]) > 4:
            hit[3].clear()
        eff = hit[3][key] = SL.compose(spf.segments_of(row), line.length, spf.zone_intervals(line, h, zones), cap, grace=pol["grace"])
    return SL.TripLimiter(cap, line, eff, None, zones)


class Live:
    """One running trip."""

    def __init__(self, trip: dict, row: Optional[dict], *, light: bool = False):
        self.trip, self.id, self.org = trip, trip["id"], trip["org_id"]
        self.row_id = (row or {}).get("id")
        self.day = date.fromisoformat((row or {}).get("plan_date") or str(_dt(trip["started_at"]).astimezone(tc.LOCAL_TZ).date()))
        self.depart = (row or {}).get("depart_min")
        self.direction = (row or {}).get("direction") or "in"
        self.vehicle_id, self.driver_id = trip["vehicle_id"], trip["driver_id"]
        self.started = _dt(trip["started_at"])
        self.source = trip.get("tracking_source") or "phone"
        self.t0 = self.started
        self.pts: list = []                  # (t, lat, lng, mps, heading)
        self.fix: list = []                  # the last minutes, for speed and off-route episodes
        self.state = sp.new_state()
        self.visits: dict = {}
        self.bad = 0
        self.last: Optional[datetime] = None
        self.heard: Optional[datetime] = None        # clock time of the newest point
        self.still: Optional[tuple] = None   # (since, lat, lng)
        self.eps: dict = {}                  # (type, start) -> last written
        self.speeding: dict = {}
        self.offs: dict = {}
        self.stands: list = []
        self.saved_track = 0.0
        self.saved_trip = 0.0
        self.dirty = False
        self.ended = False
        self.light = light
        self.ep_at = 0.0
        self.set_route(trip.get("route_id"))

    # ── the road ──
    def set_route(self, route_id: Optional[str]) -> None:
        self.route_id = route_id
        self.route_row, self.stops, self.cfg, self.coords, self.route, self.line = road_of(self.org, route_id)
        self.planned = {}
        base = self.depart
        if base is not None and self.stops:
            t0 = tc.parse_time(str(self.stops[0].get("arrival_time") or self.route_row.get("start_time") or "")[:5])
            for s in self.stops:
                a = tc.parse_time(str(s.get("arrival_time") or "")[:5])
                if a is not None and t0 is not None:
                    self.planned[s["id"]] = tc.at(self.day, base + (a - t0) % 1440)
        self._limiter = None

    def limiter(self):
        if self._limiter is None:
            try:
                from log_settings_logic import effective_log_settings
                from routers.trips import _load_active_rules
                hit = _org_rules.get(self.org)
                if not hit or time.monotonic() - hit[0] > 120:
                    hit = _org_rules[self.org] = (time.monotonic(), effective_log_settings(self.org), _load_active_rules(self.org))
                self.settings, self.rules = hit[1], hit[2]
                self._limiter = _limits_of(self.org, self.trip, self.rules, self.settings, self.coords, self.route_row.get("speed_limit_kmh")) or False
            except Exception as exc:
                log.warning("limiter %s: %s", self.id, str(exc)[:160])
                self._limiter = False
        return self._limiter or None

    # ── points in ──
    def add(self, points: list) -> list:
        """points: [{at, lat, lng, speed, heading}] in time order. Returns the stop decisions."""
        out: list = []
        used = 0
        late = [p for p in points if self.last is not None and p["at"] <= self.last]
        if late:
            have = {round(x[0]) for x in self.pts}
            late = [p for p in late if round((p["at"] - self.t0).total_seconds()) not in have]
            if late:
                self._replay(late)
        for p in points:
            if self.last is not None and p["at"] <= self.last:
                continue
            if self.last is not None and self.pts:
                dt = (p["at"] - self.last).total_seconds()
                d = dist_m(self.pts[-1][1], self.pts[-1][2], p["lat"], p["lng"])
                if d > 200 and d / max(dt, 1.0) > MAX_MPS and self.bad < 4:
                    self.bad += 1
                    continue
            self.bad = 0
            out += self._one(p)
            used += 1
        if used:
            self.heard = tc.now_utc()
            self.dirty = True
            if used > 40 or time.monotonic() - self.ep_at > 15:
                self._episodes(points[-1]["at"], 12 + (points[-1]["at"] - points[0]["at"]).total_seconds() / 60)
        self._keep(out)
        return out

    def _one(self, p: dict) -> list:
        v = p.get("speed")
        if v is None and self.pts:
            dt = (p["at"] - self.last).total_seconds()
            v = dist_m(self.pts[-1][1], self.pts[-1][2], p["lat"], p["lng"]) / dt if 0 < dt < 60 else 0.0
        if self.stops and self.pts and self.pts[-1][3] <= 0.8:
            # a bus that stands still says so once, then nothing until it moves again (devices do this, and so does the
            # packed track): the silence between the two points at the same place IS the standing
            q, dt = self.pts[-1], (p["at"] - self.last).total_seconds()
            if 9 <= dt <= 900 and dist_m(q[1], q[2], p["lat"], p["lng"]) <= 60:
                for k in range(5, int(dt - 4), 10):
                    self.state, ds = sp.step(self.state, self.stops, {"lat": q[1], "lng": q[2], "speed": 0.0, "recorded_at": (self.last + timedelta(seconds=k)).isoformat()}, self.cfg, self.route)
                    self._keep(ds)
        self.pts.append(((p["at"] - self.t0).total_seconds(), p["lat"], p["lng"], v or 0.0, p.get("heading") or 0.0))
        self.last = p["at"]
        self.fix.append({"lat": p["lat"], "lng": p["lng"], "speed": v, "heading": p.get("heading"), "accuracy": 8.0, "recorded_dt": p["at"]})
        moved = self.still is None or dist_m(self.still[1], self.still[2], p["lat"], p["lng"]) > 45
        if moved:
            self._stood(p["at"])
            self.still = (p["at"], p["lat"], p["lng"])
        if not self.stops:
            return []
        self.state, ds = sp.step(self.state, self.stops, {"lat": p["lat"], "lng": p["lng"], "speed": v, "recorded_at": p["at"].isoformat()}, self.cfg, self.route)
        return ds

    def _keep(self, ds: list) -> None:
        for d in ds:
            if d["type"] == "visit" and d.get("stop_id"):
                self.visits[d["stop_id"]] = {**self.visits.get(d["stop_id"], {}), **{k: x for k, x in d.items() if x is not None}}
        got = [d["stop_id"] for d in ds if d["type"] == "visit" and d.get("stop_id")]
        if got and not self.light:                           # a trip only being looked at (or a finished demo drive) writes nothing
            with _lock:
                _visits.extend(self.visit_row(s) for s in dict.fromkeys(got))

    def visit_row(self, sid: str) -> dict:
        v = self.visits[sid]
        st = next((s for s in self.stops if s["id"] == sid), {})
        arr, dep = v.get("arrival_time"), v.get("departure_time") if v["status"] == "visited" else None
        return {"trip_id": self.id, "org_id": self.org, "stop_id": sid, "stop_order": v.get("stop_order") or st.get("stop_order"),
                "arrival_time": arr or (self.last or tc.now_utc()).isoformat(), "departure_time": dep, "planned_dwell_seconds": (st.get("dwell_minutes") or 0) * 60,
                "actual_dwell_seconds": max(0, int((_dt(dep) - _dt(arr)).total_seconds())) if arr and dep else None, "status": v["status"],
                "closest_m": v.get("closest_m"), "decided_by": "server", "stop_name": st.get("name")}

    def _replay(self, extra: list) -> None:
        """Points that arrived out of order: run the whole trip again in recorded order."""
        old = [{"at": self.t0 + timedelta(seconds=x[0]), "lat": x[1], "lng": x[2], "speed": x[3], "heading": x[4]} for x in self.pts] + extra
        first = min(p["at"] for p in old)
        self.t0 = min(self.t0, first)
        self.pts, self.state, self.visits, self.last, self.still, self.stands = [], sp.new_state(), {}, None, None, []
        ds: list = []
        for p in sorted(old, key=lambda p: p["at"]):
            if self.last is None or p["at"] > self.last:
                ds += self._one(p)
        self.fix = self.fix[-900:]
        self._keep(ds)

    # ── stand-stills away from the stops ──
    def _stood(self, until: datetime) -> None:
        if self.still is None:
            return
        since, lat, lng = self.still
        s = (until - since).total_seconds()
        if s < 150:
            return
        near = min(((dist_m(x["lat"], x["lng"], lat, lng), x) for x in self.stops), key=lambda t: t[0], default=(1e9, {}))
        if near[0] <= AT_STOP_M or self.arrived_last():
            return
        self.stands.append({"at": since.isoformat(), "s": round(s), "lat": lat, "lng": lng, "near": near[1].get("name"), "near_m": round(near[0])})
        if s >= self.stand_limit_s() and not self.light:
            self._write("long_stop", since, until, lat, lng, near[0])

    def stand_limit_s(self) -> float:
        s = (getattr(self, "settings", None) or {}).get("long_stop") or {}
        return float(s.get("threshold") or 5) * 60.0

    def _write(self, kind: str, a: datetime, b: datetime, lat, lng, near_m, ongoing: bool = False) -> None:
        import event_engine as ee
        try:
            ee.long_stop(self.trip, {"recorded_dt": a, "lat": lat, "lng": lng}, {"recorded_dt": b, "lat": lat, "lng": lng}, ongoing=ongoing, near_m=near_m,
                         threshold_min=self.stand_limit_s() / 60)
        except Exception as exc:
            log.warning("long stop %s: %s", self.id, str(exc)[:160])

    # ── speeding and off route ──
    def _episodes(self, now: datetime, minutes: float = 12) -> None:
        """Judge the last minutes again (an episode still growing keeps its start in the window)."""
        self.ep_at = time.monotonic()
        going = [_dt(k) for (_, k), v in self.eps.items() if not v[1]]
        a = min([now - timedelta(minutes=minutes)] + [g - timedelta(minutes=2) for g in going])
        self.fix = [f for f in self.fix if f["recorded_dt"] >= a]
        lim = self.limiter()
        if lim is not None and any((f.get("speed") or 0) > 12 for f in self.fix[-60:]):
            try:
                lim.reset()
                self._note("speeding", episodes.speeding_episodes(self.fix, lim), lim)
            except Exception as exc:
                log.warning("speeding %s: %s", self.id, str(exc)[:160])
        if self.line is not None and not self.arrived_last():
            far = [f for f in self.fix[-40:] if (self.line(f["lat"], f["lng"]) or 0) > 150]
            if far or self.offs:
                conf = (getattr(self, "settings", None) or {}).get("off_route") or {}
                limit = float(conf.get("threshold") or 200)
                hold = float(conf.get("duration_s") or 60)
                self._note("off_route", episodes.off_route_episodes(self.fix, lambda f: self.line(f["lat"], f["lng"]), limit, hold), None, limit, hold)

    def _note(self, kind: str, eps: list, lim, limit: Optional[float] = None, hold: float = 0) -> None:
        import event_engine as ee
        import event_text as tx
        book = self.speeding if kind == "speeding" else self.offs
        for ep in eps:
            key = ep["start"].isoformat()
            closed = bool(ep.get("closed", True))
            book[key] = {"s": round((ep["end"] - ep["start"]).total_seconds()), "peak": round(float(ep["peak"]), 1), "limit": ep.get("limit"),
                         "at": ep["start"].isoformat(), "peak_at": ep["peak_at"].isoformat() if ep.get("peak_at") else None, "lat": ep.get("peak_lat"), "lng": ep.get("peak_lng")}
            if self.light:
                continue
            done = self.eps.get((kind, key))
            if done and (done[1] or (not closed and time.monotonic() - done[0] < 30)):
                continue
            self.eps[(kind, key)] = (time.monotonic(), closed)
            try:
                if kind == "speeding":
                    from routers.trips import _speed_detail
                    d = _speed_detail(ep, lim)
                    ee.episode(self.trip, kind, ep, limit_value=round(float(ep["limit"]), 1), limit_source=d["src"],
                               messages=tx.speeding_road(ep, d, not closed), metrics=d["metrics"])
                else:
                    ee.episode(self.trip, kind, ep, limit_value=limit, limit_source="org", messages=tx.off_route(ep, "route line", not closed),
                               metrics={"basis": "route line", "duration_limit_s": hold})
            except Exception as exc:
                log.warning("%s event %s: %s", kind, self.id, str(exc)[:160])

    def whole(self) -> None:
        """The finished trip judged once from its first point to its last."""
        if not self.pts:
            return
        self.fix = [{"lat": x[1], "lng": x[2], "speed": x[3], "heading": x[4], "accuracy": 8.0, "recorded_dt": self.t0 + timedelta(seconds=x[0])} for x in self.pts]
        self.speeding, self.offs = {}, {}
        self._episodes(self.last, (self.last - self.fix[0]["recorded_dt"]).total_seconds() / 60 + 5)

    # ── where it is in its day ──
    def arrived_last(self) -> bool:
        return bool(self.stops) and (self.visits.get(self.stops[-1]["id"]) or {}).get("status") in ("visited", "passed")

    def along(self) -> Optional[float]:
        rm = self.state.get("rm") or {}
        return rm.get("prog") if self.route and self.route.get("ok") else None

    def delay_s(self, now: datetime) -> Optional[float]:
        """How late the bus is right now: where it is on the road against where the plan has it at this minute."""
        if not self.planned or not self.stops:
            return None
        k = min(self.state.get("k", 0), len(self.stops))
        if k >= len(self.stops):
            v = self.visits.get(self.stops[-1]["id"]) or {}
            p = self.planned.get(self.stops[-1]["id"])
            return (_dt(v["arrival_time"]) - p).total_seconds() if v.get("arrival_time") and p else None
        nxt = self.stops[k]
        plan_n = self.planned.get(nxt["id"])
        if plan_n is None:
            return None
        at = self.last or now
        if k == 0:
            left = self.state.get("inside") is None and self.pts and dist_m(self.pts[-1][1], self.pts[-1][2], nxt["lat"], nxt["lng"]) > 200
            return max(0.0, (now - plan_n).total_seconds()) if not left else max(-300.0, (at - plan_n).total_seconds())
        prev = self.stops[k - 1]
        plan_p = self.planned.get(prev["id"]) or plan_n
        here = None
        a = self.along()
        rs = (self.route or {}).get("stops") or {}
        if a is not None and rs.get(prev["id"]) and rs.get(nxt["id"]):
            x, y = rs[prev["id"]]["along"], rs[nxt["id"]]["along"]
            if y > x:
                here = max(0.0, min(1.0, (a - x) / (y - x)))
        if here is None and self.pts:
            x = dist_m(prev["lat"], prev["lng"], self.pts[-1][1], self.pts[-1][2])
            y = dist_m(nxt["lat"], nxt["lng"], self.pts[-1][1], self.pts[-1][2])
            here = x / (x + y) if x + y > 0 else 0.0
        due = plan_p + (plan_n - plan_p) * (here or 0.0)
        return (at - due).total_seconds()

    def view(self, now: datetime) -> dict:
        k = min(self.state.get("k", 0), len(self.stops))
        nxt = self.stops[k] if k < len(self.stops) else None
        d = self.delay_s(now)
        last = self.pts[-1] if self.pts else None
        ago = (now - self.last).total_seconds() if self.last else None
        eta = None
        if nxt and d is not None and self.planned.get(nxt["id"]):
            eta = max(now + timedelta(seconds=20), self.planned[nxt["id"]] + timedelta(seconds=max(d, -120))).isoformat()
        end = self.planned.get(self.stops[-1]["id"]) if self.stops else None
        return {"trip_id": self.id, "lat": last[1] if last else None, "lng": last[2] if last else None,
                "kmh": round(last[3] * 3.6) if last and ago is not None and ago < 90 else None, "heading": last[4] if last else None,
                "at": self.last.isoformat() if self.last else None, "ago_s": round(ago) if ago is not None else None, "source": self.source,
                "next": {"id": nxt["id"], "name": nxt["name"], "k": k, "eta": eta, "planned": self.planned[nxt["id"]].isoformat() if self.planned.get(nxt["id"]) else None,
                         "at_stop": self.state.get("inside") == nxt["id"]} if nxt else None,
                "stops_n": len(self.stops), "done_n": k, "delay_s": round(d) if d is not None else None, "pct": self.pct(),
                "end_eta": (end + timedelta(seconds=max(0.0, d or 0.0))).isoformat() if end and d is not None else None,
                "lost": ago is None and (now - self.started).total_seconds() > LOST_MIN * 60 or (ago or 0) > LOST_MIN * 60,
                "not_moving": self.not_moving(now), "still_s": round((now - self.still[0]).total_seconds()) if self.still and ago is not None and ago < 180 else 0,
                "off_route": any(not v[1] for (kd, _), v in self.eps.items() if kd == "off_route")}

    def pct(self) -> int:
        a, L = self.along(), (self.route or {}).get("length_m")
        if a is not None and L:
            return max(0, min(100, round(100 * a / L)))
        return round(100 * min(self.state.get("k", 0), len(self.stops)) / max(1, len(self.stops)))

    def not_moving(self, now: datetime) -> bool:
        """Start was pressed, minutes passed, and the bus is where it was."""
        if (now - self.started).total_seconds() < 300 or not self.pts or self.state.get("k", 0) > 1:
            return False
        a, b = self.pts[0], self.pts[-1]
        return dist_m(a[1], a[2], b[1], b[2]) < MOVED_M and all(dist_m(a[1], a[2], x[1], x[2]) < MOVED_M for x in self.pts[::12])

    # ── the numbers kept for ratings, reports and the trip page ──
    def facts(self, ended: datetime) -> dict:
        import trip_summary
        fixes = [{"lat": x[1], "lng": x[2], "speed": x[3], "recorded_dt": self.t0 + timedelta(seconds=x[0]), "heading": x[4], "accuracy": 8.0} for x in self.pts]
        summ = trip_summary.compute({**self.trip, "ended_at": ended.isoformat(), "status": "completed"}, fixes)
        rows = []
        for s in self.stops:
            v, p = self.visits.get(s["id"]) or {}, self.planned.get(s["id"])
            arr, dep = _dt(v.get("arrival_time")), _dt(v.get("departure_time"))
            rows.append({"s": v.get("status"), "a": arr, "d": dep, "p": p})
        late = float(tc.settings(self.org)["late_min"]) * 60
        first, last = (rows[0], rows[-1]) if rows else ({}, {})
        left = first.get("d") or first.get("a")
        start_d = (left - first["p"]).total_seconds() if left and first.get("p") else None
        end_d = (last["a"] - last["p"]).total_seconds() if last.get("a") and last.get("p") else None
        judged = [r for r in rows[1:] if r["a"] and r["p"] and r["s"] in ("visited", "passed")]
        cov = summ.get("coverage") or {}
        sp_real = [e for e in self.speeding.values() if e["s"] >= 10]
        f = {"start_delay_s": round(start_d) if start_d is not None else None, "end_delay_s": round(end_d) if end_d is not None else None,
             "stops": len(rows), "served": sum(1 for r in rows if r["s"] in ("visited", "passed")), "judged": len(judged),
             "on_time": sum(1 for r in judged if (r["a"] - r["p"]).total_seconds() <= 300), "km": summ["distance_km"], "dur_s": round((ended - self.started).total_seconds()),
             "top": summ["top_speed_kmh"], "over_s": sum(e["s"] for e in sp_real), "speeding": len(sp_real),
             "worst": max((round(e["peak"] - (e["limit"] or 0)) for e in sp_real), default=0), "off_route": sum(1 for e in self.offs.values() if e["s"] >= 60),
             "stands": len([x for x in self.stands if x["s"] >= 180]), "stand_s": sum(x["s"] for x in self.stands), "src": self.source,
             "tracked": round(100 * summ["tracked_s"] / max(1, summ["tracked_s"] + summ["untracked_s"])) if summ["points"] else 0, "gap_s": summ["untracked_s"]}
        d = end_d if self.direction == "in" else start_d
        f["delay_s"] = round(d) if d is not None else None
        outcome = "late" if d is not None and d > late else "done"
        summ["coverage"] = cov or None
        return {"facts": f, "summary": summ, "outcome": outcome}


# ── starting ────────────────────────────────────────────────────────────────
def adopt(trip: dict, row: Optional[dict] = None) -> Live:
    """A trips row that exists (the app's start button, or read back after a restart) joins the engine."""
    with _lock:
        lv = _live.get(trip["id"])
    if lv is None:
        if row is None:
            key, val = ("assignment_id", trip["assignment_id"]) if trip.get("assignment_id") else ("trip_id", trip["id"])
            got = tc.rows(supabase.table("tr_trips").select("*").eq("org_id", trip["org_id"]).eq(key, val).limit(1))
            row = got[0] if got else None
        lv = Live(trip, row)
        with _lock:
            lv = _live.setdefault(trip["id"], lv)
    return lv


def mark_started(lv: Live, *, by: Optional[str] = None) -> None:
    if not lv.row_id:
        return
    f = {"trip_id": lv.id, "started_at": lv.started.isoformat()}
    d = tp.get_day(lv.org, lv.day)
    r = d.rows.get(lv.row_id) or {}
    if not r.get("confirmed_at"):
        f["confirmed_at"] = lv.started.isoformat()           # starting the trip is the clearest "yes"
        f["seen_at"] = r.get("seen_at") or lv.started.isoformat()
        f["facts"] = {**(r.get("facts") or {}), "confirmed_by": "start"}
    if by:
        f["facts"] = {**(f.get("facts") or r.get("facts") or {}), "started_by": by}
    tp.set_fields(lv.org, lv.day, [{"id": lv.row_id, "set": f}])


def start(org_id: str, day: date, row: dict, at: datetime, *, source: str = "device", by: str = "device") -> Optional[Live]:
    """Open the trip of a plan row (the bus itself began moving, or the simulator)."""
    if not row.get("driver_id") or not row.get("vehicle_id") or not row.get("route_id"):
        return None
    # the trip carries the plan row's own id: a phone with no connection can begin recording under it at once
    payload = {"id": row["id"], "org_id": org_id, "assignment_id": row.get("assignment_id"), "driver_id": row["driver_id"], "route_id": row["route_id"], "vehicle_id": row["vehicle_id"],
               "status": "active", "started_at": at.isoformat(), "start_mode": "auto" if by != "driver" else "manual", "tracking_source": source}
    try:
        t = supabase.table("trips").insert(payload).execute().data[0]
    except Exception as exc:
        if "duplicate key" not in str(exc):
            log.warning("start %s failed: %s", row["id"], str(exc)[:200])
            return None
        who = [f"{k}.eq.{v}" for k, v in (("driver_id", row.get("driver_id")), ("assignment_id", row.get("assignment_id"))) if v]
        won = tc.rows(supabase.table("trips").select("*").eq("org_id", org_id).eq("status", "active").or_(",".join(who)).limit(1)) if who else []
        if not won or won[0].get("assignment_id") != row.get("assignment_id"):
            if won and won[0].get("tracking_source"):        # the driver's previous trip was never ended
                finish(adopt(won[0]), at, "auto_completed")
                return start(org_id, day, row, at, source=source, by=by)
            return None
        t = won[0]
    lv = adopt(t, row)
    mark_started(lv, by=by)
    return lv


def began_earlier(trip: dict, at: datetime) -> None:
    lv = adopt(trip)
    if not (timedelta(seconds=5) < lv.started - at < timedelta(hours=6)):
        return
    lv.started = at
    supabase.table("trips").update({"started_at": at.isoformat()}).eq("id", lv.id).execute()
    lv.trip = {**lv.trip, "started_at": at.isoformat()}
    if lv.row_id:
        tp.set_fields(lv.org, lv.day, [{"id": lv.row_id, "set": {"started_at": at.isoformat()}}])


def _due_rows(org_id: str, vehicle_id: str, at: datetime) -> list:
    """The published trips this bus should be doing around this moment."""
    day = at.astimezone(tc.LOCAL_TZ).date()
    out = []
    for d in (day, day - timedelta(days=1)):
        pl = tp.get_day(org_id, d)
        m = tc.minute_of(d, at)
        for r in list(pl.rows.values()):
            if r.get("vehicle_id") == vehicle_id and r["status"] == "planned" and r.get("pub") and not r.get("trip_id") and not r.get("outcome") \
                    and r["depart_min"] - START_EARLY_MIN <= m <= r["depart_min"] + START_LATE_MIN:
                out.append((d, r))
    return sorted(out, key=lambda x: abs(tc.minute_of(x[0], at) - x[1]["depart_min"]))


def _watch(org_id: str, vehicle_id: str, p: dict) -> Optional[Live]:
    """No trip is open for this bus: has it just set off on its next one?"""
    book = _near.setdefault(vehicle_id, {})
    refs = tc.refs(org_id)
    for day, r in _due_rows(org_id, vehicle_id, p["at"]):
        first = (refs.place(r.get("route_id")) or {}).get("first")
        if not first:
            continue
        d = dist_m(first["lat"], first["lng"], p["lat"], p["lng"])
        if d <= 220:
            book[r["id"]] = p["at"]
            return None
        was = book.get(r["id"])
        if was and p["at"] - was <= timedelta(minutes=8) and d > 220 and (p.get("speed") or 0) > 2.5 \
                and tc.minute_of(day, p["at"]) >= r["depart_min"] - 12:
            book.clear()
            return start(org_id, day, r, was)
    return None


# ── feeding ─────────────────────────────────────────────────────────────────
def feed(org_id: str, vehicle_id: str, points: list, source: str = "device") -> None:
    """New points of one bus, oldest first: [{at, lat, lng, speed m/s, heading}]."""
    if not points:
        return
    points = sorted(points, key=lambda p: p["at"])
    new = points[-1]
    if source == "device":
        _dev_at[vehicle_id] = max(new["at"], _dev_at.get(vehicle_id, new["at"]))
    _place(org_id, vehicle_id, new, source)
    lv = running(vehicle_id)
    if lv is None:
        if source == "device":
            lv = _watch(org_id, vehicle_id, new)
            if lv is not None:
                lv.add([p for p in points if p["at"] >= lv.started])
        return
    if source == "phone" and device_fresh(lv, new["at"]):
        return                                               # the device already told us: never counted twice
    lv.source = source
    lv.add(points)
    _maybe_end(lv, new["at"])


def device_fresh(lv: Live, at: datetime) -> bool:
    d = _dev_at.get(lv.vehicle_id)
    return d is not None and (at - d).total_seconds() < float(tc.settings(lv.org)["device_silent_min"]) * 60


def place_gps(org_id: str, vehicle_id: str, p: dict) -> None:
    """Where the company's own tracking account says the vehicle is (transport_itrack.py). Only its place on the map: the
    running trip, its stops and the driver's numbers stay with the driver's app."""
    old = _pos.get(vehicle_id)
    if not (old and old["source"] == "itrack" and old["at"] >= p["at"]):
        _place(org_id, vehicle_id, p, "itrack")


def forget_gps(vehicle_id: str) -> None:
    """Its tracking device was changed or taken off: the place that device gave goes with it."""
    with _lock:
        p = _pos.get(vehicle_id)
        if p and p["source"] == "itrack":
            _pos.pop(vehicle_id)
            _changed.discard(vehicle_id)
    supabase.table("tr_positions").delete().eq("vehicle_id", vehicle_id).eq("source", "itrack").execute()


def _place(org_id: str, vehicle_id: str, p: dict, source: str) -> None:
    """One place per vehicle. The tracking account wins over the driver's phone while its last place is younger than
    `device_silent_min`; after that the newer of the two is shown."""
    old = _pos.get(vehicle_id)
    if old and "itrack" in (source, old["source"]) and "phone" in (source, old["source"]):
        gps = p if source == "itrack" else old
        fresh = (tc.now_utc() - gps["at"]).total_seconds() < float(tc.settings(org_id)["device_silent_min"]) * 60
        if fresh and source == "phone" or not fresh and old["at"] > p["at"]:
            return
    elif old and old["at"] > p["at"]:
        return
    still = (old or {}).get("still_since")
    if not old or dist_m(old["a_lat"], old["a_lng"], p["lat"], p["lng"]) > 60:
        still, a = p["at"], (p["lat"], p["lng"])
    else:
        a = (old["a_lat"], old["a_lng"])
    with _lock:
        _pos[vehicle_id] = {"org": org_id, "lat": p["lat"], "lng": p["lng"], "speed": p.get("speed"), "heading": p.get("heading"), "at": p["at"], "source": source,
                            "still_since": still, "a_lat": a[0], "a_lng": a[1]}
        _changed.add(vehicle_id)


def running(vehicle_id: str) -> Optional[Live]:
    with _lock:
        return next((x for x in _live.values() if x.vehicle_id == vehicle_id and not x.ended), None)


def by_row(row_id: str) -> Optional[Live]:
    with _lock:
        return next((x for x in _live.values() if x.row_id == row_id and not x.ended), None)


def _maybe_end(lv: Live, at: datetime) -> None:
    if lv.ended or not lv.arrived_last():
        return
    v = lv.visits[lv.stops[-1]["id"]]
    arr = _dt(v.get("arrival_time")) or at
    waited = (at - arr).total_seconds()
    gone = v.get("departure_time") is not None or dist_m(lv.stops[-1]["lat"], lv.stops[-1]["lng"], lv.pts[-1][1], lv.pts[-1][2]) > 250
    if waited >= 75 or gone:
        finish(lv, arr + timedelta(seconds=min(60, max(0, waited))), "auto_completed")


def finish(lv: Live, at: datetime, reason: str = "normal", *, by: Optional[str] = None) -> dict:
    """End the trip once: stops closed, numbers computed, everything saved."""
    with _lock:
        if lv.ended:
            return lv.trip
        lv.ended = True
    lv._stood(at)
    lv.state, ds = sp.finalize(lv.state, lv.stops, at.isoformat(), lv.cfg) if lv.stops else (lv.state, [])
    lv._keep(ds)
    lv.whole()
    got = lv.facts(at)
    flush_visits()
    upd = {"status": "completed", "ended_at": at.isoformat(), "end_reason": reason, "summary": got["summary"], "summary_at": tc.now_utc().isoformat(),
           "last_fix_at": lv.last.isoformat() if lv.last else None, "live_state": None, "progress_state": lv.state, "tracking_source": lv.source}
    for n in range(3):
        try:
            t = supabase.table("trips").update(upd).eq("id", lv.id).execute().data
            break
        except Exception as exc:
            log.warning("finish %s: %s", lv.id, str(exc)[:160])
            t = None
            time.sleep(0.5 * (n + 1))
    lv.trip = (t or [{**lv.trip, **upd}])[0]
    save_tracks([lv])
    if lv.eps:
        try:
            import event_engine as ee
            ee.close_trip(lv.trip, at)
        except Exception as exc:
            log.warning("close events %s: %s", lv.id, str(exc)[:160])
    if lv.row_id:
        r = tp.get_day(lv.org, lv.day).rows.get(lv.row_id) or {}
        f = {**(r.get("facts") or {}), **got["facts"], **_proof(lv)}
        if by:
            f["ended_by"] = by
        tp.set_fields(lv.org, lv.day, [{"id": lv.row_id, "set": {"ended_at": at.isoformat(), "outcome": got["outcome"], "facts": f, "trip_id": lv.id,
                                                               "started_at": lv.started.isoformat()}}])
        if ((r.get("cover") or {}).get("kind")) == "helper":
            try:
                import transport_cover
                transport_cover.on_finish(lv, got)
            except Exception as exc:
                log.warning("merged stops %s: %s", lv.id, str(exc)[:160])
    with _lock:
        _live.pop(lv.id, None)
        last = lv.stops[-1] if lv.stops else None
        if last:
            _driver_pos[lv.driver_id] = (last["lat"], last["lng"], at)
    return lv.trip


def _proof(lv: Live) -> dict:
    """Long silence on a phone-tracked trip: is it PROVEN to be the driver's own doing (location off, app closed by hand)?"""
    if lv.source != "phone" or len(lv.pts) < 2:
        return {}
    gaps = [(a[0], b[0]) for a, b in zip(lv.pts, lv.pts[1:]) if b[0] - a[0] > 180]
    if not gaps:
        return {}
    try:
        import silence
        data = silence.load(lv.id, fixes=False)
        a, b = max(gaps, key=lambda g: g[1] - g[0])
        v = silence.for_window(data, lv.t0 + timedelta(seconds=a), lv.t0 + timedelta(seconds=b))
        code = v.get("cause") or v.get("code")
        return {"gap_cause": code, "gap_driver": code in ("location_off", "permission_removed", "user_closed", "airplane")}
    except Exception as exc:
        log.info("silence cause %s: %s", lv.id, str(exc)[:120])
        return {}


# ── the driver app's points (routers/trips.post_pings hands transport trips over) ──
def phone_pings(trip: dict, pings: list) -> dict:
    now = tc.now_utc()
    pts = []
    for p in pings:
        at = p.recorded_at or now
        at = at if at.tzinfo else at.replace(tzinfo=timezone.utc)
        if at > now + timedelta(minutes=5):
            at = now
        if p.accuracy is not None and p.accuracy > 120:
            continue
        pts.append({"at": at, "lat": p.lat, "lng": p.lng, "speed": p.speed if p.speed is not None and p.speed >= 0 else None, "heading": p.heading})
    pts.sort(key=lambda p: p["at"])
    res = {"recorded": len(pts), "accepted": len(pts), "rejected": [], "duplicates_skipped": 0, "trip_id": trip["id"], "detection": {}, "progress": None,
           "trip_status": trip["status"], "end_reason": trip.get("end_reason"), "ended_at": trip.get("ended_at"), "speed_limit": None}
    if trip["status"] != "active":
        if pts and trip["status"] == "completed":
            _backlog(trip, pts)
        return res
    lv = adopt(trip)
    if pts:
        _place(lv.org, lv.vehicle_id, pts[-1], "phone") if not device_fresh(lv, pts[-1]["at"]) else None
        _driver_pos[lv.driver_id] = (pts[-1]["lat"], pts[-1]["lng"], pts[-1]["at"])
        if not device_fresh(lv, pts[-1]["at"]):
            lv.source = "phone"
            lv.add(pts)
            _maybe_end(lv, pts[-1]["at"])
    if lv.ended:
        res.update(trip_status="completed", end_reason=lv.trip.get("end_reason"), ended_at=lv.trip.get("ended_at"))
    if lv.stops:
        res["progress"] = {**sp.summary(lv.state, lv.stops, lv.cfg, lv.route), "stop_config": sp.app_config(lv.cfg)}
    lim = lv._limiter or None
    if lim is not None and lv.fix:
        try:
            from routers.trips import _driver_limit
            info = lim.info.get(lv.fix[-1]["recorded_dt"])
            res["speed_limit"] = _driver_limit(info, lv.settings) if info else None
        except Exception:
            pass
    return res


def _backlog(trip: dict, pts: list) -> None:
    """Points recorded during the trip that reached us after it ended (the phone was offline)."""
    a, b = _dt(trip["started_at"]) - timedelta(minutes=2), _dt(trip.get("ended_at")) or tc.now_utc()
    pts = [p for p in pts if a <= p["at"] <= b + timedelta(minutes=1)]
    if not pts:
        return
    lv = rebuild(trip)
    if lv is None:
        return
    lv.add(pts)
    lv.ended = False
    finish(lv, b, trip.get("end_reason") or "normal")


def end_from_app(trip: dict, at: datetime) -> dict:
    lv = adopt(trip)
    if not lv.pts:
        got = tc.rows(supabase.table("tr_tracks").select("data, t0").eq("trip_id", trip["id"]).limit(1))
        if got:
            _load_points(lv, got[0])
    return finish(lv, at, "normal", by="driver")


# ── tracks, restart, saving ─────────────────────────────────────────────────
def track_of(trip_id: str) -> list:
    """[(datetime, lat, lng, mps, heading)] of a transport trip, running or finished."""
    with _lock:
        lv = _live.get(trip_id)
        if lv is not None and lv.pts:
            return [(lv.t0 + timedelta(seconds=x[0]), *x[1:]) for x in lv.pts]
    got = tc.rows(supabase.table("tr_tracks").select("data, t0").eq("trip_id", trip_id).limit(1))
    if not got:
        return []
    t0 = _dt(got[0]["t0"])
    return [(t0 + timedelta(seconds=x[0]), *x[1:]) for x in tt.unpack(got[0]["data"])]


def _load_points(lv: Live, rec: dict) -> None:
    t0 = _dt(rec["t0"])
    lv.t0 = t0
    lv.light = True                                          # its events were written the first time
    ds: list = []
    for x in tt.unpack(rec["data"]):
        ds += lv._one({"at": t0 + timedelta(seconds=x[0]), "lat": x[1], "lng": x[2], "speed": x[3], "heading": x[4]})
    for d in ds:
        if d["type"] == "visit" and d.get("stop_id"):
            lv.visits[d["stop_id"]] = {**lv.visits.get(d["stop_id"], {}), **{k: v for k, v in d.items() if v is not None}}
    lv.whole()
    lv.light = False
    for k in lv.speeding:
        lv.eps[("speeding", k)] = (time.monotonic(), True)
    for k in lv.offs:
        lv.eps[("off_route", k)] = (time.monotonic(), True)


def rebuild(trip: dict) -> Optional[Live]:
    row = tc.rows(supabase.table("tr_trips").select("*").eq("org_id", trip["org_id"]).eq("trip_id", trip["id"]).limit(1))
    lv = Live(trip, row[0] if row else None)
    got = tc.rows(supabase.table("tr_tracks").select("data, t0").eq("trip_id", trip["id"]).limit(1))
    if got:
        _load_points(lv, got[0])
    return lv


def load_org(org_id: str) -> None:
    """After a restart: read this company's running trips and last places back."""
    if org_id in _loaded:
        return
    with _lock:
        if org_id in _loaded:
            return
        _loaded.add(org_id)
    try:
        for p in tc.rows(supabase.table("tr_positions").select("*").eq("org_id", org_id)):
            if p["vehicle_id"] not in _pos:
                _pos[p["vehicle_id"]] = {"org": org_id, "lat": p["lat"], "lng": p["lng"], "speed": p["speed"], "heading": p["heading"], "at": _dt(p["recorded_at"]),
                                         "source": p["source"], "still_since": _dt(p["still_since"]), "a_lat": p["lat"], "a_lng": p["lng"]}
                if p["source"] == "device":
                    _dev_at[p["vehicle_id"]] = _dt(p["recorded_at"])
        trips = tc.rows(supabase.table("trips").select("*").eq("org_id", org_id).eq("status", "active").not_.is_("tracking_source", "null").limit(400))
        for t in trips:
            if t["id"] in _live:
                continue
            try:
                lv = rebuild(t)
                with _lock:
                    _live.setdefault(t["id"], lv)
            except Exception as exc:
                log.warning("rebuild %s: %s", t["id"], str(exc)[:160])
        if trips:
            log.info("transport: %d running trips read back", len(trips))
    except Exception as exc:
        _loaded.discard(org_id)
        log.warning("load org %s: %s", org_id, str(exc)[:160])


def save_tracks(lives: list) -> None:
    rows = [{"trip_id": x.id, "org_id": x.org, "n": len(x.pts), "t0": x.t0.isoformat(), "data": tt.pack(tt.thin(x.pts, 6.0))} for x in lives if x.pts]
    for part in tc.chunks(rows, 40):
        try:
            tc.rpc("tr_engine_flush", {"p": {"tracks": part}})
        except Exception as exc:
            if "23503" not in str(exc):
                raise
            gone = _gone([r["trip_id"] for r in part])
            if gone and len(gone) < len(part):
                tc.rpc("tr_engine_flush", {"p": {"tracks": [r for r in part if r["trip_id"] not in gone]}})
    for x in lives:
        x.saved_track = time.monotonic()


def _gone(ids: list) -> set:
    """Trips that no longer exist (a removed demo day, a deleted trip): forget them, so one of them never blocks the others."""
    there = {r["id"] for part in tc.chunks(list(set(ids)), 100) for r in tc.rows(supabase.table("trips").select("id").in_("id", part))}
    gone = set(ids) - there
    for i in gone:
        drop(i)
    return gone


def flush_visits() -> None:
    with _lock:
        rows, _visits[:] = list(_visits), []
    if not rows:
        return
    final = {(r["trip_id"], r["stop_id"]): r for r in rows}
    try:
        for part in tc.chunks(list(final.values()), 300):
            supabase.table("stop_visits").upsert(part, on_conflict="trip_id,stop_id").execute()
    except Exception as exc:
        log.warning("stop visits: %s", str(exc)[:200])
        gone = _gone([r["trip_id"] for r in rows]) if "23503" in str(exc) else set()
        with _lock:
            _visits[:0] = [r for r in rows if r["trip_id"] not in gone]


def _row(v: str, p: dict, trip_id: Optional[str]) -> dict:
    return {"vehicle_id": v, "org_id": p["org"], "lat": p["lat"], "lng": p["lng"], "speed": p["speed"], "heading": p["heading"], "source": p["source"],
            "recorded_at": p["at"].isoformat(), "still_since": p["still_since"].isoformat() if p["still_since"] else None, "trip_id": trip_id}


def flush_gps() -> None:
    """A local server reads the tracking account without running this engine: it saves those places itself, and nothing of the trips."""
    if _started:
        return
    with _lock:
        ch = [(v, dict(_pos[v])) for v in _changed if v in _pos and _pos[v]["source"] == "itrack"]
        _changed.difference_update(v for v, _ in ch)
    if ch:
        tc.rpc("tr_engine_flush", {"p": {"positions": [_row(v, p, None) for v, p in ch], "trips": []}})


def flush() -> None:
    now = time.monotonic()
    flush_visits()
    with _lock:
        ch = [(v, dict(_pos[v])) for v in _changed if v in _pos]
        _changed.clear()
        lives = list(_live.values())
    run = {x.vehicle_id: x.id for x in lives if not x.ended}
    pos = [_row(v, p, run.get(v)) for v, p in ch]
    trips = [x for x in lives if x.dirty and now - x.saved_trip > 30]
    if pos or trips:
        tc.rpc("tr_engine_flush", {"p": {"positions": pos, "trips": [{"id": x.id, "progress_state": x.state, "last_fix_at": x.last.isoformat() if x.last else None} for x in trips]}})
        for x in trips:
            x.saved_trip, x.dirty = now, False
    due = [x for x in lives if x.pts and now - x.saved_track > TRACK_EVERY_S]
    if due:
        save_tracks(due[:60])


# ── the clock ───────────────────────────────────────────────────────────────
def sweep(org_id: str, now: Optional[datetime] = None) -> None:
    """Trips nobody ended, and planned trips that never ran."""
    now = now or tc.now_utc()
    with _lock:
        lives = [x for x in _live.values() if x.org == org_id and not x.ended]
    for lv in lives:
        end = lv.planned.get(lv.stops[-1]["id"]) if lv.stops else None
        end = end or lv.started + timedelta(hours=2)
        quiet = (now - (lv.last or lv.started)).total_seconds()
        if now > end + timedelta(minutes=45) and (quiet > 1500 or (lv.still and (now - lv.still[0]).total_seconds() > 1800)):
            finish(lv, lv.last or now, "auto_completed" if lv.arrived_last() else "uncertain")
        elif lv.arrived_last():
            _maybe_end(lv, now)
    today = tc.today()
    for day in (today, today - timedelta(days=1)):
        d = tp.get_day(org_id, day)
        if not d.rows or not d.meta.get("published_at"):
            continue
        m = tc.minute_of(day, now)
        lost = [r for r in list(d.rows.values()) if r["status"] == "planned" and not r.get("trip_id") and not r.get("outcome") and m > r["depart_min"] + r["duration_min"] + 60
                and (r.get("pub") or not r.get("site_id"))]          # a work site's trip nobody was told about was not missed
        if lost and org_id not in _no_miss:
            tp.set_fields(org_id, day, [{"id": r["id"], "set": {"outcome": "missed"}} for r in lost])


_no_miss: set = set()                # companies whose drivers do not use tracking yet: nothing is called "missed"
_started = False


def orgs() -> list:
    import module_orgs
    return sorted(module_orgs.transport_ids())


def _loop() -> None:
    n = 0
    while True:
        t = time.monotonic()
        try:
            ids = orgs()
            for o in ids:
                load_org(o)
            flush()
            if n % 6 == 0:
                for o in ids:
                    sweep(o)
            if n % 60 == 0:
                tp.prepare_ahead()
            if n % 60 == 30:
                import transport_rating
                for o in ids:
                    transport_rating.keep_fresh(o)
        except Exception as exc:
            log.warning("engine tick: %s", str(exc)[:200])
        n += 1
        time.sleep(max(1.0, TICK_S - (time.monotonic() - t)))


def start_worker() -> None:
    global _started
    if _started or not tc.enabled() or os.getenv("LIFECYCLE_SWEEP", "1") == "0":
        return
    _started = True
    threading.Thread(target=_loop, name="transport-engine", daemon=True).start()


# ── changes from the office while the bus is out ────────────────────────────
def follow(trip_id: str, *, driver_id: Optional[str] = None, vehicle_id: Optional[str] = None, route_id: Optional[str] = None) -> None:
    """The dispatcher changed the driver, the bus or the stops of a running trip."""
    with _lock:
        lv = _live.get(trip_id)
    if lv is None:
        return
    if driver_id:
        lv.driver_id = lv.trip["driver_id"] = driver_id
    if vehicle_id and vehicle_id != lv.vehicle_id:
        lv.vehicle_id = lv.trip["vehicle_id"] = vehicle_id
    if route_id and route_id != lv.route_id:
        reroute(lv, route_id)


def reroute(lv: Live, route_id: str) -> None:
    """The trip continues on a road with other stops: what was driven so far is
    judged again on the new list, so stops already served stay served."""
    old = lv.pts
    t0 = lv.t0
    lv.trip["route_id"] = route_id
    lv.set_route(route_id)
    with _lock:
        _visits[:] = [v for v in _visits if v["trip_id"] != lv.id]
    try:
        supabase.table("stop_visits").delete().eq("trip_id", lv.id).execute()
    except Exception as exc:
        log.warning("reroute %s: %s", lv.id, str(exc)[:120])
    lv.pts, lv.state, lv.visits, lv.last, lv.still, lv.fix = [], sp.new_state(), {}, None, None, []
    lv.stands = []
    ds: list = []
    for x in old:
        ds += lv._one({"at": t0 + timedelta(seconds=x[0]), "lat": x[1], "lng": x[2], "speed": x[3], "heading": x[4]})
    lv.fix = lv.fix[-900:]
    lv._keep(ds)
    lv.dirty = True


def drop(trip_id: str) -> None:
    """The trip was cancelled."""
    with _lock:
        lv = _live.pop(trip_id, None)
        if lv:
            lv.ended = True


def position(vehicle_id: Optional[str], max_age_min: float = 15) -> Optional[dict]:
    p = _pos.get(vehicle_id) if vehicle_id else None
    if not p or (tc.now_utc() - p["at"]).total_seconds() > max_age_min * 60:
        return None
    return p


def driver_position(driver_id: Optional[str], max_age_min: float = 30) -> Optional[tuple]:
    p = _driver_pos.get(driver_id) if driver_id else None
    return p if p and (tc.now_utc() - p[2]).total_seconds() <= max_age_min * 60 else None


def driver_seen(driver_id: str, lat: float, lng: float, at: datetime) -> None:
    old = _driver_pos.get(driver_id)
    if not old or old[2] < at:
        _driver_pos[driver_id] = (lat, lng, at)
