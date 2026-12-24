"""Trip-lifecycle LOG POINTS + multi-signal END-REASON inference.

SHARED logic: one implementation for school and university orgs (no module
branching anywhere in this file). Log points are ordinary rows in `alerts`
(migration 045 adds the four types), so they appear in Logs / Alerts / History
/ the passenger track feeds like every other event, and are switchable per org
in Edit Logs (log_settings_logic catalog).

Events
  trip_started        at POST /trips/start; marker = first ACCEPTED fix (patched in)
  trip_ended          at End Trip / cancel / deactivate / stale auto-close, with HOW
  connection_lost     sweeper: no ping ARRIVED for > grace (default 90 s); marker =
                      last accepted fix
  connection_restored ping path: pings resumed after an open episode; meta carries
                      the gap and how many buffered fixes came back with their
                      original timestamps

End reason (never a guess dressed as a fact — "uncertain" is a valid answer)
  normal               driver pressed End Trip
  cancelled            manager cancelled (or deleted the assignment)
  driver_deactivated   manager deactivated the driver mid-trip
  app_closed           the app's graceful "closed" beacon arrived and nothing came after it
  network_lost_resumed the trip was auto-closed after a silence but data RESUMED
                       (buffered fixes / a heartbeat came back) → it was the network
  device_power         silence never resumed and the last battery report was low
  uncertain            silence never resumed, no better evidence

Signals (migration 046, all optional): trips.last_signal_at / last_heartbeat_at /
last_battery / last_net_state / app_closed_at / conn_lost_at / end_reason,
trip_heartbeats, location_pings.battery/net_state, alerts.meta. Every column is
probed once; when one is missing the code just proceeds without that signal.
"""

from __future__ import annotations

import logging
import os
import threading
import time
from datetime import datetime, timedelta, timezone
from typing import Optional

import gps_filter
import live_status
import trip_events
from capacity_logic import LOCAL_TZ
from database import supabase
from log_settings_logic import effective_log_settings

log = logging.getLogger("trip_lifecycle")

EVENT_TYPES = ("trip_started", "trip_ended", "connection_lost", "connection_restored")
END_REASONS = ("normal", "cancelled", "driver_deactivated", "app_closed", "network_lost_resumed", "device_power", "uncertain",
               "auto_completed")  # auto_completed: auto_trip.py (migration 052)
INFERRED_REASONS = ("app_closed", "device_power", "uncertain")  # can be revised to network_lost_resumed
# Guessed ends that the driver's own (late-delivered) End Trip replaces with "normal".
REVISABLE_BY_DRIVER_END = INFERRED_REASONS + ("network_lost_resumed",)
LATE_END_REPORT_S = 120            # an End reaching the server this long after it was pressed was queued offline

DEFAULT_CONN_LOST_GRACE_S = 90     # Edit Logs: connection_lost.threshold (seconds)
DEFAULT_STALE_CLOSE_MIN = 30       # Edit Logs: trip_ended.threshold (minutes without ANY signal)
PRE_MIGRATION_STALE_CLOSE_H = 6    # without 046 there are no heartbeats: only close very old silences
LOW_BATTERY_PCT = 15
SWEEP_INTERVAL_S = 30
PLACE_MAX_M = 300                  # a fix within this of a route stop is "at <stop>"
TRIP_LIFECYCLE_COLS = "last_signal_at, last_heartbeat_at, last_battery, last_net_state, app_closed_at, conn_lost_at, end_reason, end_detail"


def lifecycle_cols() -> str:
    """TRIP_LIFECYCLE_COLS + the phone's last reported state (061) when present."""
    if has_col("trips", "last_phone"):
        return TRIP_LIFECYCLE_COLS + ", last_phone, last_phone_at"
    return TRIP_LIFECYCLE_COLS


# ── schema probes (cached; re-checked every few minutes so a migration applied
#    while the server runs is picked up without a restart) ──────────────────
_probe: dict = {}
_PROBE_TTL_S = 300


def _cached(key: str, fn) -> bool:
    hit = _probe.get(key)
    if hit and time.time() - hit[1] < _PROBE_TTL_S:
        return hit[0]
    try:
        ok = bool(fn())
    except Exception:
        ok = False
    _probe[key] = (ok, time.time())
    return ok


def has_col(table: str, col: str) -> bool:
    def _f():
        supabase.table(table).select(col).limit(1).execute()
        return True
    return _cached(f"{table}.{col}", _f)


def has_table(table: str) -> bool:
    def _f():
        supabase.table(table).select("id").limit(1).execute()
        return True
    return _cached(f"table:{table}", _f)


def lifecycle_types_available() -> bool:
    """True once migration 045 added the four enum values."""
    def _f():
        supabase.table("alerts").select("id").eq("type", "trip_started").limit(1).execute()
        return True
    return _cached("enum:lifecycle", _f)


# ── time / text helpers ───────────────────────────────────────────────────────
_AR_DIGITS = str.maketrans("0123456789", "٠١٢٣٤٥٦٧٨٩")


def now_utc() -> datetime:
    return datetime.now(timezone.utc)


def parse_dt(v) -> Optional[datetime]:
    if v is None:
        return None
    if isinstance(v, datetime):
        return v if v.tzinfo else v.replace(tzinfo=timezone.utc)
    try:
        return gps_filter.parse_dt(v)
    except Exception:
        return None


def fmt_time_en(dt: Optional[datetime]) -> str:
    if not dt:
        return "—"
    return dt.astimezone(LOCAL_TZ).strftime("%I:%M %p").lstrip("0")


def fmt_time_ar(dt: Optional[datetime]) -> str:
    if not dt:
        return "—"
    local = dt.astimezone(LOCAL_TZ)
    hm = local.strftime("%I:%M").lstrip("0").translate(_AR_DIGITS)
    return f"{hm} {'ص' if local.hour < 12 else 'م'}"


