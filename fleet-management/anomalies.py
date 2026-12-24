"""CRITICAL ANOMALIES → admin (Part 5).

Three situations an admin must hear about while they can still act:

  gps_lost          the driver app is ALIVE (signals / heartbeats keep arriving)
                    but no accepted GPS fix for >= threshold minutes (default 3):
                    location switched off, permission revoked, phone in a metal
                    box... Parents see a frozen bus. One alert per episode (the
                    episode is keyed by the last fix time, so after GPS comes
                    back a new loss is a new alert).
  trip_not_started  an assignment for TODAY whose start_time + threshold
                    minutes (default 10) has passed without any trip started for
                    it (driver forgot, or the app could not start). One per
                    assignment per day; stops being checked after end_time
                    (or 3 h after the start when there is no end time).
  off_route         already DETECTED (routers/trips.py, Edit Logs off_route);
                    this module only adds the admin notification, at most one
                    per trip per 15 minutes.

Where it lands, keeping School / University separate:
  * an `alerts` row (both modules — the Logs page and the dashboard alert
    feed); Arabic text in meta like every other log point,
  * a manager notification (School orgs only: notifications_logic is School-
    gated; University admins read the Logs page),
  * the trip decision log (Trip debug) with a plain-language reason.

Configurable per org in Edit Logs (organizations.log_settings): enabled,
threshold, and `notify` (admin notification on/off). The two new alert types
need migration 050 (enum values); until it is applied, the module detects and
logs to Trip debug only (probe cached like the other schema probes).
Never raises into the caller.
"""
from __future__ import annotations

import logging
import time
from datetime import date, datetime, timedelta, timezone
from typing import Optional

import live_status
import trip_events
import trip_lifecycle as lc
from database import supabase
from log_settings_logic import effective_log_settings


def _legacy_notify() -> bool:
    """The old per-type manager notifications, used only when the calm event
    policy is switched off (EVENT_POLICY_ENABLED=0). With the policy on, the
    event engine decides: red events ring once, the rest stay silent."""
    try:
        import event_engine
        return not event_engine.policy_enabled()
    except Exception:
        return True

log = logging.getLogger("anomalies")

DEFAULT_GPS_LOST_MIN = 3
DEFAULT_NOT_STARTED_MIN = 10
NOT_STARTED_WINDOW_H = 3
OFF_ROUTE_NOTIFY_EVERY_S = 15 * 60
NOT_STARTED_EVERY_S = 60

_last_not_started_check = 0.0


def _settings(org_id: str, type_: str, default_threshold: float) -> tuple[bool, float, bool]:
    """(enabled, threshold, notify) from Edit Logs; defaults when missing."""
    try:
        s = effective_log_settings(org_id).get(type_) or {}
        return (bool(s.get("enabled", True)), float(s.get("threshold") or default_threshold),
                bool(s.get("notify", True)))
    except Exception:
        return True, float(default_threshold), True


def types_available() -> bool:
    """True once migration 050 added gps_lost / trip_not_started to alert_type."""
    def _f():
        supabase.table("alerts").select("id").eq("type", "gps_lost").limit(1).execute()
        return True
    return lc._cached("enum:anomalies", _f)


def _module(org_id: str) -> Optional[str]:
    try:
        from capacity_logic import org_module
        return org_module(org_id)
    except Exception:
        return None


def _notify_manager(org_id: str, ntype: str, title: str, body: str, related_id: Optional[str], dedup_key: str) -> None:
    """Manager notification — School orgs only (create_notification is School-
    gated itself; checked here too so University never even tries)."""
    if _module(org_id) != "school":
        return
    try:
        from notifications_logic import create_notification
        create_notification(org_id, "manager", None, ntype, title, body, related_id=related_id, dedup_key=dedup_key)
    except Exception as exc:
        log.info("anomaly notification skipped (%s): %s", dedup_key, str(exc)[:120])


