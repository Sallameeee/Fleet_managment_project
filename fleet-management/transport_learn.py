"""TRANSPORT MODULE — what the company's own old lists teach the system.

  read(...)    the text of a distribution exactly as it was sent on WhatsApp -> one line per trip: hour, zones, driver.
               What is not clear is asked, never guessed, and an answer is remembered for the next list.
  save(...)    keeps the lines in tr_learned. The hours of a list replace the same hours that were known before,
               so the same list twice counts once, and a day may come in two or three messages.
  past(...)    everything known about who drove what before a day: the company's lists, and the days of this system
               that are over. Where both exist, the company's own list wins.
  habits(...)  how often each driver goes to each zone, for the engine and for the driver's page.
  usual(...)   the hour each driver starts and ends at and how many trips he has, for the engine.
  gaps(...)    the drivers whose written hours are far from the hours they really had. Only a person changes them (set_hours).

A driver who is not one of ours is kept with the name the company wrote, only to offer it again (transport_hired). Nothing here changes a trip,
starts a plan or tells anybody anything. A test day teaches nothing once it is taken back: only lists are stored,
the system's own days are read again every time.
"""

from __future__ import annotations

import math
import re
import time
from collections import Counter
from datetime import date, timedelta
from difflib import SequenceMatcher
from statistics import median
from typing import Optional

import transport_core as tc
import transport_sheet as sheet
from database import supabase

SYSTEM_DAYS = 45                       # how far back the system's own days are read
USUAL_DAYS = 14                        # a driver's normal day is read from this many of his last days
FRESH = 0.97                           # each day further back counts this much of the day after it
MAX_TEXT = 60_000
_KIND = {"حضور": "in", "الحضور": "in", "انصراف": "out", "الانصراف": "out"}
_HEAD = re.compile(r"^(?:ال)?(حضور|انصراف)(?: (?:ورديه|الورديه|الساعه|ساعه|وردي))? (\d{1,2})(?: (\d{2}))?(?: (ص|م|ظ|صباح\w*|مساء?\w*|ظهرا?|عصرا?|ليلا?|فجرا?|(?:منتصف|نص) الليل|am|pm))?$")
_TITLE = re.compile(r"^(?:ال)?(حضور|انصراف)(?:ات)?\b")
_NIGHT = "بعد منتصف الليل"
_CHAT = re.compile(r"^\s*\[?\d{1,2}[/.\-]\d{1,2}[/.\-]\d{2,4}[,،]?\s+\d{1,2}:\d{2}[^\]\-:]*[\]\-:]\s*(?:[^:\n]{1,60}:\s?)?")
_FOR = re.compile(r" (?:مكان|بدل|بدلا من) ")             # "somebody in place of somebody": the first one worked, the second one did not
_ROAD_TO = {"الشروق": ("دائري", "الدائري", "عبور", "العبور")}      # the road before a zone's name is the way there, not a zone of its own
_NO_NAME = {"باص", "باصات", "الباص", "اتوبيس", "ميكروباص", "عربيه", "سياره", "بدون", "سايق", "سواق"}


def norm(s) -> str:
    """As names are compared everywhere, with a digit that is glued to a word set apart."""
    return re.sub(r"(?<=[^\W\d])(?=\d)|(?<=\d)(?=[^\W\d])", " ", tc.norm(s))


# ── places ──────────────────────────────────────────────────────────────────
def _forms(w: str) -> set:
    """The short ways a zone's name is written: ح for حدائق, م for مدينة, with or without ال."""
    out = {w}
    for a, b in (("حدايق ", "ح "), ("مدينه ", "م ")):                 # as norm writes them
        out |= {x.replace(a, b, 1) for x in out if x.startswith(a)}
    out |= {x[2:] for x in out if x.startswith("ال") and len(x) > 4} | {"ال" + x for x in out if not x.startswith("ال") and " " not in x}
    return {x for x in out if len(x) > 1}