def ar_num(n) -> str:
    return str(n).translate(_AR_DIGITS)


def ar_minutes(n: int) -> str:
    if n == 1:
        return "دقيقة واحدة"
    if n == 2:
        return "دقيقتين"
    if 3 <= n <= 10:
        return f"{ar_num(n)} دقائق"
    return f"{ar_num(n)} دقيقة"


def en_minutes(n: int) -> str:
    return "1 min" if n == 1 else f"{n} min"


def nearest_stop_name(route_id: Optional[str], lat, lng) -> Optional[str]:
    """Place name for a marker = the route stop within PLACE_MAX_M, if any.
    (No server-side reverse geocoding exists; stops are the names drivers,
    parents and managers already know.)"""
    if not route_id or lat is None or lng is None:
        return None
    try:
        stops = supabase.table("route_stops").select("name, lat, lng").eq("route_id", route_id).execute().data
    except Exception:
        return None
    best, best_d = None, PLACE_MAX_M
    for s in stops:
        try:
            d = gps_filter.haversine_m(float(lat), float(lng), float(s["lat"]), float(s["lng"]))
        except Exception:
            continue
        if d <= best_d:
            best, best_d = s.get("name"), d
    return best


# ── bilingual messages ───────────────────────────────────────────────────────
def build_messages(type_: str, p: dict) -> tuple[str, str]:
    """(message_en, message_ar) for a log point. `p` = params (time, place,
    gap_min, buffered, reason, battery, last_signal)."""
    t = parse_dt(p.get("time"))
    place = p.get("place")
    at_en = f" at {place}" if place else ""
    at_ar = f" عند {place}" if place else ""
    if type_ == "trip_started":
        if p.get("start_mode") == "auto":
            return (f"Trip started automatically {fmt_time_en(t)}{at_en}: the bus left the first stop",
                    f"بدأت الرحلة تلقائيًا {fmt_time_ar(t)}{at_ar}: غادرت الحافلة المحطة الأولى")
        return (f"Trip started {fmt_time_en(t)}{at_en}", f"بدأت الرحلة {fmt_time_ar(t)}{at_ar}")
    if type_ == "connection_lost":
        near_en = f" near {place}" if place else ""
        near_ar = f" قرب {place}" if place else ""
        alive = p.get("app_alive")
        if p.get("no_fix_yet"):
            if alive:
                return (f"No location received since the trip started {fmt_time_en(t)} — the app is running but its GPS is not reporting",
                        f"لم يصل أي موقع منذ بدء الرحلة {fmt_time_ar(t)}، والتطبيق يعمل لكن خدمة الموقع لا تُرسل")
            return (f"No location received since the trip started {fmt_time_en(t)}",
                    f"لم يصل أي موقع منذ بدء الرحلة {fmt_time_ar(t)}")
        tail_en = " — app still alive, GPS not reporting" if alive else ""
        tail_ar = " — التطبيق يعمل لكن الموقع لا يُرسَل" if alive else ""
        said = _cause_words(p.get("cause"), p.get("cause_evidence"))
        if said:
            tail_en, tail_ar = f" — {said[0]}", f" — {said[1]}"
        return (f"Connection lost {fmt_time_en(t)} (last known fix{near_en}){tail_en}",
                f"انقطع الاتصال {fmt_time_ar(t)} (آخر موقع معروف{near_ar}){tail_ar}")
    if type_ == "connection_restored":
        gap = int(p.get("gap_min") or 0)
        buffered = int(p.get("buffered") or 0)
        en = f"Connection restored {fmt_time_en(t)} after {en_minutes(gap)} offline"
        ar = f"عاد الاتصال {fmt_time_ar(t)} بعد انقطاع {ar_minutes(gap)}"
        if buffered:
            en += f" — {buffered} buffered {'fix' if buffered == 1 else 'fixes'} uploaded with {'its' if buffered == 1 else 'their'} original {'timestamp' if buffered == 1 else 'timestamps'}"
            if buffered == 1:
                pts_ar = "نقطة واحدة مخزّنة بوقتها الأصلي"
            elif buffered == 2:
                pts_ar = "نقطتان مخزّنتان بوقتيهما الأصليين"
            elif buffered <= 10:
                pts_ar = f"{ar_num(buffered)} نقاط مخزّنة بأوقاتها الأصلية"
            else:
                pts_ar = f"{ar_num(buffered)} نقطة مخزّنة بأوقاتها الأصلية"
            ar += f" — ورُفعت {pts_ar}"
        return (en, ar)
    if type_ == "trip_ended":
        en, ar = _trip_ended_messages(p, t, at_en, at_ar)
        said = _cause_words(p.get("cause"), p.get("cause_evidence")) if (p.get("reason") or "uncertain") in INFERRED_REASONS + ("network_lost_resumed",) else None
        if said:
            en = en.replace(" (cause unknown)", "") + f" — {said[0]}"
            ar = ar.replace(" (السبب غير معروف)", "") + f" — {said[1]}"
        return (en, ar)
    return (type_, type_)


def _cause_words(cause: Optional[str], evidence: Optional[dict] = None) -> Optional[tuple[str, str]]:
    """The clause for a silence cause — the ONE shared wording (silence.py), or None."""
    if not cause:
        return None
    import phone_cause
    import silence
    if not (phone_cause.enabled() and silence.enabled()):
        return None
    return silence.words(cause, evidence)


