"""Arabic messages for the DETECTION alerts (speeding / off_route / short_stop /
long_stop / offline) — the same bilingual `alerts.meta` mechanism the trip-
lifecycle log points use, extended to the older types. Numbers are written in
Arabic-Indic digits; real place names (route stops) stay in their own language,
like Google Maps does: "توقف ٠ دقيقة عند Orouba Mall، المطلوب ٤ دقائق".

The English `detail` stays the source of truth (it is what the detectors have
always written); this module PARSES it, so the very same rules also run in the
dashboard (lib/alertText.ts) for rows that predate meta. Keep both in sync.
"""

from __future__ import annotations

import re
from typing import Optional

_AR_DIGITS = str.maketrans("0123456789.", "٠١٢٣٤٥٦٧٨٩٫")


def ar_num(s) -> str:
    """'12' -> '١٢', '0.0' -> '٠', '0.2' -> '٠٫٢'."""
    txt = str(s)
    if re.fullmatch(r"-?\d+\.0+", txt):
        txt = txt.split(".")[0]
    return txt.translate(_AR_DIGITS)


def ar_minutes(n_txt: str) -> str:
    """Arabic plural for 'N minutes' given the (possibly decimal) English number."""
    try:
        n = float(n_txt)
    except ValueError:
        return f"{ar_num(n_txt)} دقيقة"
    if n == 1:
        return "دقيقة واحدة"
    if n == 2:
        return "دقيقتين"
    if n != int(n):
        return f"{ar_num(n_txt)} دقيقة"
    if 3 <= n <= 10:
        return f"{ar_num(int(n))} دقائق"
    return f"{ar_num(int(n))} دقيقة"


_SHORT_STOP = re.compile(r"^Stopped (?P<x>[\d.]+) min at (?P<place>.+?), required (?P<n>[\d.]+) min$")
_OFFLINE = re.compile(r"^No GPS data for (?P<g>[\d.]+) min \(limit (?P<l>[\d.]+) min\)$")
_LONG_STOP = re.compile(r"^Long stop: stationary for (?P<m>[\d.]+) min \((?P<where>.+?); limit (?P<l>[\d.]+) min\)$")
_SPEEDING = re.compile(r"^Speed (?P<s>[\d.]+) km/h exceeded limit (?P<t>[\d.]+) km/h(?: \(rule '(?P<rule>.*)'\))?$")
_OFF_ROUTE = re.compile(
    r"^Off route by (?P<d>[\d.]+) m from the (?P<basis>route line|nearest stop) for (?P<s>[\d.]+) s "
    r"\(limit (?P<L>[\d.]+) m / (?P<S>[\d.]+) s(?:, rule '(?P<rule>.*)')?\)$"
)


def alert_message_ar(type_: str, detail: Optional[str]) -> Optional[str]:
    """Arabic rendering of a detector's English detail, or None if unrecognised."""
    if not detail:
        return None
    d = detail.strip()
    if type_ == "short_stop" or d.startswith("Stopped "):
        m = _SHORT_STOP.match(d)
        if m:
            return f"توقف {ar_num(m['x'])} دقيقة عند {m['place']}، المطلوب {ar_minutes(m['n'])}"
    if type_ == "offline" or d.startswith("No GPS"):
        m = _OFFLINE.match(d)
        if m:
            return f"لا توجد بيانات GPS لمدة {ar_minutes(m['g'])} (الحد {ar_minutes(m['l'])})"
    if type_ in ("long_stop", "short_stop") and d.startswith("Long stop"):
        m = _LONG_STOP.match(d)
        if m:
            w = m["where"]
            mw = re.fullmatch(r"([\d.]+) m from the nearest stop", w)
            where_ar = f"على بعد {ar_num(mw.group(1))} م من أقرب محطة" if mw else "على مسار بلا محطات"
            return f"توقف طويل: ثابت لمدة {ar_minutes(m['m'])} ({where_ar}؛ الحد {ar_minutes(m['l'])})"
    if type_ == "speeding":
        m = _SPEEDING.match(d)
        if m:
            rule = f" (قاعدة '{m['rule']}')" if m["rule"] else ""
            return f"السرعة {ar_num(m['s'])} كم/س تجاوزت الحد {ar_num(m['t'])} كم/س{rule}"
    if type_ == "off_route":
        m = re.match(r"^Bus ([\d.]+) m off route, limit ([\d.]+) m$", d)  # legacy wording
        if m:
            return f"الحافلة خارج المسار بمقدار {ar_num(m.group(1))} م، الحد {ar_num(m.group(2))} م"
        m = _OFF_ROUTE.match(d)
        if m:
            basis = "خط المسار" if m["basis"] == "route line" else "أقرب محطة"
            rule = f"، قاعدة '{m['rule']}'" if m["rule"] else ""
            return (f"خرج عن المسار بمقدار {ar_num(m['d'])} م عن {basis} لمدة {ar_num(m['s'])} ث "
                    f"(الحد {ar_num(m['L'])} م / {ar_num(m['S'])} ث{rule})")
    return None


