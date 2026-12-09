"""Plain sentences for the driver evaluation (Arabic first, formal English).

Sentences are NOUN PHRASES ("تجاوز السرعة المسموح بها ٣ مرات هذا الأسبوع",
"التزام ممتاز بالمواعيد رغم الزحام"): the same text reads correctly for a
driver, a bus driver or a supervisor, male or female, in the admin's ranking
and on the driver's own screen. Tips use "يُرجى" + verbal noun for the same reason.

Arabic numbers use Arabic-Indic digits and the counted noun agrees with the
number: مرة واحدة / مرتين / ٣ مرات / ١١ مرة.
"""
from __future__ import annotations

from datetime import datetime, timedelta
from typing import Optional

_AR_DIGITS = str.maketrans("0123456789.%", "٠١٢٣٤٥٦٧٨٩٫٪")

# singular, dual (oblique), plural (3-10), feminine?
NOUNS = {
    "time": ("مرة", "مرتين", "مرات", True),
    "trip": ("رحلة", "رحلتين", "رحلات", True),
    "stop": ("محطة", "محطتين", "محطات", True),
    "minute": ("دقيقة", "دقيقتين", "دقائق", True),
    "week": ("أسبوع", "أسبوعين", "أسابيع", False),
    "point": ("نقطة", "نقطتين", "نقاط", True),
}
EN = {"time": ("time", "times"), "trip": ("trip", "trips"), "stop": ("stop", "stops"), "minute": ("minute", "minutes"),
      "week": ("week", "weeks"), "point": ("point", "points")}


def ar_num(n) -> str:
    if isinstance(n, float) and n.is_integer():
        n = int(n)
    return str(n).translate(_AR_DIGITS)


def ar_count(n: int, noun: str) -> str:
    one, two, many, fem = NOUNS[noun]
    n = int(n)
    if n == 1:
        return f"{one} {'واحدة' if fem else 'واحد'}"
    if n == 2:
        return two
    if 3 <= n <= 10:
        return f"{ar_num(n)} {many}"
    return f"{ar_num(n)} {one}"


def en_count(n: int, noun: str) -> str:
    one, many = EN[noun]
    return f"{n} {one if int(n) == 1 else many}"


def _both(ar: str, en: str) -> dict:
    return {"ar": ar, "en": en}


# ── per-person facts summary ────────────────────────────────────────────────

def summarize(records: list, end: datetime) -> dict:
    """Counts of what happened in the window, for the sentences."""
    week_from = end - timedelta(days=7)
    s: dict = {"trips": 0, "speeding": 0, "speeding_week": 0, "max_kmh": 0, "limit": None, "severe": 0,
               "late": 0, "late_min": [], "early_start": 0, "on_time": 0, "start_measured": 0,
               "slow": 0, "jam_ok": 0, "running_measured": 0, "left_early": 0,
               "skipped": 0, "passed": 0, "stop_names": {}, "all_served": 0, "stops_measured": 0,
               "off_route": 0, "wrong_way": 0, "route_measured": 0,
               "ended_early": 0, "not_ended": 0, "phone_died": 0, "auto_ended": 0, "not_ready": 0, "warnings": 0,
               "moved": 0, "missed": 0, "discipline_measured": 0,
               "tracking_off": 0, "power_saving": 0, "unstable": 0, "mock": 0, "tracking_measured": 0}
    for r in records:
        s["trips"] += 1
        if r.get("missed"):
            s["missed"] += 1
            continue
        t = r.get("started_at")
        this_week = bool(t and datetime.fromisoformat(str(t).replace("Z", "+00:00")) >= week_from)
        for c in ("start", "running", "stops", "route", "discipline", "tracking"):
            if c in (r.get("criteria") or {}):
                s[f"{c}_measured"] = s.get(f"{c}_measured", 0) + 1
        for f in r.get("facts") or []:
            code = f["code"]
            if code == "speeding":
                s["speeding"] += 1
                s["speeding_week"] += this_week
                s["max_kmh"] = max(s["max_kmh"], f.get("max_kmh") or 0)
                s["limit"] = f.get("limit")
                s["severe"] += f.get("severity") == "severe"
            elif code == "no_speeding":
                s["limit"] = s["limit"] or f.get("limit")
            elif code == "late_start":
                s["late"] += 1
                s["late_min"].append(f.get("minutes") or 0)
            elif code == "early_start":
                s["early_start"] += 1
            elif code == "on_time_start":
                s["on_time"] += 1
            elif code == "slow_running":
                s["slow"] += 1
            elif code == "on_time_despite_traffic":
                s["jam_ok"] += 1
            elif code == "left_stop_early":
                s["left_early"] += 1
            elif code in ("stop_skipped", "stop_passed"):
                s["skipped" if code == "stop_skipped" else "passed"] += 1
                s["stop_names"][f.get("stop")] = s["stop_names"].get(f.get("stop"), 0) + 1
            elif code == "all_stops_served":
                s["all_served"] += 1
            elif code in ("off_route", "wrong_way"):
                s[code] += 1
            elif code in ("ended_early", "not_ended", "phone_died", "auto_ended"):
                s[code] += 1
            elif code == "started_not_ready":
                s["not_ready"] += 1
            elif code == "started_with_warnings":
                s["warnings"] += 1
            elif code == "moved_without_start":
                s["moved"] += 1
            elif code == "tracking_off":
                s["tracking_off"] += 1
            elif code == "power_saving":
                s["power_saving"] += 1
            elif code == "tracking_unstable":
                s["unstable"] += 1
            elif code == "mock_location":
                s["mock"] += 1
    return s