def _trip_ended_messages(p: dict, t, at_en: str, at_ar: str) -> tuple[str, str]:
    r = p.get("reason") or "uncertain"
    ls = parse_dt(p.get("last_signal"))
    batt = p.get("battery")
    if r == "normal":
        # reported_at: the End was pressed OFFLINE and reached the server later.
        rep = parse_dt(p.get("reported_at"))
        tail_en = f" (offline; delivered {fmt_time_en(rep)} when the connection returned)" if rep else ""
        tail_ar = f" (دون إنترنت، ووصل الإنهاء {fmt_time_ar(rep)} بعد عودة الاتصال)" if rep else ""
        return (f"Trip ended normally {fmt_time_en(t)}{at_en} — driver pressed End Trip{tail_en}",
                f"انتهت الرحلة {fmt_time_ar(t)}{at_ar}: أنهى السائق الرحلة{tail_ar}")
    if r == "auto_completed":
        if p.get("auto_en") and p.get("auto_ar"):
            return (p["auto_en"], p["auto_ar"])
        return (f"Trip ended automatically {fmt_time_en(t)}{at_en}", f"انتهت الرحلة تلقائيًا {fmt_time_ar(t)}{at_ar}")
    if r == "cancelled":
        return (f"Trip cancelled by the manager {fmt_time_en(t)}", f"تم إلغاء الرحلة من الإدارة {fmt_time_ar(t)}")
    if r == "driver_deactivated":
        return (f"Trip ended {fmt_time_en(t)}: the driver's account was deactivated",
                f"انتهت الرحلة {fmt_time_ar(t)}: تم إيقاف حساب السائق")
    if r == "app_closed":
        return (f"Trip ended: driver closed the app (last signal {fmt_time_en(ls)}{at_en})",
                f"انتهت الرحلة: أغلق السائق التطبيق (آخر إشارة {fmt_time_ar(ls)}{at_ar})")
    if r == "network_lost_resumed":
        gap = int(p.get("gap_min") or 0)
        return (f"Network connection was lost ({en_minutes(gap)}) then resumed — the trip was closed at {fmt_time_en(ls)}",
                f"انقطع الاتصال بالشبكة ({ar_minutes(gap)}) ثم عاد — أُغلقت الرحلة {fmt_time_ar(ls)}")
    if r == "device_power":
        b_en = f", last battery {batt}%" if batt is not None else ""
        b_ar = f"، وآخر شحن {ar_num(batt)}٪" if batt is not None else ""
        return (f"Trip closed by the system: no signal since {fmt_time_en(ls)}{at_en} — the phone was probably switched off or its battery ran out{b_en}",
                f"أغلق النظام الرحلة: لا توجد إشارة منذ {fmt_time_ar(ls)}{at_ar}، والأرجح أن الهاتف أُغلق أو نفدت بطاريته{b_ar}")
    return (f"Trip closed by the system: no signal since {fmt_time_en(ls)}{at_en} (cause unknown)",
            f"أغلق النظام الرحلة: لا توجد إشارة منذ {fmt_time_ar(ls)}{at_ar} (السبب غير معروف)")


# ── low-level persistence (never raises) ─────────────────────────────────────
def update_trip(trip_id: str, fields: dict) -> None:
    fields = {k: v for k, v in fields.items() if has_col("trips", k)}
    if not fields:
        return
    try:
        supabase.table("trips").update(fields).eq("id", trip_id).execute()
    except Exception as exc:
        log.warning("update_trip %s failed: %s", trip_id, str(exc)[:120])


def load_signals(trip_id: str) -> dict:
    """The trip's lifecycle columns (empty dict when 046 is not applied)."""
    if not has_col("trips", "last_signal_at"):
        return {}
    try:
        rows = supabase.table("trips").select(lifecycle_cols()).eq("id", trip_id).limit(1).execute().data
        return rows[0] if rows else {}
    except Exception:
        return {}


def _enabled(org_id: str, type_: str) -> bool:
    try:
        return bool(effective_log_settings(org_id).get(type_, {}).get("enabled", True))
    except Exception:
        return True


def org_thresholds(org_id: str) -> tuple[int, int]:
    """(connection-lost grace seconds, stale auto-close minutes) for the org."""
    grace, stale = DEFAULT_CONN_LOST_GRACE_S, DEFAULT_STALE_CLOSE_MIN
    try:
        s = effective_log_settings(org_id)
        grace = int(s.get("connection_lost", {}).get("threshold") or grace)
        stale = int(s.get("trip_ended", {}).get("threshold") or stale)
    except Exception:
        pass
    return grace, stale


def log_event(trip: dict, type_: str, *, occurred_at: datetime, lat=None, lng=None, params: Optional[dict] = None) -> Optional[dict]:
    """Insert one log point (an `alerts` row). Honours Edit Logs, needs 045.
    Deduped on (trip, type, occurred_at). Returns the row or None. Never raises."""
    try:
        if type_ not in EVENT_TYPES or not lifecycle_types_available() or not _enabled(trip["org_id"], type_):
            return None
        p = dict(params or {})
        p.setdefault("time", occurred_at.isoformat())
        if p.get("place") is None and lat is not None and lng is not None:
            p["place"] = nearest_stop_name(trip.get("route_id"), lat, lng)
        en, ar = build_messages(type_, p)
        row = {"org_id": trip["org_id"], "trip_id": trip["id"], "driver_id": trip.get("driver_id"), "type": type_,
               "lat": lat, "lng": lng, "detail": en, "occurred_at": occurred_at.isoformat()}
        if has_col("alerts", "meta"):
            row["meta"] = {"event": type_, **{k: v for k, v in p.items() if k != "time"}, "message_en": en, "message_ar": ar}
        dup = (
            supabase.table("alerts").select("id").eq("trip_id", trip["id"]).eq("type", type_)
            .eq("occurred_at", occurred_at.isoformat()).limit(1).execute().data
        )
        if dup:
            return dup[0]
        res = supabase.table("alerts").insert(row).execute()
        trip_events.emit(trip, f"lifecycle_{type_}", en, {**{k: v for k, v in p.items() if k != "time"}, "lat": lat, "lng": lng},
                         occurred_at=occurred_at)
        stored = res.data[0] if res.data else row
        # The EVENT model (event_engine): connection lost + restored become one
        # event, trip started / ended stay single events.
        import event_engine
        event_engine.on_log_point(trip, type_, occurred_at=occurred_at, lat=lat, lng=lng, params=p,
                                  messages=(en, ar), alert_id=stored.get("id"))
        return stored
    except Exception as exc:
        log.warning("log_event %s/%s failed: %s", trip.get("id"), type_, str(exc)[:160])
        return None