def alert_meta(type_: str, detail: Optional[str]) -> Optional[dict]:
    """alerts.meta for a detection alert: {message_en, message_ar} or None."""
    ar = alert_message_ar(type_, detail)
    return {"message_en": detail, "message_ar": ar} if ar else None


# ── type labels: ONE catalog for every alert type (alerts page, logs, bell) ──
# Formal, simple Arabic for the admin. Keep in sync with the alert_type enum.
TYPE_LABELS: dict = {
    "speeding": ("Speeding", "تجاوز السرعة"),
    "off_route": ("Off route", "خروج عن المسار"),
    "short_stop": ("Stop shorter than required", "توقف أقصر من المطلوب"),
    "stop_missed": ("Did not stop at a stop", "عدم التوقف عند محطة"),
    "long_stop": ("Long stop away from the stops", "توقف طويل بعيدًا عن المحطات"),
    "offline": ("No location data", "انقطاع بيانات الموقع"),
    "trip_started": ("Trip started", "بدء الرحلة"),
    "trip_ended": ("Trip ended", "انتهاء الرحلة"),
    "connection_lost": ("Connection lost", "انقطاع الاتصال"),
    "connection_restored": ("Connection restored", "عودة الاتصال"),
    "gps_lost": ("Location stopped (app running)", "توقف إرسال الموقع والتطبيق يعمل"),
    "trip_not_started": ("Trip not started on time", "تأخر بدء الرحلة"),
    "wrong_way": ("Wrong direction on the route", "السير عكس اتجاه المسار"),
    "stop_arrival": ("Arrival at a stop", "الوصول إلى المحطة"),
    "stop_departure": ("Left a stop before its time", "مغادرة المحطة قبل موعدها"),
    "running_late": ("Bus running late", "الحافلة متأخرة عن الجدول"),
}


def type_label(type_: Optional[str], lang: str = "en") -> str:
    """Human label for an alert type; never a raw key like 'trip_not_started'."""
    pair = TYPE_LABELS.get(type_ or "")
    if pair:
        return pair[1] if lang == "ar" else pair[0]
    words = (type_ or "event").replace("_", " ").strip()
    return words[:1].upper() + words[1:]


# Legacy rows carry the name of the rule that produced them (" (rule 'Edit Logs')");
# "Edit Logs" is the settings PAGE, not a rule anyone created, and a rule name is
# not information the admin needs in every line. Stripped at read time (the stored
# history is left untouched).
_RULE_TAILS = (
    re.compile(r" \(rule '[^']*'\)"),
    re.compile(r", rule '[^']*'"),
    re.compile(r" \(قاعدة '[^']*'\)"),
    re.compile(r"، قاعدة '[^']*'"),
)


def strip_rule(text: Optional[str]) -> Optional[str]:
    if not text:
        return text
    for rx in _RULE_TAILS:
        text = rx.sub("", text)
    return text


