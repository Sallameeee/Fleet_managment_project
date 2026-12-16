"""EVENT ENGINE (alerts Task 2) — everything that happens on a trip is ONE event
with a lifecycle, a severity and a complete record.

Shared by both modules (no School / University branching in the logic; the only
module-aware line is WHICH existing channel rings for a red event, see _notify).

Where it lives
  `alert_events` (migration 057). The `alerts` table stays what it always was —
  the raw log the Logs page, History, the passenger feeds, trip debug and the
  driver evaluation read — and is never rewritten by this module. An event
  links the raw rows it covers (`alert_ids`).

The model (per type: TYPES below; the report documents the choice)
  episode   has a start and an end and can be ONGOING: speeding, off_route,
            long_stop, connection_lost (+ its "restored" = the end), offline,
            gps_lost, trip_not_started (late start -> started / never), wrong_way
  instant   one moment: trip_started, trip_ended, short_stop, stop_missed
  Each event stores status, start, end, duration, peak value (when, where), the
  limit in force and where it came from, type metrics, the levels reached
  (when + where each level was first reached), the escalations seen live, the
  bilingual text, and a snapshot of the driven track when it ends (the stored
  location_pings stay the source; the snapshot keeps the record self-contained).

Severity: green / yellow / red, from MAGNITUDE and DURATION
  Every level is "value >= V (held for SUSTAIN_S) OR lasted >= M minutes" with
  per-type defaults (DEFAULT_RULES) that admins can change in Edit Logs
  (organizations.log_settings.severity). An event keeps the worst level it
  reached; every upgrade is recorded with when and where it happened.

  Graded types (speeding, off_route — SEVERITY_V2, on by default) follow the
  "red means act now" rules (study item 1):
    * the MAGNITUDE decides the level: speeding in km/h over the limit in force
      (not percent: +12 on a 100 road is not like +12 on a 40 school zone, so
      roads at or below LOW_LIMIT use tighter thresholds), off-route in metres;
    * speeding at or above the bus CAP (absolute km/h) is red on any road;
    * DURATION lifts an event by at most ONE level: yellow.minutes lifts green
      to yellow (speeding: only while at least the meaningful excess), and
      red.minutes counts only the time spent at the YELLOW magnitude — so a
      small excess or a small detour can never turn red by lasting long.
  The rules a stored event was judged by are kept in metrics.rules_v; the
  level it had before a recompute stays in metrics.severity_original.

Notification policy (EVENT_POLICY_ENABLED, ON unless set to 0)
  red     notify now (sound): the admin's dashboard pulse (both modules) and,
          for School orgs, the existing manager bell — one sound per trip and
          type per COOLDOWN_S; repeats inside it are listed silently
  yellow  unread + counted, no sound
  green   recorded only (stored as read)
  An upgrade (green -> yellow -> red) of an ongoing event updates the SAME row
  and makes it unread again; reaching red notifies once.
  Delivery beyond the open dashboard (push to browsers and phones, email, the
  yellow summary, quiet hours, caps, escalation) is alert_delivery.py: it reads
  what this module stamped (notified_at / notify_sound) and is woken here.

Pure parts (rules, evaluate, levels) need no database, so the replay and the
historical conversion judge exactly like production.
"""

from __future__ import annotations

import logging
import os
import time
from datetime import datetime, timedelta, timezone
from typing import Optional

import event_text as tx
import phone_cause as pc
import trip_lifecycle as lc
from database import supabase

log = logging.getLogger("event_engine")

TABLE = "alert_events"
LEVELS = ("green", "yellow", "red")
RANK = {"green": 0, "yellow": 1, "red": 2}
SUSTAIN_S = 10.0          # a value must be held this long to count (one GPS spike is not driving)
COOLDOWN_S = 10 * 60      # one sound per trip + type per 10 min; repeats are listed silently
STALE_S = 5 * 60          # a ping-driven episode with no fix for this long is over
WRONG_WAY_MERGE_S = 10 * 60
FLAP_MERGE_S = 3 * 60     # a connection lost again within 3 min of coming back = the same event
TRACK_PAD_S = 30
TRACK_MAX = 5000

# kind: episode | instant. value: what the magnitude rule measures (None = duration only).
TYPES: dict = {
    "speeding": {"kind": "episode", "value": "excess", "unit": "km/h"},
    "off_route": {"kind": "episode", "value": "distance", "unit": "m"},
    "long_stop": {"kind": "episode", "value": None, "unit": None},
    "connection_lost": {"kind": "episode", "value": None, "unit": None},
    "offline": {"kind": "episode", "value": None, "unit": None, "rules": "connection_lost"},
    "gps_lost": {"kind": "episode", "value": None, "unit": None},
    "trip_not_started": {"kind": "episode", "value": None, "unit": None},
    "wrong_way": {"kind": "episode", "value": "distance", "unit": "m"},
    "short_stop": {"kind": "instant", "value": "pct", "unit": "%"},
    "stop_missed": {"kind": "instant", "value": "speed", "unit": "km/h"},
    "trip_started": {"kind": "instant", "value": None, "unit": None, "fixed": "green"},
    "trip_ended": {"kind": "instant", "value": None, "unit": None},
    # Task 3 — stop schedules (schedule.py). value = minutes vs the trip's schedule.
    "stop_arrival": {"kind": "instant", "value": "minutes", "unit": "min", "quiet_if": "running_late"},
    "stop_departure": {"kind": "instant", "value": "minutes", "unit": "min"},
    "running_late": {"kind": "episode", "value": "minutes", "unit": "min"},
}
# connection_restored is never an event of its own: it is the END of connection_lost.

# value: magnitude threshold (unit above); minutes: duration threshold. None = not used.
DEFAULT_RULES: dict = {
    # Speeding: km/h OVER the limit in force. Duration lifts one level only:
    # red.minutes = minutes spent at the yellow excess or more (not just "over").
    "speeding": {"yellow": {"value": 10, "minutes": None}, "red": {"value": 20, "minutes": 10}},
    # Off route: metres from the planned line. yellow.minutes = how long the
    # detour lasted (any distance); red.minutes = minutes at the yellow distance or more.
    "off_route": {"yellow": {"value": 1000, "minutes": 5}, "red": {"value": 3000, "minutes": 15}},
    "long_stop": {"yellow": {"value": None, "minutes": 10}, "red": {"value": None, "minutes": 25}},
    "connection_lost": {"yellow": {"value": None, "minutes": 5}, "red": {"value": None, "minutes": 20}},
    "gps_lost": {"yellow": {"value": None, "minutes": 3}, "red": {"value": None, "minutes": 10}},
    "trip_not_started": {"yellow": {"value": None, "minutes": 10}, "red": {"value": None, "minutes": 30}},
    "wrong_way": {"yellow": {"value": 0, "minutes": None}, "red": {"value": 1000, "minutes": 5}},
    "short_stop": {"yellow": {"value": 50, "minutes": None}, "red": {"value": None, "minutes": None}},
    "stop_missed": {"yellow": {"value": 0, "minutes": None}, "red": {"value": None, "minutes": None}},
    # Arrival: minutes LATE (an early arrival is never a problem by itself).
    "stop_arrival": {"yellow": {"value": 10, "minutes": None}, "red": {"value": 20, "minutes": None}},
    # Departure: minutes EARLY — leaving before the time riders were given strands them.
    "stop_departure": {"yellow": {"value": 1, "minutes": None}, "red": {"value": 3, "minutes": None}},
    # Running late: the EXPECTED delay at the next stop — warns before riders are late.
    "running_late": {"yellow": {"value": 10, "minutes": None}, "red": {"value": 20, "minutes": None}},
}
RULE_BOUNDS: dict = {  # (min, max) for value / minutes, per type
    "speeding": {"value": (1, 100), "minutes": (1, 120)},
    "off_route": {"value": (100, 50000), "minutes": (1, 240)},
    "long_stop": {"minutes": (1, 240)},
    "connection_lost": {"minutes": (1, 240)},
    "gps_lost": {"minutes": (1, 240)},
    "trip_not_started": {"minutes": (1, 240)},
    "wrong_way": {"value": (0, 50000), "minutes": (1, 240)},
    "short_stop": {"value": (1, 100)},
    "stop_missed": {"value": (0, 200)},
    "stop_arrival": {"value": (1, 240)},
    "stop_departure": {"value": (1, 120)},
    "running_late": {"value": (1, 240)},
}
# Settings page: plain words, Arabic first (what the two numbers of a level mean).
RULE_WORDS: dict = {
    "speeding": {"value": ("km/h above the limit in force", "كم/س فوق الحد المسموح"),
                 "minutes": ("minutes at the yellow excess or more (yellow) / at the yellow excess (red)",
                             "دقائق بزيادة «انتباه» أو أكثر")},
    "off_route": {"value": ("metres away from the route", "مترًا بعيدًا عن المسار"),
                  "minutes": ("minutes off the route (for red: at the yellow distance)", "دقائق خارج المسار (للأحمر: على مسافة «انتباه»)")},
    "long_stop": {"minutes": ("minutes standing still", "دقائق من التوقف")},
    "connection_lost": {"minutes": ("minutes without connection", "دقائق دون اتصال")},
    "gps_lost": {"minutes": ("minutes without location", "دقائق دون موقع")},
    "trip_not_started": {"minutes": ("minutes late", "دقائق تأخير")},
    "wrong_way": {"value": ("metres the wrong way", "مترًا عكس الاتجاه"), "minutes": ("minutes the wrong way", "دقائق عكس الاتجاه")},
    "short_stop": {"value": ("% of the waiting time skipped", "٪ من مدة الانتظار لم تُنتظر")},
    "stop_missed": {"value": ("km/h or faster when passing the stop", "كم/س أو أكثر عند المرور بالمحطة")},
    "running_late": {"value": ("minutes behind the schedule (expected at the next stop)", "دقائق تأخير متوقعة عند المحطة التالية")},
    "stop_arrival": {"value": ("minutes late at the stop", "دقائق تأخير عند الوصول إلى المحطة")},
    "stop_departure": {"value": ("minutes before the scheduled time", "دقائق قبل الموعد")},
}
# Extra settings of the graded types (study item 1): the absolute bus cap and
# the tighter thresholds on low-limit roads (school zones, residential streets).
DEFAULT_EXTRA: dict = {
    "speeding": {"cap_kmh": 110.0, "low_limit_kmh": 40.0, "low_yellow": 5.0, "low_red": 10.0},
}
EXTRA_BOUNDS: dict = {
    "speeding": {"cap_kmh": (60, 160), "low_limit_kmh": (20, 70), "low_yellow": (1, 50), "low_red": (2, 80)},
}
EXTRA_WORDS: dict = {
    "speeding": {
        "cap_kmh": ("Top speed for a bus: red at this speed on any road (km/h)", "أقصى سرعة للحافلة: أحمر عند هذه السرعة على أي طريق (كم/س)"),
        "low_limit_kmh": ("Roads with a limit of this or less use the stricter numbers (km/h)", "الطرق التي حدّها هذا الرقم أو أقل تُستخدم لها الأرقام الأشد (كم/س)"),
        "low_yellow": ("On those roads: yellow at this many km/h over", "على هذه الطرق: «انتباه» عند هذه الزيادة (كم/س)"),
        "low_red": ("On those roads: red at this many km/h over", "على هذه الطرق: «عاجل» عند هذه الزيادة (كم/س)"),
    },
}
GRADED = {"speeding", "off_route"}
RULES_VERSION = 2
OFF_ROUTE_PLAUSIBLE_M = 50_000.0   # farther than this from the route = corrupt data, never an event