class Reader:
    """Reads lines for one company and one work site."""

    def __init__(self, refs: tc.Refs, site_id: str, said: dict):
        self.refs, self.said = refs, said
        self.zones = sheet.zones_of(refs, site_id)
        words: dict = {}
        full = {norm(z["name"]) for z in self.zones.values()}

        def add(w: str, zs: frozenset, sure: bool) -> None:
            k = w.replace(" ", "")
            if k and (sure or k not in words):
                words[k] = zs if sure or words.get(k, zs) == zs else frozenset()
        for sure in (True, False):
            for z in self.zones.values():
                one = frozenset([z["id"]])
                for w in [z["name"], *(z.get("aliases") or [])]:
                    n = norm(w)
                    if sure:
                        add(n, one, True)
                    else:
                        parts = [p for p in re.split(r" و(?=\S)", n)] if " و" in n else []
                        for x in {n, *(p for p in parts if p not in full)}:
                            for f in _forms(x):
                                add(f, one, False)
                            for road in _ROAD_TO.get(x, ()):
                                add(norm(f"{road} {x}"), one, False)
        self.not_now = set()                                 # a place the person passed over this time
        for (kind, w), m in said.items():
            zs = frozenset(z for z in m.get("zones") or [] if z in self.zones)
            if kind == "place" and zs:
                words[w.replace(" ", "")] = zs
            elif kind == "place" and m.get("skip"):
                self.not_now.add(w)
        self.words = {k: v for k, v in words.items() if v}
        self.longest = max((len(k) for k in self.words), default=0)
        self.details = {w for (k, w) in said if k == "detail"}
        self.names = {}
        self.drivers = [d for d in refs.drivers.values() if d["status"] != "removed"]
        for d in self.drivers:
            for w in [*(d.get("name_aliases") or []), d["name"]]:
                if norm(w):
                    self.names[norm(w).replace(" ", "")] = d["id"]

    def _atom(self, t: list) -> Optional[tuple]:
        """(zones, how many words) of the longest place these words begin with."""
        best, s = None, ""
        for i, w in enumerate(t):
            s += w
            if len(s) > self.longest:
                break
            if s in self.words:
                best = self.words[s], i + 1
        return best

    def place(self, t: list) -> Optional[tuple]:
        """(zones, how many words): one place, or several joined with و."""
        got = self._atom(t)
        if not got:
            return None
        zs, n = got
        while n < len(t):
            more = self._atom([t[n][1:], *t[n + 1:]]) if t[n].startswith("و") and len(t[n]) > 1 else self._atom(t[n + 1:]) if t[n] == "و" else None
            if not more:
                break
            zs, n = zs | more[0], n + more[1] + (t[n] == "و")
        return zs, n

    def who(self, t: list) -> dict:
        """{driver} one of ours or None, {said} the name as written, {ask} the drivers it could be, {instead} the driver he works in place of."""
        two = _FOR.split(" ".join(t), 1)
        if len(two) == 2 and two[0].strip():
            x, y = self.who(two[0].split()), self.who(two[1].split())
            return {**x, "instead": {"driver": y["driver"], "said": y["said"]}} if y["said"] else x
        t = [w for w in t if w not in _NO_NAME]
        while t and t[-1] in self.details:
            k = " ".join(t)
            if k.replace(" ", "") in self.names or ("driver", k) in self.said:
                break
            t = t[:-1]
        if not t:
            return {"driver": None, "said": ""}
        w = " ".join(t)
        if ("driver", w) in self.said:
            i = self.said["driver", w].get("driver")
            return {"driver": i if i in self.refs.drivers else None, "said": w}
        got = self.names.get(w.replace(" ", ""))
        if got:
            return {"driver": got, "said": w}
        near = []
        for d in self.drivers:
            for x in {norm(d["name"]), *(norm(a) for a in d.get("name_aliases") or [])}:
                y = x.split()
                if y and (t[:len(y)] == y or y[:len(t)] == t or SequenceMatcher(None, x.replace(" ", ""), w.replace(" ", "")).ratio() >= 0.86):
                    near.append(d["id"])
                    break
        return {"driver": None, "said": w, **({"ask": near} if near else {})}

    def line(self, text: str) -> dict:
        n = norm(text)
        if ("line", n) in self.said:
            m = self.said["line", n]
            zs = [z for z in m.get("zones") or [] if z in self.zones]
            if zs or m.get("skip"):
                return {"zones": sorted(zs), "driver": m.get("driver") if m.get("driver") in self.refs.drivers else None, "said": "", "skip": bool(m.get("skip"))}
        t = n.split()
        if any(t[:len(w.split())] == w.split() for w in self.not_now):
            return {"zones": [], "driver": None, "said": "", "skip": True}
        got = self.place(t)
        if not got:                                          # the name may still be clear: only the place is asked then, once for all its lines
            tail = next(((i, w) for i in range(1, len(t)) for w in [self.who(t[i:])] if w["driver"] or ("driver", w["said"]) in self.said), None)
            return {"zones": [], "driver": tail and tail[1]["driver"], "said": "", **({"ask_place": " ".join(t[:tail[0]])} if tail else {"ask_line": True})}
        rest = t[got[1]:]
        x = {"zones": sorted(got[0]), **self.who(rest)}
        more = self._atom(rest)
        if more and not x["driver"] and (more[1] < len(rest) or more[0] != got[0]):          # two places without "and" between them
            x = {**x, "driver": None, "said": "", "ask_place": " ".join(t[:got[1] + more[1]])}
            x.pop("ask", None)
        return x


