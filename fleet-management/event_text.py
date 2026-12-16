"""Bilingual texts for EVENTS (event_engine.py) — one short sentence per event,
in English and in plain formal Arabic, with Cairo times and one numeral style
per language (Arabic-Indic digits in Arabic, Latin digits in English).

An event that has a start and an end says both in ONE line ("Connection lost
10:39 AM, back 11:08 AM (29 min)") instead of the two rows the old log points
were; while it is still going on the same line says "so far". Pure (no
database), so the live engine, the historical conversion and the replay all
write exactly the same words.
"""

from __future__ import annotations

from datetime import datetime
from typing import Optional
from zoneinfo import ZoneInfo

from alert_text import ar_distance, ar_duration, ar_minutes, ar_num, en_distance, en_duration, off_route_messages, speeding_messages

CAIRO = ZoneInfo("Africa/Cairo")
_AR_DIGITS = str.maketrans("0123456789", "٠١٢٣٤٥٦٧٨٩")


def t_en(dt: Optional[datetime]) -> str:
    if not dt:
        return "—"
    return dt.astimezone(CAIRO).strftime("%I:%M %p").lstrip("0")


def t_ar(dt: Optional[datetime]) -> str:
    if not dt:
        return "—"
    local = dt.astimezone(CAIRO)
    return f"{local.strftime('%I:%M').lstrip('0').translate(_AR_DIGITS)} {'ص' if local.hour < 12 else 'م'}"


def span_en(seconds: float) -> str:
    """Human length of a gap / stop: '45 s', '29 min', '1 h 5 min'."""
    s = max(0, int(round(seconds)))
    if s < 60:
        return f"{s} s"
    m = int(round(s / 60))
    if m < 60:
        return f"{m} min"
    h, mm = divmod(m, 60)
    return f"{h} h" + (f" {mm} min" if mm else "")


def span_ar(seconds: float) -> str:
    s = max(0, int(round(seconds)))
    if s < 60:
        return ar_duration(s)
    m = int(round(s / 60))
    if m < 60:
        return ar_minutes(str(m))
    h, mm = divmod(m, 60)
    hours = "ساعة" if h == 1 else ("ساعتين" if h == 2 else f"{ar_num(h)} ساعات")
    return hours + (f" و{ar_minutes(str(mm))}" if mm else "")


def _so_far(ongoing: bool) -> tuple[str, str]:
    return (" so far", " حتى الآن") if ongoing else ("", "")


def speeding(ep: dict, source: str, ongoing: bool) -> tuple[str, str]:
    en, ar = speeding_messages(ep, source)
    if ongoing:
        en = en.replace(" (", " so far (", 1)
        ar = ar.replace(" (", " حتى الآن (", 1)
    return en, ar


def speeding_road(ep: dict, d: dict, ongoing: bool) -> tuple[str, str]:
    """Road-aware speeding (Task 4), one line:
    'Speeding up to 82 km/h on Shubra-Banha Road (road limit 60 km/h) for 3 min'
    'تجاوز السرعة حتى ٨٢ كم/س على طريق شبرا بنها الحر (حد الطريق ٦٠ كم/س) لمدة ٣ دقائق'
    The speed and limit are those at the PEAK (the moment furthest over the limit
    in force). Above the fleet maximum while another (lower) limit was in force,
    that is said too — the fleet maximum is always visible."""
    from alert_text import en_duration
    from speed_limits import SRC_LABEL
    peak = int(round(float(ep["peak"])))
    lim = int(round(float(ep["limit"])))
    dur = float(ep.get("duration_s") or 0)
    src = d.get("src") or "org"
    l_en, l_ar = SRC_LABEL.get(src, SRC_LABEL["org"])
    road_ar = (d.get("road_ar") or "").strip()
    road_en = (d.get("road_en") or "").strip()
    on_en = f" on {road_en}" if road_en else ""
    on_ar = f" على {road_ar.translate(_AR_DIGITS)}" if road_ar else ""
    so_en, so_ar = (" so far", " حتى الآن") if ongoing else ("", "")
    # The posted road limit is ALWAYS shown next to a lower limit applied by a
    # rule (bus law, fleet maximum, route / bus / driver limit): never silent.
    at = ((d.get("metrics") or {}).get("limit_at_peak") or {})
    road_k = at.get("road_kmh")
    road_k = int(round(float(road_k))) if road_k is not None else None
    lim_en, lim_ar = f"{l_en} {lim} km/h", f"{l_ar} {ar_num(lim)} كم/س"
    if src in ("bus_law", "org", "rule", "route", "vehicle", "driver") and road_k is not None and road_k > lim:
        kind_en = "road sign" if at.get("road_src") == "road" else "road limit"
        kind_ar = "لافتة الطريق" if at.get("road_src") == "road" else "حد الطريق"
        lim_en = f"{kind_en} {road_k} km/h; applied {lim} km/h: {l_en}"
        lim_ar = f"{kind_ar} {ar_num(road_k)} كم/س، والمطبَّق {ar_num(lim)} كم/س: {l_ar}"
    en = f"Speeding up to {peak} km/h{on_en} ({lim_en}) for {en_duration(dur)}{so_en}"
    ar = f"تجاوز السرعة حتى {ar_num(peak)} كم/س{on_ar} ({lim_ar}) لمدة {ar_duration(dur)}{so_ar}"
    fleet = d.get("fleet")
    top = d.get("top")
    # only when a LOWER limit was in force (road 80 = fleet 80 says nothing new),
    # and the bus really stayed above the fleet maximum (>= 10 s), not one spike
    lim_peak = ep.get("limit")
    m = d.get("metrics")
    held = m.get("over_fleet_max") if m else (top is not None and fleet is not None and top >= float(fleet) + 1.0)
    lower = lim_peak is not None and float(lim_peak) < float(fleet or 0)
    if fleet and top is not None and src not in ("org", "default", "rule", "bus_law") and lower and held:
        en += f" — above the fleet maximum {int(round(float(fleet)))} km/h"
        ar += f" — وفوق الحد الأقصى للأسطول {ar_num(int(round(float(fleet))))} كم/س"
    return en, ar