def graded_enabled() -> bool:
    """The recalibrated severity of speeding / off-route (SEVERITY_V2, ON by default)."""
    return os.getenv("SEVERITY_V2", "1").strip().lower() not in ("0", "false", "off", "no")


TIME_DRIVEN = {"connection_lost", "gps_lost", "trip_not_started"}  # grow with the clock while ongoing
END_REASON_LEVEL = {"app_closed": "yellow", "device_power": "yellow", "uncertain": "yellow"}  # others green


def policy_enabled() -> bool:
    """The calm notification policy (red rings, yellow is silent, green is only
    recorded). ON by default; EVENT_POLICY_ENABLED=0 restores the old
    everything-is-unread behaviour and the old per-type notifications."""
    return os.getenv("EVENT_POLICY_ENABLED", "1").strip().lower() not in ("0", "false", "off", "no")


def available() -> bool:
    """True once migration 057 created alert_events (probe cached)."""
    return lc.has_table(TABLE)


def _now() -> datetime:
    return lc.now_utc()


def _dt(v) -> Optional[datetime]:
    return lc.parse_dt(v)


def _iso(d) -> Optional[str]:
    if d is None:
        return None
    return d.astimezone(timezone.utc).isoformat() if isinstance(d, datetime) else str(d)


def _max_level(a: str, b: str) -> str:
    return a if RANK.get(a, 0) >= RANK.get(b, 0) else b


# ── rules (pure) ────────────────────────────────────────────────────────────
def merge_rules(saved: Optional[dict]) -> dict:
    """Defaults overlaid with an org's saved values (organizations.log_settings.severity)."""
    out: dict = {}
    saved = saved if isinstance(saved, dict) else {}
    for t, levels in DEFAULT_RULES.items():
        cur = saved.get(t) if isinstance(saved.get(t), dict) else {}
        if t == "speeding" and cur and int(cur.get("v") or 1) < RULES_VERSION:
            cur = {}  # saved in the old unit (% over the limit): the new defaults apply
        out[t] = {}
        if t in DEFAULT_EXTRA:
            ex = dict(DEFAULT_EXTRA[t])
            mine = cur.get("extra") if isinstance(cur.get("extra"), dict) else {}
            for k in ex:
                if mine.get(k) is not None:
                    ex[k] = float(mine[k])
            out[t]["extra"] = ex
        for lv in ("yellow", "red"):
            base = dict(levels[lv])
            mine = cur.get(lv) if isinstance(cur.get(lv), dict) else {}
            for k in ("value", "minutes"):
                if k in mine:
                    base[k] = None if mine[k] is None else float(mine[k])
            out[t][lv] = base
    return out


def validate_rules(patch: dict, current: Optional[dict] = None) -> dict:
    """Validate {type: {yellow|red: {value?, minutes?}}} and return the JSON to
    store (merged over `current`). null switches a measure off. Raises ValueError."""
    merged = {k: {lv: dict(v) for lv, v in d.items()} for k, d in (current or {}).items() if isinstance(d, dict)}
    for t, levels in (patch or {}).items():
        if t not in DEFAULT_RULES:
            raise ValueError(f"'{t}' has no adjustable importance levels.")
        if not isinstance(levels, dict):
            raise ValueError(f"'{t}' must be an object.")
        if t == "speeding":
            merged.setdefault(t, {})["v"] = RULES_VERSION
        for lv, vals in levels.items():
            if lv == "v":
                continue
            if lv == "extra" and t in DEFAULT_EXTRA and isinstance(vals, dict):
                for k, v in vals.items():
                    if k not in DEFAULT_EXTRA[t]:
                        raise ValueError(f"'{t}.extra.{k}' is not a setting.")
                    if v is not None:
                        try:
                            v = float(v)
                        except (TypeError, ValueError):
                            raise ValueError(f"'{t}.extra.{k}' must be a number.")
                        lo, hi = EXTRA_BOUNDS[t][k]
                        if not (lo <= v <= hi):
                            raise ValueError(f"'{t}.extra.{k}' must be between {lo:g} and {hi:g}.")
                    merged.setdefault(t, {}).setdefault("extra", {})[k] = v
                continue
            if lv not in ("yellow", "red") or not isinstance(vals, dict):
                raise ValueError(f"'{t}.{lv}' is not a level (yellow or red).")
            for k, v in vals.items():
                if k not in ("value", "minutes"):
                    raise ValueError(f"'{t}.{lv}.{k}' is not a setting.")
                if v is not None:
                    lo_hi = RULE_BOUNDS.get(t, {}).get(k)
                    if lo_hi is None:
                        raise ValueError(f"'{t}' has no '{k}' setting.")
                    try:
                        v = float(v)
                    except (TypeError, ValueError):
                        raise ValueError(f"'{t}.{lv}.{k}' must be a number.")
                    if not (lo_hi[0] <= v <= lo_hi[1]):
                        raise ValueError(f"'{t}.{lv}.{k}' must be between {lo_hi[0]:g} and {lo_hi[1]:g}.")
                merged.setdefault(t, {}).setdefault(lv, {})[k] = v
    # Red must not be easier to reach than yellow (it would skip "needs attention").
    eff = merge_rules(merged)
    for t, lv in eff.items():
        ex = lv.get("extra") or {}
        if ex.get("low_yellow") is not None and ex.get("low_red") is not None and ex["low_red"] < ex["low_yellow"]:
            raise ValueError(f"'{t}': the red number on low-limit roads must not be lower than the yellow one.")
        for k in ("value", "minutes"):
            y, r = lv["yellow"].get(k), lv["red"].get(k)
            if y is not None and r is not None and r < y:
                raise ValueError(f"'{t}': the red {k} must not be lower than the yellow one.")
    return merged


_rules_cache: dict = {}
_RULES_TTL_S = 60


def org_rules(org_id: Optional[str]) -> dict:
    if not org_id:
        return merge_rules(None)
    hit = _rules_cache.get(org_id)
    if hit and time.time() - hit[1] < _RULES_TTL_S:
        return hit[0]
    saved = None
    try:
        rows = supabase.table("organizations").select("log_settings").eq("id", org_id).limit(1).execute().data
        ls = rows[0].get("log_settings") if rows else None
        saved = ls.get("severity") if isinstance(ls, dict) else None
    except Exception:
        pass
    rules = merge_rules(saved)
    _rules_cache[org_id] = (rules, time.time())
    return rules


def forget_rules(org_id: str) -> None:
    _rules_cache.pop(org_id, None)


def _rules_for(type_: str, rules: dict) -> Optional[dict]:
    key = TYPES.get(type_, {}).get("rules", type_)
    return rules.get(key)


# ── severity (pure) ─────────────────────────────────────────────────────────
def sample_value(type_: str, s: tuple) -> Optional[float]:
    """Magnitude of one episode sample (t, value, limit, lat, lng) in the rule's unit."""
    _t, v, lim = s[0], s[1], s[2]
    if v is None:
        return None
    if type_ == "speeding":
        if not lim:
            return None
        return float(v) - float(lim)
    if type_ == "off_route" and float(v) > OFF_ROUTE_PLAUSIBLE_M:
        return None  # corrupt data (an emulator jump), never a magnitude
    return float(v)


def sustained(type_: str, samples: list) -> list:
    """[(t, value held for >= SUSTAIN_S, lat, lng)] — the lowest value over the
    shortest run of fixes that covers SUSTAIN_S and ends at t (no run across a
    gap > 30 s). A single fast fix never decides a level."""
    out = []
    vals = [(s[0], sample_value(type_, s), s[3], s[4]) for s in samples]
    for i, (t, v, lat, lng) in enumerate(vals):
        if v is None:
            continue
        lo, j, ok = v, i, False
        while j > 0:
            tj, vj = vals[j - 1][0], vals[j - 1][1]
            if vj is None or (vals[j][0] - tj).total_seconds() > 30:
                break
            j -= 1
            lo = min(lo, vj)
            if (t - tj).total_seconds() >= SUSTAIN_S:
                ok = True
                break
        if ok:
            out.append((t, lo, lat, lng))
    return out


def _crossing(rule: dict, start: datetime, end: datetime, sus: list, value: Optional[float],
              value_at: Optional[datetime], where: tuple) -> Optional[dict]:
    """When (and where) this level was first reached, or None."""
    cands = []
    v_thr, m_thr = rule.get("value"), rule.get("minutes")
    if v_thr is not None:
        if sus:
            for t, sv, lat, lng in sus:
                if sv >= v_thr:
                    cands.append({"at": t, "by": "value", "value": round(sv, 1), "lat": lat, "lng": lng})
                    break
        elif value is not None and value >= v_thr:
            cands.append({"at": value_at or start, "by": "value", "value": round(value, 1), "lat": where[0], "lng": where[1]})
    if m_thr is not None and end is not None:
        at = start + timedelta(minutes=m_thr)
        if end >= at:
            lat, lng = where
            for t, _sv, la, ln in sus:  # the place at that moment, when the track is known
                if t >= at:
                    lat, lng = la, ln
                    break
            cands.append({"at": at, "by": "minutes", "minutes": m_thr, "lat": lat, "lng": lng})
    if not cands:
        return None
    return min(cands, key=lambda c: c["at"])


