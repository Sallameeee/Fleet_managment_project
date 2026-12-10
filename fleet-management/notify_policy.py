"""NOTIFY POLICY — who hears about an alert, on which channel, and when.

Pure (no database), so the live delivery engine (alert_delivery.py) and the
replay of a real trip decide exactly the same way.

The rule of the house (study roadmap item 4)
  red      reaches the right people NOW: push on every device they turned on,
           and email as the safety net (immediately when the person has no
           device that can ring; otherwise only if nobody has opened the alert
           within `email_wait_min`). One ping per alert per person; a repeat of
           the same type on the same trip inside 10 minutes is listed silently
           (the event engine's cooldown — the same rule as the dashboard chime).
  yellow   never pinged one by one: it goes into a short summary every few
           hours (only when there is something new).
  green    never sent anywhere (recorded only).

  Quiet hours: nothing rings, EXCEPT red safety alerts (the bus itself: speed,
  direction, route, an unexplained stop, losing sight of it) when the person
  keeps "safety alerts break through" on. Held alerts go into the first
  summary after the quiet hours.
  Daily cap: after `daily_cap` urgent pings of ONE type in a day, more of that
  type go into the summary (the cap is per person, per type, per Cairo day).
  Escalation: a red alert nobody opened within `after_min` goes to the next
  person (default: the owner); when there is nobody new, the same people get
  ONE reminder. Never more than one escalation per alert.

Recipients per module (defaults an owner can change on the Notifications page)
  University  transport staff: owner, managers, dispatchers get urgent alerts
              and the summary; escalation after 10 min to the owner.
              Students hear about delays through the rider service (next task)
              — never these alerts. The driver is driving: never pinged.
  School      school staff: owner, managers, dispatchers; escalation after
              5 min (children on board). The bus supervisor riding the bus gets
              the few red alerts he can act on at once (speed, wrong way, off
              the route) on his phone app. Parents never get these alerts (they
              get "bus late / approaching" from the rider service).
"""
from __future__ import annotations

import re
from datetime import datetime, time as dtime, timedelta
from typing import Optional
from zoneinfo import ZoneInfo

LOCAL_TZ = ZoneInfo("Africa/Cairo")

STAFF_ROLES = ("owner", "manager", "dispatcher", "viewer")
# Safety = about the bus itself and the people in it: may break through quiet hours.
SAFETY = ("speeding", "wrong_way", "off_route", "long_stop", "connection_lost", "gps_lost")
SERVICE = ("trip_not_started", "running_late", "stop_departure", "stop_arrival")
# Types a person can choose from (the others never reach red).
URGENT_TYPES = SAFETY + SERVICE
DIGEST_EVERY = {"1h": 1, "2h": 2, "4h": 4, "daily": 24, "off": None}
DAILY_AT = 18          # the once-a-day summary goes out at 6 PM Cairo time
BREAKTHROUGH = ("safety", "all", "none")
CHANNELS = ("push", "email")  # what a person switches; push = every browser / phone they turned on

MODULE_DEFAULTS: dict = {
    "university": {
        "urgent_roles": ["owner", "manager", "dispatcher"],
        "digest_roles": ["owner", "manager", "dispatcher"],
        "escalation": {"enabled": True, "after_min": 10, "to_roles": ["owner"]},
        "daily_cap": 5,
        "quiet": {"enabled": True, "start": "23:00", "end": "06:00", "breakthrough": "safety"},
        "digest_every": "2h",
        "email_wait_min": 3,
        "onboard": {"enabled": False, "types": []},
    },
    "school": {
        "urgent_roles": ["owner", "manager", "dispatcher"],
        "digest_roles": ["owner", "manager", "dispatcher"],
        "escalation": {"enabled": True, "after_min": 5, "to_roles": ["owner"]},
        "daily_cap": 5,
        "quiet": {"enabled": True, "start": "21:00", "end": "05:30", "breakthrough": "safety"},
        "digest_every": "2h",
        "email_wait_min": 3,
        "onboard": {"enabled": True, "types": ["speeding", "wrong_way", "off_route"]},
    },
}
BOUNDS = {"after_min": (2, 120), "daily_cap": (1, 50), "email_wait_min": (0, 60)}
_HHMM = re.compile(r"^([01]\d|2[0-3]):([0-5]\d)$")


# ── merging + validation ────────────────────────────────────────────────────
def _module(m: Optional[str]) -> str:
    return "school" if m == "school" else "university"


def _roles(v, fallback: list) -> list:
    if not isinstance(v, list):
        return list(fallback)
    return [r for r in STAFF_ROLES if r in v]