def off_route(ep: dict, basis: str, ongoing: bool) -> tuple[str, str]:
    en, ar = off_route_messages(ep, basis)
    if ongoing:
        en = en.replace(" (limit", " so far (limit", 1)
        ar = ar.replace(" (الحد", " حتى الآن (الحد", 1)
    return en, ar


def long_stop(duration_s: float, near_m: Optional[float], ongoing: bool) -> tuple[str, str]:
    where_en = f"{en_distance(near_m)} from the nearest stop" if near_m is not None else "on a route with no stops"
    where_ar = f"على بعد {ar_distance(near_m)} من أقرب محطة" if near_m is not None else "على مسار بلا محطات"
    if ongoing:
        return (f"Standing still for {span_en(duration_s)} so far, away from the stops ({where_en})",
                f"الحافلة متوقفة منذ {span_ar(duration_s)} بعيدًا عن المحطات ({where_ar})")
    return (f"Stopped for {span_en(duration_s)} away from the stops ({where_en})",
            f"توقفت {span_ar(duration_s)} بعيدًا عن المحطات ({where_ar})")


def connection_lost(start: datetime, end: Optional[datetime], duration_s: float, *, ongoing: bool,
                    place: Optional[str] = None, buffered: int = 0, app_alive: bool = False,
                    gps_off: bool = False, no_fix_yet: bool = False, not_restored: bool = False,
                    data_gap_s: Optional[float] = None, cause: Optional[str] = None,
                    cause_evidence: Optional[dict] = None) -> tuple[str, str]:
    """The cause is the ONE shared verdict of silence.py (stored on the event
    as metrics.cause + cause_evidence): points recorded all through = only the
    network was down; Android's exit record; no check-in written = the app was
    closed; what the phone reported (location off, permission, ...); check-ins
    without location = the app was running but sent no location. Without a
    verdict the text says no cause (legacy rows keep the proven "kept
    recording" clause)."""
    near_en = f" near {place}" if place else ""
    near_ar = f" قرب {place}" if place else ""
    if no_fix_yet:
        head_en, head_ar = (f"No location received since the trip started {t_en(start)}",
                            f"لم يصل أي موقع منذ بدء الرحلة {t_ar(start)}")
    elif ongoing:
        head_en, head_ar = (f"Connection lost since {t_en(start)} ({span_en(duration_s)} so far), last known position{near_en}",
                            f"انقطع الاتصال منذ {t_ar(start)} ({span_ar(duration_s)} حتى الآن)، وآخر موقع معروف{near_ar}")
    elif not_restored:
        head_en, head_ar = (f"Connection lost {t_en(start)}{near_en} and did not come back before the trip ended ({span_en(duration_s)})",
                            f"انقطع الاتصال {t_ar(start)}{near_ar} ولم يعد قبل انتهاء الرحلة ({span_ar(duration_s)})")
    else:
        head_en, head_ar = (f"Connection lost {t_en(start)}{near_en}, back {t_en(end)} ({span_en(duration_s)})",
                            f"انقطع الاتصال {t_ar(start)}{near_ar} وعاد {t_ar(end)} ({span_ar(duration_s)})")
    if no_fix_yet and ongoing:
        head_en += f" ({span_en(duration_s)} so far)"
        head_ar += f" ({span_ar(duration_s)} حتى الآن)"
    tail_en = tail_ar = ""
    kept_recording = bool(buffered) and data_gap_s is not None and data_gap_s <= 60 and not ongoing
    said = _silence_words(cause, cause_evidence, ongoing)
    if said:
        tail_en, tail_ar = f" — {said[0]}", f" — {said[1]}"
    elif kept_recording:
        tail_en, tail_ar = " — the phone kept recording; only the network was down", " — الهاتف ظل يسجّل الموقع، والشبكة فقط كانت منقطعة"
    elif gps_off and ongoing:
        tail_en, tail_ar = " — the app is running but sends no location", " — التطبيق يعمل لكنه لا يرسل الموقع"
    if buffered and not ongoing:
        if buffered == 1:
            pts_ar = "نقطة واحدة سُجّلت"
        elif buffered == 2:
            pts_ar = "نقطتان سُجّلتا"
        elif buffered <= 10:
            pts_ar = f"{ar_num(buffered)} نقاط سُجّلت"
        else:
            pts_ar = f"{ar_num(buffered)} نقطة سُجّلت"
        tail_en += f"; {buffered} {'point' if buffered == 1 else 'points'} recorded meanwhile {'was' if buffered == 1 else 'were'} uploaded"
        tail_ar += f"، ورُفعت {pts_ar} أثناء الانقطاع"
    return head_en + tail_en, head_ar + tail_ar