def _grade(type_: str, r: dict, v, lim) -> tuple:
    """(grade, basis) of ONE reading for a graded type: 0 green, 1 yellow, 2 red;
    (None, None) when it cannot be judged."""
    if v is None:
        return None, None
    v = float(v)
    if type_ == "speeding":
        if not lim:
            return None, None
        ex = {**DEFAULT_EXTRA["speeding"], **{k: x for k, x in (r.get("extra") or {}).items() if x is not None}}
        excess = v - float(lim)
        low = ex.get("low_limit_kmh") is not None and float(lim) <= float(ex["low_limit_kmh"])
        y = ex.get("low_yellow") if low else (r.get("yellow") or {}).get("value")
        rd = ex.get("low_red") if low else (r.get("red") or {}).get("value")
        if rd is not None and excess >= float(rd):
            return 2, "value"
        if ex.get("cap_kmh") is not None and v >= float(ex["cap_kmh"]):
            return 2, "cap"
        if y is not None and excess >= float(y):
            return 1, "value"
        return 0, None
    if v > OFF_ROUTE_PLAUSIBLE_M:
        return None, None
    y, rd = (r.get("yellow") or {}).get("value"), (r.get("red") or {}).get("value")
    if rd is not None and v >= float(rd):
        return 2, "value"
    if y is not None and v >= float(y):
        return 1, "value"
    return 0, None


def _meaningful(type_: str, r: dict, v, lim) -> bool:
    """Is this reading enough for DURATION to count towards yellow? Speeding:
    at least the low-road yellow excess (5 km/h by default); off route: any
    reading inside the episode (the episode already needs > the off-route limit)."""
    if v is None:
        return False
    if type_ == "speeding":
        if not lim:
            return False
        ex = {**DEFAULT_EXTRA["speeding"], **{k: x for k, x in (r.get("extra") or {}).items() if x is not None}}
        return float(v) - float(lim) >= float(ex.get("low_yellow") or 5.0)
    return float(v) <= OFF_ROUTE_PLAUSIBLE_M


def _graded(type_: str, r: dict, *, start: datetime, end: datetime, samples: Optional[list], value, value_at,
            where: tuple) -> dict:
    """Crossings {level: {...}} under the graded rules (see the module doc)."""
    levels: dict = {}
    pts = [(s[0], s[1], s[2], s[3], s[4]) for s in (samples or [])]
    if not pts:
        # One reading only (an instant or an old row): its magnitude, no cap (no speed known).
        g = None
        if value is not None:
            if type_ == "speeding":
                y, rd = (r.get("yellow") or {}).get("value"), (r.get("red") or {}).get("value")
                g = 2 if rd is not None and value >= rd else (1 if y is not None and value >= y else 0)
            else:
                g, _ = _grade(type_, r, value, None)
        at = value_at or start
        c = {"at": at, "by": "value", "value": None if value is None else round(float(value), 1), "lat": where[0], "lng": where[1]}
        if g and g >= 1:
            levels["yellow"] = dict(c)
        if g == 2:
            levels["red"] = dict(c)
        ym, rm = (r.get("yellow") or {}).get("minutes"), (r.get("red") or {}).get("minutes")
        dur = (end - start).total_seconds() if end else 0.0
        if type_ == "off_route" and ym is not None and "yellow" not in levels and value is not None and dur >= ym * 60:
            levels["yellow"] = {"at": start + timedelta(minutes=ym), "by": "minutes", "minutes": ym, "lat": where[0], "lng": where[1]}
        if rm is not None and g == 1 and dur >= rm * 60:
            levels["red"] = {"at": start + timedelta(minutes=rm), "by": "minutes", "minutes": rm, "lat": where[0], "lng": where[1]}
        return levels
    gr = [_grade(type_, r, p[1], p[2]) for p in pts]
    # 1. magnitude, held for SUSTAIN_S (the lowest grade over the shortest run covering it)
    for i, (t, v, lim, lat, lng) in enumerate(pts):
        g, basis = gr[i]
        if g is None or g == 0:
            continue
        lo, j, ok = g, i, False
        while j > 0:
            gj = gr[j - 1][0]
            if gj is None or (pts[j][0] - pts[j - 1][0]).total_seconds() > 30:
                break
            j -= 1
            lo = min(lo, gj)
            if (t - pts[j][0]).total_seconds() >= SUSTAIN_S:
                ok = True
                break
        if not ok or lo == 0:
            continue
        mag = round(float(v) - float(lim), 1) if type_ == "speeding" else round(float(v), 1)
        c = {"at": t, "by": "value", "value": mag, "lat": lat, "lng": lng}
        if type_ == "speeding":
            c.update(speed=round(float(v), 1), limit=round(float(lim), 1))
        if lo >= 1 and "yellow" not in levels:
            levels["yellow"] = dict(c)
        if lo >= 2 and "red" not in levels:
            levels["red"] = {**c, "by": "cap" if basis == "cap" else "value"}
            break
    # 2. duration lifts by ONE level at most
    ym, rm = (r.get("yellow") or {}).get("minutes"), (r.get("red") or {}).get("minutes")
    if ym is not None and "yellow" not in levels:
        if type_ == "off_route":
            at = start + timedelta(minutes=ym)
            if end is not None and end >= at and any(g[0] is not None for g in gr):
                lat, lng = next(((p[3], p[4]) for p in pts if p[0] >= at), where)
                levels["yellow"] = {"at": at, "by": "minutes", "minutes": ym, "lat": lat, "lng": lng}
        else:
            acc = 0.0
            for a, b in zip(pts, pts[1:]):
                dt = (b[0] - a[0]).total_seconds()
                if 0 < dt <= 30 and _meaningful(type_, r, a[1], a[2]) and _meaningful(type_, r, b[1], b[2]):
                    acc += dt
                    if acc >= ym * 60:
                        levels["yellow"] = {"at": b[0], "by": "minutes", "minutes": ym, "lat": b[3], "lng": b[4]}
                        break
    if rm is not None and "red" not in levels and "yellow" in levels:
        acc = 0.0
        for i in range(1, len(pts)):
            dt = (pts[i][0] - pts[i - 1][0]).total_seconds()
            ga, gb = gr[i - 1][0], gr[i][0]
            if 0 < dt <= 30 and ga is not None and gb is not None and min(ga, gb) >= 1:
                acc += dt
                if acc >= rm * 60:
                    levels["red"] = {"at": pts[i][0], "by": "minutes", "minutes": rm, "lat": pts[i][3], "lng": pts[i][4]}
                    break
    return levels


def implausible(samples: Optional[list], peak: Optional[tuple] = None) -> bool:
    """Off-route data no bus can produce (tens of km from the line: an emulator
    or a corrupt fix) — corrupt data, never an event."""
    vals = [float(s[1]) for s in (samples or []) if s[1] is not None]
    if vals:
        return min(vals) > OFF_ROUTE_PLAUSIBLE_M or sum(1 for v in vals if v > OFF_ROUTE_PLAUSIBLE_M) > len(vals) / 2
    return bool(peak and peak[0] is not None and float(peak[0]) > OFF_ROUTE_PLAUSIBLE_M)


def time_at_yellow_s(type_: str, rules: dict, samples: list) -> float:
    """Seconds an episode spent at the YELLOW magnitude or more (what red.minutes counts)."""
    r = _rules_for(type_, rules) or {}
    pts = samples or []
    acc = 0.0
    for a, b in zip(pts, pts[1:]):
        dt = (b[0] - a[0]).total_seconds()
        ga, gb = _grade(type_, r, a[1], a[2])[0], _grade(type_, r, b[1], b[2])[0]
        if 0 < dt <= 30 and ga is not None and gb is not None and min(ga, gb) >= 1:
            acc += dt
    return round(acc, 1)


def evaluate(type_: str, rules: dict, *, start: datetime, end: Optional[datetime] = None,
             samples: Optional[list] = None, value: Optional[float] = None, value_at: Optional[datetime] = None,
             where: tuple = (None, None), fixed: Optional[str] = None, forced: Optional[dict] = None) -> dict:
    """{'severity', 'levels': {level: crossing}} — pure. `fixed` = a level decided
    by the type itself (trip_started, trip_ended by reason); `forced` = extra
    crossings (e.g. {'red': {...}} when a bus moved without a trip)."""
    levels: dict = {}
    if fixed:
        if fixed != "green":
            levels[fixed] = {"at": start, "by": "fixed", "lat": where[0], "lng": where[1]}
        return {"severity": fixed, "levels": _iso_levels(levels)}
    r = _rules_for(type_, rules) or {}
    end = end or start
    if type_ in GRADED and graded_enabled():
        levels.update(_graded(type_, r, start=start, end=end, samples=samples, value=value, value_at=value_at, where=where))
    else:
        sus = sustained(type_, samples) if samples else []
        for lv in ("yellow", "red"):
            if lv in r and isinstance(r[lv], dict):
                c = _crossing(r[lv], start, end, sus, value, value_at, where)
                if c:
                    levels[lv] = c
    for lv, c in (forced or {}).items():
        if lv not in levels or c["at"] < levels[lv]["at"]:
            levels[lv] = c
    if "red" in levels and "yellow" not in levels:
        levels["yellow"] = dict(levels["red"])  # red implies it needed attention from then on
    sev = "red" if "red" in levels else ("yellow" if "yellow" in levels else "green")
    return {"severity": sev, "levels": _iso_levels(levels)}


def _iso_levels(levels: dict) -> dict:
    return {lv: {**c, "at": _iso(c["at"])} for lv, c in levels.items()}


def peak_sustained(type_: str, samples: list) -> Optional[float]:
    sus = sustained(type_, samples or [])
    return round(max(s[1] for s in sus), 1) if sus else None


# ── context ─────────────────────────────────────────────────────────────────
_trip_cache: dict = {}


def _trip_ctx(trip: dict) -> dict:
    """org / trip / driver / vehicle / route / assignment for an event row."""
    need = ("vehicle_id", "route_id", "assignment_id", "driver_id")
    t = dict(trip or {})
    if t.get("id") and any(k not in t for k in need):
        hit = _trip_cache.get(t["id"])
        if hit is None:
            try:
                rows = (supabase.table("trips").select("id, org_id, driver_id, vehicle_id, route_id, assignment_id")
                        .eq("id", t["id"]).limit(1).execute().data)
                hit = rows[0] if rows else {}
            except Exception:
                hit = {}
            if len(_trip_cache) > 2000:
                _trip_cache.clear()
            _trip_cache[t["id"]] = hit
        t = {**hit, **{k: v for k, v in t.items() if v is not None}}
    return {"org_id": t.get("org_id"), "trip_id": t.get("id"), "driver_id": t.get("driver_id"),
            "vehicle_id": t.get("vehicle_id"), "route_id": t.get("route_id"), "assignment_id": t.get("assignment_id")}


def _context(start: datetime, ctx: dict, limit_source: Optional[str]) -> dict:
    """Conditions a later relative driver evaluation compares peers on."""
    local = start.astimezone(tx.CAIRO)
    return {"local_date": local.date().isoformat(), "local_hour": local.hour, "weekday": local.isoweekday(),
            "route_id": ctx.get("route_id"), "limit_source": limit_source}