# ── the text ────────────────────────────────────────────────────────────────
def _hour(h: int, mi: int, half: str) -> Optional[int]:
    if h > 23 or mi > 59:
        return None
    if half[:1] in ("ص", "ف") or half == "am" or half.endswith("الليل"):
        h = 0 if h == 12 else h
    elif half and h < 12:
        h += 12
    return h * 60 + mi


def said_of(org_id: str, site_id: str) -> dict:
    got = tc.all_rows(lambda: supabase.table("tr_said").select("kind, site, said, means").eq("org_id", org_id).in_("site", ["", site_id]).order("kind").order("said").order("site"))
    return {(r["kind"], r["said"]): r["means"] or {} for r in got}


def read(refs: tc.Refs, site_id: str, day: date, text: str, fixes: Optional[list] = None) -> dict:
    """fixes: [{kind, said, driver?, zones?, skip?}], what the person answered on the screen."""
    if len(text or "") > MAX_TEXT:
        raise tc.bad("النص طويل جدًا. الصق قائمة يوم واحد.", "The text is too long. Paste the list of one day.", 413)
    said = {**said_of(refs.org_id, site_id), **{(f["kind"], norm(f["said"])): f for f in fixes or []}}
    r, cut = Reader(refs, site_id, said), tc.settings(refs.org_id)["sheet"]["cutoff_min"]
    lines, notes, hours, dates = [], [], [], set()
    at = side = None
    whole = {}                                               # "somebody in place of somebody" on a line of its own holds for the whole list
    for raw in (text or "").splitlines():
        shown = tc.clean(re.sub(r"[*_~]+", " ", _CHAT.sub("", raw)))
        n = norm(shown)
        if not n:
            continue
        if n.startswith(_NIGHT):                             # the heading this system writes over the hours after midnight
            at = None
            continue
        m, d = _HEAD.match(n), sheet.guess_date(shown)
        if m:
            side, minute = _KIND[m[1]], _hour(int(m[2]), int(m[3] or 0), m[4] or "")
            if minute is None:
                at = None
                lines.append({"text": shown, "at": None, "ask_line": True, "zones": [], "driver": None, "said": "", "head": True})
                continue
            if minute < cut or side == "out" and minute < 720:
                minute += 1440                               # after midnight it is still this day's work, and so are the departures of the next morning, in a list of their own too
            at = (side, minute)
            hours.append(at)
            continue
        x = r.who(n.split()) if _FOR.search(n) and not r.place(n.split()) else {}
        if x.get("said") and (x.get("instead") or {}).get("driver"):
            whole[x["instead"]["driver"]] = x
            continue
        if _TITLE.match(n) or d and len(n.split()) <= 8 and not r.place(n.split()):
            if d:
                dates.add(d)
            t = _TITLE.match(n)
            side, at = _KIND[t[1]] if t else side, None
            continue
        if at is None:
            if sheet.guess_site(refs, shown) and len(n.split()) <= 4:
                continue                                     # the site's name over the list
            if lines or r.place(n.split()):
                notes.append(shown)                          # a line with no hour above it says nothing
            continue
        lines.append({"text": shown, "at": list(at), **r.line(shown)})
    for i, x in enumerate(lines):
        if x["driver"] in whole:                             # his name was left in the list, and somebody else drove
            x.update({k: whole[x["driver"]].get(k) for k in ("said", "instead", "driver")})
        x["n"] = i + 1
        x["ok"] = bool(x["zones"]) and not any(x.get(k) for k in ("ask", "ask_line", "ask_place", "skip"))
    other = Counter(x["said"] for x in lines if x["ok"] and x["said"] and not x["driver"])
    first = {x["said"]: x["text"] for x in reversed(lines)}
    good = [x for x in lines if x["ok"]]
    swaps = {(x["said"], x["instead"]["said"]): x["instead"]["driver"] for x in [*whole.values(), *good] if x.get("instead")}
    return {"lines": lines, "instead": [{"said": a, "of": (refs.drivers.get(i) or {}).get("name") or b} for (a, b), i in swaps.items()], "understood": len(good), "ours": sum(bool(x["driver"]) for x in good), "asks": [x for x in lines if not x["ok"] and not x.get("skip")],
            "others": [{"said": w, "n": k, "text": first[w]} for w, k in other.most_common()], "hours": sorted({tuple(h) for h in hours}), "no_hour": notes[:20],
            "other_date": sorted(x.isoformat() for x in dates if x != day), "skipped": sum(bool(x.get("skip")) for x in lines)}