def _stop_list(names: dict, ar: bool) -> str:
    top = sorted(names.items(), key=lambda kv: -kv[1])[:2]
    sep = "، " if ar else ", "
    return sep.join(f"⁨{n}⁩" for n, _ in top if n)


def negative(crit: str, s: dict, weeks: int) -> Optional[dict]:
    """The sentence for a criterion that pulls the score down."""
    win_ar = f"خلال آخر {ar_count(weeks, 'week')}"
    win_en = f"in the last {en_count(weeks, 'week')}"
    if crit == "speeding" and s["speeding"]:
        n = s["speeding_week"] or s["speeding"]
        when_ar, when_en = ("خلال آخر ٧ أيام", "in the last 7 days") if s["speeding_week"] else (win_ar, win_en)
        return _both(f"تجاوز السرعة المسموح بها {ar_count(n, 'time')} {when_ar} (أعلى سرعة {ar_num(s['max_kmh'])} كم/س)",
                     f"Exceeded the speed limit {en_count(n, 'time')} {when_en} (top speed {s['max_kmh']} km/h)")
    if crit == "start" and (s["late"] or s["early_start"]):
        if s["late"] >= s["early_start"]:
            avg = round(sum(s["late_min"]) / len(s["late_min"])) if s["late_min"] else 0
            return _both(f"بدء متأخر في {ar_count(s['late'], 'trip')} (متوسط التأخير {ar_count(avg, 'minute')})",
                         f"Late start on {en_count(s['late'], 'trip')} (average delay {en_count(avg, 'minute')})")
        return _both(f"مغادرة المحطة الأولى قبل الموعد في {ar_count(s['early_start'], 'trip')}",
                     f"Left the first stop before the scheduled time on {en_count(s['early_start'], 'trip')}")
    if crit == "running" and s["slow"]:
        return _both(f"وقت أطول من المعتاد بين المحطات في {ar_count(s['slow'], 'trip')}، دون زحام يفسّر ذلك",
                     f"Took longer than usual between stops on {en_count(s['slow'], 'trip')}, with no traffic to explain it")
    if crit == "early_departure" and s["left_early"]:
        return _both(f"مغادرة {ar_count(s['left_early'], 'stop')} قبل موعدها",
                     f"Left {en_count(s['left_early'], 'stop')} before the scheduled time")
    if crit == "stops" and (s["skipped"] or s["passed"]):
        n = s["skipped"] + s["passed"]
        names = _stop_list(s["stop_names"], True)
        names_en = _stop_list(s["stop_names"], False)
        return _both(f"عدم التوقف عند {ar_count(n, 'stop')} {win_ar}" + (f" (منها {names})" if names else ""),
                     f"Did not stop at {en_count(n, 'stop')} {win_en}" + (f" (including {names_en})" if names_en else ""))
    if crit == "route" and (s["off_route"] or s["wrong_way"]):
        if s["off_route"] >= s["wrong_way"]:
            return _both(f"الخروج عن المسار {ar_count(s['off_route'], 'time')} {win_ar}",
                         f"Left the route {en_count(s['off_route'], 'time')} {win_en}")
        return _both(f"السير عكس اتجاه المسار {ar_count(s['wrong_way'], 'time')}",
                     f"Drove against the route direction {en_count(s['wrong_way'], 'time')}")
    if crit == "discipline":
        opts = [
            (s["missed"] * 100, f"عدم بدء {ar_count(s['missed'], 'trip')} مجدولة في التطبيق",
             f"{en_count(s['missed'], 'trip').capitalize()} scheduled but never started in the app"),
            (s["ended_early"] * 60, f"إنهاء {ar_count(s['ended_early'], 'trip')} قبل الوصول إلى آخر محطة",
             f"Ended {en_count(s['ended_early'], 'trip')} before reaching the last stop"),
            (s["not_ended"] * 40, f"ترك {ar_count(s['not_ended'], 'trip')} دون إنهاء حتى أغلقها النظام",
             f"Left {en_count(s['not_ended'], 'trip')} open until the system closed them"),
            (s["moved"] * 30, f"تحريك الحافلة دون بدء الرحلة {ar_count(s['moved'], 'time')}",
             f"Moved the bus without starting the trip {en_count(s['moved'], 'time')}"),
            (s["not_ready"] * 30, f"بدء {ar_count(s['not_ready'], 'trip')} رغم عدم جاهزية الهاتف",
             f"Started {en_count(s['not_ready'], 'trip')} although the phone was not ready"),
            (s["phone_died"] * 20, f"نفاد بطارية الهاتف أثناء {ar_count(s['phone_died'], 'trip')}",
             f"The phone battery ran out during {en_count(s['phone_died'], 'trip')}"),
            (s["warnings"] * 10, f"بدء {ar_count(s['warnings'], 'trip')} مع تنبيهات جاهزية لم تُعالج",
             f"Started {en_count(s['warnings'], 'trip')} with readiness warnings left"),
            (s["auto_ended"] * 5, f"إنهاء {ar_count(s['auto_ended'], 'trip')} تلقائيًا بدلًا من إنهائها يدويًا",
             f"{en_count(s['auto_ended'], 'trip').capitalize()} ended automatically instead of by hand"),
        ]
        best = max(opts, key=lambda o: o[0])
        if best[0] > 0:
            return _both(best[1], best[2])
        return None
    if crit == "tracking":
        if s["mock"]:
            return _both(f"استخدام موقع وهمي في {ar_count(s['mock'], 'trip')}",
                         f"A mock location was used on {en_count(s['mock'], 'trip')}")
        if s["tracking_off"]:
            return _both(f"إيقاف الموقع أو إغلاق التطبيق أثناء {ar_count(s['tracking_off'], 'trip')}",
                         f"Location turned off or the app closed during {en_count(s['tracking_off'], 'trip')}")
        if s["power_saving"]:
            return _both(f"تشغيل وضع توفير الطاقة أثناء {ar_count(s['power_saving'], 'trip')}",
                         f"Power saving turned on during {en_count(s['power_saving'], 'trip')}")
        if s["unstable"]:
            return _both("انقطاع تتبع الهاتف أكثر من المعتاد في المؤسسة",
                         "Phone tracking dropped more often than is usual in the organisation")
        return None
    if crit == "consistency":
        return _both("أداء متفاوت من رحلة لأخرى", "Performance varies from trip to trip")
    return None


