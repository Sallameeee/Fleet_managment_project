"""DEMO PHONE — a virtual driver phone for demo organisations.

It does what the driver app does (RouteMind-app lib/tracking_service.dart and
lib/ping_buffer.dart), through the same public endpoints with the same payloads:

  sign in                POST /auth/login, renewed with /auth/refresh
  phone check            POST /drivers/me/readiness
  start / end            POST /trips/start, POST /trips/{id}/end
  a GPS fix every 5 s    POST /trips/{id}/pings, uploaded every 15 s, every 5 s
                         near or at a stop; up to 200 fixes a batch
  a heartbeat a minute   POST /trips/{id}/heartbeat with the phone's own state,
                         and at once when that state changes
  the app's own log      POST /trips/{id}/events
  attendance (School)    POST /trips/{id}/attendance
  stop decisions         POST /trips/{id}/stop-visits from the app's own stop
                         tracker (stop_progress, the rule the app mirrors 1:1),
                         through an outbox that waits for the network

When the plan takes the network away, fixes and heartbeats wait in the phone
with their original times and go up together afterwards. When the app is closed
nothing is recorded, and the first heartbeat after it carries Android's reason.

It never writes to the database: alerts, schedule verdicts, silence causes and
automatic endings come from the real engine, and the server checks the app's
stop decisions against its own as it does for every phone.

The clock and the HTTP client are passed in (tests drive it without a server).
"""

from __future__ import annotations

import logging
import math
import random
import time as _time
import uuid
from datetime import datetime, timezone
from typing import Callable, Optional

import route_match
import stop_progress

log = logging.getLogger("demo_phone")

APP_VERSION = "1.7.0"
APP_BUILD = 9
FLUSH_FAR_S = 15.0
FLUSH_NEAR_S = 5.0
NEAR_STOP_M = 1000.0
HEARTBEAT_S = 60.0
PING_BATCH = 200
HB_BATCH = 100
EVENT_BATCH = 200
VISIT_BATCH = 20             # the app's stop-visit outbox, per flush

PHONES = [  # maker, model, Android, sdk, app closed how
    ("samsung", "SM-A155F", "14", 34), ("samsung", "SM-A256E", "15", 35), ("Xiaomi", "23108RN04Y", "14", 34),
    ("OPPO", "CPH2579", "14", 34), ("realme", "RMX3834", "14", 34), ("samsung", "SM-A057F", "14", 34),
    ("Infinix", "Infinix X6525", "13", 33), ("vivo", "V2317", "14", 34),
]


class PhoneError(Exception):
    """The run cannot go on (the server said no)."""


def iso(epoch: float) -> str:
    return datetime.fromtimestamp(epoch, timezone.utc).isoformat(timespec="milliseconds").replace("+00:00", "Z")