def _update_event(alert_id: str, fields: dict) -> None:
    if "meta" in fields and not has_col("alerts", "meta"):
        fields = {k: v for k, v in fields.items() if k != "meta"}
    try:
        supabase.table("alerts").update(fields).eq("id", alert_id).execute()
    except Exception as exc:
        log.warning("update event %s failed: %s", alert_id, str(exc)[:120])


def _find_event(trip_id: str, type_: str) -> Optional[dict]:
    try:
        rows = (
            supabase.table("alerts").select("id, lat, lng, occurred_at, detail" + (", meta" if has_col("alerts", "meta") else ""))
            .eq("trip_id", trip_id).eq("type", type_).order("occurred_at", desc=True).limit(1).execute().data
        )
        return rows[0] if rows else None
    except Exception:
        return None


# ── signals from the phone ───────────────────────────────────────────────────
def record_signal(trip_id: str, *, at: Optional[datetime] = None, battery=None, net_state=None,
                  heartbeat: bool = False, app_state: Optional[str] = None, phone: Optional[dict] = None,
                  phone_at: Optional[datetime] = None) -> None:
    at = at or now_utc()
    fields: dict = {"last_signal_at": at.isoformat()}
    if isinstance(phone, dict):  # 061: what the phone last said about itself (phone_cause.py)
        fields["last_phone"] = phone
        fields["last_phone_at"] = (phone_at or at).isoformat()
    if heartbeat:
        fields["last_heartbeat_at"] = at.isoformat()
    if battery is not None:
        fields["last_battery"] = int(battery)
    if net_state:
        fields["last_net_state"] = str(net_state)[:16]
    if app_state == "detached":
        fields["app_closed_at"] = at.isoformat()
    elif app_state == "resumed":
        fields["app_closed_at"] = None
    update_trip(trip_id, fields)


def store_heartbeats(trip: dict, beats: list) -> int:
    """Append heartbeats (deduped on trip+sent_at). Returns rows stored (0 pre-046)."""
    if not beats or not has_table("trip_heartbeats"):
        return 0
    rows = [{"trip_id": trip["id"], "org_id": trip["org_id"], "driver_id": trip.get("driver_id"),
             "sent_at": b["sent_at"].isoformat(), "battery": b.get("battery"), "net_state": b.get("net_state")} for b in beats]
    if has_col("trip_heartbeats", "phone"):  # 061
        for r, b in zip(rows, beats):
            if isinstance(b.get("phone"), dict):
                r["phone"] = b["phone"]
    try:
        return len(supabase.table("trip_heartbeats").upsert(rows, on_conflict="trip_id,sent_at", ignore_duplicates=True).execute().data)
    except Exception:
        stored = 0
        for r in rows:
            try:
                stored += len(supabase.table("trip_heartbeats").insert(r).execute().data)
            except Exception:
                pass
        return stored


# ── lifecycle hooks ──────────────────────────────────────────────────────────
def on_trip_started(trip: dict, *, start_mode: str = "manual") -> None:
    started = parse_dt(trip.get("started_at")) or now_utc()
    record_signal(trip["id"], at=started)
    log_event(trip, "trip_started", occurred_at=started, params={"start_mode": start_mode} if start_mode != "manual" else None)


def on_first_fix(trip: dict, lat, lng, recorded_dt: datetime) -> None:
    """Give the trip_started log point its marker: the first ACCEPTED fix."""
    ev = _find_event(trip["id"], "trip_started")
    if not ev or ev.get("lat") is not None:
        return
    place = nearest_stop_name(trip.get("route_id"), lat, lng)
    p = {"time": ev.get("occurred_at"), "place": place, "first_fix_at": recorded_dt.isoformat()}
    en, ar = build_messages("trip_started", p)
    fields = {"lat": lat, "lng": lng, "detail": en}
    meta = ev.get("meta") if isinstance(ev.get("meta"), dict) else {}
    fields["meta"] = {**meta, "place": place, "first_fix_at": recorded_dt.isoformat(), "message_en": en, "message_ar": ar}
    _update_event(ev["id"], fields)
    import event_engine
    event_engine.update_instant(trip["id"], "trip_started", {"lat": lat, "lng": lng, "message_en": en, "message_ar": ar})


def _open_episode(trip_id: str, sig: dict) -> Optional[datetime]:
    """Start of an OPEN connection-loss episode, or None. Uses trips.conn_lost_at
    (046); before that, the newest connection_lost vs connection_restored rows."""
    if has_col("trips", "conn_lost_at"):
        return parse_dt(sig.get("conn_lost_at"))
    lost = _find_event(trip_id, "connection_lost")
    if not lost:
        return None
    restored = _find_event(trip_id, "connection_restored")
    if restored and parse_dt(restored["occurred_at"]) >= parse_dt(lost["occurred_at"]):
        return None
    return parse_dt(lost["occurred_at"])