def _clean_fixes(refs: tc.Refs, site_id: str, fixes: Optional[list]) -> list:
    zones, out = sheet.zones_of(refs, site_id), []
    for f in fixes or []:
        w = norm(f.get("said"))
        if not w or f.get("kind") not in ("driver", "line", "place"):
            continue
        x = {"kind": f["kind"], "said": w, "driver": f.get("driver") if f.get("driver") in refs.drivers else None}
        if f["kind"] != "driver":
            x["zones"] = sorted({z for z in f.get("zones") or [] if z in zones})
            x["skip"] = bool(f.get("skip"))
            if not x["zones"] and not x["skip"]:
                continue
        out.append(x)
    return out


def look(refs: tc.Refs, site_id: str, day: date, text: str, fixes: Optional[list] = None) -> dict:
    tc.need(site_id in refs.sites, 404, "This site does not exist.")
    got = read(refs, site_id, day, text, _clean_fixes(refs, site_id, fixes))
    known = {(r["direction"], r["shift_min"]) for r in _stored(refs.org_id, day, site_id)}
    return {**got, "replaces": sum(h in known for h in got["hours"])}


def save(refs: tc.Refs, user: dict, site_id: str, day: date, text: str, fixes: Optional[list] = None) -> dict:
    """What was understood is kept. A line that is still not clear is left out, and says so."""
    fixes = _clean_fixes(refs, site_id, fixes)
    got = look(refs, site_id, day, text, fixes)
    rows = [{"direction": x["at"][0], "shift_min": x["at"][1], "zone_ids": x["zones"], "driver_id": x["driver"], "other_name": None if x["driver"] else _shown(x)} for x in got["lines"] if x["ok"]]
    if not rows:
        raise tc.bad("لم أجد أي رحلة في هذا النص. الصق القائمة كما أرسلتها الشركة، مع سطر الساعة فوق كل مجموعة.",
                     "No trip was found in this text. Paste the list as the company sent it, with the hour above each group.", 422)
    who = tc.actor(user)
    remember(refs.org_id, [f for f in fixes if not f.get("skip")], who["id"], site_id)
    keep(refs.org_id, site_id, day, rows, got["hours"], who)
    return {"ok": True, "saved": len(rows), "ours": got["ours"], "left_out": len(got["asks"]), "days": days(refs)}


def _shown(x: dict) -> Optional[str]:
    """The name of somebody who is not one of ours, in the letters of the list (they are compared in a simpler form)."""
    t = [w for w in re.sub(r"[^\w\s]+", " ", x["text"]).split() if norm(w)]
    return next((" ".join(t[i:j]) for i in range(len(t)) for j in range(len(t), i, -1) if norm(" ".join(t[i:j])) == x["said"]), x["said"]) or None


def remember(org_id: str, items: list, by: Optional[str], site_id: str = "") -> None:
    """[{kind, said, driver?, zones?, …}]. Names hold everywhere, places and lines only at their site."""
    out = {}
    for f in items:
        m = {k: v for k, v in f.items() if k not in ("kind", "said", "skip")}
        site = "" if f["kind"] in ("driver", "detail") else site_id
        out[f["kind"], site, norm(f["said"])] = {"org_id": org_id, "kind": f["kind"], "site": site, "said": norm(f["said"]), "means": m, "updated_at": tc.now_utc().isoformat(), "updated_by": by}
    for part in tc.chunks(list(out.values()), 200):
        supabase.table("tr_said").upsert(part, on_conflict="org_id,kind,site,said").execute()