def offline(start: datetime, end: datetime, duration_s: float) -> tuple[str, str]:
    return (f"No location recorded {t_en(start)}–{t_en(end)} ({span_en(duration_s)})",
            f"لم يُسجَّل أي موقع من {t_ar(start)} إلى {t_ar(end)} ({span_ar(duration_s)})")


def _cause_words(cause: Optional[str]) -> Optional[tuple[str, str]]:
    if not cause:
        return None
    import phone_cause
    return phone_cause.text(cause) if phone_cause.enabled() else None


def _silence_words(cause: Optional[str], evidence: Optional[dict], ongoing: bool) -> Optional[tuple[str, str]]:
    """The shared silence verdict's clause (silence.py), or None."""
    if not cause:
        return None
    import phone_cause
    import silence
    if not (silence.enabled() and phone_cause.enabled()):
        return None
    return silence.words(cause, evidence, ongoing=ongoing)


def gps_lost(start: datetime, end: Optional[datetime], duration_s: float, ongoing: bool,
             cause: Optional[str] = None, cause_evidence: Optional[dict] = None) -> tuple[str, str]:
    # the headline already says the app was running without location
    said = _silence_words(cause, cause_evidence, ongoing) if cause != "app_running_no_location" else None
    tail_en, tail_ar = (f" — {said[0]}", f" — {said[1]}") if said else ("", "")
    if ongoing:
        return (f"The driver app is running but sends no location since {t_en(start)} ({span_en(duration_s)} so far){tail_en}",
                f"تطبيق السائق يعمل لكنه لا يرسل الموقع منذ {t_ar(start)} ({span_ar(duration_s)} حتى الآن){tail_ar}")
    return (f"The driver app was running but sent no location {t_en(start)}–{t_en(end)} ({span_en(duration_s)}){tail_en}",
            f"كان تطبيق السائق يعمل دون إرسال الموقع من {t_ar(start)} إلى {t_ar(end)} ({span_ar(duration_s)}){tail_ar}")


def trip_not_started(route: Optional[str], due: datetime, late_s: float, *, ongoing: bool,
                     started_at: Optional[datetime] = None, moved_from: Optional[str] = None,
                     moved_at: Optional[datetime] = None) -> tuple[str, str]:
    r_en = f"route {route}" if route else "the route"
    r_ar = f"المسار {route}" if route else "المسار"
    if started_at is not None:
        en = f"Trip of {r_en} started {span_en(late_s)} late (due {t_en(due)}, started {t_en(started_at)})"
        ar = f"بدأت رحلة {r_ar} متأخرة {span_ar(late_s)} (الموعد {t_ar(due)}، وبدأت {t_ar(started_at)})"
    elif ongoing:
        en = f"Trip of {r_en} due {t_en(due)} is {span_en(late_s)} late and not started yet"
        ar = f"رحلة {r_ar} موعدها {t_ar(due)} متأخرة {span_ar(late_s)} ولم تبدأ بعد"
    else:
        en = f"Trip of {r_en} was not started (due {t_en(due)})"
        ar = f"لم تبدأ رحلة {r_ar} (الموعد {t_ar(due)})"
    if moved_at is not None:
        stop_en = moved_from or "the first stop"
        stop_ar = moved_from or "المحطة الأولى"
        en += f" — the bus left {stop_en} at {t_en(moved_at)} without a trip in the app"
        ar += f" — تحركت الحافلة من {stop_ar} الساعة {t_ar(moved_at)} دون بدء الرحلة في التطبيق"
    return en, ar