def on_pings_arrived(trip: dict, accepted: list, *, now: datetime, battery=None, net_state=None, first_fix: bool = False) -> Optional[dict]:
    """Ping path hook (after the batch is stored). Closes an open connection-loss
    episode (connection_restored), patches the trip_started marker, records the
    phone's state. Returns the restored event (if any). Never raises."""
    try:
        sig = load_signals(trip["id"])
        restored = None
        lost_at = _open_episode(trip["id"], sig)
        if accepted:  # an "app running, no GPS" spell ends with the first new fix
            import event_engine
            event_engine.on_fixes_resumed(trip, min(n["recorded_dt"] for n in accepted))
        if lost_at is not None and accepted:
            grace, _ = org_thresholds(trip["org_id"])
            gap_min = max(1, int(round((now - lost_at).total_seconds() / 60)))
            buffered = sum(1 for n in accepted if (now - n["recorded_dt"]).total_seconds() > grace)
            first = accepted[0]
            restored = log_event(trip, "connection_restored", occurred_at=now, lat=first["lat"], lng=first["lng"],
                                 params={"gap_min": gap_min, "buffered": buffered, "lost_at": lost_at.isoformat(),
                                         "original_timestamps": buffered > 0})
            update_trip(trip["id"], {"conn_lost_at": None})
        record_signal(trip["id"], at=now, battery=battery, net_state=net_state)
        if first_fix and accepted:
            f = accepted[0]
            on_first_fix(trip, f["lat"], f["lng"], f["recorded_dt"])
        return restored
    except Exception as exc:
        log.warning("on_pings_arrived failed: %s", str(exc)[:160])
        return None


def last_fix(trip_id: str) -> Optional[dict]:
    """Newest ACCEPTED fix of the trip ({lat, lng, recorded_at}) or None."""
    try:
        return gps_filter.latest_position(supabase, trip_id)
    except Exception:
        return None


def on_trip_ended(trip: dict, reason: str, *, at: Optional[datetime] = None, detail: Optional[dict] = None,
                  gap_min: Optional[int] = None, reported_at: Optional[datetime] = None) -> None:
    """Record HOW the trip ended (trips.end_reason) + the trip_ended log point at
    the last accepted fix. `at` = the trip's ended_at. `reported_at` = when the
    server received the driver's End (later than `at` when it was queued offline)."""
    at = at or now_utc()
    sig = load_signals(trip["id"])
    fields: dict = {"end_reason": reason}
    late = bool(reported_at and (reported_at - at).total_seconds() > LATE_END_REPORT_S)
    if late:
        detail = {**(detail if detail is not None else (sig.get("end_detail") or {})),
                  "driver_end_at": at.isoformat(), "reported_at": reported_at.isoformat()}
    if detail is not None:
        fields["end_detail"] = detail
    update_trip(trip["id"], fields)
    fx = last_fix(trip["id"]) or {}
    params = {"reason": reason, "last_signal": (sig.get("last_signal_at") or fx.get("recorded_at") or at.isoformat()),
              "battery": sig.get("last_battery"), "net_state": sig.get("last_net_state"), "gap_min": gap_min}
    if late:
        params["reported_at"] = reported_at.isoformat()
    if reason == "auto_completed" and isinstance(detail, dict):
        params["auto_en"], params["auto_ar"] = detail.get("message_en"), detail.get("message_ar")
        params["rule"] = detail.get("rule")
    if isinstance(detail, dict) and detail.get("cause"):
        params["cause"] = detail["cause"]
    log_event(trip, "trip_ended", occurred_at=at, lat=fx.get("lat"), lng=fx.get("lng"), params=params)
    try:  # Riders app: a cancelled trip is told to its riders
        import rider_notify
        rider_notify.on_trip_ended(trip, reason)
    except Exception:
        pass


def phone_cause_now(sig: dict, since: Optional[datetime]) -> tuple[Optional[str], dict]:
    """The cause the phone's LAST report shows, if it was sent at or after
    `since` (the moment fixes stopped). (None, {}) otherwise."""
    import phone_cause as pc
    if not pc.enabled() or not isinstance(sig.get("last_phone"), dict):
        return None, {}
    at = parse_dt(sig.get("last_phone_at"))
    if not at or (since and at < since - timedelta(seconds=30)):
        return None, {}
    c = pc.from_phone(sig["last_phone"], sig.get("last_net_state"))
    if c == "no_network":
        return None, {}  # the phone's report arrived, so it was online then
    return (c, {"source": "heartbeat", "at": at.isoformat(), "issues": sig["last_phone"].get("issues") or [],
                "gps": sig["last_phone"].get("gps")}) if c else (None, {})


