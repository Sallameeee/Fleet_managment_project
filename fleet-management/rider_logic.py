"""Riders app — the RULES (pure: no database, no clock of its own).

Riders are parents (School) and students (University). The two modules share
these rules but never their defaults, wording or data.

  * settings   what an organisation lets its riders see (per module defaults)
  * prefs      what one rider chose to be told
  * eta_view   how an arrival time is said honestly (single time, range, none)
  * ride_state the ONE state of a rider's bus, so every screen and every
               notification agree
  * texts      the notifications, written in English and in Arabic
"""
from __future__ import annotations

import math
from datetime import datetime, timedelta, timezone
from typing import Optional

SCHOOL, UNIVERSITY = "school", "university"

# ── organisation settings ───────────────────────────────────────────────────
VISIBILITY = ("own", "nearby", "all")
LANGS = ("auto", "ar", "en")
STUDENT_CHOICE = ("none", "stop", "route_and_stop")
NOTIFY_KINDS = ("started", "approaching", "arrived", "late", "attendance", "cancelled", "office")
NEARBY_M = 3000.0

DEFAULTS = {
    SCHOOL: {
        "visibility": "own",
        "show_other_stops": False,        # stops are homes
        "show_supervisor_phone": True,    # school staff on the bus
        "show_driver_name": True,
        "show_driver_phone": False,
        "default_lang": "auto",
        "student_choice": "none",         # routes and stops stay with the school
        "notify": {k: True for k in NOTIFY_KINDS},
        "absences": True,                 # parents may say "won't ride"
        "absence_days_ahead": 30,
        "absence_late": True,             # accepted after the bus left, until it reaches the stop (supervisor alerted)
        "sharing": True,                  # a parent may share a child with a second parent or guardian
        "sharing_max": 3,                 # guardians per child, besides the parent
    },
    UNIVERSITY: {
        "visibility": "all",
        "show_other_stops": True,         # public pick-up points
        "show_supervisor_phone": False,   # not used in University
        "show_driver_name": True,
        "show_driver_phone": False,
        "default_lang": "auto",
        "student_choice": "stop",
        "notify": {**{k: True for k in NOTIFY_KINDS}, "attendance": False},
        "absences": True,
        "absence_days_ahead": 30,
        "absence_late": True,
        "sharing": False,                 # University: a student's own account, never shared
        "sharing_max": 0,
    },
}
_BOOL_KEYS = ("show_other_stops", "show_supervisor_phone", "show_driver_name", "show_driver_phone", "absences", "absence_late",
              "sharing")
ABSENCE_DAYS = (7, 14, 30, 60)
SHARING_MAX = (1, 2, 3, 4, 5)


def module_of(value: Optional[str]) -> str:
    return SCHOOL if value == SCHOOL else UNIVERSITY


def settings_for(saved: Optional[dict], module: str) -> dict:
    """The organisation's effective settings: its saved choices over the
    module's defaults. Unknown or invalid saved values fall back to the default."""
    module = module_of(module)
    base = DEFAULTS[module]
    out = {**base, "notify": dict(base["notify"])}
    s = saved if isinstance(saved, dict) else {}
    if s.get("visibility") in VISIBILITY:
        out["visibility"] = s["visibility"]
    if s.get("default_lang") in LANGS:
        out["default_lang"] = s["default_lang"]
    if module == UNIVERSITY and s.get("student_choice") in STUDENT_CHOICE:
        out["student_choice"] = s["student_choice"]
    for k in _BOOL_KEYS:
        if isinstance(s.get(k), bool):
            out[k] = s[k]
    n = s.get("notify") if isinstance(s.get("notify"), dict) else {}
    for k in NOTIFY_KINDS:
        if isinstance(n.get(k), bool):
            out["notify"][k] = n[k]
    if s.get("absence_days_ahead") in ABSENCE_DAYS:
        out["absence_days_ahead"] = s["absence_days_ahead"]
    if s.get("sharing_max") in SHARING_MAX:
        out["sharing_max"] = s["sharing_max"]
    if module == SCHOOL:
        out["student_choice"] = "none"
    else:
        out["show_supervisor_phone"] = False
        out["notify"]["attendance"] = False
        out["sharing"], out["sharing_max"] = False, 0
    return out