def _insert_alert(row: dict) -> bool:
    """Insert unless the same (type, driver, occurred_at) exists. True if new."""
    try:
        q = (supabase.table("alerts").select("id").eq("type", row["type"]).eq("driver_id", row["driver_id"])
             .eq("occurred_at", row["occurred_at"]))
        if row.get("trip_id"):
            q = q.eq("trip_id", row["trip_id"])
        if q.limit(1).execute().data:
            return False
        if "meta" in row and not lc.has_col("alerts", "meta"):
            row = {k: v for k, v in row.items() if k != "meta"}
        supabase.table("alerts").insert(row).execute()
        return True
    except Exception as exc:
        log.warning("anomaly alert %s failed: %s", row.get("type"), str(exc)[:160])
        return False


def _hm(dt: datetime) -> str:
    return lc.fmt_time_en(dt)


# ── gps_lost ────────────────────────────────────────────────────────────────
def check_gps_lost(trip: dict, *, now: Optional[datetime] = None) -> Optional[str]:
    """Called by the lifecycle sweeper for every ACTIVE trip (the row carries
    the signal columns). Returns 'alerted' / 'logged' / None."""
    now = now or lc.now_utc()
    try:
        enabled, thr_min, notify = _settings(trip["org_id"], "gps_lost", DEFAULT_GPS_LOST_MIN)
        if not enabled:
            return None
        st = live_status.for_trip({**trip, "status": "active"}, now=now)
        if st.get("state") != live_status.ONLINE_NO_GPS:
            return None
        since = lc.parse_dt(trip.get("last_fix_at")) or lc.parse_dt(trip.get("started_at"))
        if since is None:
            return None
        mins = (now - since).total_seconds() / 60.0
        if mins < thr_min:
            return None
        had_fix = trip.get("last_fix_at") is not None
        # Fixes are ARRIVING (a buffered backlog uploaded in several batches, the
        # newest still on its way): the GPS is reporting, the fixes are just old.
        # On the 2026-12-01 replay the sweeper ran between two backlog batches and
        # would have called a 16-min "GPS lost" during a pure network outage.
        arrival = lc._last_arrival(trip["id"])
        arrived_at = lc.parse_dt(arrival.get("created_at")) if arrival else None
        if arrived_at is not None and (now - arrived_at).total_seconds() <= 90:
            return None
        en = (f"Driver app is running but has sent no GPS position for {int(mins)} min "
              f"(since {_hm(since)}{'' if had_fix else ', trip start — never had a fix'}). "
              f"Location may be switched off or blocked on the phone; parents see a frozen bus.")
        ar = (f"تطبيق السائق يعمل لكن لم يرسل أي موقع GPS منذ {lc.ar_minutes(int(mins))} "
              f"(منذ {lc.fmt_time_ar(since)}). قد تكون خدمة الموقع مغلقة أو محجوبة على الهاتف.")
        key = f"gps_lost:{trip['id']}:{since.isoformat()}"
        # ONE real event = ONE alert: the lifecycle may already have logged this
        # very silence as CONNECTION LOST (same marker: the last fix). Enrich that
        # alert instead of adding a second row; the manager notification below
        # still goes out once per episode.
        import event_engine
        if _merge_into_connection_lost(trip, since, int(mins), en, ar):
            if _episode_logged(trip, key):
                return None
            event_engine.gps_off_on_connection_lost(trip, since)  # ONE event: "lost, app running, location off"
            trip_events.emit(trip, "anomaly_gps_lost", en + " (added to the connection-lost alert of the same moment)",
                             {"minutes": round(mins, 1), "since": since.isoformat(), "merged": True}, occurred_at=now)
            if notify and _legacy_notify():
                _notify_manager(trip["org_id"], "gps_lost", "Bus GPS lost", en, trip["id"], key)
            return "merged"
        if types_available():
            if not _insert_alert({"org_id": trip["org_id"], "trip_id": trip["id"], "driver_id": trip.get("driver_id"),
                                  "type": "gps_lost", "lat": None, "lng": None, "detail": en,
                                  "occurred_at": since.isoformat(),
                                  "meta": {"event": "gps_lost", "minutes": int(mins), "since": since.isoformat(),
                                           "had_fix": had_fix, "live_reason": st.get("reason"),
                                           "message_en": en, "message_ar": ar}}):
                return None  # this episode was already alerted
            _episode_logged(trip, key)
        elif _episode_logged(trip, key):
            return None  # pre-050: once per episode per process
        # The event: ongoing from the last fix until fixes resume (event_engine).
        event_engine.gps_lost_opened(trip, since, metrics={"had_fix": had_fix, "threshold_min": thr_min,
                                                           "live_reason": st.get("reason")})
        trip_events.emit(trip, "anomaly_gps_lost", en,
                         {"minutes": round(mins, 1), "since": since.isoformat(), "threshold_min": thr_min,
                          "live_state": st.get("state"), "live_reason": st.get("reason"), "notify": notify},
                         occurred_at=now)
        if notify and _legacy_notify():
            _notify_manager(trip["org_id"], "gps_lost", "Bus GPS lost", en, trip["id"], key)
        return "alerted" if types_available() else "logged"
    except Exception as exc:
        log.warning("gps_lost check %s failed: %s", trip.get("id"), str(exc)[:160])
        return None