class VirtualPhone:
    """One driver's phone for one trip. Call tick() about once a second."""

    def __init__(self, plan: dict, t0: float, *, http, login: str, password: str, assignment_id: str,
                 vehicle_id: Optional[str], stops: list, seed: int, progress: Optional[dict] = None,
                 end_mode: str = "auto", roster: Optional[Callable] = None, clock: Callable[[], float] = _time.time,
                 relogin: Optional[Callable[[], str]] = None, school: bool = False, afternoon: bool = False,
                 route_coords: Optional[list] = None):
        self.plan, self.t0, self.http = plan, t0, http
        self.login_name, self.password, self.relogin = login, password, relogin
        self.assignment_id, self.vehicle_id, self.stops = assignment_id, vehicle_id, stops
        self.clock = clock
        self.end_mode, self.school, self.afternoon = end_mode, school, afternoon
        self.rnd = random.Random(seed ^ 0x5EED)
        self.fixes = plan["fixes"]
        p = progress or {}
        self.trip_id: Optional[str] = p.get("trip_id")
        self.resumed = bool(self.trip_id)
        self.i = int(p.get("i") or 0)               # fixes the server has
        self.cap = self.i                           # fixes the phone has looked at
        self.hb_at = p.get("hb_at")                 # plan seconds of the last heartbeat
        self.marked = set(p.get("marked") or [])
        self.done_marks = set(p.get("windows") or [])
        self.ended = bool(p.get("ended"))
        self.end_reason = p.get("end_reason")
        self.stats = dict(p.get("stats") or {"fixes": 0, "late_fixes": 0, "heartbeats": 0, "requests": 0, "errors": 0})
        self.buf: list = []
        self.hbs: list = []
        self.events: list = []
        self.students: Optional[list] = None
        self.access = self.refresh = None
        self.last_flush = -1e9
        self.retry_at = -1e9
        self.fails = 0
        self.net_was = True
        self.loc_was = True
        self.dead_was = False
        self.exit_info = None
        self.model = PHONES[seed % len(PHONES)]
        self.battery0 = 62 + seed % 37
        self.last_fix_rel = None
        self.now_rel = 0.0
        self.trip_status = "active"
        # The app's own stop tracker: the shared rule (stop_progress, mirrored
        # 1:1 by the app) on the phone's own fixes, in route mode. Its verdicts
        # go up through the outbox to POST /trips/{id}/stop-visits, as the app's do.
        self.sp_stops = [{"id": s["id"], "stop_order": k + 1, "name": s.get("name"), "lat": s["lat"], "lng": s["lng"]}
                         for k, s in enumerate(stops)]
        self.sp_cfg = stop_progress.config()
        self.sp_route = None
        if route_coords:
            try:
                self.sp_route = route_match.prepare(route_coords, self.sp_stops)
            except Exception:  # noqa: BLE001 — the 2D rule then, like the app without a line
                self.sp_route = None
        self.sp_state = p.get("sp") or stop_progress.new_state()
        self.visits: list = list(p.get("vq") or [])

    # ── progress kept in demo_runs (so a server restart continues the trip) ──
    def progress(self) -> dict:
        return {"trip_id": self.trip_id, "i": self.i, "hb_at": self.hb_at, "marked": sorted(self.marked),
                "windows": sorted(self.done_marks), "ended": self.ended, "end_reason": self.end_reason, "stats": self.stats,
                "at": round(self.now_rel), "waiting": len(self.buf), "sp": self.sp_state, "vq": self.visits}

    # ── HTTP, like api.dart ──────────────────────────────────────────────────
    def _sign_in(self) -> None:
        r = self.http.post("/auth/login", json={"login": self.login_name, "password": self.password})
        if r.status_code == 401 and self.relogin:
            self.password = self.relogin()
            r = self.http.post("/auth/login", json={"login": self.login_name, "password": self.password})
        if r.status_code in (401, 403):
            raise PhoneError(f"sign-in refused: {r.status_code} {r.text[:160]}")
        r.raise_for_status()
        d = r.json()
        self.access, self.refresh = d["access_token"], d.get("refresh_token")

    def _call(self, method: str, path: str, body=None):
        if not self.access:
            self._sign_in()
        self.stats["requests"] += 1
        for attempt in (0, 1):
            r = self.http.request(method, path, json=body, headers={"Authorization": f"Bearer {self.access}"})
            if r.status_code != 401 or attempt:
                return r
            try:
                rr = self.http.post("/auth/refresh", json={"refresh_token": self.refresh})
                if rr.status_code == 200:
                    d = rr.json()
                    self.access, self.refresh = d["access_token"], d.get("refresh_token") or self.refresh
                    continue
            except Exception:  # noqa: BLE001
                pass
            self._sign_in()
        return r

    # ── phone state ──────────────────────────────────────────────────────────
    def _window(self, kind: str, rel: float) -> Optional[dict]:
        for w in self.plan.get("phone") or []:
            if w["kind"] == kind and w["from"] <= rel < w["to"]:
                return w
        return None

    def _battery(self, rel: float) -> int:
        return int(max(6, min(100, self.battery0 - max(0.0, rel - self.plan["start_rel"]) / 60.0 * 0.22)))

    def _health(self, rel: float, loc_on: bool, online: bool) -> dict:
        maker, _model, _rel, sdk = self.model
        age = None if self.last_fix_rel is None else max(0, round(rel - self.last_fix_rel))
        h = {"issues": [] if loc_on else ["location_on"], "loc_on": loc_on, "gps": "ok" if loc_on else "off",
             "perm": "always", "saver": False, "gps_on": loc_on, "airplane": False, "ignoring_opt": True,
             "bg_restricted": False, "bucket": 10, "autostart": True, "exact_alarm": True, "notif": True,
             "maker": maker, "sdk": sdk, "net": "cellular" if online else "none"}
        if age is not None:
            h["fix_age_s"] = age
        return h

    def _event(self, rel: float, type_: str, message: Optional[str] = None, data: Optional[dict] = None) -> None:
        e = {"id": str(uuid.uuid4()), "type": type_, "at": iso(self.t0 + rel)}
        if message:
            e["message"] = message
        if data is not None:
            e["data"] = data
        self.events.append(e)

    def _heartbeat(self, rel: float, loc_on: bool, online: bool, why: Optional[str] = None) -> None:
        phone = self._health(rel, loc_on, online)
        if why:
            phone["why"] = why
        if self.exit_info:
            phone["exit"] = self.exit_info
        self.hbs.append({"sent_at": iso(self.t0 + rel), "battery": self._battery(rel),
                         "net_state": "online" if online else "offline", "phone": phone})
        self.hb_at = rel

    # ── before and at the start ──────────────────────────────────────────────
    def _readiness(self) -> None:
        maker, model, android, sdk = self.model
        ok = ["location_on", "location_permission", "location_accuracy", "location_always", "notifications",
              "battery_optimization", "autostart", "battery_saver", "battery_level", "internet", "auto_time", "app_update"]
        items = [{"key": k, "status": "ok", "blocking": k in ("location_on", "location_permission")} for k in ok]
        try:
            self._call("POST", "/drivers/me/readiness", {
                "items": items, "context": "pre_trip", "checked_at": iso(self.clock()), "manufacturer": maker,
                "phone_model": model, "android_version": android, "sdk_int": sdk, "app_version": APP_VERSION, "app_build": APP_BUILD})
        except Exception as exc:  # noqa: BLE001
            log.info("readiness: %s", str(exc)[:120])

    def _start(self, rel: float) -> None:
        self._sign_in()
        self._call("GET", "/trips/my-assignments")
        self._readiness()
        r = self._call("POST", "/trips/start", {"assignment_id": self.assignment_id, "vehicle_id": self.vehicle_id})
        if r.status_code == 409:
            t = ((r.json().get("detail") or {}) if isinstance(r.json().get("detail"), dict) else {}).get("active_trip") or {}
            if t.get("assignment_id") != self.assignment_id:
                raise PhoneError(f"the driver already has an active trip: {r.text[:160]}")
            self.trip_id = t.get("id") or t.get("trip_id")
        elif r.status_code in (200, 201):
            d = r.json()
            self.trip_id = d.get("id") or d.get("trip_id") or (d.get("trip") or {}).get("id")
        elif r.status_code >= 500:
            r.raise_for_status()
        else:
            raise PhoneError(f"start refused: {r.status_code} {r.text[:200]}")
        if not self.trip_id:
            raise PhoneError(f"no trip id in the answer: {r.text[:160]}")
        self._event(rel, "svc.started", data={"resumed": False, "stops": len(self.stops), "next_index": 0})
        self._event(rel, "app.start", data={"manufacturer": self.model[0], "model": self.model[1], "android": self.model[2], "sdk": self.model[3]})
        self._event(rel, "perm.location", data={"permission": "always", "location_service_on": True})
        self._event(rel, "gps.stream_start", data={"provider": "fused", "restarts": 0})
        self._heartbeat(rel, True, True)

    # ── sending ──────────────────────────────────────────────────────────────
    def _near_stop(self) -> bool:
        if not self.buf and self.cap == 0:
            return True
        f = self.fixes[min(self.cap, len(self.fixes)) - 1]
        kx = 111_320.0 * math.cos(math.radians(f[1]))
        return any(math.hypot((s["lng"] - f[2]) * kx, (s["lat"] - f[1]) * 110_574.0) <= NEAR_STOP_M for s in self.stops)

    def _answer(self, d: dict) -> None:
        st = d.get("trip_status") or d.get("status")
        if st and st != "active":
            self.trip_status = st
            self.end_reason = d.get("end_reason") or self.end_reason
            self.ended = True

    def _send(self, rel: float) -> None:
        """Everything waiting, oldest first; a failure keeps it all."""
        if rel < self.retry_at or not self.trip_id:
            return
        try:
            while self.buf:
                batch = self.buf[:PING_BATCH]
                r = self._call("POST", f"/trips/{self.trip_id}/pings", [x[1] for x in batch])
                if r.status_code >= 500 or r.status_code == 429:
                    raise RuntimeError(f"pings {r.status_code}")
                self.stats["fixes"] += len(batch)
                self.stats["late_fixes"] += sum(1 for x in batch if rel - x[2] > 90)
                self.buf = self.buf[len(batch):]
                self.i = batch[-1][0] + 1
                if r.status_code < 300:
                    self._answer(r.json() if r.content else {})
                else:
                    self.stats["errors"] += 1
                    self.stats["last_error"] = f"pings {r.status_code} {r.text[:120]}"
                    if r.status_code in (404, 409):
                        self.ended = True
                        return
            while self.hbs:
                batch = self.hbs[:HB_BATCH]
                r = self._call("POST", f"/trips/{self.trip_id}/heartbeat", batch)
                if r.status_code >= 500 or r.status_code == 429:
                    raise RuntimeError(f"heartbeat {r.status_code}")
                self.stats["heartbeats"] += len(batch)
                self.hbs = self.hbs[len(batch):]
                self.exit_info = None
                if r.status_code < 300:
                    self._answer(r.json() if r.content else {})
            for v in self.visits[:VISIT_BATCH]:
                r = self._call("POST", f"/trips/{self.trip_id}/stop-visits", v)
                if r.status_code >= 500 or r.status_code == 429:
                    raise RuntimeError(f"stop-visits {r.status_code}")
                if r.status_code >= 300:      # refused: the app moves it to its dead letters
                    self.stats["errors"] += 1
                    self.stats["last_error"] = f"stop-visits {r.status_code} {r.text[:120]}"
                self.stats["visits"] = self.stats.get("visits", 0) + 1
                self.visits.pop(0)
            if self.events:
                batch = self.events[:EVENT_BATCH]
                r = self._call("POST", f"/trips/{self.trip_id}/events",
                               {"app_version": APP_VERSION, "build": str(APP_BUILD), "platform": "android", "events": batch})
                if r.status_code >= 500:
                    raise RuntimeError(f"events {r.status_code}")
                self.events = self.events[len(batch):]
            self.fails = 0
        except PhoneError:
            raise
        except Exception as exc:  # noqa: BLE001 — the app keeps its buffer and tries again
            self.fails += 1
            self.stats["errors"] += 1
            self.stats["last_error"] = f"{type(exc).__name__}: {str(exc)[:120]}"
            self.retry_at = rel + min(60.0, 5.0 * self.fails)

    # ── attendance (School only) ─────────────────────────────────────────────
    def _attendance(self, rel: float) -> None:
        for n, v in enumerate(self.plan.get("visits") or []):
            key = f"v{v['k']}"
            if key in self.marked or rel < v["arrive"] + 8:
                continue
            if self.students is None:
                r = self._call("GET", f"/trips/{self.trip_id}/students")
                self.students = (r.json().get("students") or []) if r.status_code < 300 else []
            name = (v.get("name") or "").strip()
            here = [s for s in self.students if (s.get("drop_off_stop") or "").strip() == name]
            last = v["k"] == len(self.stops) - 1
            if self.afternoon and v["k"] == 0:
                here = []
            for s in here:
                sid = s.get("student_id") or s.get("id")
                absent = random.Random(f"{self.assignment_id}{sid}").random() < 0.07
                body = {"student_id": sid, "boarded": not absent}
                if self.afternoon and not absent:
                    body["drop_off_stop"] = name
                r = self._call("POST", f"/trips/{self.trip_id}/attendance", body)
                if r.status_code >= 500:
                    return
                if r.status_code >= 300:
                    self.stats["last_error"] = f"attendance {r.status_code} {r.text[:120]}"
            self.marked.add(key)
            if last:
                return

    # ── the app's loop ───────────────────────────────────────────────────────
    def tick(self) -> None:
        if self.ended:
            return
        rel = self.now_rel = self.clock() - self.t0
        if not self.trip_id:
            if rel < self.plan["start_rel"] or rel < self.retry_at:
                return
            try:
                self._start(rel)
            except PhoneError:
                raise
            except Exception as exc:  # noqa: BLE001
                self.fails += 1
                self.stats["last_error"] = f"start: {str(exc)[:120]}"
                if self.fails > 12:
                    raise PhoneError(f"could not start the trip: {exc}")
                self.retry_at = rel + min(60.0, 5.0 * self.fails)
            return
        dead = self._window("killed", rel)
        if dead:
            if not self.dead_was:
                self.dead_was = True
                try:                                     # the app's own last word, when Android lets it
                    self._call("POST", f"/trips/{self.trip_id}/app-state", {"state": "detached"})
                except Exception:  # noqa: BLE001
                    pass
            self._skip(rel)
            return
        if self.dead_was:
            self.dead_was = False
            w = next((w for w in self.plan.get("phone") or [] if w["kind"] == "killed" and w["to"] <= rel), None) or {}
            self.exit_info = {"cause": w.get("cause", "user_closed"), "reason": "USER_REQUESTED", "at": iso(self.t0 + w.get("from", rel)),
                              "desc": "remove task"}
            self._event(rel, "svc.exit", "the app had stopped: " + self.exit_info["cause"], dict(self.exit_info))
            self._event(rel, "svc.started", data={"resumed": True, "stops": len(self.stops)})
            self._heartbeat(rel, True, True, "start")
            self.last_flush = -1e9
        online = self._window("offline", rel) is None
        loc_on = self._window("loc_off", rel) is None
        # the server (and this simulator) was restarted: a real phone kept beating meanwhile
        while self.resumed and self.hb_at is not None and rel - self.hb_at >= 2 * HEARTBEAT_S:
            at = self.hb_at + HEARTBEAT_S
            if self._window("killed", at):
                self.hb_at = at
                continue
            self._heartbeat(at, self._window("loc_off", at) is None, self._window("offline", at) is None)
        self.resumed = False
        self._capture(rel)
        if loc_on != self.loc_was:
            self.loc_was = loc_on
            self._event(rel, "gps.switch", f"location switch turned {'on' if loc_on else 'off'}", {"on": loc_on})
            self._event(rel, "ready.trip_restored" if loc_on else "ready.trip_broken",
                        f"location_on {'is fine again' if loc_on else 'stopped during the trip'}", {"key": "location_on", "reason": "watch"})
            self._heartbeat(rel, loc_on, online, "health")
        elif self.hb_at is None or rel - self.hb_at >= HEARTBEAT_S:
            self._heartbeat(rel, loc_on, online)
        back = online and not self.net_was
        self.net_was = online
        if not online:
            return
        if back:
            self._event(rel, "queue.sent", data={"pings": len(self.buf), "heartbeats": len(self.hbs), "offline": True})
            self.last_flush = -1e9
        every = FLUSH_NEAR_S if (self._near_stop() or len(self.buf) > 6 or self.fails) else FLUSH_FAR_S
        if rel - self.last_flush >= every - 0.05 and (self.buf or self.hbs or self.events or self.visits):
            self.last_flush = rel
            self._send(rel)
            if self.ended:
                return
            if self.school and not self.fails:
                try:
                    self._attendance(rel)
                except PhoneError:
                    raise
                except Exception as exc:  # noqa: BLE001
                    self.stats["last_error"] = f"attendance: {str(exc)[:120]}"
        self._maybe_end(rel)

    def _capture(self, rel: float) -> None:
        while self.cap < len(self.fixes) and self.fixes[self.cap][0] <= rel:
            f = self.fixes[self.cap]
            ix = self.cap
            self.cap += 1
            if self._window("killed", f[0]) or self._window("loc_off", f[0]):
                continue
            online = self._window("offline", f[0]) is None
            self.last_fix_rel = f[0]
            self.buf.append((ix, {"lat": f[1], "lng": f[2], "speed": f[3], "heading": f[4], "accuracy": f[5],
                                  "speed_accuracy": f[6], "recorded_at": iso(self.t0 + f[0]), "battery": self._battery(f[0]),
                                  "net_state": "online" if online else "offline"}, f[0]))
            self._track({"lat": f[1], "lng": f[2], "speed": f[3], "accuracy": f[5], "recorded_at": iso(self.t0 + f[0])}, f[0])

    def _track(self, fix: dict, rel: float) -> None:
        try:
            self.sp_state, ds = stop_progress.step(self.sp_state, self.sp_stops, fix, self.sp_cfg, self.sp_route)
        except Exception as exc:  # noqa: BLE001 — the app logs and carries on
            self.stats["last_error"] = f"tracker: {str(exc)[:120]}"
            return
        self._visits(ds, rel)

    def _visits(self, ds: list, rel: float) -> None:
        for d in ds:
            if d.get("type") != "visit":
                continue
            v = {"stop_id": d["stop_id"], "status": d["status"], "arrival_time": d.get("arrival_time") or iso(self.t0 + rel),
                 "skipped": d["status"] == "skipped"}
            if d.get("departure_time"):
                v["departure_time"] = d["departure_time"]
            if d.get("closest_m") is not None:
                v["closest_m"] = d["closest_m"]
            self.visits.append(v)

    def _finish_stops(self, rel: float) -> None:
        """Driver pressed End: the app closes the stop it is at, the rest are skipped."""
        try:
            self.sp_state, ds = stop_progress.finalize(self.sp_state, self.sp_stops, iso(self.t0 + rel), self.sp_cfg)
            self._visits(ds, rel)
        except Exception as exc:  # noqa: BLE001
            self.stats["last_error"] = f"tracker end: {str(exc)[:120]}"

    def _skip(self, rel: float) -> None:
        while self.cap < len(self.fixes) and self.fixes[self.cap][0] <= rel:
            self.cap += 1

    def _maybe_end(self, rel: float) -> None:
        end = self.plan["end_s"]
        wait = 95 if self.end_mode == "driver" else 780      # 'auto': the server closes it; 13 min is the safety net
        if rel < end + wait or self.buf:
            return
        if rel < self.retry_at:
            return
        self._finish_stops(rel)
        self._send(rel)
        if self.ended or self.visits or self.buf:
            return
        try:
            r = self._call("POST", f"/trips/{self.trip_id}/end", {"ended_at": iso(self.t0 + rel)})
        except Exception as exc:  # noqa: BLE001 — no network: the driver presses End again a little later
            self.stats["last_error"] = f"end: {str(exc)[:120]}"
            self.retry_at = rel + 15
            return
        if r.status_code < 500:
            self.ended = True
            self.end_reason = self.end_reason or ("driver" if self.end_mode == "driver" else "driver_after_wait")

    def stop(self) -> None:
        """Someone pressed Stop on the demo page: the driver ends the trip now."""
        if self.trip_id and not self.ended:
            rel = self.clock() - self.t0
            self._finish_stops(rel)
            self.retry_at = -1e9
            self._send(rel)
            if not self.ended:
                self._call("POST", f"/trips/{self.trip_id}/end", {"ended_at": iso(self.t0 + rel)})
            self.ended = True
            self.end_reason = "stopped"

    def drain(self) -> None:
        """The last log lines go up after the trip is over, like the app's buffer."""
        self.retry_at = -1e9
        if self.trip_id and self.events:
            try:
                self._call("POST", f"/trips/{self.trip_id}/events",
                           {"app_version": APP_VERSION, "build": str(APP_BUILD), "platform": "android", "events": self.events[:EVENT_BATCH]})
                self.events = []
            except Exception:  # noqa: BLE001
                pass