def keep(org_id: str, site_id: str, day: date, rows: list, hours: Optional[list], who: dict) -> int:
    n = tc.rpc("tr_learn", {"p": {"org": org_id, "day": day.isoformat(), "site": site_id, "actor": who["id"], "actor_name": who["name"],
                                  "hours": None if hours is None else [list(h) for h in hours], "rows": rows}})
    forget(org_id)
    return n


def drop(refs: tc.Refs, user: dict, site_id: str, day: date) -> dict:
    keep(refs.org_id, site_id, day, [], None, tc.actor(user))
    return {"ok": True, "days": days(refs)}


def _stored(org_id: str, day: date, site_id: str) -> list:
    return tc.all_rows(lambda: supabase.table("tr_learned").select("id, direction, shift_min").eq("org_id", org_id).eq("day", day.isoformat()).eq("site_id", site_id).order("id"))


def days(refs: tc.Refs) -> list:
    """[{day, site_id, site, lines, ours, drivers, arrivals, departures}], the newest first."""
    out: dict = {}
    for r in lists(refs.org_id):
        x = out.setdefault((r["day"], r["site_id"]), {"day": r["day"], "site_id": r["site_id"], "site": (refs.sites.get(r["site_id"]) or {}).get("name") or "", "lines": 0, "ours": 0, "arrivals": 0, "departures": 0, "who": set()})
        x["lines"] += 1
        x["arrivals" if r["direction"] == "in" else "departures"] += 1
        if r["driver_id"]:
            x["ours"] += 1
            x["who"].add(r["driver_id"])
    return [{**{k: v for k, v in x.items() if k != "who"}, "drivers": len(x["who"])} for _k, x in sorted(out.items(), reverse=True)]


# ── what is known before a day ──────────────────────────────────────────────
_cache: dict = {}


def forget(org_id: str) -> None:
    for k in [k for k in _cache if k[0] == org_id]:
        _cache.pop(k, None)


def lists(org_id: str) -> list:
    return tc.all_rows(lambda: supabase.table("tr_learned").select("id, day, site_id, direction, shift_min, zone_ids, driver_id, other_name").eq("org_id", org_id).order("day").order("id"))


def of_day(org_id: str, day: date) -> list:
    """The company's own list of one day."""
    return tc.all_rows(lambda: supabase.table("tr_learned").select("id, day, site_id, direction, shift_min, zone_ids, driver_id").eq("org_id", org_id).eq("day", day.isoformat()).order("id"))


def past(org_id: str, day: date) -> list:
    """[{day, over, site_id, direction, shift_min, zone_ids, driver_id}] before this day, the oldest first, only our drivers."""
    hit = _cache.get((org_id, "past", day))
    if hit and time.monotonic() - hit[0] < 120:
        return hit[1]
    first, cut = day - timedelta(days=SYSTEM_DAYS), tc.settings(org_id)["sheet"]["cutoff_min"]
    got = tc.parallel(
        lists=lambda: [r for r in lists(org_id) if r["day"] < day.isoformat()],
        own=lambda: tc.all_rows(lambda: supabase.table("tr_trips").select("plan_date, driver_id, site_id, zone_ids, direction, shift_min").eq("org_id", org_id)
                                .gte("plan_date", first.isoformat()).lt("plan_date", day.isoformat()).eq("status", "planned")
                                .not_.is_("driver_id", "null").not_.is_("site_id", "null").order("plan_date").order("id")))
    told, out = {(r["day"], r["site_id"]) for r in got["lists"]}, []
    others = tc.refs(org_id).stand_ins                       # somebody else drove for him that day: it says nothing about his own
    for r in got["lists"]:
        d, m = r["day"], r["shift_min"]
        if m >= 1440 + cut:                                  # the departures of the next morning belong to the next day's plan
            d, m = (date.fromisoformat(d) + timedelta(days=1)).isoformat(), m - 1440
        if r["driver_id"] and d < day.isoformat():
            out.append({**{k: v for k, v in r.items() if k not in ("id", "other_name")}, "day": d, "shift_min": m, "over": True})
    over: dict = {}
    for r in got["own"]:
        d = r.pop("plan_date")
        if not r["zone_ids"] or r["shift_min"] is None or (d, r["site_id"]) in told or (r["driver_id"], d) in others:
            continue
        if d not in over:
            over[d] = tc.minute_of(date.fromisoformat(d)) >= 1440 + cut
        out.append({**r, "day": d, "over": over[d]})
    out.sort(key=lambda r: r["day"])
    if len(_cache) > 60:
        _cache.clear()
    _cache[(org_id, "past", day)] = (time.monotonic(), out)
    return out


