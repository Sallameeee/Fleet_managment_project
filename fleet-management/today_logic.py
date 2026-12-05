"""The manager's "Today" screen: every trip scheduled today, in four groups,
each row explained by ONE plain sentence (pure; tests/test_today_logic.py).

Groups (in screen order)
  attention  something the manager should act on now
  running    trip in progress, nothing wrong
  scheduled  not started yet, not late
  completed  finished (or cancelled) today

Rules for "attention", first match wins:
  running trip   no bus location received for >= NO_LOCATION_MIN (red)
                 off the planned route within the last OFF_ROUTE_RECENT_MIN (amber)
  no trip        the bus moved without the trip being started (red)
                 late: start time + late threshold passed (red); after the end
                 time (or start + 3 h) it reads "was not run"
                 phone not ready and the start is <= PHONE_SOON_MIN away (amber)
  completed      ended without stopping at some stops (amber)

Never shows technical data: no coordinates, ids, accuracy, heartbeats or UTC.
Times are Cairo wall clock, Arabic with Arabic-Indic digits like every other
server-made sentence (trip_lifecycle helpers).
"""
from __future__ import annotations

from datetime import datetime, timedelta
from typing import Optional

from trip_lifecycle import ar_minutes, ar_num, en_minutes, fmt_time_ar, fmt_time_en, parse_dt

NO_LOCATION_MIN = 3
OFF_ROUTE_RECENT_MIN = 10
PHONE_SOON_MIN = 15
ON_TIME_GRACE_MIN = 5
DEFAULT_LATE_MIN = 10
NOT_RUN_AFTER_H = 3

GROUPS = ("attention", "running", "scheduled", "completed")

# Blocking readiness items in plain words (readiness_logic.ITEMS keys).
READY_ITEM_TEXT = {
    "location_on": ("location is switched off on the phone", "خدمة الموقع مغلقة على الهاتف"),
    "location_permission": ("the app is not allowed to use the location", "التطبيق غير مسموح له باستخدام الموقع"),
    "app_update": ("the app must be updated", "يجب تحديث التطبيق"),
}


def _n(name) -> str:
    """A place name inside a sentence, wrapped in Unicode direction isolates
    (FSI ... PDI): an Arabic stop name in an English sentence, or a Latin one in
    an Arabic sentence, keeps its own direction and never flips its digits."""
    return f"⁨{name}⁩"