def _merge_into_connection_lost(trip: dict, since: datetime, mins: int, en: str, ar: str) -> bool:
    """A connection_lost alert at the same last fix (+-60 s) = the same silence.
    Mark it as "app running, location stopped" (meta) and keep one row."""
    try:
        rows = (supabase.table("alerts").select("id, occurred_at, meta").eq("trip_id", trip["id"])
                .eq("type", "connection_lost").gte("occurred_at", (since - timedelta(seconds=60)).isoformat())
                .lte("occurred_at", (since + timedelta(seconds=60)).isoformat()).limit(1).execute().data)
    except Exception:
        return False
    if not rows:
        return False
    meta = rows[0].get("meta") if isinstance(rows[0].get("meta"), dict) else {}
    try:
        supabase.table("alerts").update({"meta": {**meta, "gps_lost": True, "gps_lost_min": mins,
                                                  "gps_lost_en": en, "gps_lost_ar": ar}}).eq("id", rows[0]["id"]).execute()
    except Exception:
        pass
    return True


_logged_episodes: dict = {}


def _episode_logged(trip: dict, key: str) -> bool:
    """In-process guard so the Trip debug line is written once per episode even
    before migration 050 (no alert row to dedupe on)."""
    if key in _logged_episodes:
        return True
    if len(_logged_episodes) > 5000:
        _logged_episodes.clear()
    _logged_episodes[key] = time.time()
    return False


# ── trip_not_started ────────────────────────────────────────────────────────
def _parse_hm(v) -> Optional[tuple[int, int]]:
    try:
        h, m = str(v).split(":")[:2]
        return int(h), int(m)
    except Exception:
        return None