# ── persistence ─────────────────────────────────────────────────────────────
ROW_COLS = ("id, org_id, trip_id, driver_id, vehicle_id, route_id, assignment_id, type, kind, event_key, status, severity, "
            "started_at, ended_at, duration_s, last_seen_at, lat, lng, end_lat, end_lng, peak_value, peak_at, peak_lat, peak_lng, "
            "value_unit, limit_value, limit_source, metrics, context, levels, escalations, message_en, message_ar, alert_ids, "
            "source, is_read, notified_at, notify_sound, notify_count, created_at")  # everything but the track snapshot


def _select(**eq) -> list:
    q = supabase.table(TABLE).select(ROW_COLS)
    for k, v in eq.items():
        q = q.eq(k, v)
    try:
        return q.execute().data or []
    except Exception as exc:
        log.warning("alert_events select failed: %s", str(exc)[:160])
        return []


def _update(ev_id, fields: dict) -> None:
    fields = {**fields, "updated_at": _iso(_now())}
    try:
        supabase.table(TABLE).update(fields).eq("id", ev_id).execute()
    except Exception as exc:
        log.warning("alert_events update %s failed: %s", ev_id, str(exc)[:160])


def _delete(ev_id) -> None:
    try:
        supabase.table(TABLE).delete().eq("id", ev_id).execute()
    except Exception as exc:
        log.warning("alert_events delete %s failed: %s", ev_id, str(exc)[:160])


def track_snapshot(trip_id: Optional[str], start: datetime, end: Optional[datetime]) -> Optional[dict]:
    """The driven track around an event (clean stored fixes, +-TRACK_PAD_S):
    {t0, cols: [s, lat, lng, kmh], pts: [[seconds from t0, lat, lng, km/h], ...]}."""
    if not trip_id or start is None:
        return None
    try:
        import gps_filter
        a = start - timedelta(seconds=TRACK_PAD_S)
        b = (end or start) + timedelta(seconds=TRACK_PAD_S)
        rows = gps_filter.select_pings_tolerant(
            lambda cols: supabase.table("location_pings").select(cols).eq("trip_id", trip_id)
            .gte("recorded_at", _iso(a)).lte("recorded_at", _iso(b)).order("recorded_at", desc=False).limit(TRACK_MAX))
        clean = gps_filter.clean_pings([r for r in rows if r.get("lat") is not None and r.get("lng") is not None])
    except Exception as exc:
        log.warning("track snapshot %s failed: %s", trip_id, str(exc)[:160])
        return None
    pts = []
    for r in clean:
        t = _dt(r["recorded_at"])
        sp = r.get("speed")
        kmh = round(float(sp) * 3.6, 1) if sp is not None else None
        pts.append([round((t - start).total_seconds(), 1), round(float(r["lat"]), 6), round(float(r["lng"]), 6), kmh])
    return {"t0": _iso(start), "cols": ["s", "lat", "lng", "kmh"], "pts": pts}


# ── notifications ───────────────────────────────────────────────────────────
def _has_bell(org_id: str) -> bool:
    """School orgs with the Notifications feature have the manager bell (the
    existing notification system with sound); University orgs have none, so the
    dashboard pulse rings for them."""
    try:
        from capacity_logic import org_module
        if org_module(org_id) != "school":
            return False
        rows = supabase.table("organizations").select("enabled_features").eq("id", org_id).limit(1).execute().data
        feats = rows[0].get("enabled_features") if rows else None
        return feats is None or "notifications" in feats
    except Exception:
        return False


def _notify(ev: dict, now: datetime) -> dict:
    """Fields to store for a red event. One sound per trip + type per COOLDOWN_S
    (a repeat inside it is listed in the pulse silently — never a second ring)."""
    grouped = False
    try:  # the admin switched "Notify admin" off for this type (Edit Logs): listed, never rings
        from log_settings_logic import effective_log_settings
        if effective_log_settings(ev["org_id"]).get(ev["type"], {}).get("notify") is False:
            return {"notified_at": _iso(now), "notify_sound": False, "notify_count": int(ev.get("notify_count") or 0) + 1}
    except Exception:
        pass
    quiet = TYPES.get(ev.get("type"), {}).get("quiet_if")
    if quiet and ev.get("trip_id"):
        # A late ARRIVAL does not ring again when the trip's "running late"
        # warning already rang red: the admin already knows the bus is late.
        try:
            for r in supabase.table(TABLE).select("id, notify_sound").eq("trip_id", ev["trip_id"]).eq("type", quiet)                     .eq("severity", "red").execute().data or []:
                if r.get("notify_sound"):
                    grouped = True
                    break
        except Exception:
            pass
    try:
        q = supabase.table(TABLE).select("id, notified_at, notify_sound").eq("org_id", ev["org_id"]).eq("type", ev["type"])
        q = q.eq("trip_id", ev["trip_id"]) if ev.get("trip_id") else q.eq("driver_id", ev.get("driver_id"))
        for r in q.gte("notified_at", _iso(now - timedelta(seconds=COOLDOWN_S))).execute().data or []:
            if r["id"] != ev.get("id") and r.get("notify_sound"):
                grouped = True
                break
    except Exception:
        pass
    fields = {"notified_at": _iso(now), "notify_sound": not grouped, "notify_count": int(ev.get("notify_count") or 0) + 1}
    if not grouped and _has_bell(ev["org_id"]):
        try:
            from alert_text import type_label
            from notifications_logic import create_notification
            title = f"Urgent: {type_label(ev['type'])}"
            if ev.get("trip_id"):  # the trip's human number (migration 062), e.g. "— TR-1042"
                try:
                    no = (supabase.table("trips").select("trip_no").eq("id", ev["trip_id"]).limit(1).execute().data or [{}])[0].get("trip_no")
                    if no:
                        title += f" — TR-{no}"
                except Exception:
                    pass
            create_notification(ev["org_id"], "manager", None, "safety_event", title,
                                ev.get("message_en"), related_id=ev.get("id"), dedup_key=f"event:{ev.get('id')}:red")
        except Exception as exc:
            log.info("bell notification skipped: %s", str(exc)[:120])
    return fields


def _delivery_wake() -> None:
    """A red event was just notified: the delivery worker (alert_delivery.py)
    sends it to people's browsers / phones / email right away instead of at
    its next pass. Never raises (the ping path must not care)."""
    try:
        import alert_delivery
        alert_delivery.wake()
    except Exception:
        pass


# ── the upsert ──────────────────────────────────────────────────────────────
_TS_FIELDS = ("started_at", "ended_at", "last_seen_at", "peak_at")


def _same(k: str, a, b) -> bool:
    """Equal as stored? Timestamps compare as instants (Postgres and Python
    format them differently), numbers to 0.05."""
    if a is None or b is None:
        return a is b
    if k in _TS_FIELDS:
        return _dt(a) == _dt(b)
    if isinstance(a, (int, float)) and isinstance(b, (int, float)):
        return abs(float(a) - float(b)) < 0.05
    return a == b


def _span(r: dict) -> tuple:
    s = _dt(r.get("started_at"))
    e = _dt(r.get("ended_at")) or _dt(r.get("last_seen_at")) or s
    return s, e


def _fold(primary: dict, others: list) -> dict:
    """Merge rows that turned out to be ONE event into `primary` (worst level,
    earliest level times, all escalations, first notification) and delete them."""
    for o in others:
        primary["severity"] = _max_level(primary.get("severity") or "green", o.get("severity") or "green")
        lv = dict(primary.get("levels") or {})
        for k, c in (o.get("levels") or {}).items():
            if k not in lv or (_dt(c.get("at")) and _dt(lv[k].get("at")) and _dt(c["at"]) < _dt(lv[k]["at"])):
                lv[k] = c
        primary["levels"] = lv
        primary["escalations"] = (primary.get("escalations") or []) + (o.get("escalations") or [])
        if o.get("notified_at") and (not primary.get("notified_at") or _dt(o["notified_at"]) < _dt(primary["notified_at"])):
            primary["notified_at"], primary["notify_sound"] = o["notified_at"], o.get("notify_sound")
        primary["notify_count"] = int(primary.get("notify_count") or 0) + int(o.get("notify_count") or 0)
        primary["alert_ids"] = sorted(set((primary.get("alert_ids") or []) + (o.get("alert_ids") or [])))
        primary["is_read"] = bool(primary.get("is_read")) and bool(o.get("is_read"))
        _delete(o["id"])
    return primary


