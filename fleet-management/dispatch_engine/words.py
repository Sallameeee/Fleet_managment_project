"""The sentences, in simple Arabic and in English, always with real figures."""

from __future__ import annotations

_AR = str.maketrans("0123456789.", "٠١٢٣٤٥٦٧٨٩٫")


def ar_num(x) -> str:
    return f"{x}".translate(_AR)


def clock(m: float) -> tuple:
    h, mi = divmod(int(round(m)) % 1440, 60)
    t = f"{h % 12 or 12}:{mi:02d}"
    return ar_num(t) + (" ص" if h < 12 else " م"), t + (" am" if h < 12 else " pm")


def minutes(n: float) -> tuple:
    n = max(1, int(round(n)))
    ar = "دقيقة واحدة" if n == 1 else "دقيقتين" if n == 2 else f"{ar_num(n)} دقائق" if n % 100 in range(3, 11) else f"{ar_num(n)} دقيقة"
    return ar, "1 minute" if n == 1 else f"{n} minutes"


def km(x: float) -> tuple:
    v = f"{x:.0f}" if x >= 1 else f"{x:.1f}"
    return ar_num(v) + " كم", v + " km"


def hours(m: float) -> tuple:
    v = f"{m / 60:.1f}".removesuffix(".0")
    return ar_num(v) + " ساعة", v + " hours"


def away(m: float) -> tuple:
    if m < 1:
        return "وهذه تبدأ من المكان نفسه", "and this one starts at the same place"
    ar, en = minutes(m)
    return f"والطريق إلى هذه {ar}", f"and this one is {en} away"


def of_his_trips(n: int) -> tuple:
    return "إحدى رحلاته" if n == 1 else "اثنتين من رحلاته" if n == 2 else f"{ar_num(n)} من رحلاته", "one trip" if n == 1 else f"{n} trips"


def pair(ar: str, en: str, **kw) -> dict:
    """Fill both sentences. A value that is a tuple gives (Arabic, English)."""
    return {"ar": ar.format(**{k: v[0] if isinstance(v, tuple) else ar_num(v) if isinstance(v, (int, float)) else v for k, v in kw.items()}),
            "en": en.format(**{k: v[1] if isinstance(v, tuple) else v for k, v in kw.items()})}


def times(n: int) -> tuple:
    return ("مرة واحدة" if n == 1 else "مرتين" if n == 2 else f"{ar_num(n)} مرات" if n % 100 in range(3, 11) else f"{ar_num(n)} مرة",
            "once" if n == 1 else "twice" if n == 2 else f"{n} times")


# why a driver cannot take a trip
CANNOT = {
    "absent": ("غائب", "is absent"),
    "away": ("غير متاح في هذا الوقت", "is away at that time"),
    "no_bus": ("ليس معه باص", "has no bus"),
    "bus_out": ("باصه خارج الخدمة في هذا الوقت", "has a bus that is out of service then"),
    "no_hours": ("لا يعمل في هذا اليوم", "does not work this day"),
    "only_given": ("ساعات عمله غير مكتوبة", "has no working hours written"),
    "needs_bus": ("معه سيارة، وفي الرحلة {riders} ركاب", "has a car, and this trip has {riders} riders"),
    "seats": ("في باصه {seats} مقاعد، وفي الرحلة {riders} ركاب", "has {seats} seats, and this trip has {riders} riders"),
    "before_hours": ("يبدأ عمله من وردية {t}", "starts with the {t} shift"),
    "after_hours": ("ينتهي عمله مع وردية {t}", "ends with the {t} shift"),
    "locked": ("الرحلة مثبتة لسائق آخر", "cannot take a trip that is locked to another driver"),
    "not_his_area": ("مكتوب في صفحته أنه لا يذهب إلى هذه المنطقة", "does not go to this area, as written on the driver's page"),
    "same_hour_in": ("معه مجموعة أخرى في حضور {t}", "already has another group of the {t} arrivals"),
    "same_hour_out": ("معه مجموعة أخرى في انصراف {t}", "already has another group of the {t} departures"),
    "busy": ("معه رحلة أخرى من {a} إلى {b}", "has another trip from {a} to {b}"),
    "late": ("يصل متأخرًا {late}: ينهي رحلته السابقة {end}، {go}", "would be {late} late: the previous trip ends at {end}, {go}"),
    "next_late": ("يتأخر {late} عن رحلته التالية ({t})", "would be {late} late for the next trip ({t})"),
    "not_free_yet": ("لا يصل إليها قبل {t}", "cannot be there before {t}"),
    "too_long": ("يصبح يومه {len}، والحد {limit}", "would have a day of {len}, and the limit is {limit}"),
    "short_rest": ("تصبح راحته أقل من {rest}", "would rest less than {rest}"),
    "bus_shared": ("الباص مع زميله في هذا الوقت", "shares the bus, and a colleague has it then"),
    "too_soon": ("لا يكفي الوقت لإبلاغه والوصول", "cannot be told and get there in time"),
    "costly": ("يستطيع، لكن مع {km} فارغة ويوم طوله {len}", "could, but with {km} empty and a day of {len}"),
}


def cannot(code: str, **facts) -> dict:
    ar, en = CANNOT[code]
    return {"code": code, **pair(ar, en, **facts)}