def positive(crit: str, s: dict) -> Optional[dict]:
    if crit == "speeding" and not s["speeding"] and s["limit"]:
        return _both(f"الالتزام بالسرعة المسموح بها ({ar_num(s['limit'])} كم/س) في جميع الرحلات",
                     f"Kept within the speed limit ({s['limit']} km/h) on every trip")
    if crit == "running" and s["jam_ok"]:
        return _both("التزام ممتاز بالمواعيد رغم الزحام", "Excellent punctuality despite heavy traffic")
    if crit == "running" and not s["slow"]:
        return _both("زمن القيادة بين المحطات ضمن المعتاد", "Driving time between stops within the usual range")
    if crit == "start" and s["on_time"] and not s["late"]:
        return _both(f"بدء الرحلات في موعدها ({ar_count(s['on_time'], 'trip')})",
                     f"Started on time ({en_count(s['on_time'], 'trip')})")
    if crit == "start" and s["on_time"]:
        return _both("بدء معظم الرحلات في موعدها", "Started most trips on time")
    if crit == "early_departure" and not s["left_early"]:
        return _both("عدم مغادرة أي محطة قبل موعدها", "Never left a stop before its scheduled time")
    if crit == "stops" and s["all_served"]:
        return _both(f"خدمة جميع المحطات في {ar_count(s['all_served'], 'trip')}",
                     f"Served every stop on {en_count(s['all_served'], 'trip')}")
    if crit == "route" and not (s["off_route"] or s["wrong_way"]):
        return _both("الالتزام بالمسار المحدد في جميع الرحلات", "Stayed on the planned route on every trip")
    if crit == "discipline":
        return _both("بدء الرحلات وإنهاؤها بانتظام", "Starts and ends trips properly")
    if crit == "tracking":
        return _both("تتبع مستقر للهاتف طوال الرحلات", "Stable phone tracking throughout the trips")
    if crit == "consistency":
        return _both("أداء ثابت من رحلة لأخرى", "Consistent performance from trip to trip")
    return None