def validate_settings(body: dict, module: str) -> dict:
    """The part of [body] that may be saved for this module. Raises ValueError
    with a plain message on a bad value."""
    module = module_of(module)
    out: dict = {}
    b = body if isinstance(body, dict) else {}
    if "visibility" in b:
        if b["visibility"] not in VISIBILITY:
            raise ValueError("'visibility' must be one of: own, nearby, all.")
        out["visibility"] = b["visibility"]
    if "default_lang" in b:
        if b["default_lang"] not in LANGS:
            raise ValueError("'default_lang' must be one of: auto, ar, en.")
        out["default_lang"] = b["default_lang"]
    if "student_choice" in b and module == UNIVERSITY:
        if b["student_choice"] not in STUDENT_CHOICE:
            raise ValueError("'student_choice' must be one of: none, stop, route_and_stop.")
        out["student_choice"] = b["student_choice"]
    for k in _BOOL_KEYS:
        if k in b:
            if not isinstance(b[k], bool):
                raise ValueError(f"'{k}' must be true or false.")
            if k in ("show_supervisor_phone", "sharing") and module != SCHOOL:
                continue
            out[k] = b[k]
    if "absence_days_ahead" in b:
        if b["absence_days_ahead"] not in ABSENCE_DAYS:
            raise ValueError("'absence_days_ahead' must be one of: 7, 14, 30, 60.")
        out["absence_days_ahead"] = b["absence_days_ahead"]
    if "sharing_max" in b and module == SCHOOL:
        if b["sharing_max"] not in SHARING_MAX:
            raise ValueError("'sharing_max' must be between 1 and 5.")
        out["sharing_max"] = b["sharing_max"]
    if "notify" in b:
        if not isinstance(b["notify"], dict):
            raise ValueError("'notify' must be an object.")
        n = {}
        for k, v in b["notify"].items():
            if k not in NOTIFY_KINDS:
                continue
            if not isinstance(v, bool):
                raise ValueError(f"'notify.{k}' must be true or false.")
            if k == "attendance" and module != SCHOOL:
                continue
            n[k] = v
        out["notify"] = n
    return out


# ── a rider's own preferences ───────────────────────────────────────────────
APPROACH_MINUTES = (5, 10, 15)
APPROACH_STOPS = (1, 2, 3)
RIDER_KINDS = ("started", "approaching", "arrived", "late", "attendance")  # what a rider may switch off
PREF_DEFAULTS = {"started": True, "approaching": True, "arrived": True, "late": True, "attendance": True,
                 "approach_mode": "minutes", "approach_minutes": 10, "approach_stops": 2, "onboarded": False}


def prefs_for(saved: Optional[dict]) -> dict:
    out = dict(PREF_DEFAULTS)
    s = saved if isinstance(saved, dict) else {}
    for k in RIDER_KINDS:
        if isinstance(s.get(k), bool):
            out[k] = s[k]
    if s.get("approach_mode") in ("minutes", "stops"):
        out["approach_mode"] = s["approach_mode"]
    if s.get("approach_minutes") in APPROACH_MINUTES:
        out["approach_minutes"] = s["approach_minutes"]
    if s.get("approach_stops") in APPROACH_STOPS:
        out["approach_stops"] = s["approach_stops"]
    if isinstance(s.get("onboarded"), bool):
        out["onboarded"] = s["onboarded"]
    return out


def validate_prefs(body: dict) -> dict:
    out: dict = {}
    b = body if isinstance(body, dict) else {}
    for k in RIDER_KINDS:
        if k in b:
            if not isinstance(b[k], bool):
                raise ValueError(f"'{k}' must be true or false.")
            out[k] = b[k]
    if "approach_mode" in b:
        if b["approach_mode"] not in ("minutes", "stops"):
            raise ValueError("'approach_mode' must be 'minutes' or 'stops'.")
        out["approach_mode"] = b["approach_mode"]
    if "approach_minutes" in b:
        if b["approach_minutes"] not in APPROACH_MINUTES:
            raise ValueError("'approach_minutes' must be 5, 10 or 15.")
        out["approach_minutes"] = b["approach_minutes"]
    if "approach_stops" in b:
        if b["approach_stops"] not in APPROACH_STOPS:
            raise ValueError("'approach_stops' must be 1, 2 or 3.")
        out["approach_stops"] = b["approach_stops"]
    if "onboarded" in b:
        if not isinstance(b["onboarded"], bool):
            raise ValueError("'onboarded' must be true or false.")
        out["onboarded"] = b["onboarded"]
    return out


def wants(kind: str, org_settings: dict, prefs: dict) -> bool:
    """Is this kind of notification on for this rider? The organisation's
    switch first, then the rider's own (for the kinds a rider controls)."""
    if not (org_settings.get("notify") or {}).get(kind, True):
        return False
    if kind in RIDER_KINDS:
        return bool(prefs.get(kind, True))
    return True


def resolve_lang(chosen: Optional[str], org_default: Optional[str], phone: Optional[str]) -> str:
    """The rider's choice, else the organisation's default, else the phone
    (Arabic phone = Arabic, anything else = English)."""
    if chosen in ("ar", "en"):
        return chosen
    if org_default in ("ar", "en"):
        return org_default
    return "ar" if (phone or "").lower().startswith("ar") else "en"