def record(trip: dict, type_: str, *, start: datetime, end: Optional[datetime] = None, ongoing: bool = False,
           key: Optional[str] = None, match: str = "overlap", samples: Optional[list] = None,
           value: Optional[float] = None, value_at: Optional[datetime] = None,
           peak: Optional[tuple] = None, lat=None, lng=None, end_lat=None, end_lng=None,
           limit_value: Optional[float] = None, limit_source: Optional[str] = None, value_unit: Optional[str] = None,
           metrics: Optional[dict] = None, messages: Optional[tuple] = None, last_seen: Optional[datetime] = None,
           alert_id: Optional[str] = None, fixed: Optional[str] = None, forced: Optional[dict] = None,
           ctx: Optional[dict] = None, source: str = "live", is_read: Optional[bool] = None,
           snapshot: bool = True, now: Optional[datetime] = None) -> Optional[dict]:
    """Insert or update ONE event. Never raises (a failure must never break the
    ping path); returns the stored row or None.

    match='overlap'  the trip's events of this type whose time span overlaps
                     [start, end] are the same real event (an episode that grew,
                     or two rows a late backlog proved to be one) — folded into one
    match='key'      the event identified by `key` (instants, per-assignment)
    match='recent'   the newest event of this type on the trip whose last
                     evidence is within WRONG_WAY_MERGE_S / FLAP_MERGE_S of start
    """
    try:
        if not available():
            return None
        now = now or _now()
        ctx = ctx or _trip_ctx(trip)
        if not ctx.get("org_id"):
            return None
        kind = TYPES.get(type_, {}).get("kind", "episode")
        if type_ == "off_route" and implausible(samples, peak):
            log.info("off_route on trip %s skipped: %s m from the route is corrupt data", ctx.get("trip_id"), peak and peak[0])
            return None
        end = end if end is not None else (None if ongoing else start)
        span_end = end or last_seen or start
        # How far the event is judged: time-driven events grow with the clock
        # while ongoing; ping-driven ones only as far as their last fix (a late
        # backlog must never be judged against "now").
        judge_end = (now if type_ in TIME_DRIVEN else span_end) if ongoing else (end or start)
        rules = org_rules(ctx["org_id"])
        ev_eval = evaluate(type_, rules, start=start, end=judge_end,
                           samples=samples, value=value, value_at=value_at, where=(lat, lng),
                           fixed=fixed if fixed else TYPES.get(type_, {}).get("fixed"), forced=forced)
        # existing rows
        existing: list = []
        if match == "key" and key:
            existing = _select(org_id=ctx["org_id"], event_key=key)
        elif ctx.get("trip_id"):
            rows = _select(trip_id=ctx["trip_id"], type=type_)
            if match == "overlap":
                existing = [r for r in rows if _span(r)[0] is not None and _span(r)[0] <= span_end and start <= _span(r)[1]]
            elif match == "recent":
                gap = FLAP_MERGE_S if type_ == "connection_lost" else WRONG_WAY_MERGE_S
                rows = [r for r in rows if _span(r)[0] is not None and _span(r)[0] <= start
                        and (start - _span(r)[1]).total_seconds() <= gap]
                existing = sorted(rows, key=lambda r: _span(r)[0])[-1:]
        dur = round((judge_end - start).total_seconds(), 1)
        en, ar = messages or (None, None)
        fields = {
            "type": type_, "kind": kind, "status": "ongoing" if ongoing else "ended",
            "started_at": _iso(start), "ended_at": None if ongoing else _iso(end or start), "duration_s": max(0.0, dur),
            "last_seen_at": _iso(last_seen or end or start),
            "lat": lat, "lng": lng, "end_lat": end_lat, "end_lng": end_lng,
            "limit_value": limit_value, "limit_source": limit_source, "value_unit": value_unit or TYPES.get(type_, {}).get("unit"),
            "metrics": metrics or {}, "message_en": en, "message_ar": ar,
        }
        if peak:
            fields.update(peak_value=peak[0], peak_at=_iso(peak[1]), peak_lat=peak[2], peak_lng=peak[3])
        policy = policy_enabled()
        if not existing:
            sev = ev_eval["severity"]
            row = {**ctx, **fields, "event_key": key or f"{type_}:{ctx.get('trip_id') or ctx.get('assignment_id')}:{_iso(start)}",
                   "severity": sev, "levels": ev_eval["levels"], "escalations": [],
                   "context": _context(start, ctx, limit_source), "source": source,
                   "alert_ids": [alert_id] if alert_id else [],
                   "is_read": is_read if is_read is not None else (policy and sev == "green")}
            if snapshot and not ongoing and kind == "episode":
                row["track"] = track_snapshot(ctx.get("trip_id"), start, end)
            res = supabase.table(TABLE).insert(row).execute().data
            stored = res[0] if res else row
            if policy and sev == "red" and source == "live":
                upd = _notify(stored, now)
                _update(stored["id"], upd)
                stored.update(upd)
                _delivery_wake()
            return stored
        # update: one row, the others folded into it
        existing.sort(key=lambda r: (_dt(r.get("created_at")) or now, str(r.get("id"))))
        primary = _fold(dict(existing[0]), existing[1:])
        prev = primary.get("severity") or "green"
        sev = _max_level(prev, ev_eval["severity"])
        levels = dict(primary.get("levels") or {})
        for lv, c in ev_eval["levels"].items():
            if lv not in levels or (_dt(c.get("at")) and _dt(levels[lv].get("at")) and _dt(c["at"]) < _dt(levels[lv]["at"])):
                levels[lv] = c
        upd = {**fields, "severity": sev, "levels": levels, "escalations": primary.get("escalations") or [],
               "alert_ids": sorted(set((primary.get("alert_ids") or []) + ([alert_id] if alert_id else []))),
               "notify_count": primary.get("notify_count") or 0}
        if key:
            upd["event_key"] = key
        elif match == "overlap" and _dt(primary.get("started_at")) != start:
            upd["event_key"] = f"{type_}:{ctx.get('trip_id')}:{_iso(start)}"
        if RANK[sev] > RANK[prev]:
            c = levels.get(sev) or {}
            w_en, w_ar = tx.escalation_line(type_, sev, c.get("by"), c.get("value"), fields["value_unit"], c.get("minutes"))
            upd["escalations"] = upd["escalations"] + [{
                "from": prev, "to": sev, "at": c.get("at"), "lat": c.get("lat"), "lng": c.get("lng"),
                "by": c.get("by"), "value": c.get("value"), "minutes": c.get("minutes"),
                "seen_at": _iso(now), "text_en": w_en, "text_ar": w_ar}]
            if policy:
                upd["is_read"] = False
                if sev == "red" and source == "live":
                    upd.update(_notify({**primary, **upd}, now))
        elif primary.get("is_read") is not None:
            upd["is_read"] = primary.get("is_read")
        was_ended = primary.get("status") == "ended"
        if snapshot and not ongoing and kind == "episode" and (
                not was_ended or not _same("ended_at", primary.get("ended_at"), fields["ended_at"])
                or not _same("started_at", primary.get("started_at"), fields["started_at"])):
            upd["track"] = track_snapshot(ctx.get("trip_id"), start, end)
        sig = ("status", "ended_at", "started_at", "last_seen_at", "severity", "message_en", "message_ar", "peak_value",
               "event_key", "levels", "metrics", "duration_s", "is_read", "lat", "lng")
        if all(_same(k, primary.get(k), upd.get(k, primary.get(k))) for k in sig) and "track" not in upd \
                and len(existing) == 1 and "notified_at" not in upd:
            return primary
        _update(primary["id"], upd)
        primary.update(upd)
        if upd.get("notified_at") and RANK[sev] > RANK[prev]:
            _delivery_wake()
        return primary
    except Exception as exc:
        log.warning("event %s/%s failed: %s", (trip or {}).get("id"), type_, str(exc)[:200])
        return None


# ── type-specific entry points (called by the detectors) ────────────────────
def episode(trip: dict, type_: str, ep: dict, *, limit_value=None, limit_source=None, messages=None,
            metrics: Optional[dict] = None) -> Optional[dict]:
    """A threshold episode from episodes.py (speeding / off_route)."""
    ongoing = not ep.get("closed", True)
    samples = ep.get("samples") or []
    m = {"points": ep.get("points"), "peak_excess": round(float(ep.get("excess") or 0), 1),
         "peak_sustained": peak_sustained(type_, samples), **(metrics or {})}
    if type_ == "speeding" and ep.get("limit"):
        m["peak_pct"] = round((float(ep["peak"]) - float(ep["limit"])) / float(ep["limit"]) * 100.0, 1)
        m["time_over_s"] = time_at_or_above(type_, samples)
    if type_ in GRADED:
        m["rules_v"] = RULES_VERSION if graded_enabled() else 1
        try:
            m["at_yellow_s"] = time_at_yellow_s(type_, org_rules((trip or {}).get("org_id")), samples)
        except Exception:
            pass
    return record(trip, type_, start=ep["start"], end=None if ongoing else ep["end"], ongoing=ongoing,
                  samples=samples, peak=(round(float(ep["peak"]), 1), ep.get("peak_at"), ep.get("peak_lat"), ep.get("peak_lng")),
                  lat=ep.get("start_lat"), lng=ep.get("start_lng"), end_lat=ep.get("end_lat"), end_lng=ep.get("end_lng"),
                  limit_value=limit_value, limit_source=limit_source, metrics=m, messages=messages,
                  last_seen=ep.get("last_seen") or ep.get("end"))


def time_at_or_above(type_: str, samples: list, ladder=(0, 5, 10, 20, 30, 40)) -> dict:
    """Seconds spent at or above each excess step (km/h over the limit) — the
    exposure profile a relative driver evaluation compares across peers."""
    out = {str(x): 0.0 for x in ladder}
    for a, b in zip(samples, samples[1:]):
        dt = (b[0] - a[0]).total_seconds()
        if dt <= 0 or dt > 30:
            continue
        va, vb = sample_value(type_, a), sample_value(type_, b)
        if va is None or vb is None:
            continue
        held = min(va, vb)
        for x in ladder:
            if held >= x:
                out[str(x)] += dt
    return {k: round(v, 1) for k, v in out.items()}


def instant(trip: dict, type_: str, *, at: datetime, key: str, lat=None, lng=None, value=None,
            messages=None, metrics=None, fixed=None, alert_id=None, ctx=None, start=None, end=None) -> Optional[dict]:
    """A one-moment event (trip started / ended, short stop, missed stop).
    start/end: the visit window it summarises (a short stop: arrival -> departure)."""
    return record(trip, type_, start=start or at, end=end or at, ongoing=False, key=key, match="key", value=value, value_at=at,
                  lat=lat, lng=lng, messages=messages, metrics=metrics, fixed=fixed, alert_id=alert_id, ctx=ctx, snapshot=False)


def delete_where(trip_id: str, type_: str, pred=None) -> int:
    """Remove events that turned out not to have happened (a stop_missed later
    upgraded to a visit, a guessed trip end replaced by the real one). Only the
    derived event goes; the raw alerts rows are handled by their own code."""
    n = 0
    for r in _select(trip_id=trip_id, type=type_):
        if pred is None or pred(r):
            _delete(r["id"])
            n += 1
    return n


def ongoing_of(trip_id: str, type_: Optional[str] = None) -> list:
    eq = {"trip_id": trip_id, "status": "ongoing"}
    if type_:
        eq["type"] = type_
    return _select(**eq)


def long_stop(trip: dict, a: dict, b: dict, *, ongoing: bool, near_m: Optional[float], threshold_min) -> Optional[dict]:
    """A stand-still away from the stops (routers/trips._long_stop_events): from
    fix `a` to fix `b`. A stand-still longer than the detector's window keeps the
    start of the event it continues."""
    start, last = a["recorded_dt"], b["recorded_dt"]
    for r in _select(trip_id=trip["id"], type="long_stop"):
        s0, e0 = _span(r)
        if s0 and s0 < start and e0 and (start - e0).total_seconds() <= 60 and gps_close(r, a):
            start = s0
    en, ar = tx.long_stop((last - start).total_seconds(), near_m, ongoing)
    return record(trip, "long_stop", start=start, end=None if ongoing else last, ongoing=ongoing, last_seen=last,
                  lat=a["lat"], lng=a["lng"], end_lat=b["lat"], end_lng=b["lng"],
                  metrics={"near_m": round(near_m, 1) if near_m is not None else None, "threshold_min": threshold_min},
                  messages=(en, ar))


def gps_close(r: dict, p: dict, within_m: float = 60.0) -> bool:
    try:
        import gps_filter
        return gps_filter.haversine_m(float(r["lat"]), float(r["lng"]), float(p["lat"]), float(p["lng"])) <= within_m
    except Exception:
        return False