TIPS = {
    "speeding": lambda s: _both(f"يُرجى الحفاظ على سرعة لا تتجاوز {ar_num(s.get('limit') or 80)} كم/س طوال الرحلة.",
                                f"Please keep your speed at or below {s.get('limit') or 80} km/h for the whole trip."),
    "start": lambda s: _both("يُرجى التحرك مبكرًا بما يكفي لمغادرة المحطة الأولى في الموعد المحدد.",
                             "Please set off early enough to leave the first stop at the scheduled time."),
    "running": lambda s: _both("يُرجى الالتزام بالطريق المعتاد وتجنب التوقفات غير الضرورية بين المحطات.",
                               "Please keep to the usual road and avoid unnecessary stops between stops."),
    "early_departure": lambda s: _both("يُرجى الانتظار حتى الموعد المحدد قبل مغادرة كل محطة.",
                                       "Please wait until the scheduled time before leaving each stop."),
    "stops": lambda s: _both("يُرجى التوقف عند كل محطة على المسار.", "Please stop at every stop on the route."),
    "route": lambda s: _both("يُرجى الالتزام بالمسار المحدد وإبلاغ الإدارة عند الحاجة إلى تحويلة.",
                             "Please keep to the planned route and inform the office when a diversion is needed."),
    "tracking": lambda s: _both("يُرجى إبقاء الموقع مفعّلًا والتطبيق يعمل طوال الرحلة.",
                                "Please keep location on and the app running for the whole trip."),
    "consistency": lambda s: _both("يُرجى الحفاظ على المستوى نفسه في كل رحلة.", "Please keep the same standard on every trip."),
}


def discipline_tip(s: dict) -> dict:
    if s["missed"]:
        return _both("يُرجى بدء كل رحلة مجدولة من التطبيق.", "Please start every scheduled trip in the app.")
    if s["ended_early"]:
        return _both("يُرجى إنهاء الرحلة بعد الوصول إلى آخر محطة فقط.", "Please end the trip only after reaching the last stop.")
    if s["not_ended"]:
        return _both("يُرجى الضغط على «إنهاء الرحلة» عند الوصول إلى آخر محطة.", "Please press End trip when you reach the last stop.")
    if s["not_ready"] or s["warnings"]:
        return _both("يُرجى إكمال فحص جاهزية الهاتف قبل بدء الرحلة.", "Please complete the phone readiness check before starting.")
    if s["moved"]:
        return _both("يُرجى بدء الرحلة في التطبيق قبل تحريك الحافلة.", "Please start the trip in the app before moving the bus.")
    if s["phone_died"]:
        return _both("يُرجى شحن الهاتف قبل الرحلة.", "Please charge the phone before the trip.")
    return _both("يُرجى إنهاء الرحلة يدويًا عند آخر محطة بعد التأكد من نزول جميع الركاب.",
                 "Please end the trip yourself at the last stop once every passenger is off.")