def note_end_cause(trip: dict, beats: list) -> bool:
    """Heartbeats reached a trip the sweeper had closed for SILENCE: the phone's
    own report (sent offline, or carried by its restart: Android's record of
    why the app had stopped) says why it was silent. Add it to the trip's end
    and rewrite the trip-ended event. Returns True when it changed."""
    import phone_cause as pc
    if not pc.enabled():
        return False
    try:
        sig = load_signals(trip["id"])
        reason = sig.get("end_reason")
        if reason not in INFERRED_REASONS + ("network_lost_resumed",):
            return False
        ended = parse_dt(trip.get("ended_at"))
        if not ended:
            return False
        detail = dict(sig.get("end_detail") or {})
        # The ONE shared verdict for the silence that ended the trip: from the
        # last signal to the first check-in after it (silence.py ranks the
        # evidence: Android's record > no check-in written > a phone report).
        import silence
        data = silence.load(trip["id"])
        seen = {str(b.get("sent_at"))[:19] for b in data["beats"]}
        data["beats"] += [b for b in (beats or []) if str(b.get("sent_at"))[:19] not in seen]
        data["queues"] = silence.queues_offline(data["beats"])
        after = sorted(t for t in (parse_dt(b.get("sent_at")) for b in data["beats"]) if t and t > ended)
        back = after[0] if after else None
        v = silence.for_window(data, ended, back) if back else silence.for_window(data, ended, None, ongoing=True)
        cause, ev = v.get("code"), v.get("evidence") or {}
        if not cause or silence.rank(cause) >= silence.rank(detail.get("cause")):
            return False
        detail.update({"cause": cause, "cause_evidence": ev, "cause_basis": v.get("basis")})
        update_trip(trip["id"], {"end_detail": detail})
        e = _find_event(trip["id"], "trip_ended")
        if e:
            meta = e.get("meta") if isinstance(e.get("meta"), dict) else {}
            p = {**{k: v for k, v in meta.items() if k not in ("event", "message_en", "message_ar")},
                 "time": e.get("occurred_at"), "reason": reason, "cause": cause, "cause_evidence": ev}
            en, ar = build_messages("trip_ended", p)
            _update_event(e["id"], {"detail": en, "meta": {**meta, "cause": cause, "message_en": en, "message_ar": ar}})
            import event_engine
            for r in event_engine._select(trip_id=trip["id"], type="trip_ended"):
                event_engine._update(r["id"], {"message_en": en, "message_ar": ar,
                                               "metrics": {**(r.get("metrics") or {}), "cause": cause}})
        return True
    except Exception as exc:
        log.warning("note_end_cause %s failed: %s", trip.get("id"), str(exc)[:160])
        return False


def revise_to_driver_end(trip: dict, *, at: datetime, reported_at: datetime) -> Optional[dict]:
    """The driver's End Trip, pressed OFFLINE and delivered once the phone was
    back online, for a trip the sweeper had meanwhile auto-closed with a GUESSED
    reason (app_closed / device_power / uncertain, or network_lost_resumed after
    the uploaded backlog). The driver's own End is the truth: ended_at = when it
    was pressed, end_reason = normal, and the guessed trip_ended log point is
    replaced. Returns the updated trip row, or None when the trip's end is not a
    guess (a real End is never overwritten). Never raises."""
    try:
        sig = load_signals(trip["id"])
        prev = sig.get("end_reason")
        if prev not in REVISABLE_BY_DRIVER_END:
            return None
        upd = (
            supabase.table("trips").update({"ended_at": at.isoformat()})
            .eq("id", trip["id"]).eq("status", "completed").execute()
        ).data
        if not upd:
            return None
        ev = _find_event(trip["id"], "trip_ended")
        if ev:  # the guessed end never happened; on_trip_ended logs the real one
            try:
                supabase.table("alerts").delete().eq("id", ev["id"]).execute()
            except Exception:
                pass
        import event_engine
        event_engine.delete_where(trip["id"], "trip_ended")
        detail = dict(sig.get("end_detail") or {})
        detail.update({"revised_from": prev, "guessed_ended_at": trip.get("ended_at")})
        on_trip_ended({**trip, **upd[0]}, "normal", at=at, detail=detail, reported_at=reported_at)
        return upd[0]
    except Exception as exc:
        log.warning("revise_to_driver_end %s failed: %s", trip.get("id"), str(exc)[:160])
        return None


def infer_end_reason(sig: dict, last_signal_at: Optional[datetime]) -> tuple[str, dict]:
    """Multi-signal inference for a trip that went silent and never came back."""
    closed = parse_dt(sig.get("app_closed_at"))
    batt = sig.get("last_battery")
    evidence = {"last_signal_at": last_signal_at.isoformat() if last_signal_at else None,
                "app_closed_at": closed.isoformat() if closed else None,
                "last_battery": batt, "last_net_state": sig.get("last_net_state"),
                "last_heartbeat_at": sig.get("last_heartbeat_at")}
    # The graceful "closed" beacon counts only if nothing arrived AFTER it.
    if closed and (last_signal_at is None or closed >= last_signal_at - timedelta(seconds=60)):
        return "app_closed", evidence
    if batt is not None and int(batt) <= LOW_BATTERY_PCT:
        return "device_power", evidence
    return "uncertain", evidence


def on_signal_after_close(trip: dict, *, kind: str, at: datetime) -> bool:
    """A completed trip whose end was INFERRED just got a signal (late backlog,
    heartbeat, beacon): the silence was a network outage. Revise the reason and
    rewrite the trip_ended log point. Returns True if revised."""
    try:
        sig = load_signals(trip["id"])
        reason = sig.get("end_reason")
        if reason not in INFERRED_REASONS:
            return False
        # A graceful "closed" beacon is strong evidence; only a BACKLOG of fixes
        # recorded during the silence (the phone kept tracking, the network did
        # not) overrides it. A mere later heartbeat/beacon (driver reopened the
        # app) does not turn "app closed" into "network lost".
        if reason == "app_closed" and kind != "backlog":
            return False
        ended = parse_dt(trip.get("ended_at")) or at
        gap_min = max(1, int(round((at - ended).total_seconds() / 60)))
        detail = dict(sig.get("end_detail") or {})
        detail.update({"revised_from": sig.get("end_reason"), "resumed_at": at.isoformat(), "resumed_by": kind, "gap_min": gap_min})
        update_trip(trip["id"], {"end_reason": "network_lost_resumed", "end_detail": detail})
        ev = _find_event(trip["id"], "trip_ended")
        if ev:
            p = {"time": ev.get("occurred_at"), "reason": "network_lost_resumed", "last_signal": ended.isoformat(), "gap_min": gap_min}
            en, ar = build_messages("trip_ended", p)
            meta = ev.get("meta") if isinstance(ev.get("meta"), dict) else {}
            _update_event(ev["id"], {"detail": en, "meta": {**meta, "reason": "network_lost_resumed", "gap_min": gap_min,
                                                              "resumed_by": kind, "message_en": en, "message_ar": ar}})
            import event_engine
            event_engine.update_instant(trip["id"], "trip_ended", {"message_en": en, "message_ar": ar,
                                                                   "metrics": {"reason": "network_lost_resumed", "gap_min": gap_min,
                                                                               "revised_from": reason}})
        return True
    except Exception as exc:
        log.warning("on_signal_after_close failed: %s", str(exc)[:160])
        return False