def check_not_started(*, now: Optional[datetime] = None, force: bool = False) -> int:
    """Throttled (once a minute) scan of TODAY's assignments. Returns alerts made."""
    global _last_not_started_check
    if not force and time.time() - _last_not_started_check < NOT_STARTED_EVERY_S:
        return 0
    _last_not_started_check = time.time()
    from capacity_logic import LOCAL_TZ
    now = now or lc.now_utc()
    local_now = now.astimezone(LOCAL_TZ)
    today = local_now.date()
    made = 0
    try:
        from module_orgs import without_transport   # the transport module watches its own departures
        rows = (without_transport(supabase.table("assignments")
                .select("id, org_id, driver_id, route_id, trip_date, start_time, end_time, shift_label")
                .eq("trip_date", today.isoformat())).execute().data) or []
    except Exception as exc:
        log.warning("not_started: assignments query failed: %s", str(exc)[:120])
        return 0
    due = []
    for a in rows:
        hm = _parse_hm(a.get("start_time"))
        if not hm:
            continue
        start_local = datetime(today.year, today.month, today.day, hm[0], hm[1], tzinfo=LOCAL_TZ)
        enabled, thr_min, notify = _settings(a["org_id"], "trip_not_started", DEFAULT_NOT_STARTED_MIN)
        if not enabled:
            continue
        due_at = start_local + timedelta(minutes=thr_min)
        end_hm = _parse_hm(a.get("end_time"))
        stop_at = (datetime(today.year, today.month, today.day, end_hm[0], end_hm[1], tzinfo=LOCAL_TZ)
                   if end_hm else start_local + timedelta(hours=NOT_STARTED_WINDOW_H))
        if due_at <= local_now < stop_at:
            due.append((a, start_local, due_at, thr_min, notify))
    if not due:
        return 0
    try:
        day_start = datetime(today.year, today.month, today.day, tzinfo=LOCAL_TZ).astimezone(timezone.utc)
        started = {t.get("assignment_id") for t in (supabase.table("trips").select("assignment_id")
                   .in_("assignment_id", [a["id"] for a, *_ in due]).gte("started_at", day_start.isoformat())
                   .execute().data or [])}
    except Exception as exc:
        log.warning("not_started: trips query failed: %s", str(exc)[:120])
        return 0
    for a, start_local, due_at, thr_min, notify in due:
        if a["id"] in started:
            continue
        late = int((local_now - start_local).total_seconds() // 60)
        route = _route_name(a.get("route_id"))
        # The EVENT: one per assignment per day, ONGOING while the trip is late
        # and escalating with the delay; it ends when the trip starts.
        try:
            import event_engine
            end_hm = _parse_hm(a.get("end_time"))
            window_end = (datetime(today.year, today.month, today.day, end_hm[0], end_hm[1], tzinfo=LOCAL_TZ)
                          if end_hm else start_local + timedelta(hours=NOT_STARTED_WINDOW_H))
            event_engine.not_started(a, start_local, now=now, window_end=window_end, route_name=route, threshold_min=thr_min)
        except Exception as exc:
            log.warning("not_started event %s failed: %s", a.get("id"), str(exc)[:120])
        en = (f"Trip not started: {route or 'route'}{' (' + a['shift_label'] + ')' if a.get('shift_label') else ''} "
              f"was due at {start_local.strftime('%H:%M')} and is {late} min late — no trip started by the driver yet.")
        # One numeral style per message: the time in Arabic digits like the rest.
        ar = f"لم تبدأ الرحلة: موعد رحلة {route or 'المسار'} كان {lc.fmt_time_ar(start_local)}، وهي متأخرة {lc.ar_minutes(late)}."
        key = f"not_started:{a['id']}:{today.isoformat()}"
        if types_available():
            new = _insert_alert({"org_id": a["org_id"], "trip_id": None, "driver_id": a["driver_id"], "type": "trip_not_started",
                                 "lat": None, "lng": None, "detail": en, "occurred_at": due_at.astimezone(timezone.utc).isoformat(),
                                 "meta": {"event": "trip_not_started", "assignment_id": a["id"], "route_id": a.get("route_id"),
                                          "due_at": start_local.isoformat(), "late_min": late, "threshold_min": thr_min,
                                          "message_en": en, "message_ar": ar}})
        else:
            new = not _episode_logged({}, key)
        if not new:
            continue
        made += 1
        if notify and _legacy_notify():
            _notify_manager(a["org_id"], "trip_not_started", "Trip not started", en, a["id"], key)
    return made


def _route_name(route_id: Optional[str]) -> Optional[str]:
    if not route_id:
        return None
    try:
        r = supabase.table("routes").select("name").eq("id", route_id).limit(1).execute().data
        return r[0]["name"] if r else None
    except Exception:
        return None


# ── off_route notification ──────────────────────────────────────────────────
_off_route_sent: dict = {}


def off_route_detected(trip: dict, detail: str, occurred_dt: datetime) -> bool:
    """Called right after an off_route alert row is inserted. Notifies managers
    (School) at most once per trip per 15 min, and logs it to Trip debug."""
    try:
        enabled, _thr, notify = _settings(trip["org_id"], "off_route", 300)
        if not enabled:
            return False
        trip_events.emit(trip, "anomaly_off_route", f"Driver is off the planned route: {detail}",
                         {"detail": detail, "notify": notify}, occurred_at=occurred_dt)
        if not notify or not _legacy_notify():
            return False
        bucket = int(occurred_dt.timestamp() // OFF_ROUTE_NOTIFY_EVERY_S)
        last = _off_route_sent.get(trip["id"])
        if last is not None and bucket - last < 1:
            return False
        _off_route_sent[trip["id"]] = bucket
        _notify_manager(trip["org_id"], "off_route", "Bus off route", detail, trip["id"], f"off_route:{trip['id']}:{bucket}")
        return True
    except Exception as exc:
        log.warning("off_route notify %s failed: %s", trip.get("id"), str(exc)[:160])
        return False


# ── moved without starting (driver app's departure watch, auto_trip.py) ─────
def _today_not_started_rows(driver_id: str, day_start_utc: datetime) -> list:
    try:
        cols = "id, occurred_at" + (", meta" if lc.has_col("alerts", "meta") else "")
        return (supabase.table("alerts").select(cols).eq("type", "trip_not_started").eq("driver_id", driver_id)
                .gte("occurred_at", day_start_utc.isoformat()).execute().data) or []
    except Exception:
        return []


def moved_without_start(a: dict, start_local: Optional[datetime], detected: datetime, *,
                        stop_name: Optional[str] = None, distance_m: Optional[float] = None) -> bool:
    """The bus left stop 1 inside the window and no trip was started. One
    `trip_not_started` row per assignment per day (meta.event =
    moved_without_start), manager notification for School orgs. True if new."""
    try:
        from capacity_logic import LOCAL_TZ
        local = detected.astimezone(LOCAL_TZ)
        day_start = datetime(local.year, local.month, local.day, tzinfo=LOCAL_TZ).astimezone(timezone.utc)
        for r in _today_not_started_rows(a["driver_id"], day_start):
            m = r.get("meta") if isinstance(r.get("meta"), dict) else {}
            if m.get("assignment_id") == a["id"] and m.get("event") == "moved_without_start":
                return False
        route = _route_name(a.get("route_id")) or "route"
        stop = stop_name or "the first stop"
        en = (f"The bus left {stop} at {_hm(detected)} but the trip of {route} was not started in the driver app."
              + (f" Scheduled start {start_local.strftime('%H:%M')}." if start_local else ""))
        ar = (f"تحركت الحافلة من {stop_name or 'المحطة الأولى'} الساعة {lc.fmt_time_ar(detected)} دون بدء رحلة {route} في تطبيق السائق.")
        key = f"moved_without_start:{a['id']}:{local.date().isoformat()}"
        if types_available():
            new = _insert_alert({"org_id": a["org_id"], "trip_id": None, "driver_id": a["driver_id"], "type": "trip_not_started",
                                 "lat": None, "lng": None, "detail": en, "occurred_at": detected.isoformat(),
                                 "meta": {"event": "moved_without_start", "assignment_id": a["id"], "route_id": a.get("route_id"),
                                          "due_at": start_local.isoformat() if start_local else None,
                                          "stop_name": stop_name, "distance_m": distance_m,
                                          "message_en": en, "message_ar": ar}})
        else:
            new = not _episode_logged({}, key)
        # The late-start event of this assignment turns red: a bus is moving
        # with nobody tracking it (one event, escalated - not a second row).
        try:
            import event_engine
            due = start_local or detected
            event_engine.not_started(a, due, now=detected, window_end=due + timedelta(hours=NOT_STARTED_WINDOW_H),
                                     route_name=_route_name(a.get("route_id")), moved_at=detected, moved_from=stop_name)
        except Exception as exc:
            log.warning("moved_without_start event %s failed: %s", a.get("id"), str(exc)[:120])
        if new:
            _settings_ok = _settings(a["org_id"], "trip_not_started", DEFAULT_NOT_STARTED_MIN)
            if _settings_ok[2] and _legacy_notify():
                _notify_manager(a["org_id"], "trip_not_started", "Bus moved without starting the trip", en, a["id"], key)
        return bool(new)
    except Exception as exc:
        log.warning("moved_without_start %s failed: %s", a.get("id"), str(exc)[:160])
        return False


# ── wrong way along the route (route mode of the shared stop rule) ──────────
WRONG_WAY_EVERY_S = 15 * 60
_wrong_way_sent: dict = {}


def wrong_way_type_available() -> bool:
    """True once migration 053 added wrong_way to alert_type."""
    def _f():
        supabase.table("alerts").select("id").eq("type", "wrong_way").limit(1).execute()
        return True
    return lc._cached("enum:wrong_way", _f)


def wrong_way_detected(trip: dict, decision: dict, last_fix: Optional[dict] = None) -> bool:
    """The shared rule (route mode) saw the bus drive the wrong way along its
    route (>= 80 m backwards on the line). One alert + one notification per trip
    per 15 minutes; Trip debug already has the decision line. Never raises."""
    try:
        enabled, _thr, notify = _settings(trip["org_id"], "wrong_way", 0)
        if not enabled:
            return False
        at = datetime.fromisoformat(str(decision["at"]).replace("Z", "+00:00"))
        try:  # every detection feeds ONE growing event (event_engine)
            import event_engine
            pl0 = decision.get("payload") or {}
            event_engine.wrong_way(trip, at, back_m=pl0.get("back_m"), lat=(last_fix or {}).get("lat"),
                                   lng=(last_fix or {}).get("lng"), route_name=_route_name(trip.get("route_id")),
                                   confidence=pl0.get("confidence"))
        except Exception as exc:
            log.warning("wrong_way event %s failed: %s", trip.get("id"), str(exc)[:120])
        bucket = int(at.timestamp() // WRONG_WAY_EVERY_S)
        last = _wrong_way_sent.get(trip["id"])
        if last is not None and bucket - last < 1:
            return False
        _wrong_way_sent[trip["id"]] = bucket
        pl = decision.get("payload") or {}
        conf = pl.get("confidence") or "medium"
        name = _route_name(trip.get("route_id")) or ""
        en = f"The bus is driving the wrong way along route {name}." if name else "The bus is driving the wrong way along its route."
        ar = f"الحافلة تسير عكس اتجاه المسار {name}." if name else "الحافلة تسير عكس اتجاه مسارها."
        if wrong_way_type_available():
            _insert_alert({"org_id": trip["org_id"], "trip_id": trip["id"], "driver_id": trip.get("driver_id"),
                           "type": "wrong_way", "lat": (last_fix or {}).get("lat"), "lng": (last_fix or {}).get("lng"),
                           "detail": en, "occurred_at": at.isoformat(),
                           "meta": {"message_ar": ar, "message_en": en, "confidence": conf, "back_m": pl.get("back_m")}})
        if notify and _legacy_notify():
            _notify_manager(trip["org_id"], "wrong_way", "Bus driving the wrong way", en, trip["id"],
                            f"wrong_way:{trip['id']}:{bucket}")
        return True
    except Exception as exc:
        log.warning("wrong_way alert %s failed: %s", trip.get("id"), str(exc)[:160])
        return False