def factors(crits: dict, s: dict, weeks: int, prior: float) -> dict:
    """Top positive / negative factors with their sentences, by impact."""
    pos, neg = [], []
    for c, v in crits.items():
        if v.get("score") is None:
            continue
        imp = v.get("impact") or 0.0
        if imp <= -0.4 or (v.get("raw") is not None and v["raw"] < prior - 5 and imp < 0):
            t = negative(c, s, weeks)
            if t:
                neg.append({"crit": c, "impact": imp, **t})
        elif imp >= 0.3 or (v.get("raw") is not None and v["raw"] >= 97):
            t = positive(c, s)
            if t:
                pos.append({"crit": c, "impact": imp, **t})
    neg.sort(key=lambda x: x["impact"])
    pos.sort(key=lambda x: -x["impact"])
    return {"positive": pos[:3], "negative": neg[:3]}


def tips(neg: list, s: dict) -> list:
    out = []
    for n in neg[:3]:
        c = n["crit"]
        out.append(discipline_tip(s) if c == "discipline" else TIPS[c](s))
    return out


def headline(status: str, stars: Optional[float], fac: dict, trips: int, min_trips: int, cap: Optional[dict]) -> dict:
    if status != "rated":
        return _both(f"قيد التقييم: {ar_num(min(trips, min_trips))} من {ar_count(min_trips, 'trip')}",
                     f"Under evaluation: {min(trips, min_trips)} of {en_count(min_trips, 'trip')}")
    if cap:
        neg = next((n for n in fac["negative"] if n["crit"] == "speeding"), None)
        if neg:
            return {"ar": neg["ar"], "en": neg["en"]}
    if fac["negative"] and (fac["negative"][0]["impact"] <= -1.5 or (stars or 0) < 4.5 or not fac["positive"]):
        return {"ar": fac["negative"][0]["ar"], "en": fac["negative"][0]["en"]}
    if fac["positive"]:
        return {"ar": fac["positive"][0]["ar"], "en": fac["positive"][0]["en"]}
    return _both("أداء جيد دون ملاحظات", "Good performance with no remarks")


# ── trip-level decisions (Trip debug, dispute view) ─────────────────────────

CRIT_NAMES = {
    "start": ("بدء الرحلة في الموعد", "Starting on time"),
    "running": ("زمن القيادة بين المحطات", "Driving time between stops"),
    "early_departure": ("عدم مغادرة المحطات مبكرًا", "Not leaving stops early"),
    "stops": ("خدمة المحطات", "Stop service"),
    "speeding": ("الالتزام بالسرعة", "Speed"),
    "route": ("الالتزام بالمسار", "Route adherence"),
    "discipline": ("انضباط الرحلة", "Trip discipline"),
    "tracking": ("موثوقية الهاتف والتتبع", "Phone and tracking reliability"),
    "consistency": ("ثبات الأداء", "Consistency"),
}

EXCLUDED = {
    "admin_excluded": ("استبعدها المسؤول من التقييم", "Excluded from the evaluation by an admin"),
    "marked_test": ("رحلة تجريبية", "Marked as a test trip"),
    "qa_account": ("حساب أو مسار اختبار", "Test account or route"),
    "not_completed": ("لم تكتمل الرحلة", "The trip did not finish"),
    "emulator_location": ("مواقع من محاكي", "Positions from an emulator"),
    "constant_speed": ("سرعة ثابتة بشكل غير طبيعي (محاكاة)", "Unnaturally constant speed (simulated)"),
    "constant_accuracy": ("دقة موقع متطابقة (محاكاة)", "Identical GPS accuracy (simulated)"),
}

WHY_LOSS = {
    "known_build": ("خلل معروف في إصدار قديم من التطبيق", "a known fault of an old app version"),
    "before_tracking_fixes": ("قبل إصلاحات التتبع في ٢٩ نوفمبر ٢٠٢٦", "before the tracking fixes of 29 November 2026"),
    "watchdog_restart": ("أعاد النظام تشغيل خدمة التتبع", "the system restarted the tracking service"),
    "gps_restart": ("أعاد التطبيق تشغيل الموقع", "the app restarted the location stream"),
    "server_error": ("خطأ في الخادم", "a server error"),
    "server_outage": ("انقطاع في الخادم أثّر على جميع الحافلات", "a server outage that affected every bus"),
    "dead_zone": ("منطقة ضعيفة التغطية (انقطع فيها الاتصال لدى سائقين آخرين)", "a coverage dead zone (other drivers lost it there too)"),
    "same_place": ("المكان نفسه في عدة رحلات (مشكلة تغطية في المكان)", "the same place on several trips (a coverage problem there)"),
    "network_only": ("الهاتف ظل يسجّل، والشبكة فقط انقطعت", "the phone kept recording; only the network was down"),
    "closed_by_phone": ("أغلق الهاتف التطبيق (إدارة البطارية أو الذاكرة)", "the phone closed the app (battery or memory manager)"),
    "app_crash": ("توقف التطبيق بخطأ", "the app crashed"),
    "app_update": ("تحديث التطبيق", "an app update"),
    "phone_restarted": ("أُعيد تشغيل الهاتف", "the phone restarted"),
    "app_stopped": ("توقف التطبيق", "the app stopped"),
}