# ── the sweeper: connection lost + stale auto-close ──────────────────────────
def _last_arrival(trip_id: str) -> Optional[dict]:
    """Newest ping by ARRIVAL time (created_at), any quality."""
    try:
        rows = (
            supabase.table("location_pings").select("recorded_at, created_at, lat, lng")
            .eq("trip_id", trip_id).order("created_at", desc=True).limit(1).execute().data
        )
        return rows[0] if rows else None
    except Exception:
        return None


def _auto_close(trip: dict, sig: dict, last_signal_at: datetime, now: datetime) -> None:
    reason, evidence = infer_end_reason(sig, last_signal_at)
    evidence["auto_closed_at"] = now.isoformat()
    fx_at = parse_dt((last_fix(trip["id"]) or {}).get("recorded_at"))
    cause, cev = phone_cause_now(sig, fx_at)
    if cause:  # the phone's own last report (location off, permission removed, ...)
        evidence["cause"], evidence["cause_evidence"] = cause, cev
    ended_at = last_signal_at  # honest: the trip effectively ended when the phone went silent
    try:
        upd = (
            supabase.table("trips").update({"status": "completed", "ended_at": ended_at.isoformat()})
            .eq("id", trip["id"]).eq("status", "active").execute()
        ).data
    except Exception as exc:
        log.warning("auto-close %s failed: %s", trip["id"], str(exc)[:120])
        return
    if not upd:
        return
    on_trip_ended({**trip, **upd[0]}, reason, at=ended_at, detail=evidence)
    try:  # school-only best-effort metrics, exactly as End Trip does
        from routers.trips import _compute_trip_performance
        _compute_trip_performance(upd[0])
    except Exception:
        pass
    log.info("auto-closed trip %s (%s) — silent since %s", trip["id"], reason, ended_at.isoformat())


def sweep_once(only_trip_ids: Optional[set] = None, now: Optional[datetime] = None) -> dict:
    """One pass over ACTIVE trips (all orgs). Returns counters. `only_trip_ids`
    scopes a pass to specific trips (tests); `now` overrides the clock (tests)."""
    out = {"checked": 0, "connection_lost": 0, "auto_closed": 0, "live_state_changes": 0}
    now = now or now_utc()
    cols = "id, org_id, driver_id, route_id, started_at, status"
    full = has_col("trips", "last_signal_at")
    live_cols = has_col("trips", "live_state") and has_col("trips", "last_fix_at")
    if live_cols:
        cols += ", last_fix_at, live_state, live_state_at"
    try:
        q = supabase.table("trips").select(cols + (", " + lifecycle_cols() if full else "")).eq("status", "active")
        if has_col("trips", "tracking_source"):  # transport trips have their own engine: transport_engine.py
            q = q.is_("tracking_source", "null")
        if only_trip_ids:
            q = q.in_("id", list(only_trip_ids))
        trips = q.execute().data
    except Exception as exc:
        log.warning("sweep: could not list active trips: %s", str(exc)[:120])
        return out
    thresholds: dict = {}
    for trip in trips:
        out["checked"] += 1
        try:
            org = trip["org_id"]
            if org not in thresholds:
                thresholds[org] = org_thresholds(org)
            grace_s, stale_min = thresholds[org]
            sig = trip if full else {}
            started = parse_dt(trip.get("started_at")) or now
            arrival = _last_arrival(trip["id"])
            arrived_at = parse_dt(arrival["created_at"]) if arrival else None
            last_signal = max([d for d in (started, arrived_at, parse_dt(sig.get("last_signal_at")), parse_dt(sig.get("last_heartbeat_at"))) if d])

            # 1. connection lost: no ping ARRIVED for > grace, and no open episode.
            silent_since = arrived_at or started
            if (now - silent_since).total_seconds() > grace_s and _open_episode(trip["id"], sig) is None and lifecycle_types_available():
                fx = last_fix(trip["id"]) or {}
                hb = parse_dt(sig.get("last_heartbeat_at"))
                # "App alive" needs a heartbeat that arrived AFTER the fixes stopped
                # (on 2026-12-01 a heartbeat from before an offline stretch was read
                # as "app alive, GPS not reporting" while the phone was simply offline).
                app_alive = bool(hb and hb > silent_since + timedelta(seconds=30) and (now - hb).total_seconds() <= grace_s * 2)
                occurred = parse_dt(fx.get("recorded_at")) or silent_since
                cause, cev = phone_cause_now(sig, occurred)
                ev = log_event(trip, "connection_lost", occurred_at=occurred, lat=fx.get("lat"), lng=fx.get("lng"),
                               params={"app_alive": app_alive, "silent_since": silent_since.isoformat(),
                                       **({"no_fix_yet": True} if not fx else {}),
                                       **({"cause": cause, "cause_evidence": cev} if cause else {})})
                if ev:
                    update_trip(trip["id"], {"conn_lost_at": silent_since.isoformat()})
                    out["connection_lost"] += 1
                    if not has_col("trips", "conn_lost_at"):
                        pass  # pre-046: _open_episode reads the alert rows instead

            # 1b. live state (online / online_no_gps / offline): log every
            #     transition with the inputs that decided it (trip decision log).
            if live_cols:
                if note_live_state(trip, now=now):
                    out["live_state_changes"] += 1

            # 1c. critical anomaly: app alive, GPS lost (anomalies.py).
            if live_cols:
                try:
                    import anomalies
                    if anomalies.check_gps_lost(trip, now=now):
                        out["gps_lost"] = out.get("gps_lost", 0) + 1
                except Exception as exc:
                    log.warning("sweep: gps_lost %s: %s", trip.get("id"), str(exc)[:120])

            # 1d. automatic end (auto_trip.py): stayed at the last stop / parked
            #     after the route. Only while fixes are fresh (nothing to decide
            #     otherwise); the stale auto-close below stays the fallback.
            if live_cols:
                lf_at = parse_dt(trip.get("last_fix_at"))
                import auto_trip as _at
                if lf_at and ((now - lf_at).total_seconds() <= 180
                              or (now - lf_at).total_seconds() >= _at.SILENT_END_MIN * 60):
                    try:
                        import auto_trip
                        if auto_trip.maybe_auto_end(trip, now=now, source="sweeper"):
                            out["auto_ended"] = out.get("auto_ended", 0) + 1
                            continue
                    except Exception as exc:
                        log.warning("sweep: auto-end %s: %s", trip.get("id"), str(exc)[:120])

            # 2. stale auto-close: no signal of ANY kind for > threshold.
            limit = timedelta(minutes=stale_min) if full else timedelta(hours=PRE_MIGRATION_STALE_CLOSE_H)
            if now - last_signal > limit:
                _auto_close(trip, sig, last_signal, now)
                out["auto_closed"] += 1
        except Exception as exc:
            log.warning("sweep: trip %s: %s", trip.get("id"), str(exc)[:160])
    # Events that grow with time (a connection still lost, a trip still not
    # started): re-judged every pass so they escalate the moment they cross a
    # level (event_engine.py).
    try:
        import event_engine
        out["events"] = event_engine.sweep(now=now, only_trip_ids=only_trip_ids)
    except Exception as exc:
        log.warning("sweep: events: %s", str(exc)[:120])
    # Scheduled trips nobody started (throttled to once a minute; all orgs).
    if not only_trip_ids:
        try:
            import anomalies
            out["not_started"] = anomalies.check_not_started(now=now)
        except Exception as exc:
            log.warning("sweep: not_started: %s", str(exc)[:120])
        # The learning ETA: finished trips teach the model (eta_learning.py,
        # throttled inside; never in a request).
        try:
            import eta_learning
            out["eta_learned"] = eta_learning.sweep(now=now)
        except Exception as exc:
            log.warning("sweep: eta learning: %s", str(exc)[:120])
        # The driver evaluation: finished trips are measured, organisations
        # re-judged (driver_scoring_runtime.py, throttled inside).
        try:
            import driver_scoring_runtime
            out["scored"] = driver_scoring_runtime.sweep(now=now)
        except Exception as exc:
            log.warning("sweep: driver scoring: %s", str(exc)[:120])
    return out