# ── durations / distances in words ──────────────────────────────────────────
def en_duration(seconds: float) -> str:
    s = max(0, int(round(seconds)))
    m, sec = divmod(s, 60)
    if m == 0:
        return f"{sec} s"
    return f"{m} min" + (f" {sec} s" if sec else "")


def _ar_seconds(n: int) -> str:
    if n == 1:
        return "ثانية واحدة"
    if n == 2:
        return "ثانيتين"
    if 3 <= n <= 10:
        return f"{ar_num(n)} ثوانٍ"
    return f"{ar_num(n)} ثانية"


def ar_duration(seconds: float) -> str:
    s = max(0, int(round(seconds)))
    m, sec = divmod(s, 60)
    if m == 0:
        return _ar_seconds(sec)
    return ar_minutes(str(m)) + (f" و{_ar_seconds(sec)}" if sec else "")


def en_distance(m: float) -> str:
    return f"{m / 1000:.1f} km" if m >= 1000 else f"{int(round(m))} m"


def ar_distance(m: float) -> str:
    return f"{ar_num(f'{m / 1000:.1f}')} كم" if m >= 1000 else f"{ar_num(int(round(m)))} م"


# ── episode messages (speeding / off route) ─────────────────────────────────
# Where the limit came from, so "80 km/h" is never a mystery.
_LIMIT_SOURCE = {
    "default": ("default limit", "الحد الافتراضي"),
    "org": ("organization limit", "حد المؤسسة"),
    "vehicle": ("limit for this bus", "حد هذه الحافلة"),
    "driver": ("limit for this driver", "حد هذا السائق"),
    "rule": ("organization limit", "حد المؤسسة"),
}


def speeding_messages(ep: dict, source: str = "org") -> tuple[str, str]:
    """('Speeding up to 124 km/h for 2 min 35 s (default limit 80 km/h)', Arabic)."""
    peak = int(round(float(ep["peak"])))
    lim = int(round(float(ep["limit"])))
    dur = float(ep.get("duration_s") or 0)
    src_en, src_ar = _LIMIT_SOURCE.get(source, _LIMIT_SOURCE["org"])
    en = f"Speeding up to {peak} km/h for {en_duration(dur)} ({src_en} {lim} km/h)"
    ar = f"تجاوز السرعة حتى {ar_num(peak)} كم/س لمدة {ar_duration(dur)} ({src_ar} {ar_num(lim)} كم/س)"
    return en, ar


def off_route_messages(ep: dict, basis: str = "route line") -> tuple[str, str]:
    """('Off route up to 3.3 km from the planned line for 25 min 10 s (limit 300 m)', Arabic)."""
    peak = float(ep["peak"])
    lim = float(ep["limit"])
    dur = float(ep.get("duration_s") or 0)
    if basis == "route line":
        b_en, b_ar = "the planned route line", "خط المسار المخطط"
    else:
        b_en, b_ar = "the nearest stop", "أقرب محطة"
    en = f"Off route up to {en_distance(peak)} from {b_en} for {en_duration(dur)} (limit {en_distance(lim)})"
    ar = f"خروج عن المسار حتى {ar_distance(peak)} عن {b_ar} لمدة {ar_duration(dur)} (الحد {ar_distance(lim)})"
    return en, ar


def stop_missed_messages(stop_name: str, required_min, top_kmh: Optional[float]) -> tuple[str, str]:
    """A scheduled stop passed WITHOUT stopping (not a 0-minute stop)."""
    req = int(round(float(required_min or 0)))
    spd_en = f" at up to {int(round(top_kmh))} km/h" if top_kmh else ""
    spd_ar = f" بسرعة حتى {ar_num(int(round(top_kmh)))} كم/س" if top_kmh else ""
    en = f"Did not stop at {stop_name}: passed{spd_en}; the stop requires a {req}-minute wait"
    ar = f"لم تتوقف الحافلة عند {stop_name}: مرّت{spd_ar}، والمطلوب انتظار {ar_minutes(str(req))}"
    return en, ar