def wrong_way(route: Optional[str], start: datetime, end: Optional[datetime], back_m: Optional[float], ongoing: bool) -> tuple[str, str]:
    r_en = f"route {route}" if route else "its route"
    r_ar = f"المسار {route}" if route else "مسارها"
    far_en = f" (about {en_distance(back_m)} backwards)" if back_m else ""
    far_ar = f" (نحو {ar_distance(back_m)} للخلف)" if back_m else ""
    if ongoing or end is None or (end - start).total_seconds() < 60:
        return (f"The bus drove the wrong way along {r_en} at {t_en(start)}{far_en}",
                f"سارت الحافلة عكس اتجاه {r_ar} الساعة {t_ar(start)}{far_ar}")
    return (f"The bus drove the wrong way along {r_en} {t_en(start)}–{t_en(end)}{far_en}",
            f"سارت الحافلة عكس اتجاه {r_ar} من {t_ar(start)} إلى {t_ar(end)}{far_ar}")


# ── stop schedules (alerts Task 3, schedule.py) ─────────────────────────────
def _by_ar(m: int) -> str:
    """'بدقيقة واحدة' / 'بدقيقتين' / 'بـ٤ دقائق'."""
    if m == 1:
        return "بدقيقة واحدة"
    if m == 2:
        return "بدقيقتين"
    return "بـ" + ar_minutes(str(m))


def _vs(status: str, delta_s: float, *, verb_ar: str = "") -> tuple[str, str]:
    """('12 min late', 'متأخرة ١٢ دقيقة') / ('4 min early', 'قبل موعدها بـ٤ دقائق') / ('on time', 'في الموعد')."""
    m = int(round(abs(delta_s) / 60.0))
    if status == "late":
        return f"{m} min late", f"متأخرة {ar_minutes(str(m))}"
    if status == "early":
        return f"{m} min early", f"قبل موعدها {_by_ar(m)}"
    return "on time", "في الموعد"


def stop_arrival(name: str, arrived: datetime, planned: datetime, delta_s: float, status: str,
                 departed: Optional[datetime] = None) -> tuple[str, str]:
    """'Arrived at X 12 min late: 8:52 AM (scheduled 8:40 AM), left 8:56 AM'."""
    v_en, v_ar = _vs(status, delta_s)
    en = f"Arrived at {name} {v_en}: {t_en(arrived)} (scheduled {t_en(planned)})"
    ar = f"وصلت الحافلة إلى «{name}» {v_ar}: {t_ar(arrived)} (الموعد {t_ar(planned)})"
    if departed is not None:
        en += f", left {t_en(departed)}"
        ar += f"، وغادرت {t_ar(departed)}"
    return en, ar


def stop_departure(name: str, departed: datetime, planned: datetime, delta_s: float, status: str, *,
                   first: bool = False, passed: bool = False) -> tuple[str, str]:
    """Departure vs the scheduled time. delta_s > 0 = left EARLY (before the time
    riders were given), < 0 = late. A first stop says so; a stop driven past
    without stopping says that too."""
    m = int(round(abs(delta_s) / 60.0))
    if status == "early":
        v_en, v_ar = f"{m} min before its time", f"قبل موعدها {_by_ar(m)}"
    elif status == "late":
        v_en, v_ar = f"{m} min late", f"متأخرة {ar_minutes(str(m))}"
    else:
        v_en, v_ar = "on time", "في الموعد"
    where_en = f"{name} (the start)" if first else name
    where_ar = f"«{name}» (نقطة البداية)" if first else f"«{name}»"
    if passed:
        en = f"Drove past {where_en} without stopping, {v_en}: {t_en(departed)} (scheduled {t_en(planned)})"
        ar = f"مرّت الحافلة بـ{where_ar} دون توقف {v_ar}: {t_ar(departed)} (الموعد {t_ar(planned)})"
    else:
        en = f"Left {where_en} {v_en}: {t_en(departed)} (scheduled {t_en(planned)})"
        ar = f"غادرت الحافلة {where_ar} {v_ar}: {t_ar(departed)} (الموعد {t_ar(planned)})"
    if status == "early" and not first:
        en += " — a rider who came on time could have missed the bus"
        ar += " — قد يفوت الحافلةَ من جاء في الموعد"
    return en, ar