def _quiet(v, fallback: dict) -> dict:
    q = dict(fallback)
    if isinstance(v, dict):
        if isinstance(v.get("enabled"), bool):
            q["enabled"] = v["enabled"]
        for k in ("start", "end"):
            if isinstance(v.get(k), str) and _HHMM.match(v[k]):
                q[k] = v[k]
        if v.get("breakthrough") in BREAKTHROUGH:
            q["breakthrough"] = v["breakthrough"]
    return q


def _int(v, k: str, fallback: int) -> int:
    lo, hi = BOUNDS[k]
    try:
        return max(lo, min(hi, int(v)))
    except (TypeError, ValueError):
        return fallback


def org_policy(saved: Optional[dict], module: Optional[str]) -> dict:
    """The org's effective policy: its saved choices over the module defaults."""
    d = MODULE_DEFAULTS[_module(module)]
    s = saved if isinstance(saved, dict) else {}
    esc = dict(d["escalation"])
    if isinstance(s.get("escalation"), dict):
        e = s["escalation"]
        if isinstance(e.get("enabled"), bool):
            esc["enabled"] = e["enabled"]
        if "after_min" in e:
            esc["after_min"] = _int(e["after_min"], "after_min", esc["after_min"])
        if "to_roles" in e:
            esc["to_roles"] = _roles(e["to_roles"], esc["to_roles"])
    onboard = dict(d["onboard"])
    if _module(module) == "school" and isinstance(s.get("onboard"), dict):
        if isinstance(s["onboard"].get("enabled"), bool):
            onboard["enabled"] = s["onboard"]["enabled"]
        if isinstance(s["onboard"].get("types"), list):
            onboard["types"] = [t for t in SAFETY if t in s["onboard"]["types"]]
    return {
        "module": _module(module),
        "urgent_roles": _roles(s.get("urgent_roles"), d["urgent_roles"]),
        "digest_roles": _roles(s.get("digest_roles"), d["digest_roles"]),
        "escalation": esc,
        "daily_cap": _int(s.get("daily_cap", d["daily_cap"]), "daily_cap", d["daily_cap"]),
        "quiet": _quiet(s.get("quiet"), d["quiet"]),
        "digest_every": s.get("digest_every") if s.get("digest_every") in DIGEST_EVERY else d["digest_every"],
        "email_wait_min": _int(s.get("email_wait_min", d["email_wait_min"]), "email_wait_min", d["email_wait_min"]),
        "onboard": onboard,
    }


def clean_org_patch(patch: dict) -> dict:
    """Only the keys an owner may save (validated by org_policy on read)."""
    keep = ("urgent_roles", "digest_roles", "escalation", "daily_cap", "quiet", "digest_every", "email_wait_min", "onboard")
    return {k: patch[k] for k in keep if k in patch}


def person_prefs(saved: Optional[dict], policy: dict, role: Optional[str]) -> dict:
    """A person's effective choices: their own over the org's defaults for their role."""
    s = saved if isinstance(saved, dict) else {}
    urgent_default = role in policy["urgent_roles"]
    digest_default = policy["digest_every"] if role in policy["digest_roles"] else "off"
    ch = {"push": True, "email": True}
    if isinstance(s.get("channels"), dict):
        for k in CHANNELS:
            if isinstance(s["channels"].get(k), bool):
                ch[k] = s["channels"][k]
    return {
        "urgent": s["urgent"] if isinstance(s.get("urgent"), bool) else urgent_default,
        "channels": ch,
        "types_off": [t for t in URGENT_TYPES if t in (s.get("types_off") or [])],
        "digest_every": s.get("digest_every") if s.get("digest_every") in DIGEST_EVERY else digest_default,
        "quiet": _quiet(s.get("quiet"), policy["quiet"]),
        "custom": bool(s),
    }


def clean_person_patch(patch: dict) -> dict:
    keep = ("urgent", "channels", "types_off", "digest_every", "quiet")
    return {k: patch[k] for k in keep if k in patch}


# ── time rules ──────────────────────────────────────────────────────────────
def _hm(s: str) -> dtime:
    h, m = s.split(":")
    return dtime(int(h), int(m))


def local(now: datetime) -> datetime:
    return now.astimezone(LOCAL_TZ)


def in_quiet(q: dict, now: datetime) -> bool:
    if not q.get("enabled"):
        return False
    t = local(now).time()
    a, b = _hm(q["start"]), _hm(q["end"])
    return (a <= t < b) if a < b else (t >= a or t < b)


def breaks_through(q: dict, type_: str) -> bool:
    mode = q.get("breakthrough", "safety")
    return mode == "all" or (mode == "safety" and type_ in SAFETY)