def last_day(got: list) -> Optional[str]:
    """The last day of `past` that is known whole. One with only early departures is the tail of the day before it."""
    sides: dict = {}
    for r in got:
        sides.setdefault(r["day"], set()).add(r["direction"])
    return max((d for d, x in sides.items() if len(x) == 2), default=max(sides, default=None))


def habits(refs: tc.Refs, day: date) -> list:
    """[{driver, zone, trips, share, set}] for the engine: how often each driver went to each zone on the days that are over before
    this one, newer days counting a little more, and what a person has written about him."""
    n: Counter = Counter()
    w: Counter = Counter()
    for r in past(refs.org_id, day):
        if r["over"] and r["driver_id"] in refs.drivers:
            zs = [z for z in r["zone_ids"] if z in refs.zones]
            for z in zs:
                n[r["driver_id"], z] += 1
                w[r["driver_id"], z] += FRESH ** (day - date.fromisoformat(r["day"])).days / len(zs)
    whole: Counter = Counter()
    for (d, _z), x in w.items():
        whole[d] += x
    said = {(d["id"], z): v for d in refs.drivers.values() for z, v in (d.get("areas") or {}).items() if v in ("own", "never") and z in refs.zones}
    return [{"driver": d, "zone": z, "trips": n[d, z], "share": round(w[d, z] / whole[d], 4) if whole[d] else 0.0, **({"set": said[d, z]} if (d, z) in said else {})}
            for d, z in sorted({*n, *said}) if refs.drivers[d]["status"] != "removed"]


def usual(refs: tc.Refs, day: date) -> list:
    """[{driver, first_min, last_min, points, sure_first, sure_last, sure_points, morning, days}] for the engine: a driver's normal day, from the
    days that are over before this one. The more days are known and the better they agree, the surer it is. A day that is known only in
    part (a list with arrivals and no departures) says nothing. `morning` are the arrivals up to
    noon: a driver brings people at the same hours every morning, while his afternoon is another one each day. His number of trips is that of his fuller days: a quiet Friday does not lower it."""
    far = {z["id"] for z in refs.zones.values() if z.get("far")}
    got = [r for r in past(refs.org_id, day) if r["over"]]
    sides: dict = {}
    for r in got:
        sides.setdefault(r["day"], set()).add(r["direction"])
    of: dict = {}
    for r in got:
        if len(sides[r["day"]]) == 2 and r["driver_id"] in refs.drivers and refs.drivers[r["driver_id"]]["status"] != "removed":
            x = of.setdefault(r["driver_id"], {}).setdefault(r["day"], {"at": [], "in": set(), "points": 0})
            if not (r["direction"] == "out" and r["shift_min"] < 720):       # last night's work is no start of a day and is not in its number of trips, as the engine counts it
                x["points"] += 2 if far & set(r["zone_ids"]) else 1
                x["at"].append(r["shift_min"])
            if r["direction"] == "in":
                x["in"].add(r["shift_min"])
    out = []
    for d, by in sorted(of.items()):
        last = [x for _d, x in sorted(by.items()) if x["at"]][-USUAL_DAYS:]
        if not last:
            continue
        full = sorted((x["points"] for x in last), reverse=True)[:math.ceil(len(last) * 2 / 3)]
        came = Counter(m for x in last for m in x["in"] if m <= 720)
        first, end, n = median(min(x["at"]) for x in last), median(max(x["at"]) for x in last), median(full)
        known = len(last) / (len(last) + 0.5)
        sure = lambda vs, mid, step: round(known * math.exp(-sum(abs(v - mid) for v in vs) / len(vs) / step), 3)                 # noqa: E731, B023
        out.append({"driver": d, "first_min": first, "last_min": end, "points": round(n, 2), "sure_first": sure([min(x["at"]) for x in last], first, 60),
                    "sure_last": sure([max(x["at"]) for x in last], end, 60), "sure_points": sure(full, n, 3), "morning": [[m, round(k / len(last), 3)] for m, k in sorted(came.items())], "days": len(last)})
    return out