def _t(at: Optional[str]) -> str:
    if not at:
        return ""
    try:
        from driver_scoring import LOCAL_TZ
        d = datetime.fromisoformat(str(at).replace("Z", "+00:00")).astimezone(LOCAL_TZ)
        return d.strftime("%H:%M")
    except Exception:
        return ""


def fact_text(f: dict) -> dict:
    c = f["code"]
    if c == "speeding":
        return _both(f"تجاوز السرعة: {ar_num(f['max_kmh'])} كم/س لمدة {ar_num(f['s'])} ثانية (الحد {ar_num(f['limit'])} كم/س) الساعة {ar_num(_t(f.get('at')))}",
                     f"Speeding: {f['max_kmh']} km/h for {f['s']} s (limit {f['limit']} km/h) at {_t(f.get('at'))}")
    if c == "no_speeding":
        return _both("لا تجاوز للسرعة", "No speeding")
    if c == "late_start":
        return _both(f"بدء متأخر {ar_count(f['minutes'], 'minute')}", f"Late start by {en_count(f['minutes'], 'minute')}")
    if c == "early_start":
        return _both(f"مغادرة المحطة الأولى قبل الموعد بـ{ar_count(f['minutes'], 'minute')}",
                     f"Left the first stop {en_count(f['minutes'], 'minute')} early")
    if c == "on_time_start":
        return _both("بدء في الموعد", "Started on time")
    if c == "slow_running":
        return _both(f"وقت إضافي غير مبرَّر بين المحطات: {ar_count(int(f['minutes']), 'minute')}",
                     f"Unexplained extra time between stops: {en_count(int(f['minutes']), 'minute')}")
    if c == "on_time_despite_traffic":
        return _both("ضمن المعتاد رغم الزحام", "Within the usual time despite traffic")
    if c == "left_stop_early":
        return _both(f"مغادرة ⁨{f['stop']}⁩ قبل موعدها بـ{ar_count(f['minutes'], 'minute')}",
                     f"Left ⁨{f['stop']}⁩ {en_count(f['minutes'], 'minute')} early")
    if c == "stop_skipped":
        return _both(f"لم تصل الحافلة إلى ⁨{f['stop']}⁩", f"Did not reach ⁨{f['stop']}⁩")
    if c == "stop_passed":
        return _both(f"مرّت الحافلة بـ⁨{f['stop']}⁩ دون توقف", f"Drove past ⁨{f['stop']}⁩ without stopping")
    if c == "all_stops_served":
        return _both("خدمة جميع المحطات", "Every stop served")
    if c == "off_route":
        return _both(f"خروج عن المسار الساعة {ar_num(_t(f.get('at')))}", f"Left the route at {_t(f.get('at'))}")
    if c == "wrong_way":
        return _both(f"سير عكس اتجاه المسار الساعة {ar_num(_t(f.get('at')))}", f"Drove against the route direction at {_t(f.get('at'))}")
    if c == "ended_early":
        return _both(f"إنهاء الرحلة قبل {ar_count(f.get('stops') or 0, 'stop')} متبقية", f"Ended with {en_count(f.get('stops') or 0, 'stop')} still ahead")
    if c == "not_ended":
        return _both("لم تُنهَ الرحلة وأغلقها النظام", "Not ended; the system closed it")
    if c == "phone_died":
        return _both("نفدت بطارية الهاتف", "The phone battery ran out")
    if c == "auto_ended":
        return _both("أُنهيت الرحلة تلقائيًا", "Ended automatically")
    if c == "started_not_ready":
        return _both("بدء الرحلة رغم عدم جاهزية الهاتف", "Started although the phone was not ready")
    if c == "started_with_warnings":
        return _both("بدء الرحلة مع تنبيهات جاهزية", "Started with readiness warnings")
    if c == "moved_without_start":
        return _both("تحركت الحافلة قبل بدء الرحلة", "The bus moved before the trip was started")
    if c == "proper_trip":
        return _both("بدء الرحلة وإنهاؤها بشكل سليم", "Started and ended properly")
    if c == "tracking_off":
        why = {"location_off": ("إيقاف الموقع (حسب حالة الهاتف)", "location turned off (the phone's own report)"),
               "permission_removed": ("إلغاء إذن الموقع", "location access removed"),
               "airplane": ("تشغيل وضع الطيران", "airplane mode on"),
               "app_closed": ("إغلاق التطبيق", "app closed"),
               "app_closed_by_driver": ("إغلاق التطبيق من قائمة التطبيقات", "app closed from the recent apps")}.get(f.get("why"), ("إيقاف التتبع", "tracking stopped"))
        rep = (" (تكرر في الرحلة)", " (repeated in the trip)") if f.get("repeated") else ("", "")
        return _both(f"{why[0]} لمدة {ar_num(f['minutes'])} دقيقة{rep[0]}", f"{why[1].capitalize()} for {f['minutes']} min{rep[1]}")
    if c == "power_saving":
        return _both("تشغيل وضع توفير الطاقة أثناء الرحلة", "Power saving turned on during the trip")
    if c == "tracking_unstable":
        return _both(f"انقطاع غير مبرَّر للتتبع {ar_num(f['pct'])}٪ من الرحلة (المعتاد {ar_num(f['typical'])}٪)",
                     f"Unexplained tracking loss {f['pct']}% of the trip (usual {f['typical']}%)")
    if c == "tracking_stable":
        return _both("تتبع مستقر", "Stable tracking")
    if c == "mock_location":
        return _both("استُخدم موقع وهمي", "A mock location was used")
    if c == "missed_trip":
        return _both("رحلة مجدولة لم تبدأ", "Scheduled trip never started")
    return _both(c, c)