# ── time helpers ────────────────────────────────────────────────────────────
def parse_dt(v) -> Optional[datetime]:
    if not v:
        return None
    if isinstance(v, datetime):
        d = v
    else:
        try:
            d = datetime.fromisoformat(str(v).replace("Z", "+00:00"))
        except ValueError:
            return None
    return d if d.tzinfo else d.replace(tzinfo=timezone.utc)


def iso(d: Optional[datetime]) -> Optional[str]:
    return d.isoformat() if d else None


# ── honest ETA ──────────────────────────────────────────────────────────────
STALE_S = 90          # the time is kept but marked "last update N min ago"
NO_SIGNAL_S = 300     # the countdown is removed; the scheduled time is shown instead
RANGE_MIN_S = 600     # ranges only for arrivals at least 10 minutes away
TRUST_FAR_S = 1800    # beyond this, lateness needs a non-approximate prediction


def eta_view(row: Optional[dict], now: datetime) -> Optional[dict]:
    """How to SAY the prediction for one stop.

    {"kind": "live" | "range", "minutes", "at", "min_lo", "min_hi", "at_lo",
     "at_hi", "approx"} — minutes are rounded UP (a bus that comes a minute
    earlier than promised is a missed bus). None when there is nothing to say."""
    if not row or row.get("eta_at") is None:
        return None
    at = parse_dt(row["eta_at"])
    if at is None:
        return None
    secs = max(0.0, (at - now).total_seconds())
    spread = float(row.get("spread_s") or 0.0)
    approx = bool(row.get("approx"))
    minutes = int(math.ceil(secs / 60.0 - 1e-9)) if secs > 0 else 0
    out = {"kind": "live", "minutes": minutes, "at": iso(at), "approx": approx,
           "min_lo": None, "min_hi": None, "at_lo": None, "at_hi": None}
    if secs >= RANGE_MIN_S and (approx or spread >= 120):
        half = max(spread, secs * 0.12 if approx else 0.0, 60.0)
        lo_s, hi_s = max(60.0, secs - half), secs + half
        lo, hi = int(math.floor(lo_s / 60.0)), int(math.ceil(hi_s / 60.0))
        if lo >= 20:  # long waits: whole fives read calmer than "47-63"
            lo, hi = (lo // 5) * 5, int(math.ceil(hi / 5.0)) * 5
        if hi - lo >= 2:
            out.update(kind="range", min_lo=lo, min_hi=hi,
                       at_lo=iso(now + timedelta(minutes=lo)), at_hi=iso(now + timedelta(minutes=hi)))
    return out


def trusted_for_lateness(row: Optional[dict], now: datetime) -> bool:
    """Lateness is announced only from a prediction worth announcing: the far,
    live-only guess is known to be pessimistic."""
    if not row or row.get("at_stop") or row.get("eta_at") is None:
        return False
    at = parse_dt(row["eta_at"])
    if at is None:
        return False
    secs = (at - now).total_seconds()
    sources = set((row.get("sources") or {}).keys())
    if sources and sources <= {"live"}:
        return False
    return (not row.get("approx")) or secs <= TRUST_FAR_S


def late_minutes(row: Optional[dict], scheduled_at, now: datetime, window_min: float) -> Optional[int]:
    """Whole minutes behind the schedule at this stop, or None when on time /
    unknown / not trustworthy."""
    sched = parse_dt(scheduled_at)
    if sched is None or not trusted_for_lateness(row, now):
        return None
    at = parse_dt(row["eta_at"])
    late = (at - sched).total_seconds() / 60.0
    return int(round(late)) if late >= max(window_min, 3.0) else None


# ── the one state of a rider's bus ──────────────────────────────────────────
STATES = ("no_route", "no_trip_today", "scheduled", "delayed_start", "on_the_way", "approaching", "arriving",
          "at_stop", "passed", "no_signal", "finished", "cancelled")
START_GRACE_S = 300


def ride_state(now: datetime, *, has_route: bool, trip: Optional[dict], sched_start, eta_row: Optional[dict],
               eta_known: bool, visit: Optional[dict], fix_age_s: Optional[float], live_state: Optional[str],
               lead_min: int, has_stop: bool) -> dict:
    """{"state", "stale"} for a rider.

    trip       today's trip on the rider's route (None before it starts)
    sched_start the planned start of the next trip (when no trip is running)
    eta_row    the prediction row for the rider's stop (None = not in the
               list of remaining stops)
    eta_known  a current prediction exists for this trip at all
    visit      the rider's stop on this trip: {"arrival_time", "departure_time", "status"}"""
    if not has_route:
        return {"state": "no_route", "stale": False}
    status = (trip or {}).get("status")
    if status == "cancelled":
        return {"state": "cancelled", "stale": False}
    if status == "completed":
        return {"state": "finished", "stale": False}
    if status != "active":
        start = parse_dt(sched_start)
        if start is None:
            return {"state": "no_trip_today", "stale": False}
        if (now - start).total_seconds() > START_GRACE_S:
            return {"state": "delayed_start", "stale": False}
        return {"state": "scheduled", "stale": False}
    # a running trip
    v = visit or {}
    left = bool(v.get("departure_time")) or v.get("status") in ("passed", "skipped")
    if has_stop and left:
        return {"state": "passed", "stale": False}
    if has_stop and eta_known and eta_row is None and not v.get("arrival_time"):
        return {"state": "passed", "stale": False}
    silent = live_state == "offline" or fix_age_s is None or fix_age_s > NO_SIGNAL_S
    if has_stop and ((eta_row or {}).get("at_stop") or (v.get("arrival_time") and not left)):
        return {"state": "at_stop", "stale": bool(silent)}
    if silent:
        return {"state": "no_signal", "stale": True}
    stale = fix_age_s > STALE_S
    if not has_stop or eta_row is None or eta_row.get("eta_at") is None:
        return {"state": "on_the_way", "stale": stale}
    at = parse_dt(eta_row["eta_at"])
    secs = max(0.0, (at - now).total_seconds()) if at else None
    if secs is None:
        return {"state": "on_the_way", "stale": stale}
    if secs <= 60:
        return {"state": "arriving", "stale": stale}
    if secs <= lead_min * 60:
        return {"state": "approaching", "stale": stale}
    return {"state": "on_the_way", "stale": stale}


# ── privacy ─────────────────────────────────────────────────────────────────
def first_name(name: Optional[str]) -> Optional[str]:
    parts = (name or "").strip().split()
    return parts[0] if parts else None


def contacts_view(settings: dict, module: str, supervisor: Optional[dict], bus_driver: Optional[dict]) -> dict:
    """Who a rider may see and call. In University the app user on the bus IS
    the driver; in School they are the supervisor and the driver is separate."""
    out = {"supervisor": None, "driver": None}
    sup, drv = supervisor or {}, bus_driver or {}
    if module_of(module) == SCHOOL:
        if sup.get("name"):
            out["supervisor"] = {"name": sup["name"], "phone": sup.get("phone") if settings.get("show_supervisor_phone") else None}
        if drv.get("name") and settings.get("show_driver_name"):
            out["driver"] = {"name": first_name(drv["name"]), "phone": drv.get("phone") if settings.get("show_driver_phone") else None}
        return out
    person = drv if drv.get("name") else sup
    if person.get("name") and settings.get("show_driver_name"):
        out["driver"] = {"name": first_name(person["name"]), "phone": person.get("phone") if settings.get("show_driver_phone") else None}
    return out


def stops_view(stops: list, my_stop_id: Optional[str], show_others: bool) -> tuple:
    """(stops the rider may see, how many are hidden). The rider's own stop and
    the two ends of the route are always shown."""
    ordered = sorted(stops, key=lambda s: (s.get("stop_order") or 0))
    out, hidden = [], 0
    for i, s in enumerate(ordered):
        mine = my_stop_id is not None and s.get("id") == my_stop_id
        end = i == 0 or i == len(ordered) - 1
        if show_others or mine or end:
            out.append({"id": s.get("id"), "name": s.get("name"), "lat": s.get("lat"), "lng": s.get("lng"),
                        "stop_order": s.get("stop_order"), "mine": mine, "end": end})
        else:
            hidden += 1
    return out, hidden


def haversine_m(lat1: float, lng1: float, lat2: float, lng2: float) -> float:
    r = 6371000.0
    p1, p2 = math.radians(lat1), math.radians(lat2)
    a = math.sin((p2 - p1) / 2) ** 2 + math.cos(p1) * math.cos(p2) * math.sin(math.radians(lng2 - lng1) / 2) ** 2
    return 2 * r * math.asin(math.sqrt(a))


def visible_buses(visibility: str, buses: list, own_route_ids: set, my_stops: list) -> list:
    """The OTHER buses a rider may see. Each bus: {"route_id", "lat", "lng", ...}.
    'nearby' is measured from the rider's stop(s), never from the phone."""
    others = [b for b in buses if b.get("route_id") not in own_route_ids and b.get("lat") is not None]
    if visibility == "all":
        return others
    if visibility == "nearby":
        pts = [(s["lat"], s["lng"]) for s in my_stops if s and s.get("lat") is not None and s.get("lng") is not None]
        return [b for b in others if any(haversine_m(b["lat"], b["lng"], la, ln) <= NEARBY_M for la, ln in pts)]
    return []


# ── words ───────────────────────────────────────────────────────────────────
_AR_DIGITS = "٠١٢٣٤٥٦٧٨٩"


def ar_num(v) -> str:
    return "".join(_AR_DIGITS[int(c)] if c.isdigit() else c for c in str(v))


def clock_en(d: datetime, tz) -> str:
    l = d.astimezone(tz)
    h = l.hour % 12 or 12
    return f"{h}:{l.minute:02d} {'AM' if l.hour < 12 else 'PM'}"


def clock_ar(d: datetime, tz) -> str:
    l = d.astimezone(tz)
    h = l.hour % 12 or 12
    return f"{ar_num(h)}:{ar_num(f'{l.minute:02d}')} {'ص' if l.hour < 12 else 'م'}"


def minutes_en(n: int) -> str:
    return "1 minute" if n == 1 else f"{n} minutes"


def minutes_ar(n: int) -> str:
    if n == 1:
        return "دقيقة واحدة"
    if n == 2:
        return "دقيقتين"
    if 3 <= n <= 10:
        return f"{ar_num(n)} دقائق"
    return f"{ar_num(n)} دقيقة"


def stops_en(n: int) -> str:
    return "1 stop" if n == 1 else f"{n} stops"


def stops_ar(n: int) -> str:
    if n == 1:
        return "محطة واحدة"
    if n == 2:
        return "محطتين"
    return f"{ar_num(n)} محطات"


def names_en(names: list) -> str:
    n = [x for x in names if x]
    if not n:
        return "Your child"
    if len(n) == 1:
        return n[0]
    return ", ".join(n[:-1]) + " and " + n[-1]


def names_ar(names: list) -> str:
    n = [x for x in names if x]
    if not n:
        return "طفلكم"
    return " و".join(n)


def _poss(en_names: str) -> str:
    return en_names + ("'" if en_names.endswith("s") else "'s")


def text(kind: str, module: str, c: dict) -> dict:
    """A notification in both languages: {"title_en", "title_ar", "body_en", "body_ar"}.

    c (all optional): names (list, School), route, stop, at (datetime), tz,
    minutes, stops, late, bus, usual_bus, message_en, message_ar, session."""
    school = module_of(module) == SCHOOL
    tz = c.get("tz") or timezone.utc
    at = c.get("at")
    t_en = clock_en(at, tz) if at else None
    t_ar = clock_ar(at, tz) if at else None
    stop = (c.get("stop") or "").strip()
    route = (c.get("route") or "").strip()
    who_en = names_en(c.get("names") or [])
    who_ar = names_ar(c.get("names") or [])
    many = len([x for x in (c.get("names") or []) if x]) > 1

    if kind == "started":
        title_en = "The bus is on its way" if school else "Your bus has set off"
        title_ar = "الحافلة في الطريق" if school else "انطلقت حافلتك"
        if school:
            body_en = f"{_poss(who_en)} bus has set off."
            body_ar = f"انطلقت حافلة {who_ar}."
        else:
            body_en = f"The {route} bus has set off." if route else "Your bus has set off."
            body_ar = f"انطلقت حافلة مسار {route}." if route else "انطلقت حافلتك."
        if stop and t_en:
            body_en += f" It is due at {stop} at {t_en}."
            body_ar += f" موعد وصولها إلى {stop}: {t_ar}."
        if c.get("bus") and c.get("usual_bus") and c["bus"] != c["usual_bus"]:
            body_en += f" Today it is bus {c['bus']}, not the usual bus {c['usual_bus']}."
            body_ar += f" حافلة اليوم رقم {ar_num(c['bus'])} بدلًا من الحافلة المعتادة رقم {ar_num(c['usual_bus'])}."
    elif kind == "approaching":
        if c.get("stops"):
            n = int(c["stops"])
            title_en = "The bus is heading to your stop next" if n == 1 else f"The bus is {stops_en(n)} away"
            title_ar = "محطتك هي المحطة التالية للحافلة" if n == 1 else f"الحافلة على بُعد {stops_ar(n)}"
        else:
            n = int(c.get("minutes") or 0)
            title_en = f"The bus is about {minutes_en(n)} away"
            title_ar = f"الحافلة على بُعد نحو {minutes_ar(n)}"
        if stop and t_en:
            body_en = (f"{_poss(who_en)} bus" if school else "It") + f" should reach {stop} at about {t_en}."
            body_ar = (f"تصل حافلة {who_ar}" if school else "تصل الحافلة") + f" إلى {stop} نحو الساعة {t_ar}."
        else:
            body_en = (f"{_poss(who_en)} bus is getting close." if school else "Your bus is getting close.")
            body_ar = (f"حافلة {who_ar} تقترب." if school else "حافلتك تقترب.")
    elif kind == "arrived":
        title_en, title_ar = "The bus is at your stop", "الحافلة عند محطتك"
        body_en = (f"{_poss(who_en)} bus" if school else "Your bus") + (f" has arrived at {stop}." if stop else " has arrived.")
        body_ar = (f"وصلت حافلة {who_ar}" if school else "وصلت حافلتك") + (f" إلى {stop}." if stop else ".")
    elif kind == "late":
        n = int(c.get("late") or 0)
        title_en = f"The bus is running about {minutes_en(n)} late"
        title_ar = f"الحافلة متأخرة نحو {minutes_ar(n)}"
        if stop and t_en:
            body_en = f"New estimated time at {stop}: {t_en}. Sorry for the wait."
            body_ar = f"الموعد المتوقع الجديد عند {stop}: {t_ar}. نعتذر عن التأخير."
        else:
            body_en, body_ar = "Sorry for the wait. You can follow the bus live in the app.", "نعتذر عن التأخير. يمكنك متابعة الحافلة مباشرة في التطبيق."
    elif kind == "boarded":
        title_en = f"{who_en} {'are' if many else 'is'} on the bus"
        title_ar = f"{who_ar} في الحافلة"
        body_en = f"Boarded at {t_en}." if t_en else "Boarded the bus."
        body_ar = f"وقت الركوب: {t_ar}." if t_ar else "تم تسجيل الركوب."
        if c.get("session") == "afternoon" and stop:
            body_en += f" Getting off at {stop}."
            body_ar += f" محطة النزول: {stop}."
    elif kind == "absent":
        title_en = f"{who_en} did not board the bus"
        title_ar = f"غياب {who_ar} عن الحافلة"   # no verb: Arabic verbs carry a gender we do not know
        body_en = f"The supervisor marked {who_en} as not on the bus. If you did not expect this, please contact the school."
        body_ar = f"سجّل المشرف غياب {who_ar} عن الحافلة. إذا لم يكن ذلك متوقعًا، يُرجى التواصل مع المدرسة."
    elif kind == "cancelled":
        title_en, title_ar = "Today's trip was cancelled", "أُلغيت رحلة اليوم"
        office_en, office_ar = ("the school", "المدرسة") if school else ("the transport office", "مكتب النقل")
        body_en = (f"The {route} trip" if route else "The trip") + f" was cancelled by {office_en}."
        body_ar = f"ألغت {office_ar} رحلة مسار {route}." if route and school else (
            f"ألغى {office_ar} رحلة مسار {route}." if route else ("ألغت المدرسة الرحلة." if school else "ألغى مكتب النقل الرحلة."))
    elif kind == "office":
        title_en = "A message from the school" if school else "A message from the transport office"
        title_ar = "رسالة من المدرسة" if school else "رسالة من مكتب النقل"
        body_en, body_ar = c.get("message_en") or "", c.get("message_ar") or ""
    elif kind in ("absence_recorded", "absence_cancelled"):
        day, today = c.get("date"), c.get("today")
        d_en, d_ar = day_en(day, today), day_ar(day, today)
        sess = c.get("session") or ("all" if not school else "both")
        if kind == "absence_recorded":
            if school:
                title_en = f"Noted: {who_en} won't ride {d_en}"
                title_ar = f"تم تسجيل عدم ركوب {who_ar} {d_ar}"
            else:
                title_en, title_ar = f"Noted: you're not riding {d_en}", f"تم تسجيل عدم ركوبك {d_ar}"
            parts_en = [x for x in (session_en(sess).capitalize() if school else None, reason_en(c.get("reason")).capitalize()) if x]
            parts_ar = [x for x in (session_ar(sess) if school else None, reason_ar(c.get("reason"))) if x]
            body_en = " · ".join(parts_en) + ". " + ("The supervisor has been told." if school else "Your driver has been told.")
            body_ar = " · ".join(parts_ar) + ". " + ("تم إبلاغ المشرف." if school else "تم إبلاغ السائق.")
            if c.get("late"):
                body_en += " The bus had already set off, so this was sent as urgent."
                body_ar += " كانت الحافلة قد انطلقت، فأُرسل الإبلاغ عاجلًا."
        else:
            if school:
                title_en = f"{who_en} will ride {d_en} after all"
                title_ar = f"تم إلغاء إبلاغ عدم ركوب {who_ar} {d_ar}"
                body_en = f"{session_en(sess).capitalize()}. The supervisor has been told."
                body_ar = f"{session_ar(sess)}. تم إبلاغ المشرف."
            else:
                title_en, title_ar = f"Noted: you'll ride {d_en} after all", f"تم إلغاء إبلاغ عدم ركوبك {d_ar}"
                body_en, body_ar = "Your driver has been told.", "تم إبلاغ السائق."
    elif kind == "guardian_added":
        g = (c.get("guardian") or "").strip()
        title_en = (f"{g} can now follow {_poss(who_en)} bus" if g else f"Someone else can now follow {_poss(who_en)} bus")
        title_ar = (f"تمت إضافة {g} لمتابعة حافلة {who_ar}" if g else f"تمت إضافة حساب لمتابعة حافلة {who_ar}")
        body_en = "They see the bus live and get the same notifications. You can stop sharing any time in Account, Family and sharing."
        body_ar = "تظهر الحافلة مباشرة لهذا الحساب مع الإشعارات نفسها. يمكنك إيقاف المشاركة في أي وقت من الحساب، العائلة والمشاركة."
    elif kind == "guardian_removed":
        title_en = f"You no longer follow {_poss(who_en)} bus"
        title_ar = f"انتهت مشاركة متابعة حافلة {who_ar}"
        body_en = "Sharing was stopped. If this is unexpected, please contact the school."
        body_ar = "تم إيقاف المشاركة. إذا لم يكن ذلك متوقعًا، يُرجى التواصل مع المدرسة."
    else:
        raise ValueError(f"unknown notification kind: {kind}")
    return {"title_en": title_en, "title_ar": title_ar, "body_en": body_en, "body_ar": body_ar}


# ── part 2: two trips a day, "won't ride", sharing ──────────────────────────
SESSIONS = ("morning", "afternoon")
ABSENCE_REASONS = ("sick", "family", "travel", "other")
GUARDIAN_PERMS = ("absences", "requests")
GUARDIAN_PERM_DEFAULTS = {"absences": True, "requests": False}
RELATIONS = ("mother", "father", "guardian", "grandparent", "sibling", "driver", "other")
INVITE_DAYS = 7
NOTE_MAX = 200

_DAYS_EN = ("Monday", "Tuesday", "Wednesday", "Thursday", "Friday", "Saturday", "Sunday")
_DAYS_AR = ("الإثنين", "الثلاثاء", "الأربعاء", "الخميس", "الجمعة", "السبت", "الأحد")
_MONTHS_EN = ("Jan", "Feb", "Mar", "Apr", "May", "Jun", "Jul", "Aug", "Sep", "Oct", "Nov", "Dec")
_MONTHS_AR = ("يناير", "فبراير", "مارس", "أبريل", "مايو", "يونيو", "يوليو", "أغسطس", "سبتمبر", "أكتوبر", "نوفمبر", "ديسمبر")


def session_of(v) -> Optional[str]:
    """A start time ("06:45", "14:30:00", or a LOCAL datetime) -> its session:
    'morning' before noon, else 'afternoon' — the rule attendance already uses."""
    if v is None or v == "":
        return None
    if isinstance(v, datetime):
        return "morning" if v.hour < 12 else "afternoon"
    try:
        h = int(str(v).strip().split(":")[0])
    except (TypeError, ValueError):
        return None
    return "morning" if h < 12 else "afternoon"


def absence_sessions(module: str, session: Optional[str]) -> list:
    """What one "won't ride" covers. University: the whole day ('all').
    School: one trip ('morning' / 'afternoon') or both."""
    if module_of(module) == UNIVERSITY:
        return ["all"]
    return [session] if session in SESSIONS else list(SESSIONS)


def covers(absence_session: Optional[str], trip_session: Optional[str]) -> bool:
    return absence_session == "all" or (absence_session is not None and absence_session == trip_session)


def absence_window(module: str, session: str, trip_date, today, *, trip_status: Optional[str] = None,
                   visited: bool = False, boarded: bool = False, days_ahead: int = 30, late_ok: bool = True) -> tuple:
    """May a "won't ride" for this trip still be given — or taken back?
    -> ("open" | "late" | "closed", reason). 'late' = accepted, but the bus is
    already running: the supervisor is told at once, as urgent.
      * a past day, or further ahead than the organisation allows: closed
      * a later day: open
      * today: closed once the rider is on board, the trip is over, or the bus
        has passed the stop; School's trip home starts at the school, so it
        closes when that bus leaves; while the bus runs towards the stop it is
        'late' (if the organisation accepts late notices); before: open."""
    if trip_date < today:
        return "closed", "past"
    if (trip_date - today).days > days_ahead:
        return "closed", "too_far"
    if trip_date > today:
        return "open", None
    if boarded:
        return "closed", "boarded"
    if trip_status and trip_status != "active":
        return "closed", "ended"
    if module_of(module) == SCHOOL and session == "afternoon" and trip_status == "active":
        return "closed", "left"
    if visited:
        return "closed", "passed"
    if trip_status == "active":
        return ("late", None) if late_ok else ("closed", "started")
    return "open", None


WINDOW_MESSAGES = {
    "past": "That day has already passed.",
    "too_far": "That day is too far ahead.",
    "boarded": "Already on the bus for this trip.",
    "ended": "This trip is already over.",
    "left": "The bus home has already left the school.",
    "passed": "The bus has already passed the stop.",
    "started": "The bus has already set off. Please call the supervisor.",
}


def guardian_perms(saved: Optional[dict]) -> dict:
    out = dict(GUARDIAN_PERM_DEFAULTS)
    s = saved if isinstance(saved, dict) else {}
    for k in GUARDIAN_PERMS:
        if isinstance(s.get(k), bool):
            out[k] = s[k]
    return out


def day_en(d, today) -> str:
    if d is None:
        return ""
    if today is not None and d == today:
        return "today"
    if today is not None and (d - today).days == 1:
        return "tomorrow"
    return f"on {_DAYS_EN[d.weekday()]} {d.day} {_MONTHS_EN[d.month - 1]}"


def day_ar(d, today) -> str:
    if d is None:
        return ""
    if today is not None and d == today:
        return "اليوم"
    if today is not None and (d - today).days == 1:
        return "غدًا"
    return f"يوم {_DAYS_AR[d.weekday()]} {ar_num(d.day)} {_MONTHS_AR[d.month - 1]}"


def session_en(s: Optional[str]) -> str:
    return {"morning": "morning trip", "afternoon": "afternoon trip", "both": "both trips"}.get(s or "", "all trips")


def session_ar(s: Optional[str]) -> str:
    return {"morning": "رحلة الذهاب", "afternoon": "رحلة العودة", "both": "رحلتا الذهاب والعودة"}.get(s or "", "كل الرحلات")


def reason_en(r: Optional[str]) -> str:
    return {"sick": "sick", "family": "family reason", "travel": "travelling"}.get(r or "", "other reason")


def reason_ar(r: Optional[str]) -> str:
    return {"sick": "مرض", "family": "ظرف عائلي", "travel": "سفر"}.get(r or "", "سبب آخر")


def staff_text(kind: str, module: str, c: dict) -> dict:
    """What the bus's own app user (supervisor in School, driver in University)
    is told about a "won't ride". University staff never see a rider's name."""
    school = module_of(module) == SCHOOL
    name = (c.get("name") or "").strip()
    stop = (c.get("stop") or "").strip()
    late = bool(c.get("late"))
    by = c.get("by") or "parent"
    by_en = {"parent": "a parent", "guardian": "a guardian", "student": "the student", "office": "the office"}.get(by, "a parent")
    by_ar = {"student": "الطالب", "office": "الإدارة"}.get(by, "ولي الأمر")
    if kind == "absence":
        if school:
            title_en = f"Late notice: {name} won't ride" if late else f"{name} won't ride: {session_en(c.get('session'))}"
            title_ar = f"إبلاغ متأخر: عدم ركوب {name}" if late else f"عدم ركوب {name}: {session_ar(c.get('session'))}"
            body_en = f"Reported by {by_en}: {reason_en(c.get('reason'))}." + (f" Stop: {stop}." if stop else "")
            body_ar = f"أبلغ {by_ar}: {reason_ar(c.get('reason'))}." + (f" المحطة: {stop}." if stop else "")
        else:
            title_en = f"One rider fewer at {stop}" if stop else "A rider won't board today"
            title_ar = f"راكب أقل في محطة {stop}" if stop else "راكب لن يصعد اليوم"
            body_en, body_ar = "A student reported they won't ride today.", "أبلغ أحد الطلاب بعدم الركوب اليوم."
        if late:
            body_en += " The bus had already set off."
            body_ar += " وصل الإبلاغ بعد انطلاق الحافلة."
    elif kind == "absence_cancelled":
        if school:
            title_en = f"{name} will ride after all: {session_en(c.get('session'))}"
            title_ar = f"إلغاء إبلاغ عدم ركوب {name}: {session_ar(c.get('session'))}"
            body_en = (f"Stop: {stop}." if stop else "Please expect them as usual.")
            body_ar = (f"المحطة: {stop}." if stop else "يُرجى انتظاره كالمعتاد.")
        else:
            title_en = f"A rider is back at {stop}" if stop else "A rider will board after all"
            title_ar = f"عودة راكب في محطة {stop}" if stop else "سيصعد راكب كالمعتاد"
            body_en, body_ar = "A student took back their notice.", "ألغى أحد الطلاب إبلاغه."
    else:
        raise ValueError(f"unknown staff notification kind: {kind}")
    return {"title_en": title_en, "title_ar": title_ar, "body_en": body_en, "body_ar": body_ar}