def _mins(a: datetime, b: datetime) -> int:
    return max(0, int((a - b).total_seconds() // 60))


def _row(group: str, problem: Optional[str], tone: Optional[str], en: str, ar: str, **extra) -> dict:
    return {"group": group, "problem": problem, "tone": tone, "sentence_en": en, "sentence_ar": ar, **extra}


def _phone_problem(readiness: Optional[dict]) -> Optional[tuple[str, str]]:
    """(en, ar) reason when the driver's last readiness check found a blocking
    problem; None when ready / unknown (an unknown phone is not flagged)."""
    if not readiness or readiness.get("state") != "not_ready":
        return None
    for key in readiness.get("blocking_keys") or []:
        if key in READY_ITEM_TEXT:
            return READY_ITEM_TEXT[key]
    return ("a required phone setting is not ready", "أحد إعدادات الهاتف المطلوبة غير جاهز")


def classify(*, now: datetime, start: Optional[datetime], end: Optional[datetime], trip: Optional[dict],
             live: Optional[dict] = None, progress: Optional[dict] = None, readiness: Optional[dict] = None,
             off_route_at: Optional[datetime] = None, moved_at: Optional[datetime] = None,
             late_min: float = DEFAULT_LATE_MIN, off_route_now: bool = False) -> dict:
    """One assignment of today → its group, tone and sentence.

    start/end  scheduled local start / end (tz-aware), None when not set
    trip       today's trip for it: status, started_at, ended_at, end_reason, start_mode
    live       {"state": online|online_no_gps|offline, "last_fix_at"} for a running trip
    progress   stop progression summary: total, done, skipped, next_stop {name, eta_s}, stops[{status}]
    readiness  {"state": ready|warnings|not_ready|stale|never, "blocking_keys": [...]}
    off_route_at  start of the trip's newest off_route event; off_route_now  that event is
                  still going on (or ended moments ago); moved_at  "moved without starting" report
    """
    status = (trip or {}).get("status")

    # ── running ──────────────────────────────────────────────────────────────
    if status == "active":
        started = parse_dt(trip.get("started_at")) or now
        live = live or {}
        fix = parse_dt(live.get("last_fix_at"))
        state = live.get("state")
        if state in ("offline", "online_no_gps"):
            since = fix or started
            m = _mins(now, since)
            if m >= NO_LOCATION_MIN:
                if fix is None:
                    return _row("attention", "no_location", "red",
                                f"No bus location has been received since the trip started {en_minutes(m)} ago.",
                                f"لم يتم استلام موقع الحافلة منذ بدء الرحلة قبل {ar_minutes(m)}.", minutes=m)
                return _row("attention", "no_location", "red",
                            f"No bus location received for {en_minutes(m)}.",
                            f"لم يتم استلام موقع الحافلة منذ {ar_minutes(m)}.", minutes=m)
        if off_route_at is not None and (off_route_now or now - off_route_at <= timedelta(minutes=OFF_ROUTE_RECENT_MIN)):
            return _row("attention", "off_route", "amber",
                        f"The bus left the planned route at {fmt_time_en(off_route_at)}.",
                        f"خرجت الحافلة عن المسار المحدد الساعة {fmt_time_ar(off_route_at)}.")
        nxt = (progress or {}).get("next_stop") or None
        total = int((progress or {}).get("total") or 0)
        decided = int((progress or {}).get("done") or 0) + int((progress or {}).get("skipped") or 0)
        pct = round(100 * decided / total) if total else 0
        if nxt and nxt.get("name"):
            eta = nxt.get("eta_s")
            if nxt.get("at_stop"):
                en, ar = f"At {_n(nxt['name'])}.", f"في محطة {_n(nxt['name'])}."
            elif eta is not None:
                m = max(1, int(round(float(eta) / 60)))
                en, ar = (f"Next stop: {_n(nxt['name'])}, in about {en_minutes(m)}.",
                          f"المحطة التالية: {_n(nxt['name'])}، بعد حوالي {ar_minutes(m)}.")
            else:
                en, ar = f"Next stop: {_n(nxt['name'])}.", f"المحطة التالية: {_n(nxt['name'])}."
        elif total and decided >= total:
            en, ar = "All stops completed.", "اكتملت جميع المحطات."
        else:
            en, ar = (f"Started at {fmt_time_en(started)}.", f"بدأت الرحلة الساعة {fmt_time_ar(started)}.")
        return _row("running", None, None, en, ar, progress_pct=pct, stops_done=decided, stops_total=total)

    # ── completed / cancelled ────────────────────────────────────────────────
    if status in ("completed", "cancelled"):
        if status == "cancelled":
            return _row("completed", "cancelled", None, "The trip was cancelled.", "تم إلغاء الرحلة.")
        started = parse_dt(trip.get("started_at"))
        stops = (progress or {}).get("stops") or []
        total = len(stops)
        served = sum(1 for s in stops if s.get("status") == "visited")
        auto = trip.get("end_reason") == "auto_completed"
        if total and served < total:
            missed = total - served
            return _row("attention", "incomplete", "amber",
                        f"The trip ended without stopping at {missed} of {total} stops.",
                        f"انتهت الرحلة دون التوقف في {ar_num(missed)} من {ar_num(total)} محطات.",
                        stops_served=served, stops_total=total)
        late = _mins(started, start) if (started and start) else 0
        if started and start and late > ON_TIME_GRACE_MIN:
            en, ar = f"Started {en_minutes(late)} late", f"بدأت متأخرة {ar_minutes(late)}"
            punct = "late"
        else:
            en, ar = "On time", "في الموعد"
            punct = "on_time"
        if total:
            en += f". All {total} stops served"
            ar += f"، وتم التوقف في جميع المحطات ({ar_num(total)})"
        if auto:
            en += ". Ended automatically"
            ar += "، وانتهت تلقائيًا"
        return _row("completed", None, None, en + ".", ar + ".", punctuality=punct,
                    stops_served=served, stops_total=total, auto_ended=auto)

    # ── no trip yet ──────────────────────────────────────────────────────────
    if moved_at is not None:
        return _row("attention", "moved_without_start", "red",
                    f"The bus moved at {fmt_time_en(moved_at)} without the trip being started in the app.",
                    f"تحركت الحافلة الساعة {fmt_time_ar(moved_at)} دون بدء الرحلة في التطبيق.")
    if start is not None:
        late = _mins(now, start)
        if now >= start + timedelta(minutes=late_min):
            over = end if end is not None else start + timedelta(hours=NOT_RUN_AFTER_H)
            if now >= over:
                return _row("attention", "not_run", "red",
                            f"The trip was not run. It was scheduled for {fmt_time_en(start)}.",
                            f"لم تُنفَّذ الرحلة. كان موعدها الساعة {fmt_time_ar(start)}.", late_min=late)
            return _row("attention", "late", "red",
                        f"Not started yet. It was due at {fmt_time_en(start)} ({en_minutes(late)} late).",
                        f"لم تبدأ الرحلة بعد. موعدها الساعة {fmt_time_ar(start)} (متأخرة {ar_minutes(late)}).",
                        late_min=late)
        phone = _phone_problem(readiness)
        if phone and now >= start - timedelta(minutes=PHONE_SOON_MIN):
            return _row("attention", "phone_not_ready", "amber",
                        f"The driver's phone is not ready: {phone[0]}.",
                        f"هاتف السائق غير جاهز: {phone[1]}.")
        return _row("scheduled", None, None, f"Starts at {fmt_time_en(start)}.", f"تبدأ الساعة {fmt_time_ar(start)}.",
                    phone_not_ready=bool(phone))
    phone = _phone_problem(readiness)
    return _row("scheduled", None, None, "No start time set.", "لم يُحدَّد موعد البدء.", phone_not_ready=bool(phone))


def sort_key(row: dict) -> tuple:
    """Within a group: red before amber, then by scheduled start."""
    tone_rank = {"red": 0, "amber": 1}.get(row.get("tone") or "", 2)
    return (GROUPS.index(row["group"]), tone_rank, row.get("start_at") or "~")