def running_late(late_s: float, name: Optional[str], expected: Optional[datetime], planned: Optional[datetime], *,
                 ongoing: bool, start: Optional[datetime] = None, end: Optional[datetime] = None,
                 peak_s: Optional[float] = None, peak_name: Optional[str] = None) -> tuple[str, str]:
    """Ongoing: 'Running 14 min late so far: expected at X 9:52 AM instead of 9:38 AM'.
    Ended:   'Ran behind the schedule 8:10 AM–9:40 AM, up to 26 min late (at X)'."""
    if ongoing:
        m = int(round(max(0.0, late_s) / 60.0))
        en = f"Running {m} min late so far"
        ar = f"الحافلة متأخرة عن الجدول {ar_minutes(str(m))} حتى الآن"
        if name and expected and planned:
            en += f": expected at {name} {t_en(expected)} instead of {t_en(planned)}"
            ar += f": يُتوقع وصولها إلى «{name}» {t_ar(expected)} بدل {t_ar(planned)}"
        return en, ar
    pk = int(round(max(0.0, peak_s if peak_s is not None else late_s) / 60.0))
    en = f"Ran behind the schedule {t_en(start)}–{t_en(end)}, up to {pk} min late"
    ar = f"تأخرت الحافلة عن الجدول من {t_ar(start)} إلى {t_ar(end)}، وأقصى تأخير {ar_minutes(str(pk))}"
    if peak_name:
        en += f" (at {peak_name})"
        ar += f" (عند «{peak_name}»)"
    return en, ar


# What the levels mean, for escalation lines and the detail view.
LEVEL_WORD = {"green": ("normal", "عادي"), "yellow": ("needs attention", "يحتاج انتباهًا"), "red": ("urgent", "عاجل")}


def escalation_line(type_: str, level: str, by: str, value, unit: str, minutes) -> tuple[str, str]:
    """'Raised to urgent: 41% over the limit' / 'ارتفعت الأهمية إلى «عاجل»: ٤١٪ فوق الحد'."""
    w_en, w_ar = LEVEL_WORD.get(level, (level, level))
    lead_en, lead_ar = f"Raised to {w_en}", f"ارتفعت الأهمية إلى «{w_ar}»"
    if by == "minutes" and minutes is not None:
        return (f"{lead_en}: lasted {span_en(float(minutes) * 60)}", f"{lead_ar}: استمر {span_ar(float(minutes) * 60)}")
    if by == "moved":
        return (f"{lead_en}: the bus moved without a trip", f"{lead_ar}: تحركت الحافلة دون رحلة")
    if by == "cap" and value is not None:
        return (f"{lead_en}: above the top speed allowed for a bus on any road",
                f"{lead_ar}: تجاوزت أقصى سرعة مسموحة للحافلة على أي طريق")
    if value is None:
        return (lead_en, lead_ar)
    v = int(round(float(value)))
    if type_ == "speeding" and unit == "km/h":
        return (f"{lead_en}: {v} km/h over the limit", f"{lead_ar}: {ar_num(v)} كم/س فوق الحد")
    if unit == "%":
        what_en = f"{v}% over the limit" if type_ == "speeding" else f"{v}% of the wait skipped"
        what_ar = f"{ar_num(v)}٪ فوق الحد" if type_ == "speeding" else f"تخطّى {ar_num(v)}٪ من مدة الانتظار"
    elif unit == "m":
        what_en, what_ar = en_distance(float(value)), ar_distance(float(value))
    elif unit == "km/h":
        what_en, what_ar = f"{v} km/h", f"{ar_num(v)} كم/س"
    elif unit == "min":
        early = type_ == "stop_departure"
        what_en = f"{v} min {'early' if early else 'late'}"
        what_ar = f"{ar_minutes(str(v))} {'قبل الموعد' if early else 'تأخير'}"
    else:
        what_en, what_ar = str(v), ar_num(v)
    return (f"{lead_en}: {what_en}", f"{lead_ar}: {what_ar}")


__all__ = ["t_en", "t_ar", "span_en", "span_ar", "speeding", "off_route", "long_stop", "connection_lost", "offline",
           "gps_lost", "trip_not_started", "wrong_way", "escalation_line", "en_duration",
           "stop_arrival", "stop_departure", "running_late"]