def offline_gap(trip: dict, a: dict, b: dict) -> Optional[dict]:
    """No location RECORDED between fixes a and b (and no connection-loss event
    covers it — that one carries its own gap)."""
    start, end = a["recorded_dt"], b["recorded_dt"]
    for r in _select(trip_id=trip["id"], type="connection_lost"):
        s0, e0 = _span(r)
        if s0 and s0 - timedelta(minutes=2) <= end and start <= (e0 or end):
            return None
    en, ar = tx.offline(start, end, (end - start).total_seconds())
    return record(trip, "offline", start=start, end=end, lat=a.get("lat"), lng=a.get("lng"),
                  end_lat=b.get("lat"), end_lng=b.get("lng"), metrics={"data_gap_s": round((end - start).total_seconds(), 1)},
                  messages=(en, ar))


def heal_gaps(trip: dict, min_ts: datetime, max_ts: datetime, threshold_s: float) -> None:
    """A late backlog [min_ts, max_ts] landed: re-measure the gaps it overlaps.
    An `offline` event it filled is removed (nothing was missing after all); a
    connection-loss event learns how much was really recorded meanwhile."""
    try:
        for t in ("offline", "connection_lost"):
            for r in _select(trip_id=trip["id"], type=t):
                s0, e0 = _span(r)
                if r.get("status") != "ended" or not s0 or not e0 or s0 > max_ts or e0 < min_ts:
                    continue
                gap = recorded_gap_s(trip["id"], s0, e0)
                if gap is None:
                    continue
                m = dict(r.get("metrics") or {})
                if t == "offline":
                    if gap < threshold_s:
                        _delete(r["id"])
                    continue
                m["data_gap_s"] = gap
                m["buffered"] = max(int(m.get("buffered") or 0), recorded_points(trip["id"], s0, e0))
                en, ar = _conn_messages({"metrics": m}, start=s0, end=e0, ongoing=False, now=e0,
                                        not_restored=bool(m.get("not_restored")))
                if m != (r.get("metrics") or {}):
                    _update(r["id"], {"metrics": m, "message_en": en, "message_ar": ar})
    except Exception as exc:
        log.warning("heal gaps %s failed: %s", trip.get("id"), str(exc)[:160])


def recorded_points(trip_id: str, start: datetime, end: datetime) -> int:
    try:
        import gps_filter
        rows = gps_filter.select_pings_tolerant(
            lambda cols: supabase.table("location_pings").select(cols).eq("trip_id", trip_id)
            .gt("recorded_at", _iso(start)).lt("recorded_at", _iso(end)).limit(TRACK_MAX))
        return len(gps_filter.clean_pings(rows))
    except Exception:
        return 0


def wrong_way(trip: dict, at: datetime, *, back_m: Optional[float], lat=None, lng=None, route_name: Optional[str] = None,
              confidence: Optional[str] = None) -> Optional[dict]:
    """Each wrong-way decision of the stop progression; detections within
    WRONG_WAY_MERGE_S of each other are ONE event that grows (ongoing until the
    sweeper sees none for that long)."""
    start, peak = at, back_m
    rows = [r for r in _select(trip_id=trip["id"], type="wrong_way")
            if _span(r)[0] and _span(r)[0] <= at and (at - _span(r)[1]).total_seconds() <= WRONG_WAY_MERGE_S]
    m = {"route_name": route_name, "confidence": confidence, "detections": 1}
    if rows:
        r = sorted(rows, key=lambda x: _span(x)[0])[-1]
        start = _span(r)[0]
        pm = r.get("metrics") or {}
        m["detections"] = int(pm.get("detections") or 1) + 1
        if r.get("peak_value") is not None:
            peak = max(float(r["peak_value"]), float(back_m or 0))
        lat, lng = r.get("lat"), r.get("lng")
    m["back_m"] = peak
    en, ar = tx.wrong_way(route_name, start, at, peak, True)
    return record(trip, "wrong_way", start=start, ongoing=True, last_seen=at, value=peak or 0.0, value_at=at,
                  peak=(peak, at, lat, lng) if peak is not None else None, lat=lat, lng=lng, metrics=m, messages=(en, ar),
                  key=rows and sorted(rows, key=lambda x: _span(x)[0])[-1]["event_key"] or None,
                  match="key" if rows else "overlap")


# ── lifecycle hooks (trip_lifecycle.py) ─────────────────────────────────────
def on_log_point(trip: dict, type_: str, *, occurred_at: datetime, lat=None, lng=None, params: Optional[dict] = None,
                 messages: tuple = (None, None), alert_id: Optional[str] = None) -> None:
    """The four lifecycle log points -> events. Never raises."""
    try:
        p = params or {}
        if type_ == "trip_started":
            instant(trip, "trip_started", at=occurred_at, key=f"trip_started:{trip['id']}", lat=lat, lng=lng,
                    messages=messages, metrics={"start_mode": p.get("start_mode") or "manual"}, alert_id=alert_id)
            close_not_started(trip, occurred_at)
        elif type_ == "trip_ended":
            reason = p.get("reason") or "uncertain"
            instant(trip, "trip_ended", at=occurred_at, key=f"trip_ended:{trip['id']}", lat=lat, lng=lng, messages=messages,
                    metrics={"reason": reason, "gap_min": p.get("gap_min")}, fixed=END_REASON_LEVEL.get(reason, "green"),
                    alert_id=alert_id)
            close_trip(trip, occurred_at)
        elif type_ == "connection_lost":
            connection_lost_opened(trip, occurred_at, lat=lat, lng=lng, params=p, alert_id=alert_id)
        elif type_ == "connection_restored":
            connection_restored(trip, occurred_at, params=p, alert_id=alert_id)
    except Exception as exc:
        log.warning("on_log_point %s/%s failed: %s", trip.get("id"), type_, str(exc)[:160])


def update_instant_metrics(r: dict, metrics: dict) -> None:
    """Store new metrics on an existing event row (no re-judging)."""
    if r.get("id"):
        _update(r["id"], {"metrics": metrics})
        r["metrics"] = metrics


def update_instant(trip_id: str, type_: str, fields: dict) -> None:
    for r in _select(trip_id=trip_id, type=type_):
        _update(r["id"], fields)


def _conn_messages(r: dict, *, start, end, ongoing, now, not_restored=False) -> tuple:
    m = r.get("metrics") or {}
    dur = ((now if ongoing else end) - start).total_seconds()
    return tx.connection_lost(start, end, dur, ongoing=ongoing, place=m.get("place"), buffered=int(m.get("buffered") or 0),
                              app_alive=bool(m.get("app_alive")), gps_off=bool(m.get("gps_off")),
                              no_fix_yet=bool(m.get("no_fix_yet")), not_restored=not_restored,
                              data_gap_s=m.get("data_gap_s"), cause=m.get("cause"), cause_evidence=m.get("cause_evidence"))


# ── silence causes: ONE verdict (silence.py) for every connection / location gap ──
def _silence_verdict(trip_id: Optional[str], start: datetime, end: Optional[datetime], *, ongoing: bool,
                     now: Optional[datetime] = None, data: Optional[dict] = None) -> tuple:
    """(verdict, data) for the silence [start, end]; data is the trip's loaded
    evidence (reused across the trip's events). Never raises."""
    try:
        import silence
        if not trip_id or not (silence.enabled() and pc.enabled()):
            return None, data
        if data is None:
            data = silence.load(trip_id, fixes=not ongoing)  # a live silence has no points to check
        return silence.for_window(data, start, end, ongoing=ongoing, now=now or _now()), data
    except Exception as exc:
        log.warning("silence verdict %s failed: %s", trip_id, str(exc)[:160])
        return None, data


def _with_verdict(m: dict, v: Optional[dict]) -> dict:
    """Store the shared verdict on an event's metrics. With no verdict, a cause
    the data no longer supports (an earlier verdict from check-ins or points)
    is dropped; a phone's own report stays."""
    m = dict(m or {})
    if not v:
        return m
    if v.get("code"):
        m["cause"], m["cause_basis"], m["cause_evidence"] = v["code"], v.get("basis"), v.get("evidence") or {}
    elif m.get("cause_basis") in ("heartbeats", "fixes"):
        for k in ("cause", "cause_basis", "cause_evidence"):
            m.pop(k, None)
    return m


def reclassify_silences(trip: dict, *, now: Optional[datetime] = None, data: Optional[dict] = None,
                        only_ids: Optional[set] = None) -> int:
    """Give every connection-loss / no-location event of the trip the shared
    silence verdict from ALL its stored evidence (points, check-ins, the
    phone's reports). Stronger evidence replaces weaker. Returns events changed."""
    now = now or _now()
    n = 0
    rows = [r for t in ("connection_lost", "gps_lost", "offline") for r in _select(trip_id=trip["id"], type=t)]
    if data is None and any(r.get("status") != "ongoing" for r in rows):
        try:
            import silence
            data = silence.load(trip["id"])  # ended silences need the points too
        except Exception:
            data = None
    for r in rows:
        if only_ids and r["id"] not in only_ids:
            continue
        s, e = _span(r)
        if s is None:
            continue
        ongoing = r.get("status") == "ongoing"
        v, data = _silence_verdict(trip["id"], s, None if ongoing else e, ongoing=ongoing, now=now, data=data)
        if v is None:
            continue
        m = _with_verdict(r.get("metrics") or {}, v)
        if r["type"] == "connection_lost":
            en, ar = _conn_messages({"metrics": m}, start=s, end=e, ongoing=ongoing, now=now,
                                    not_restored=bool(m.get("not_restored")))
        elif r["type"] == "gps_lost":
            en, ar = tx.gps_lost(s, e, ((now if ongoing else e) - s).total_seconds(), ongoing,
                                 cause=m.get("cause"), cause_evidence=m.get("cause_evidence"))
        else:
            en, ar = r.get("message_en"), r.get("message_ar")
            said = tx._silence_words(m.get("cause"), m.get("cause_evidence"), ongoing)
            if said and en and " — " not in en:
                en, ar = f"{en} — {said[0]}", f"{ar} — {said[1]}"
        if (m.get("cause") == (r.get("metrics") or {}).get("cause") and en == r.get("message_en")
                and ar == r.get("message_ar") and m == (r.get("metrics") or {})):
            continue
        _update(r["id"], {"metrics": m, "message_en": en, "message_ar": ar})
        n += 1
    return n