def decide_urgent(type_: str, prefs: dict, policy: dict, now: datetime, sent_today: int, *, escalation: bool = False) -> tuple:
    """('send' | 'hold' | 'skip', reason) for one person and one red alert."""
    if not prefs["urgent"] and not escalation:
        return "skip", "urgent_off"
    if type_ in prefs["types_off"]:
        return "skip", "type_off"
    if in_quiet(prefs["quiet"], now) and not breaks_through(prefs["quiet"], type_):
        return "hold", "quiet_hours"
    if not escalation and sent_today >= policy["daily_cap"]:
        return "hold", "daily_cap"
    return "send", None


def email_delay_min(policy: dict, has_push: bool) -> int:
    """Email is the safety net: at once for someone with no device that rings,
    otherwise only when the alert is still unopened after email_wait_min."""
    return policy["email_wait_min"] if has_push else 0


def digest_slot(prefs: dict, now: datetime, last: Optional[datetime]) -> Optional[datetime]:
    """The summary slot due now (UTC), or None. Slots: every N hours from
    midnight Cairo time (daily: 6 PM), plus the end of the quiet hours (the
    morning catch-up). Never inside the quiet hours; each slot once."""
    every = DIGEST_EVERY.get(prefs.get("digest_every") or "off")
    if not every or in_quiet(prefs["quiet"], now):
        return None
    lt = local(now)
    day0 = lt.replace(hour=0, minute=0, second=0, microsecond=0)
    if every == 24:
        cands = [day0.replace(hour=DAILY_AT)]
    else:
        cands = [day0 + timedelta(hours=(lt.hour // every) * every)]
    q = prefs["quiet"]
    if q.get("enabled"):
        e = _hm(q["end"])
        cands.append(day0.replace(hour=e.hour, minute=e.minute))
    cands = [c for c in cands if c <= lt]
    if not cands:
        return None
    slot = max(cands)
    if last is not None and local(last) >= slot:
        return None
    return slot.astimezone(now.tzinfo)


def digest_since(prefs: dict, slot: datetime, last: Optional[datetime]) -> datetime:
    """What a summary covers: everything since the last one (at most 48 h back);
    a person's first summary covers one period."""
    every = DIGEST_EVERY.get(prefs.get("digest_every") or "off") or 24
    if last is not None:
        return max(last, slot - timedelta(hours=48))
    return slot - timedelta(hours=every)


# ── words (Arabic first; simple formal Arabic) ──────────────────────────────
def _ar_digits(s: str) -> str:
    return s.translate(str.maketrans("0123456789", "٠١٢٣٤٥٦٧٨٩"))


def school_words(text: Optional[str], lang: str, module: str) -> str:
    """The app on the bus belongs to the supervisor in School orgs."""
    t = text or ""
    if module != "school":
        return t
    if lang == "ar":
        return t.replace("تطبيق السائق", "تطبيق المشرف")
    return re.sub(r"\b[Dd]river(['’]s)? app\b", lambda m: "supervisor's app" if m.group(1) else "supervisor app", t)


def _short(text: str, n: int = 170) -> str:
    text = re.sub(r"\s+", " ", (text or "")).strip()
    return text if len(text) <= n else text[: n - 1].rstrip(" ،,") + "…"


def _labels(type_: str) -> tuple:
    from alert_text import type_label
    return type_label(type_), type_label(type_, "ar")


def urgent_text(ev: dict, *, trip_code: Optional[str], lang: str, module: str, kind: str = "alert",
                minutes: Optional[int] = None) -> tuple:
    """(title, body) of an urgent push. kind: alert | escalation | reminder | onboard."""
    en_l, ar_l = _labels(ev.get("type") or "")
    code = f" · {trip_code}" if trip_code else ""
    msg = school_words(ev.get("message_ar") if lang == "ar" else ev.get("message_en"), lang, module) \
        or school_words(ev.get("message_en"), "en", module)
    if kind == "onboard":
        return onboard_text(ev.get("type") or "", lang, trip_code)
    if lang == "ar":
        lead = {"alert": "عاجل", "escalation": "تصعيد", "reminder": "تذكير"}.get(kind, "عاجل")
        title = f"{lead}: {ar_l}{_ar_digits(code)}"
        if kind == "escalation":
            msg = f"لم يفتح أحد هذا التنبيه منذ {_ar_digits(str(minutes or 0))} دقائق. {msg}"
        elif kind == "reminder":
            msg = f"ما زال هذا التنبيه دون متابعة منذ {_ar_digits(str(minutes or 0))} دقائق. {msg}"
    else:
        lead = {"alert": "Urgent", "escalation": "Escalated", "reminder": "Reminder"}.get(kind, "Urgent")
        title = f"{lead}: {en_l}{code}"
        if kind == "escalation":
            msg = f"Nobody has opened this alert for {minutes or 0} min. {msg}"
        elif kind == "reminder":
            msg = f"Still not followed up after {minutes or 0} min. {msg}"
    return title, _short(msg)


ONBOARD_WORDS = {
    "speeding": ("The bus is over the speed limit. Ask the driver to slow down.",
                 "الحافلة تسير أسرع من المسموح. اطلب من السائق أن يخفف السرعة."),
    "wrong_way": ("The bus is going the wrong way on the route. Check the direction with the driver.",
                  "الحافلة تسير عكس اتجاه المسار. راجع الاتجاه مع السائق."),
    "off_route": ("The bus has left the planned route. Check the road with the driver.",
                  "الحافلة خرجت عن المسار المحدد. راجع الطريق مع السائق."),
}


def onboard_text(type_: str, lang: str, trip_code: Optional[str]) -> tuple:
    en_l, ar_l = _labels(type_)
    en, ar = ONBOARD_WORDS.get(type_, (f"{en_l}.", f"{ar_l}."))
    if lang == "ar":
        return f"انتبه: {ar_l}", ar
    return f"Attention: {en_l}", en


def digest_text(items: list, lang: str) -> tuple:
    """(title, body) of a summary. items: [{code, type, severity, held}] newest first."""
    n = len(items)
    reds = sum(1 for i in items if i.get("severity") == "red")
    lines = []
    for i in items[:4]:
        en_l, ar_l = _labels(i.get("type") or "")
        code = i.get("code")
        red = i.get("severity") == "red"
        if lang == "ar":
            tag = " (عاجل، لم يفتحه أحد)" if i.get("unopened") else " (عاجل)" if red else ""
            lines.append(f"• {_ar_digits(code) + ': ' if code else ''}{ar_l}{tag}")
        else:
            tag = " (urgent, nobody opened it)" if i.get("unopened") else " (urgent)" if red else ""
            lines.append(f"• {code + ': ' if code else ''}{en_l}{tag}")
    more = n - len(lines)
    if lang == "ar":
        title = f"ملخص التنبيهات: {_ar_digits(str(n))}" + (f"، منها {_ar_digits(str(reds))} عاجل" if reds else "")
        if more > 0:
            lines.append(f"و{_ar_digits(str(more))} أخرى في صفحة التنبيهات")
    else:
        title = f"Alerts summary: {n}" + (f", {reds} urgent" if reds else "")
        if more > 0:
            lines.append(f"and {more} more on the Alerts page")
    return title, "\n".join(lines)


def test_text(lang: str, label: Optional[str] = None) -> tuple:
    if lang == "ar":
        return "تجربة: الإشعارات تعمل", "ستصلك التنبيهات العاجلة هنا حتى لو كانت لوحة التحكم مغلقة."
    return "Test: notifications work", "Urgent alerts will reach you here even when the dashboard is closed."


REASON_WORDS = {
    # why a person was NOT pinged — plain words for the alert panel
    "urgent_off": ("turned off urgent alerts", "أوقف التنبيهات العاجلة"),
    "type_off": ("turned this kind of alert off", "أوقف هذا النوع من التنبيهات"),
    "quiet_hours": ("quiet hours: kept for the next summary", "ساعات الهدوء: أُجّل إلى الملخص التالي"),
    "daily_cap": ("daily limit for this kind reached: kept for the summary", "وصل الحد اليومي لهذا النوع: أُجّل إلى الملخص"),
    "no_channel": ("has not turned on notifications on any device, and has no email", "لم يفعّل الإشعارات على أي جهاز، ولا يوجد بريد"),
    "seen_elsewhere": ("not needed: the alert was already opened", "لم يلزم: فُتح التنبيه قبل موعد البريد"),
    "handled": ("not needed: the alert was already handled", "لم يلزم: تمت معالجة التنبيه"),
    "repeat": ("same kind on the same trip already rang within 10 minutes", "نفس النوع في نفس الرحلة رنّ خلال ١٠ دقائق"),
    "muted_by_org": ("this kind is set to not notify (Edit Logs)", "هذا النوع مضبوط على عدم الإشعار (إعدادات السجلات)"),
    "email_off": ("email is not set up yet", "البريد غير مُعَدّ بعد"),
    "expired": ("the device's notification permission has expired", "انتهى إذن الإشعارات على هذا الجهاز"),
    "shown_in_app": ("shown on the open dashboard instead", "ظهر في لوحة التحكم المفتوحة بدلًا من ذلك"),
}