def note_live_state(trip: dict, *, now: Optional[datetime] = None) -> bool:
    """Compute the trip's live state; on a change, store it and log the
    transition (from -> to, why, signal / fix ages). Returns True on a change.
    `trip` must carry last_signal_at / last_heartbeat_at / last_fix_at /
    live_state (as selected by the sweeper)."""
    now = now or now_utc()
    st = live_status.for_trip({**trip, "status": "active"}, now=now)
    prev = trip.get("live_state")
    if st["state"] == prev:
        return False
    update_trip(trip["id"], {"live_state": st["state"], "live_state_at": now.isoformat()})
    since = parse_dt(trip.get("live_state_at"))
    trip_events.emit(trip, "live_state", f"{prev or 'start'} → {st['state']}: {st['reason']}",
                     {**st, "from": prev, "to": st["state"],
                      "previous_for_s": round((now - since).total_seconds(), 1) if since else None,
                      "battery": trip.get("last_battery"), "net_state": trip.get("last_net_state"),
                      "signal_fresh_s": live_status.SIGNAL_FRESH.total_seconds(),
                      "fix_fresh_s": live_status.FIX_FRESH.total_seconds()},
                     occurred_at=now)
    return True


_PURGE_EVERY_S = 6 * 3600
_last_purge = 0.0


def _maybe_purge() -> None:
    global _last_purge
    if time.time() - _last_purge < _PURGE_EVERY_S:
        return
    _last_purge = time.time()
    n = trip_events.purge()
    if n:
        log.info("trip_events retention: purged %s rows older than %s days", n, trip_events.RETENTION_DAYS)


_sweeper_started = False
# Liveness of the background sweeper, surfaced on GET / so production can be
# checked from outside (no logs access needed).
_sweeper_status: dict = {"running": False, "last_sweep_at": None, "last_error_at": None}


def sweeper_status() -> dict:
    return {**_sweeper_status, "interval_s": SWEEP_INTERVAL_S}


def start_sweeper() -> None:
    """Background thread; disable with LIFECYCLE_SWEEP=0 (e.g. in tests)."""
    global _sweeper_started
    if _sweeper_started or os.getenv("LIFECYCLE_SWEEP", "1") == "0":
        return
    _sweeper_started = True
    _sweeper_status["running"] = True

    def _loop():
        time.sleep(5)
        while True:
            try:
                sweep_once()
                _maybe_purge()
                _sweeper_status["last_sweep_at"] = datetime.now(timezone.utc).isoformat()
            except Exception as exc:  # never let the loop die
                _sweeper_status["last_error_at"] = datetime.now(timezone.utc).isoformat()
                log.warning("sweep failed: %s", str(exc)[:160])
            time.sleep(SWEEP_INTERVAL_S)

    threading.Thread(target=_loop, name="trip-lifecycle-sweeper", daemon=True).start()