def connection_lost_opened(trip: dict, at: datetime, *, lat=None, lng=None, params: Optional[dict] = None,
                           alert_id: Optional[str] = None, now: Optional[datetime] = None) -> Optional[dict]:
    now = now or _now()
    p = params or {}
    place = p.get("place")
    metrics = {"place": place, "app_alive": bool(p.get("app_alive")), "silent_since": p.get("silent_since"),
               "no_fix_yet": bool(p.get("no_fix_yet"))}
    if p.get("cause"):  # what the phone itself last reported (phone_cause.py)
        metrics["cause"] = p["cause"]
        metrics["cause_evidence"] = p.get("cause_evidence") or {}
    # Flapping: lost again within FLAP_MERGE_S of coming back = the same event, reopened.
    prev = None
    for r in _select(trip_id=trip["id"], type="connection_lost"):
        s, e = _span(r)
        if r.get("status") == "ended" and e and 0 <= (at - e).total_seconds() <= FLAP_MERGE_S:
            prev = r
    start = _dt(prev["started_at"]) if prev else at
    if prev:
        pm = prev.get("metrics") or {}
        metrics = {**pm, **{k: v for k, v in metrics.items() if v}, "interruptions": int(pm.get("interruptions") or 1) + 1}
        metrics["buffered"] = pm.get("buffered")
        if pm.get("cause") and pc.rank(pm.get("cause")) <= pc.rank(metrics.get("cause")):
            metrics["cause"], metrics["cause_evidence"] = pm["cause"], pm.get("cause_evidence") or {}
    v, _ = _silence_verdict(trip.get("id"), start, None, ongoing=True, now=now)
    metrics = _with_verdict(metrics, v)
    en, ar = _conn_messages({"metrics": metrics}, start=start, end=None, ongoing=True, now=now)
    return record(trip, "connection_lost", start=start, ongoing=True, key=prev["event_key"] if prev else None,
                  match="key" if prev else "overlap", lat=lat if not prev else prev.get("lat"),
                  lng=lng if not prev else prev.get("lng"), metrics=metrics, messages=(en, ar), last_seen=at,
                  alert_id=alert_id, now=now)


def connection_restored(trip: dict, at: datetime, *, params: Optional[dict] = None, alert_id: Optional[str] = None,
                        now: Optional[datetime] = None) -> Optional[dict]:
    """Close the open connection-loss event: lost at X, back at Y, gap Z (and how
    many points the phone recorded meanwhile — the bus was tracked, just late)."""
    now = now or _now()
    p = params or {}
    rows = [r for r in _select(trip_id=trip["id"], type="connection_lost")
            if r.get("status") == "ongoing" or (r.get("metrics") or {}).get("not_restored")]
    if not rows:
        return None
    r = sorted(rows, key=lambda x: _dt(x["started_at"]))[-1]
    start = _dt(r["started_at"])
    m = {**(r.get("metrics") or {}), "buffered": int(p.get("buffered") or 0) + int((r.get("metrics") or {}).get("buffered") or 0),
         "restored_at": _iso(at), "not_restored": False}
    gap = recorded_gap_s(trip["id"], start, at)
    if gap is not None:
        m["data_gap_s"] = gap
    m["buffered"] = max(int(m.get("buffered") or 0), recorded_points(trip["id"], start, at))
    v, _ = _silence_verdict(trip["id"], start, at, ongoing=False, now=now)
    m = _with_verdict(m, v)
    en, ar = _conn_messages({"metrics": m}, start=start, end=at, ongoing=False, now=now)
    return record(trip, "connection_lost", start=start, end=at, key=r["event_key"], match="key", lat=r.get("lat"), lng=r.get("lng"),
                  metrics=m, messages=(en, ar), alert_id=alert_id, now=now)


def recorded_gap_s(trip_id: str, start: datetime, end: datetime) -> Optional[float]:
    """Longest stretch with NO recorded fix inside [start, end] — 0-ish when the
    phone kept recording offline and uploaded everything later."""
    try:
        import gps_filter
        rows = gps_filter.select_pings_tolerant(
            lambda cols: supabase.table("location_pings").select(cols).eq("trip_id", trip_id)
            .gte("recorded_at", _iso(start - timedelta(seconds=1))).lte("recorded_at", _iso(end)).order("recorded_at", desc=False).limit(TRACK_MAX))
        ts = [start] + [_dt(x["recorded_at"]) for x in gps_filter.clean_pings(rows)] + [end]
        ts.sort()
        return round(max((b - a).total_seconds() for a, b in zip(ts, ts[1:])), 1)
    except Exception:
        return None


def _phone_beats(trip_id: str, since: datetime) -> list:
    """The trip's heartbeats that carry the phone's state (061), from `since`
    (minus a margin: an exit record rides on the first beat after a restart)."""
    try:
        import trip_lifecycle as lc
        if not lc.has_col("trip_heartbeats", "phone"):
            return []
        rows = (
            supabase.table("trip_heartbeats").select("sent_at, net_state, phone").eq("trip_id", trip_id)
            .gte("sent_at", _iso(since - timedelta(minutes=2))).order("sent_at", desc=False).limit(2000).execute().data
        ) or []
        return [r for r in rows if isinstance(r.get("phone"), dict)]
    except Exception:
        return []


def apply_phone_cause(trip: dict, beats: Optional[list] = None, now: Optional[datetime] = None) -> int:
    """Heartbeats with the phone's own state arrived (live or as an offline
    backlog): re-judge every connection-loss / no-location event of the trip
    with the shared silence verdict (silence.py) — the queued check-ins are
    stored by now, so a silence they do not cover proves the app was closed.
    Stronger evidence replaces weaker; nothing is guessed. Returns events updated."""
    if not pc.enabled():
        return 0
    try:
        return reclassify_silences(trip, now=now)
    except Exception as exc:
        log.warning("phone cause %s failed: %s", trip.get("id"), str(exc)[:160])
        return 0


def gps_off_on_connection_lost(trip: dict, since: datetime) -> bool:
    """anomalies.gps_lost merged into a connection_lost at the same moment: mark it."""
    for r in _select(trip_id=trip["id"], type="connection_lost"):
        s = _dt(r.get("started_at"))
        if s and abs((s - since).total_seconds()) <= 120 and r.get("status") == "ongoing":
            m = {**(r.get("metrics") or {}), "gps_off": True, "app_alive": True}
            v, _ = _silence_verdict(trip.get("id"), s, None, ongoing=True)
            m = _with_verdict(m, v)
            en, ar = _conn_messages({"metrics": m}, start=s, end=None, ongoing=True, now=_now())
            _update(r["id"], {"metrics": m, "message_en": en, "message_ar": ar})
            return True
    return False


def gps_lost_opened(trip: dict, since: datetime, *, alert_id: Optional[str] = None, metrics: Optional[dict] = None) -> Optional[dict]:
    now = _now()
    v, _ = _silence_verdict(trip.get("id"), since, None, ongoing=True, now=now)
    metrics = _with_verdict(metrics or {}, v)
    en, ar = tx.gps_lost(since, None, (now - since).total_seconds(), True, cause=metrics.get("cause"),
                         cause_evidence=metrics.get("cause_evidence"))
    return record(trip, "gps_lost", start=since, ongoing=True, key=f"gps_lost:{trip['id']}:{_iso(since)}", match="key",
                  metrics=metrics or {}, messages=(en, ar), last_seen=now, alert_id=alert_id, now=now)


def on_fixes_resumed(trip: dict, first_fix_at: datetime) -> None:
    """New accepted fixes after an app-alive-no-GPS spell: that episode ends."""
    for r in ongoing_of(trip["id"], "gps_lost"):
        s = _dt(r["started_at"])
        end = max(s, first_fix_at)
        m = r.get("metrics") or {}
        v, _ = _silence_verdict(trip.get("id"), s, end, ongoing=False)
        m = _with_verdict(m, v)
        en, ar = tx.gps_lost(s, end, (end - s).total_seconds(), False, cause=m.get("cause"), cause_evidence=m.get("cause_evidence"))
        record(trip, "gps_lost", start=s, end=end, key=r["event_key"], match="key", metrics=m,
               messages=(en, ar))


def close_trip(trip: dict, at: datetime) -> None:
    """The trip ended: nothing on it can still be going on. A connection that
    never came back ends with the trip ('did not come back')."""
    for r in ongoing_of(trip["id"]):
        try:
            _close(trip, r, at, reason="trip_ended")
        except Exception as exc:
            log.warning("close %s failed: %s", r.get("id"), str(exc)[:160])
    if os.getenv("SILENCE_CLIP_AT_END", "1") != "0":
        _clip_silences(trip, at)


def _clip_silences(trip: dict, at: datetime) -> None:
    """A silence cannot outlast its trip. When the end is (re)decided from a late
    backlog (12 Dec 2026: closed at 9:22 PM for silence, then the uploaded points
    showed the bus parked at 10:09 PM), a connection loss that was 'restored'
    only after the end (11:57 PM, when the phone came back) is cut at the end,
    and its cause is judged again on the trip's own window: the phone recorded
    every 5 s up to the end, so only the network was down."""
    for t in ("connection_lost", "gps_lost"):
        for r in _select(trip_id=trip["id"], type=t):
            if r.get("status") == "ongoing":
                continue
            s, e = _span(r)
            if s is None or e is None or e <= at or s >= at:
                continue
            try:
                m = {k: v for k, v in (r.get("metrics") or {}).items()
                     if k not in ("cause", "cause_basis", "cause_evidence", "data_gap_s")}
                m["clipped_at_end"] = True
                m["restored_after_end_at"] = _iso(e)
                gap = recorded_gap_s(trip["id"], s, at)
                if gap is not None:
                    m["data_gap_s"] = gap
                if t == "connection_lost":
                    m["buffered"] = recorded_points(trip["id"], s, at)
                    m["not_restored"] = True  # it came back only after the trip had ended
                v, _ = _silence_verdict(trip["id"], s, at, ongoing=False)
                m = _with_verdict(m, v)
                if t == "connection_lost":
                    en, ar = _conn_messages({"metrics": m}, start=s, end=at, ongoing=False, now=at,
                                            not_restored=bool(m.get("not_restored")))
                else:
                    en, ar = tx.gps_lost(s, at, (at - s).total_seconds(), False, cause=m.get("cause"),
                                         cause_evidence=m.get("cause_evidence"))
                record(trip, t, start=s, end=at, key=r["event_key"], match="key", lat=r.get("lat"), lng=r.get("lng"),
                       metrics=m, messages=(en, ar), now=at)
            except Exception as exc:
                log.warning("clip %s failed: %s", r.get("id"), str(exc)[:160])


