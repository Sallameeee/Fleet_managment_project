"""Why a driver's phone went silent — from what the phone ITSELF reported.

The driver app sends its state on every heartbeat (`phone`: the problems it
sees — location switched off, permission removed, battery saver limiting
location, airplane mode — its GPS state, and after a restart Android's own
record of why the app had stopped: closed from recent apps, closed by the
battery manager, closed for memory, crash, phone restarted). Heartbeats are
queued while offline, so after a silence they arrive with the whole story.

This module turns those reports into ONE cause for a silence window, with
plain admin-facing words (English + Arabic). No guessing: a cause is only
returned when a report inside the window says it. Pure functions; the event
engine (event_engine.py) and the trip lifecycle (trip_lifecycle.py) store it.

Flag: PHONE_CAUSE (default on). Off = events keep their previous wording.
"""
from __future__ import annotations

import os
from datetime import datetime, timedelta, timezone
from typing import Iterable, Optional


def enabled() -> bool:
    return os.getenv("PHONE_CAUSE", "1").strip().lower() not in ("0", "false", "off", "no")


# cause -> (English, Arabic). Short clauses that follow "cause:" / "السبب:".
CAUSES: dict[str, tuple[str, str]] = {
    "location_off": ("location (GPS) was switched off on the phone", "أُوقف تحديد الموقع (GPS) في الهاتف"),
    "permission_removed": ("location permission was removed from the app", "سُحب إذن الموقع من التطبيق"),
    "background_denied": ("location was allowed only while the app is open", "كان الموقع مسموحًا فقط أثناء فتح التطبيق"),
    "battery_saver": ("battery saver limited location", "حدّ وضع توفير الطاقة من تحديد الموقع"),
    "airplane": ("airplane mode was on", "كان وضع الطيران مفعّلًا"),
    "user_closed": ("the app was closed from the recent-apps screen", "أُغلق التطبيق من قائمة التطبيقات الأخيرة"),
    "battery_manager": ("the phone's battery manager closed the app", "أغلق مدير البطارية في الهاتف التطبيق"),
    "low_memory": ("the phone closed the app to free memory", "أغلق الهاتف التطبيق لتوفير الذاكرة"),
    "crash": ("the app stopped unexpectedly", "توقف التطبيق بشكل غير متوقع"),
    "app_updated": ("the app was being updated", "كان التطبيق قيد التحديث"),
    "phone_restarted": ("the phone was restarted or switched off", "أُعيد تشغيل الهاتف أو أُطفئ"),
    "app_stopped": ("Android stopped the app", "أوقف نظام أندرويد التطبيق"),
    "gps_no_signal": ("the phone had no GPS signal (location on, app running)", "لم يلتقط الهاتف إشارة GPS (الموقع مفعّل والتطبيق يعمل)"),
    "no_network": ("the phone had no internet connection", "لم يكن في الهاتف اتصال بالإنترنت"),
}

# Stronger evidence first: Android's own exit record beats a setting seen
# during the window, which beats "no GPS signal" / "no internet".
_RANK = {c: i for i, c in enumerate([
    "phone_restarted", "user_closed", "battery_manager", "low_memory", "crash", "app_updated", "app_stopped",
    "location_off", "permission_removed", "airplane", "battery_saver", "background_denied",
    "gps_no_signal", "no_network",
])}

# Android exit cause (app: PhoneFacts.kt) -> cause.
_EXIT = {
    "user_closed": "user_closed", "battery_manager": "battery_manager", "low_memory": "low_memory",
    "crash": "crash", "permission_changed": "permission_removed", "app_updated": "app_updated",
    "phone_restarted": "phone_restarted", "system": "app_stopped", "unknown": "app_stopped",
}


def rank(cause: Optional[str]) -> int:
    return _RANK.get(cause or "", 999)


def text(cause: Optional[str]) -> Optional[tuple[str, str]]:
    return CAUSES.get(cause or "")


def _dt(v) -> Optional[datetime]:
    if isinstance(v, datetime):
        return v if v.tzinfo else v.replace(tzinfo=timezone.utc)
    if not v:
        return None
    try:
        d = datetime.fromisoformat(str(v).replace("Z", "+00:00"))
        return d if d.tzinfo else d.replace(tzinfo=timezone.utc)
    except Exception:
        return None


def from_exit(ex: Optional[dict]) -> Optional[str]:
    if not isinstance(ex, dict):
        return None
    c = _EXIT.get(str(ex.get("cause") or ""))
    return c


def from_phone(phone: Optional[dict], net_state: Optional[str] = None) -> Optional[str]:
    """The cause one phone report shows (None = nothing wrong it can name)."""
    if not isinstance(phone, dict):
        return None
    issues = set(phone.get("issues") or [])
    gps = phone.get("gps")
    if "location_on" in issues or phone.get("loc_on") is False:
        return "location_off"
    if "location_permission" in issues or phone.get("perm") == "denied":
        return "permission_removed"
    if "airplane" in issues or phone.get("airplane") is True:
        return "airplane"
    if "battery_saver" in issues and gps in ("off", "stalled", "none"):
        return "battery_saver"
    if "location_always" in issues and gps in ("off", "stalled", "none"):
        return "background_denied"
    if gps in ("stalled", "none") and (phone.get("fix_age_s") or 0) >= 60:
        return "gps_no_signal"
    if (net_state or phone.get("net")) in ("none", "offline"):
        return "no_network"
    return None


def cause_for(start: datetime, end: Optional[datetime], beats: Iterable[dict]) -> tuple[Optional[str], dict]:
    """One cause for the silence [start, end] (end None = still going) from the
    heartbeats `beats` ({sent_at, net_state, phone}). An exit record counts when
    Android says the app stopped inside the window (a beat sent after the window
    may carry it: the app reports it when it starts again). Returns (cause,
    evidence) or (None, {})."""
    start = _dt(start)
    end = _dt(end)
    if start is None:
        return None, {}
    lo = start - timedelta(seconds=90)
    hi = (end or datetime.now(timezone.utc)) + timedelta(seconds=60)
    best: Optional[str] = None
    ev: dict = {}
    for b in beats:
        phone = b.get("phone") if isinstance(b.get("phone"), dict) else None
        if not phone:
            continue
        sent = _dt(b.get("sent_at"))
        ex = phone.get("exit")
        ex_at = _dt(ex.get("at")) if isinstance(ex, dict) else None
        c = from_exit(ex) if ex_at and lo <= ex_at <= hi else None
        if c and rank(c) < rank(best):
            best, ev = c, {"source": "exit", "at": ex_at.isoformat(), "android": (ex or {}).get("cause"),
                           "desc": (ex or {}).get("desc")}
        if sent is None or not (lo <= sent <= hi):
            continue
        c = from_phone(phone, b.get("net_state"))
        if c and rank(c) < rank(best):
            best, ev = c, {"source": "heartbeat", "at": sent.isoformat(), "issues": phone.get("issues") or [],
                           "gps": phone.get("gps")}
    return best, ev