FAR_MIN, FAR_DAYS = 120, 3              # written hours are far from the real ones from two hours on, in the last three days known


def gaps(refs: tc.Refs, day: date) -> list:
    """[{driver, start, end, was_start, was_end, day, days}] for the day drivers whose written hours and real ones are far apart. start: the earliest
    first arrival of his last days, when one of them was long before the written hour or all of them long after it; end: the same for
    his last trip, only when it is later: a day that ends early was a quiet one. day: the day that shows it."""
    cut = tc.settings(refs.org_id)["sheet"]["cutoff_min"]
    got = [r for r in past(refs.org_id, day) if r["over"] and not (r["direction"] == "out" and r["shift_min"] < 720)]
    sides: dict = {}
    for r in got:
        sides.setdefault(r["day"], set()).add(r["direction"])
    by: dict = {}
    for r in got:
        if len(sides[r["day"]]) == 2:
            by.setdefault(r["driver_id"], {}).setdefault(r["day"], []).append(r)
    out = []
    for i, d in refs.drivers.items():
        a, b = d.get("work_start_min"), d.get("work_end_min")
        if d["status"] != "active" or a is None or b is None or b >= 1440 + cut or a < cut:
            continue
        a2, b2 = d.get("work_start_max") or a, d.get("work_end_max") or b
        last = [(x, by[i][x]) for x in sorted(by.get(i) or {}) if any(r["direction"] == "in" for r in by[i][x])][-FAR_DAYS:]
        if not last:
            continue
        first, on = min((min(r["shift_min"] for r in rs if r["direction"] == "in"), x) for x, rs in last)
        late, on2 = max((max(r["shift_min"] - (60 if r["direction"] == "in" else 0) for r in rs), x) for x, rs in last)
        start = first if first <= a - FAR_MIN or first >= a2 + FAR_MIN and len(last) > 1 else None
        end = late if late >= b2 + FAR_MIN else None
        if (start is None and end is None) or (d.get("hours_left") or {}) == {"start": start, "end": end}:
            continue
        out.append({"driver": i, "start": start, "end": end, "was_start": [a, a2], "was_end": [b, b2], "day": on if start is not None else on2, "days": len(last)})
    return out


def set_hours(refs: tc.Refs, did: str, take: bool) -> dict:
    """A person read what the gap is: he takes the real hours, or leaves the written ones as they are."""
    g = next((x for x in gaps(refs, tc.today() + timedelta(days=1)) if x["driver"] == did), None)
    tc.need(g is not None, 404, "These hours are already the real ones.")
    f: dict = {"hours_left": {"start": g["start"], "end": g["end"]}}
    if take:
        f = {"hours_left": None, **({"work_start_min": g["start"], "work_start_max": g["start"]} if g["start"] is not None else {}),
             **({"work_end_min": g["end"], "work_end_max": g["end"]} if g["end"] is not None else {})}
    supabase.table("tr_drivers").update(f).eq("org_id", refs.org_id).eq("profile_id", did).execute()
    tc.forget(refs.org_id)
    return {"ok": True}


def of_driver(refs: tc.Refs, did: str) -> dict:
    """What the driver's page shows: his zones by site, how often, and what a person wrote."""
    tc.need(did in refs.drivers, 404, "Driver not found.")
    got = [x for x in habits(refs, tc.today() + timedelta(days=1)) if x["driver"] == did]
    return {"areas": sorted(({**{k: v for k, v in x.items() if k != "driver"}, "site_id": refs.zones[x["zone"]]["site_id"]} for x in got), key=lambda x: (-x["trips"], x["zone"])),
            "gap": next((g for g in gaps(refs, tc.today() + timedelta(days=1)) if g["driver"] == did), None),
            "days": len({r["day"] for r in past(refs.org_id, tc.today() + timedelta(days=1)) if r["over"] and r["driver_id"] == did})}