def decision_text(d: dict) -> dict:
    c = d["code"]
    if c == "excluded_by_admin":
        return _both(f"مستبعدة من التقييم بقرار المسؤول: {d.get('reason') or ''}", f"Excluded by an admin: {d.get('reason') or ''}")
    if c == "excluded_trip":
        rs = [EXCLUDED.get(r, (r, r)) for r in d.get("reasons") or []]
        return _both("لا تدخل في التقييم: " + "، ".join(r[0] for r in rs), "Not part of the evaluation: " + ", ".join(r[1] for r in rs))
    if c == "gps_criteria_not_used":
        why = {"mock": ("موقع وهمي", "mock location"), "poor_gps": ("بيانات الموقع ضعيفة", "poor GPS data"),
               "far_from_route": ("المواقع بعيدة عن المسار", "positions far from the route"),
               "few_fixes": ("عدد قراءات الموقع قليل", "too few positions")}.get(d.get("why"), ("", ""))
        return _both(f"لم تُستخدم معايير الموقع (المحطات والسرعة والمسار وزمن القيادة): {why[0]}",
                     f"Location-based criteria (stops, speed, route, driving time) not used: {why[1]}")
    if c == "start_far_from_schedule":
        return _both("وقت البدء بعيد عن الموعد بأكثر من ٣ ساعات: لم يُقيَّم", "Start more than 3 hours from the schedule: not judged")
    if c == "start_delay_inherited":
        return _both(f"عُذر في {ar_count(d['minutes'], 'minute')} من التأخير: انتهت الرحلة السابقة متأخرة",
                     f"{en_count(d['minutes'], 'minute').capitalize()} of the delay excused: the previous trip ended late")
    if c == "start_not_measured":
        return _both("لم يُقيَّم وقت البدء: لا يوجد موعد محدد" if d.get("why") == "no_schedule" else "لم يُقيَّم وقت البدء",
                     "Start time not judged: no scheduled time" if d.get("why") == "no_schedule" else "Start time not judged")
    if c == "traffic_conditions":
        f = d.get("factor") or 1
        if f >= 1:
            return _both(f"زحام في ذلك الوقت: احتاج السائقون الآخرون {ar_num(round((f - 1) * 100))}٪ وقتًا إضافيًا، فرُفع الوقت المتوقع بالقدر نفسه",
                         f"Traffic at that time: other drivers needed {round((f - 1) * 100)}% more time, so the expectation was raised the same")
        return _both(f"طريق أسرع من المعتاد في ذلك الوقت ({ar_num(round((1 - f) * 100))}٪)", f"Roads faster than usual at that time ({round((1 - f) * 100)}%)")
    if c == "running_not_measured":
        return _both("لم يُقيَّم زمن القيادة: لم يَقُد سائق آخر هذا المسار بعد (لا يُقارَن السائق بنفسه)",
                     "Driving time not judged: no other driver has driven this route yet (a driver is never compared with himself)")
    if c == "timetable_not_applicable":
        return _both("جدول المحطات لا يناسب وقت هذه الرحلة: لم يُستخدم", "The stop timetable does not match this trip's time: not used")
    if c == "stop_unverifiable":
        if d.get("started_past"):
            return _both(f"بدأ التتبع بعد ⁨{d['stop']}⁩: لا يُحتسب", f"Tracking started after ⁨{d['stop']}⁩: not counted")
        return _both(f"لا توجد مواقع حول ⁨{d['stop']}⁩: لا يُحتسب", f"No positions around ⁨{d['stop']}⁩: not counted")
    if c == "route_not_measured":
        return _both("لم يُقيَّم الالتزام بالمسار: لا يوجد خط مسار", "Route adherence not judged: the route has no line")
    if c == "detour_excused":
        return _both(f"خروج عن المسار معذور الساعة {ar_num(_t(d.get('at')))}: خرج سائق آخر في المكان نفسه في اليوم نفسه (تحويلة)",
                     f"Route deviation at {_t(d.get('at'))} excused: another driver deviated at the same place that day (diversion)")
    if c == "loss_excused":
        w = WHY_LOSS.get(d.get("why"), ("", ""))
        kind = ("انقطاع الموقع", "No position") if d.get("kind") == "no_fix" else ("تأخر إرسال المواقع", "Positions sent late")
        return _both(f"{kind[0]} {ar_num(d['minutes'])} دقيقة الساعة {ar_num(_t(d.get('at')))}: لا يُحتسب ({w[0]})",
                     f"{kind[1]} for {d['minutes']} min at {_t(d.get('at'))}: not counted ({w[1]})")
    if c == "short_gap_not_counted":
        return _both(f"انقطاع قصير للموقع {ar_num(d['minutes'])} دقيقة الساعة {ar_num(_t(d.get('at')))}: لا يُخصم (مرة واحدة وأقل من دقيقتين)",
                     f"Short location gap of {d['minutes']} min at {_t(d.get('at'))}: not deducted (once, under 2 minutes)")
    if c == "not_judged_low_coverage":
        crit = {"stops": ("المحطات", "stops"), "speeding": ("السرعة", "speed"), "route": ("المسار", "route"),
                "running": ("زمن القيادة", "driving time"), "early_departure": ("المغادرة المبكرة", "early departure")}.get(d.get("crit"), ("", ""))
        return _both(f"لم يُقيَّم معيار {crit[0]}: بيانات الموقع تغطي {ar_num(d.get('pct'))}٪ فقط من الرحلة",
                     f"{crit[1].capitalize()} not judged: location data covers only {d.get('pct')}% of the trip")
    if c == "weighted_by_coverage":
        return _both(f"معايير الموقع وُزنت بتغطية البيانات: {ar_num(d.get('pct'))}٪ من وقت الرحلة",
                     f"Location-based criteria weighted by data coverage: {d.get('pct')}% of the trip's time")
    if c == "loss_unexplained":
        kind = ("انقطاع الموقع", "No position") if d.get("kind") == "no_fix" else ("تأخر إرسال المواقع", "Positions sent late")
        return _both(f"{kind[0]} {ar_num(d['minutes'])} دقيقة الساعة {ar_num(_t(d.get('at')))}: دون سبب معروف (يُقارَن بالمعتاد في المؤسسة)",
                     f"{kind[1]} for {d['minutes']} min at {_t(d.get('at'))}: no known cause (compared with what is usual in the organisation)")
    return _both(c, c)