def _close(trip: dict, r: dict, at: datetime, *, reason: str) -> None:
    s = _dt(r["started_at"])
    t = r["type"]
    m = dict(r.get("metrics") or {})
    if t == "connection_lost":
        end = max(s, at)
        m["not_restored"] = True
        v, _ = _silence_verdict(trip.get("id"), s, end, ongoing=False)
        m = _with_verdict(m, v)
        en, ar = _conn_messages({"metrics": m}, start=s, end=end, ongoing=False, now=end, not_restored=True)
    elif t == "gps_lost":
        end = max(s, at)
        v, _ = _silence_verdict(trip.get("id"), s, end, ongoing=False)
        m = _with_verdict(m, v)
        en, ar = tx.gps_lost(s, end, (end - s).total_seconds(), False, cause=m.get("cause"), cause_evidence=m.get("cause_evidence"))
    else:  # ping-driven episodes end at their last evidence; their text has no "so far" any more
        end = _dt(r.get("ended_at")) or _dt(r.get("last_seen_at")) or s
        en = (r.get("message_en") or "").replace(" so far", "")
        ar = (r.get("message_ar") or "").replace(" حتى الآن", "")
        if t == "long_stop":
            en, ar = tx.long_stop((end - s).total_seconds(), m.get("near_m"), False)
        elif t == "wrong_way":
            en, ar = tx.wrong_way(m.get("route_name"), s, end, m.get("back_m"), False)
        elif t == "running_late":
            pk = r.get("peak_value")
            en, ar = tx.running_late(float(pk or 0) * 60.0, None, None, None, ongoing=False, start=s, end=end,
                                     peak_s=float(pk or 0) * 60.0, peak_name=m.get("peak_stop_name"))
    m["closed_by"] = reason
    record(trip, t, start=s, end=end, key=r["event_key"], match="key", lat=r.get("lat"), lng=r.get("lng"),
           end_lat=r.get("end_lat"), end_lng=r.get("end_lng"), limit_value=r.get("limit_value"),
           limit_source=r.get("limit_source"), metrics=m, messages=(en, ar),
           peak=(r.get("peak_value"), _dt(r.get("peak_at")), r.get("peak_lat"), r.get("peak_lng")) if r.get("peak_value") is not None else None,
           value=r.get("peak_value") if t == "wrong_way" else None, value_at=_dt(r.get("peak_at")))


# ── trip not started (anomalies.py) ─────────────────────────────────────────
def not_started(a: dict, due_local: datetime, *, now: datetime, window_end: datetime, route_name: Optional[str],
                moved_at: Optional[datetime] = None, moved_from: Optional[str] = None, threshold_min=None) -> Optional[dict]:
    """The assignment's trip is late (an ONGOING event that grows with the delay)."""
    key = f"trip_not_started:{a['id']}:{due_local.date().isoformat()}"
    late = max(0.0, (now - due_local).total_seconds())
    have = _select(org_id=a["org_id"], event_key=key)
    m = dict((have[0].get("metrics") or {}) if have else {})
    if have and have[0].get("status") == "ended":
        return have[0]  # the trip started (or the window closed) — never reopen
    m.update({"assignment_id": a["id"], "due_at": _iso(due_local), "window_end": _iso(window_end), "route_name": route_name,
              "late_s": round(late, 1), "threshold_min": threshold_min})
    if moved_at is not None:
        m.update({"moved_at": _iso(moved_at), "moved_from": moved_from})
    forced = None
    if m.get("moved_at"):
        mt = _dt(m["moved_at"])
        forced = {"red": {"at": mt, "by": "moved", "lat": None, "lng": None}}
    en, ar = tx.trip_not_started(route_name, due_local, late, ongoing=True,
                                 moved_from=m.get("moved_from"), moved_at=_dt(m.get("moved_at")))
    ctx = {"org_id": a["org_id"], "trip_id": None, "driver_id": a.get("driver_id"), "vehicle_id": a.get("vehicle_id"),
           "route_id": a.get("route_id"), "assignment_id": a["id"]}
    return record({}, "trip_not_started", start=due_local, ongoing=True, key=key, match="key", metrics=m, messages=(en, ar),
                  forced=forced, ctx=ctx, last_seen=now, now=now)


def close_not_started(trip: dict, started_at: datetime) -> None:
    """A trip started for an assignment that was running late: the late-start
    event ends ('started 23 min late') and is linked to the trip."""
    aid = trip.get("assignment_id")
    if not aid:
        aid = _trip_ctx(trip).get("assignment_id")
    if not aid:
        return
    for r in _select(assignment_id=aid, type="trip_not_started", status="ongoing"):
        due = _dt((r.get("metrics") or {}).get("due_at")) or _dt(r["started_at"])
        m = {**(r.get("metrics") or {}), "started_at": _iso(started_at), "late_s": round(max(0.0, (started_at - due).total_seconds()), 1)}
        en, ar = tx.trip_not_started(m.get("route_name"), due, m["late_s"], ongoing=False, started_at=started_at,
                                     moved_from=m.get("moved_from"), moved_at=_dt(m.get("moved_at")))
        ctx = {k: r.get(k) for k in ("org_id", "driver_id", "vehicle_id", "route_id", "assignment_id")}
        ctx["trip_id"] = trip.get("id")
        forced = {"red": {"at": _dt(m["moved_at"]), "by": "moved", "lat": None, "lng": None}} if m.get("moved_at") else None
        record({}, "trip_not_started", start=_dt(r["started_at"]), end=max(_dt(r["started_at"]), started_at), key=r["event_key"],
               match="key", metrics=m, messages=(en, ar), ctx=ctx, forced=forced, snapshot=False)


# ── the periodic pass (trip_lifecycle sweeper, every 30 s) ──────────────────
def sweep(now: Optional[datetime] = None, only_trip_ids: Optional[set] = None) -> dict:
    """Events that grow with TIME, not with fixes: a connection still lost, an
    app still without GPS, a trip still not started — re-judged so an ongoing
    event escalates the moment it crosses a level; stale episodes are closed."""
    out = {"checked": 0, "updated": 0, "closed": 0}
    if not available():
        return out
    now = now or _now()
    try:
        rows = supabase.table(TABLE).select(ROW_COLS).eq("status", "ongoing").limit(1000).execute().data or []
    except Exception as exc:
        log.warning("event sweep failed: %s", str(exc)[:160])
        return out
    if only_trip_ids is not None:
        rows = [r for r in rows if r.get("trip_id") in only_trip_ids]
    trip_ids = list({r["trip_id"] for r in rows if r.get("trip_id")})
    trips: dict = {}
    if trip_ids:
        try:
            for t in supabase.table("trips").select("id, org_id, driver_id, vehicle_id, route_id, assignment_id, status, ended_at, last_fix_at").in_("id", trip_ids).execute().data or []:
                trips[t["id"]] = t
        except Exception:
            pass
    for r in rows:
        out["checked"] += 1
        try:
            t = r["type"]
            trip = trips.get(r.get("trip_id")) or {"id": r.get("trip_id"), "org_id": r["org_id"]}
            s = _dt(r["started_at"])
            m = dict(r.get("metrics") or {})
            ended_trip = trip.get("status") in ("completed", "cancelled")
            if ended_trip and r.get("trip_id"):
                _close(trip, r, _dt(trip.get("ended_at")) or now, reason="trip_ended")
                out["closed"] += 1
                continue
            if t in ("connection_lost", "gps_lost"):  # the live verdict follows the check-ins
                v, _ = _silence_verdict(r.get("trip_id"), s, None, ongoing=True, now=now)
                m = _with_verdict(m, v)
            if t == "connection_lost":
                en, ar = _conn_messages({"metrics": m}, start=s, end=None, ongoing=True, now=now)
                res = record(trip, t, start=s, ongoing=True, key=r["event_key"], match="key", lat=r.get("lat"), lng=r.get("lng"),
                             metrics=m, messages=(en, ar), last_seen=_dt(r.get("last_seen_at")), now=now)
            elif t == "gps_lost":
                en, ar = tx.gps_lost(s, None, (now - s).total_seconds(), True, cause=m.get("cause"),
                                     cause_evidence=m.get("cause_evidence"))
                res = record(trip, t, start=s, ongoing=True, key=r["event_key"], match="key", metrics=m, messages=(en, ar),
                             last_seen=now, now=now)
            elif t == "trip_not_started":
                due = _dt(m.get("due_at")) or s
                wend = _dt(m.get("window_end"))
                ctx = {k: r.get(k) for k in ("org_id", "trip_id", "driver_id", "vehicle_id", "route_id", "assignment_id")}
                forced = {"red": {"at": _dt(m["moved_at"]), "by": "moved", "lat": None, "lng": None}} if m.get("moved_at") else None
                if wend and now >= wend:  # never started within its window
                    m["late_s"] = round((wend - due).total_seconds(), 1)
                    m["never_started"] = True
                    en, ar = tx.trip_not_started(m.get("route_name"), due, m["late_s"], ongoing=False,
                                                 moved_from=m.get("moved_from"), moved_at=_dt(m.get("moved_at")))
                    res = record({}, t, start=s, end=wend, key=r["event_key"], match="key", metrics=m, messages=(en, ar),
                                 ctx=ctx, forced=forced, snapshot=False, now=now)
                    out["closed"] += 1
                else:
                    m["late_s"] = round((now - due).total_seconds(), 1)
                    en, ar = tx.trip_not_started(m.get("route_name"), due, m["late_s"], ongoing=True,
                                                 moved_from=m.get("moved_from"), moved_at=_dt(m.get("moved_at")))
                    res = record({}, t, start=s, ongoing=True, key=r["event_key"], match="key", metrics=m, messages=(en, ar),
                                 ctx=ctx, forced=forced, last_seen=now, now=now)
            elif t == "wrong_way":
                last = _dt(r.get("last_seen_at")) or s
                if (now - last).total_seconds() >= WRONG_WAY_MERGE_S:
                    _close(trip, r, last, reason="no_longer_seen")
                    out["closed"] += 1
                continue
            elif t == "running_late":
                # Still late while no fix arrives: the delay grows with the clock
                # (schedule.py re-judges it; never closed for missing fixes).
                try:
                    import schedule as sched
                    res = sched.sweep_running_late(trip, r, now)
                except Exception as exc:
                    log.warning("running_late sweep %s failed: %s", r.get("id"), str(exc)[:160])
                    res = None
            else:  # speeding / off_route / long_stop: fed by fixes; closed when the fixes stop
                last = _dt(r.get("last_seen_at")) or s
                if (now - last).total_seconds() >= STALE_S:
                    _close(trip, r, last, reason="no_new_fixes")
                    out["closed"] += 1
                continue
            if res is not None:
                out["updated"] += 1
        except Exception as exc:
            log.warning("event sweep %s failed: %s", r.get("id"), str(exc)[:160])
    return out
