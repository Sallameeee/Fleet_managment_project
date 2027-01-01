"""TRANSPORT MODULE — a work site's daily sheet becomes trips.

The sheet lists people, not trips. It is a stack of blocks, one per shift hour;
each begins with a header row (the block's hour, then Start, End, …).

  read(bytes)      the file -> `facts`: how many people per hour, zone and pickup
                   point, plus the rows only a person can answer. Names, phones
                   and ids are dropped here, in the first loop, and never leave it.
  build(facts, …)  facts + the answers so far -> trips and open questions.
                   Pure: nothing is read or written.
  compare(…)       those trips against what is in the plan now -> the difference.
  save / answer / undo   one transaction each (SQL tr_sheet_apply), even when the
                   upload touches two plan days.

How trips are made
  arrivals    the empty rows of the sheet are the grouping: whoever stands
              between two empty rows rides together, whatever the zones are called.
  departures  by the hour the shift ends and by zone. Some zones always share a
              vehicle, others only when everybody fits in one.
  vehicles    ceil(n / seats); people of one pickup point stay together, the
              vehicles are balanced; very few people ride in a private car.
  plan day    a departure before the cut-off (03:00) belongs to the evening
              before (minutes above 1440); later ones to their own morning.

Every row made from a sheet remembers what the sheet said (`sheet.of`), so a new
version of the same sheet changes only what changed in the sheet: the driver, the
bus, a lock, a note or a time moved by hand stay as they are.
"""

from __future__ import annotations

import datetime as dt
import difflib
import hashlib
import io
import math
import re
import threading
import time
import uuid
import zipfile
from collections import Counter, defaultdict
from datetime import date, timedelta
from typing import Optional

import transport_core as tc
import transport_plan as tp
import transport_rules as rules
from database import supabase

MAX_BYTES = 6_000_000
MAX_ROWS = 60_000
NO_CENTRE_MIN = 60                       # the drive when a zone is not on the map yet
SHEET_FIELDS = ("direction", "expected", "points", "zone_ids", "name", "vehicle_kind", "shift_min")


# ── reading ─────────────────────────────────────────────────────────────────
_TIME = re.compile(r"\d{1,2}(?:[:.٫]\d{2}){0,2}\s*(?:am|pm|a\.m\.?|p\.m\.?|ص|م|صباحا|مساء)?", re.I)
_LONG_NO = re.compile(r"\+?\d(?:[\s\-./]?\d){6,}")
NOT_A_SHEET = ("هذا الملف ليس شيت موظفين. يجب أن يحتوي على عمودي Start وEnd، وصف عنوان لكل ساعة.",
               "This file is not an employee sheet. It needs the Start and End columns, and a header row for each hour.")


def _blank(v) -> bool:
    return v is None or not tc.clean(v)


def _time(v) -> Optional[int]:
    """A clock time as minutes, or None. Text counts only when it is nothing but a time."""
    if isinstance(v, dt.timedelta):
        return int(v.total_seconds() // 60) % 1440
    if isinstance(v, str):
        t = tc.en_digits(tc.clean(v)).lower()
        return tc.parse_time(t) if _TIME.fullmatch(t) else None
    return None if isinstance(v, bool) else tc.parse_time(v)


def _columns(cells: tuple) -> Optional[dict]:
    """{start, end, name, …: index} when this is a header row."""
    names = [tc.norm(c) if isinstance(c, str) else "" for c in cells]
    if "start" not in names or "end" not in names:
        return None
    out = {"start": names.index("start"), "end": names.index("end")}
    for i, n in enumerate(names):
        if not n or i in (out["start"], out["end"]):
            continue
        k = "route" if "route" in n or "zone" in n else "point" if "pickup" in n or "pick up" in n else "phone" if re.search(r"phone|mobile|tel\b", n) \
            else "account" if "account" in n else "status" if "status" in n else "name" if "name" in n else "id" if re.search(r"\bids?\b", n) else None
        if k:
            out.setdefault(k, i)
    return out


def _safe(v, person: str) -> str:
    """A zone or a pickup point as text, without a phone number or the person's own name in it."""
    t = _LONG_NO.sub(" ", tc.en_digits(tc.clean(v))) if not isinstance(v, (int, float)) else ""
    words = [w for w in tc.norm(person).split() if len(w) > 1]
    if len(words) > 1 and " ".join(words) in tc.norm(t):
        t = ""
    return tc.clean(re.sub(r"\s*\n\s*", " ", t))[:120]


def _hour_of(cells: tuple, start: int) -> Optional[int]:
    for i in range(start - 1, -1, -1):
        if not _blank(cells[i]):
            m = _time(cells[i])
            if m is not None:
                return m
    return None


def _open_book(raw: bytes):
    from openpyxl import load_workbook
    if len(raw) > MAX_BYTES:
        raise tc.bad("الملف كبير جدًا. الحد الأقصى ٦ ميجابايت.", "The file is too big. The limit is 6 MB.")
    if not raw:
        raise tc.bad("الملف فارغ.", "The file is empty.")
    try:
        return load_workbook(io.BytesIO(raw), read_only=True, data_only=True)
    except (zipfile.BadZipFile, KeyError, ValueError, OSError):
        raise tc.bad("تعذر فتح الملف. ارفع ملف إكسل بصيغة xlsx.", "The file could not be opened. Upload an Excel file (.xlsx).")
    except Exception:
        raise tc.bad("تعذر قراءة الملف. افتحه في إكسل واحفظه من جديد ثم ارفعه.", "The file could not be read. Open it in Excel, save it again, then upload it.")


def read(raw: bytes, file_name: str = "", names: Optional[dict] = None) -> dict:
    """The file as numbers of people. Nothing in the result says who anybody is. names: filled with {row: name} for the caller, who
    keeps only those of the rows he has to ask about."""
    wb = _open_book(raw)
    best = None
    empty = True
    others: list = []                                        # the other lists of people in the same file: told, not read
    try:
        for ws in wb.worksheets:
            if not hasattr(ws, "iter_rows"):                 # a page with only a chart
                continue
            who: dict = {}
            f, any_cell = _read_sheet(ws, who)
            empty = empty and not any_cell
            if f and f["people"]:
                others.append({"title": tc.clean(ws.title)[:60], "people": f["people"], "of": f})
            if f and (best is None or f["people"] > best["people"]):
                best = f
                if names is not None:
                    names.clear()
                    names.update(who)
    finally:
        wb.close()
    if best is None:
        raise tc.bad("الملف فارغ.", "The file is empty.") if empty else tc.bad(*NOT_A_SHEET)
    if not best["people"]:
        raise tc.bad("لا يوجد موظفون في هذا الشيت.", "There are no employees in this sheet.")
    return {**best, "sheet": next(x["title"] for x in others if x["of"] is best), "others": [{k: x[k] for k in ("title", "people")} for x in others if x["of"] is not best]}


_MERGE = re.compile(rb'<mergeCell [^>]*?ref="([A-Z]+)(\d+):[A-Z]+(\d+)"')


def _merged(ws) -> dict:
    """{(row, column index): the row that has the value} for cells joined downwards: Excel keeps the value only in the first of them."""
    from openpyxl.utils import column_index_from_string
    try:
        with ws.parent._archive.open(ws._worksheet_path.lstrip("/")) as f:
            got = _MERGE.findall(f.read())
    except Exception:                                        # another way of keeping the page: what is written in each cell still counts
        return {}
    return {(r, column_index_from_string(c.decode()) - 1): int(a) for c, a, b in got for r in range(int(a) + 1, min(int(b), int(a) + 2000) + 1)}


def _read_sheet(ws, names: dict) -> tuple:
    rows = [c for _, c in zip(range(MAX_ROWS), ws.iter_rows(values_only=True))]
    first = next((h for h in map(_columns, rows) if h), None)
    if first is None:
        return None, any(not _blank(v) for c in rows for v in c)
    joined = _merged(ws)
    out: dict = {"none": [], "idle": [], "twice": []}        # rows with a person that no trip can come from, by reason
    seen: dict = {}
    again: list = []                                         # the same person in two rows that say different things: both count
    col: Optional[dict] = None
    block, run, gap = None, 0, True
    people = none = idle = 0
    title: list = [ws.title or ""]
    arr, dep, blocks = Counter(), Counter(), []
    run_block: dict = {}
    spell: dict = {}
    wait: list = []
    ids: Counter = Counter()
    early: dict = {}
    notes: dict = {}
    any_cell = False
    for no, cells in enumerate(rows, 1):
        if all(_blank(c) for c in cells):
            gap = True
            continue
        any_cell = True
        head = _columns(cells)
        if head:
            hour = _hour_of(cells, head["start"])
            col = {**(col or {}), **head}
            block, gap = hour, True
            blocks.append(hour)
            continue
        use = col or first
        at = lambda k: cells[use[k]] if k in use and use[k] < len(cells) else None
        if col is None and (_blank(at("name")) or all(_time(at(k)) is None for k in ("start", "end"))):
            if no < 30:                                      # above the first block: a title, perhaps with the date
                title += [tc.clean(c.date() if isinstance(c, dt.datetime) else c)[:80] for c in cells if not _blank(c)][:4]
            continue
        if all(_blank(at(k)) for k in ("start", "end", "name", "id", "phone", "route", "point")):
            gap = True                                       # a stray mark in another column is still an empty row
            continue
        if joined:
            had = {k: joined[no, use[k]] - 1 for k in ("start", "end", "route", "point", "status") if k in use and (no, use[k]) in joined and _blank(at(k))}
            if had:
                cells = list(cells) + [None] * (max(use.values()) + 1 - len(cells))
                for k, r in had.items():
                    cells[use[k]] = rows[r][use[k]] if use[k] < len(rows[r]) else None
        people += 1
        if gap:
            run, gap = run + 1, False
            run_block[run] = block
        if any("no need" in tc.norm(at(k)) for k in ("start", "end", "route", "point", "status")):
            none += 1
            out["none"].append(no)
            continue
        s, e = at("start"), at("end")
        s_min, e_min = _time(s), _time(e)
        s_only, e_only = tc.norm(s) == "only", tc.norm(e) == "only"
        if (_blank(s) and _blank(e)) or (s_only and e_only):
            idle += 1                                        # no hours at all: nothing to drive
            out["idle"].append(no)
            continue
        who = tc.clean(at("name"))
        number = next((x for x in (re.sub(r"\D", "", tc.en_digits(tc.clean(at(k)))) for k in ("id", "phone")) if len(x) > 3), None)
        if number or len(tc.norm(who).split()) > 2:
            me = (number, tc.norm(who))
            what = (s_min if s_min is not None else tc.norm(s), e_min if e_min is not None else tc.norm(e), tc.norm(at("route")), tc.norm(at("point")))
            old = seen.setdefault(me, (no, what))
            if old[0] != no and number and old[1] == what:
                out["twice"].append([no, old[0]])            # the very same line again: he rides once
                continue
            if old[0] != no:
                again.append([old[0], no])
        if who:
            names[no] = who[:80]
        z, p = _safe(at("route"), who), _safe(at("point"), who)
        hour = block if block is not None else s_min
        if note_of(p) is not None:
            notes.setdefault(tc.norm(p)[:200], {"text": p, "rows": [], "z": tc.norm(z)})["rows"].append(no)
        need = []
        if not z or "?" in z or "؟" in z:
            need.append("zone")
        if s_min is None and not s_only:
            need.append("start")
        off = 0
        if e_min is None and not e_only:
            need.append("end")
        elif e_min is not None:
            if e_min == s_min:
                need.append("end")
            off = 1 if hour is not None and e_min < hour else 0
        if need:
            sig = f"{hour}|{tc.norm(z)}|{tc.norm(p)}|{s_min}|{e_min}|{'+'.join(need)}"
            ids[sig] += 1
            key = hashlib.sha1(f"{sig}|{ids[sig]}".encode()).hexdigest()[:12]
            wait.append({"id": key, "row": no, "run": run, "block": hour, "start": s_min, "end": e_min if "end" not in need else None, "off": off,
                         "s_only": s_only, "e_only": e_only, "z": z, "p": p, "need": need})
            if "zone" not in need:
                _met(spell, z, no)
            continue
        _met(spell, z, no)
        if s_min is not None:
            arr[(run, s_min, tc.norm(z), p)] += 1
            early.setdefault(str(s_min), []).append(no) if s_min < 360 else None
        if e_min is not None:
            dep[(off, e_min, tc.norm(z), p)] += 1
    return {"title": " ".join(x for x in title if x)[:300], "people": people, "none": none, "idle": idle, "blocks": [b for b in blocks if b is not None],
            "arr": [[*k, n] for k, n in arr.items()], "dep": [[*k, n] for k, n in dep.items()],
            "runs": {str(k): v for k, v in run_block.items()}, "spell": spell, "wait": wait, "early": early, "notes": notes, "out": out, "again": again}, any_cell


_WAY = re.compile(r"(?:^|\s)(?:ال)?(حضور|انصراف)\s*[:\-]?\s+")
_ORDER = re.compile(r"(?:^| )(?:او|فقط|الساعه|ساعه|الاخري|يوم)(?: |$)|(?:^| )\d{1,2}(?: \d{2})? ?(?:ص|م|صباحا|مساء|am|pm)(?: |$)")


def note_of(p: str) -> Optional[dict]:
    """What a pickup cell says beyond one place: {in, out} when each way has its own place, {} when it is an
    instruction, None when it is only a place. Plain rules; a person decides what it means."""
    if not p:
        return None
    at = [m for m in _WAY.finditer(p)]
    if at:
        got = {("in" if m.group(1) == "حضور" else "out"): tc.clean(p[m.end():(at[i + 1].start() if i + 1 < len(at) else len(p))]).strip(" -/،,") for i, m in enumerate(at)}
        return {k: v for k, v in got.items() if v}
    return {} if _ORDER.search(tc.norm(tc.en_digits(p))) else None


def _met(spell: dict, z: str, row: int) -> None:
    x = spell.setdefault(tc.norm(z), {"text": z, "rows": []})
    x["rows"].append(row)


# ── which site, which day ───────────────────────────────────────────────────
_DATES = (re.compile(r"(?<!\d)(20\d\d)[-/._ ](\d{1,2})[-/._ ](\d{1,2})(?!\d)"), re.compile(r"(?<!\d)(\d{1,2})[-/._ ](\d{1,2})[-/._ ](20\d\d|\d\d)(?!\d)"),
          re.compile(r"(?<!\d)(\d{1,2})[-/](\d{1,2})(?!\d)"))


def guess_date(text: str) -> Optional[date]:
    t = tc.en_digits(text)
    for i, rx in enumerate(_DATES):
        for m in rx.finditer(t):
            a = [int(x) for x in m.groups()]
            y, mo, d = a if i == 0 else (a[2] + (2000 if a[2] < 100 else 0), a[1], a[0]) if i == 1 else (tc.today().year, a[1], a[0])
            try:
                got = date(y, mo, d)
            except ValueError:
                continue
            if i == 2:                                       # no year: the one nearest to today
                got = min((got.replace(year=got.year + k) for k in (-1, 0, 1) if not (got.month == 2 and got.day == 29)), key=lambda x: abs((x - tc.today()).days), default=got)
            return got
    return None


def guess_site(refs: tc.Refs, text: str) -> Optional[str]:
    t = f" {tc.norm(text)} "
    hits = {}
    for s in live_sites(refs):
        found = [len(tc.norm(w)) for w in [s["name"], *(s.get("words") or [])] if tc.norm(w) and f" {tc.norm(w)} " in t]
        if found:
            hits[s["id"]] = max(found)
    best = sorted(hits.items(), key=lambda x: -x[1])
    return best[0][0] if best and (len(best) == 1 or best[0][1] > best[1][1]) else None


def live_sites(refs: tc.Refs) -> list:
    return [s for s in refs.sites.values() if not s.get("archived_at")]


def zones_of(refs: tc.Refs, site_id: str) -> dict:
    return {z["id"]: z for z in refs.zones.values() if z["site_id"] == site_id and not z.get("archived_at")}


def _speller(zones: dict):
    """A spelling -> the zone it means, or None."""
    a, b = {}, {}
    for z in zones.values():
        for w in [z["name"], *(z.get("aliases") or [])]:
            n = tc.norm(w)
            if n:
                a.setdefault(n, z["id"])
                b.setdefault(n.replace(" ", ""), z["id"])
    return lambda s: a.get(s) or b.get(s.replace(" ", ""))


# ── groups and vehicles ─────────────────────────────────────────────────────
def pack(units: dict, seats: int, few: int = 1) -> list:
    """{(zone, point): people} -> one dict per vehicle: as few vehicles as possible, a point
    is not divided unless it must be, and the vehicles carry about the same."""
    total = sum(units.values())
    k = max(1, math.ceil(total / seats))
    if k == 1:
        return [dict(units)]
    order = sorted(units.items(), key=lambda u: (-u[1], u[0]))
    for cap in range(math.ceil(total / k), seats + 1):
        cars: list = [Counter() for _ in range(k)]
        for u, n in order:
            fits = [c for c in cars if sum(c.values()) + n <= cap]
            if not fits:
                break
            same = [c for c in fits if c and any(x[0] == u[0] for x in c)]
            min(same or fits, key=lambda c: sum(c.values()))[u] += n
        else:
            if min(sum(c.values()) for c in cars) >= min(few, total // k):
                return [dict(c) for c in cars]
    # a point is bigger than what is left in any vehicle: divide it
    size = [total // k + (i < total % k) for i in range(k)]
    cars, i = [Counter() for _ in range(k)], 0
    for u, n in sorted(units.items(), key=lambda u: (u[0][0], -u[1], u[0][1])):
        while n:
            room = size[i] - sum(cars[i].values())
            if room <= 0:
                i += 1
                continue
            t = min(room, n)
            cars[i][u] += t
            n -= t
    return [dict(c) for c in cars]


def _always(zones: dict) -> dict:
    """zone id -> the name of its always-together group."""
    up = {z: z for z in zones}

    def top(z):
        while up[z] != z:
            z = up[z]
        return z
    for z, x in zones.items():
        for o in x.get("always_with") or []:
            if o in up:
                a, b = sorted((top(z), top(o)))
                up[b] = a
    return {z: top(z) for z in zones}


def _share(groups: dict, zones: dict, seats: int) -> list:
    """Departures of one hour: groups that share only when everybody fits are joined."""
    gs = [dict(u) for _, u in sorted(groups.items())]
    of = lambda g: {z for z, _ in g}
    again = True
    while again:
        again = False
        for i in range(len(gs)):
            for j in range(i + 1, len(gs)):
                friends = any(b in (zones[a].get("fits_with") or []) or a in (zones[b].get("fits_with") or []) for a in of(gs[i]) for b in of(gs[j]))
                if friends and sum(gs[i].values()) + sum(gs[j].values()) <= seats:
                    gs[i] = dict(Counter(gs[i]) + Counter(gs.pop(j)))
                    again = True
                    break
            if again:
                break
    return gs


def _points(units: dict, many: bool) -> list:
    if many:
        return [{"name": p, "n": n, "z": z} for (z, p), n in sorted(units.items(), key=lambda u: (-u[1], u[0]))]
    return [{"name": p, "n": n} for (_, p), n in sorted(units.items(), key=lambda u: (-u[1], u[0]))]


def measure(refs: tc.Refs, site_id: str, zone_ids: list, direction: str, shift: int, n_points: int, cfg: dict) -> tuple:
    """(depart_min, duration_min) — an estimate from the zones' centres."""
    site = refs.sites.get(site_id)
    minute = shift - cfg["before_min"] if direction == "in" else shift
    got = [rules.drive_min(refs.zones.get(z), site, minute) for z in zone_ids]
    got = [g for g in got if g is not None]
    dur = int(max(5, min(480, round((max(got) if got else NO_CENTRE_MIN) + cfg["stop_min"] * max(1, n_points)))))
    return (max(0, shift - cfg["before_min"] - dur) if direction == "in" else shift), dur


def kind_of(n: int, cfg: dict) -> str:
    return "car" if n < cfg["bus_from"] else "bus"


def _plan_clock(off: int, minute: int, cut: int) -> tuple:
    """A calendar moment -> (plan day offset, minutes on that plan day's clock)."""
    return (off - 1, 1440 + minute) if minute < cut else (off, minute)


# ── facts + answers -> trips and questions ──────────────────────────────────
def build(refs: tc.Refs, site_id: str, facts: dict, answers: Optional[dict] = None) -> dict:
    """{trips, questions, counts}. `answers`: {question id: zone id | minutes | 'ok' | 'skip'}."""
    cfg = tc.settings(refs.org_id)["sheet"]
    seats, cut = cfg["seats"], cfg["cutoff_min"]
    ans = answers or {}
    zones = zones_of(refs, site_id)
    zone_at = _speller(zones)
    asks: list = []
    skipped = 0
    lost: dict = {r: k for k in ("none", "idle") for r in (facts.get("out") or {}).get(k) or []}         # row with a person -> why he is in no trip
    lost.update({r: "twice" for r, _first in (facts.get("out") or {}).get("twice") or []})
    notes = facts.get("notes") or {}
    before = _notes_said(refs.org_id, site_id) if notes else {}
    where: dict = {}                                         # a note -> {in: (zone, place), out: ...}, once a person has said
    for key, x in notes.items():
        a, part = ans.get("note:" + key), note_of(x["text"]) or {}
        two = a.split("|") if isinstance(a, str) and "|" in a else [None, None] if a == "skip" else [before[key].get("in"), before[key].get("out")] if key in before else None
        if two and all(v is None or v in zones for v in two):
            where[key] = {w: (v, part.get(w) or x["text"]) for w, v in zip(("in", "out"), two) if v}
    near: dict = defaultdict(Counter)                        # pickup point -> the zones it is written under in this sheet
    ends_of: dict = defaultdict(Counter)                     # start of the shift -> when people of that shift finish
    spelt: dict = {}

    def zone(z: str) -> Optional[str]:
        """The zone of a spelling: known, or answered now; None = still a question (or skipped)."""
        if z not in spelt:
            v = zone_at(z)
            if v is None:
                a = ans.get("spell:" + z)
                v = a if a in zones else "skip" if a == "skip" else None
            spelt[z] = v
        return spelt[z]

    def put(way: str, v: Optional[str], p: str) -> tuple:
        """Where this person really is, this way: the row's own zone and point, unless a note was explained."""
        return where.get(tc.norm(p)[:200], {}).get(way) or (v, p) if where and p else (v, p)

    for src in ("arr", "dep"):
        for *_x, z, p, n in facts[src]:
            v = zone(z)
            if v in zones and p and tc.norm(p)[:200] not in notes:
                near[tc.norm(p)][v] += n
    for key, x in notes.items():
        if key not in where:
            now, part = zone(x["z"]), note_of(x["text"]) or {}
            now = now if now in zones else None
            asks.append({"id": "note:" + key, "kind": "note", "rows": x["rows"], "text": x["text"], "now": now,
                         "ways": {w: {"text": part.get(w), "suggest": list(dict.fromkeys([*(_same_place(zones, near, part[w]) if part.get(w) else []), *([now] if now else [])]))[:3]} for w in ("in", "out")}})
    for off, e, z, p, n in facts["dep"]:
        ends_of["all"][e] += n
    for z, x in facts["spell"].items():
        if zone(z) is None:
            asks.append({"id": "spell:" + z, "kind": "spell", "rows": x["rows"], "text": x["text"],
                         "suggest": _like(zones, z) or []})
        elif zone(z) == "skip":
            skipped += len(x["rows"])
        if zone(z) not in zones:
            lost.update({r: "skipped" if zone(z) == "skip" else "asked" for r in x["rows"]})
    for key in where:                                        # the zone of these comes from the note
        for r in notes[key]["rows"]:
            lost.pop(r, None)
    arr: dict = defaultdict(lambda: defaultdict(Counter))    # run -> start -> {(zone, point): n}
    dep: dict = defaultdict(Counter)                         # (day offset, end) -> {(zone, point): n}
    starts: dict = defaultdict(Counter)
    for run, s, z, p, n in facts["arr"]:
        starts[run][s] += n
        v, p = put("in", zone(z), p)
        if v in zones:
            arr[run][s][(v, p)] += n
    for off, e, z, p, n in facts["dep"]:
        v, p = put("out", zone(z), p)
        if v in zones:
            dep[(off, e)][(v, p)] += n

    # rows only a person can answer
    for w in facts["wait"]:
        here = {"rows": [w["row"]], "block": w["block"], "start": w["start"], "end": w["end"], "point": w["p"] or None, "text": w["z"] or None}
        zid = None
        if "zone" in w["need"]:
            a = ans.get("zone:" + w["id"])
            if a == "skip":
                skipped += 1
                lost[w["row"]] = "skipped"
                continue
            zid = a if a in zones else None
            if zid is None:
                ride = Counter()
                for r2, _s, z, _p, n in facts["arr"]:
                    if r2 == w["run"] and zone(z) in zones:
                        ride[zone(z)] += n
                order = [z for z, _ in near.get(tc.norm(w["p"]), Counter()).most_common(2)] + [z for z, _ in ride.most_common(2)]
                asks.append({**here, "id": "zone:" + w["id"], "kind": "zone", "suggest": list(dict.fromkeys(order))[:3]})
        else:
            zid = zone(tc.norm(w["z"]))
            zid = zid if zid in zones else None
        s, e, off = w["start"], w["end"], w["off"]
        if "start" in w["need"]:
            a = ans.get("start:" + w["id"])
            if isinstance(a, int):
                s = a
            elif a != "skip":
                asks.append({**here, "id": "start:" + w["id"], "kind": "start", "hours": [w["block"]] if w["block"] is not None else []})
        if "end" in w["need"]:
            a = ans.get("end:" + w["id"])
            if isinstance(a, int):
                e = a
                off = 1 if w["block"] is not None and e < w["block"] else 0
            elif a != "skip":
                asks.append({**here, "id": "end:" + w["id"], "kind": "end", "hours": _usual_ends(facts, w["block"])})
        if zid is None or s is None and e is None:
            lost[w["row"]] = "skipped" if zone(tc.norm(w["z"])) == "skip" or zid and all(f"{k}:{w['id']}" in ans for k in w["need"]) else "asked"
            continue
        lost.pop(w["row"], None)
        if s is not None:
            arr[w["run"]][s][put("in", zid, w["p"])] += 1
            starts[w["run"]][s] += 1
        if e is not None:
            dep[(off, e)][put("out", zid, w["p"])] += 1

    trips: list = []

    def make(direction: str, off: int, shift: int, units: dict) -> None:
        for v in pack(units, seats, cfg["bus_from"]):
            by_z = Counter()
            for (z, _), n in v.items():
                by_z[z] += n
            zs = sorted(by_z, key=lambda z: (-by_z[z], zones[z]["name"], z))
            n = sum(v.values())
            pts = _points(v, len(zs) > 1)
            depart, dur = measure(refs, site_id, zs, direction, shift, len({p["name"] for p in pts}), cfg)
            trips.append({"dir": direction, "off": off, "shift": shift, "zones": zs, "n": n, "points": pts, "kind": kind_of(n, cfg), "depart": depart, "dur": dur})

    # arrivals
    always = _always(zones)
    per_block = Counter(facts["runs"].get(str(r)) for r in arr)
    for run in sorted(arr):
        block = facts["runs"].get(str(run))
        shift = block if block in starts[run] or not starts[run] else min(starts[run], key=lambda s: (-starts[run][s], s))
        a = ans.get(f"early:{shift}")
        if shift < cut:
            if a == "skip":
                continue
            shift = a if isinstance(a, int) else shift
        units: Counter = Counter()
        for c in arr[run].values():
            units += c
        if not units:
            continue
        off, m = _plan_clock(0, shift, cut)
        groups: dict = defaultdict(dict)
        for (z, p), n in units.items():
            groups[always[z]][(z, p)] = n
        total = sum(units.values())
        # nobody left empty rows here: several zones stand in one endless group
        merged = len(groups) > 1 and (total > 2 * seats or total > seats and per_block[block] == 1)
        for g in ([groups[k] for k in sorted(groups)] if merged else [dict(units)]):
            make("in", off, m, g)
    for s in sorted(int(x) for x in facts.get("early") or {}):
        if s < cut and f"early:{s}" not in ans:
            asks.append({"id": f"early:{s}", "kind": "early", "rows": facts["early"][str(s)], "start": s})

    # departures
    for (off, e) in sorted(dep):
        po, m = _plan_clock(off, e, cut)
        groups = defaultdict(dict)
        for (z, p), n in dep[(off, e)].items():
            groups[always[z]][(z, p)] = n
        for g in _share(groups, zones, seats):
            make("out", po, m, g)

    seq: Counter = Counter()
    for t in trips:
        b = bucket(t)
        seq[b] += 1
        t["k"] = f"{b}|{seq[b]}"
    n_in = sum(t["dir"] == "in" for t in trips)
    missing = {k: sorted(r for r, x in lost.items() if x == k) for k in ("none", "idle", "twice", "asked", "skipped")}
    counts = {"people": facts["people"], "in_trips": facts["people"] - len(lost), "twice": len(missing["twice"]), "none": facts["none"], "idle": facts["idle"], "skipped": skipped, "trips": len(trips), "arrivals": n_in,
              "departures": sum(t["dir"] == "out" and t["off"] <= 0 for t in trips), "next_day": sum(t["dir"] == "out" and t["off"] > 0 for t in trips),
              "cars": sum(t["kind"] == "car" for t in trips), "no_place": sum(1 for z in {z for t in trips for z in t["zones"]} if zones[z].get("lat") is None),
              "known": round(100 * sum(len(x["rows"]) for z, x in facts["spell"].items() if zone_at(z)) / max(1, sum(len(x["rows"]) for x in facts["spell"].values())))}
    return {"trips": trips, "questions": asks, "counts": counts, "missing": {k: v for k, v in missing.items() if v}}


def _usual_ends(facts: dict, block: Optional[int]) -> list:
    """The hours a shift that begins then usually finishes at (eight or nine hours later first)."""
    all_ = Counter()
    for _off, e, _z, _p, n in facts["dep"]:
        all_[e] += n
    if block is None:
        return [e for e, _ in all_.most_common(3)]
    far = lambda e: (e - block) % 1440
    likely = [e for e in all_ if 420 <= far(e) <= 600]
    return sorted(likely, key=lambda e: (abs(far(e) - 540), -all_[e]))[:3] or [(block + 540) % 1440]


def _notes_said(org_id: str, site_id: str) -> dict:
    """A note in the pickup column -> what a person said it means, once for every later sheet."""
    got = supabase.table("tr_said").select("said, means").eq("org_id", org_id).eq("kind", "note").eq("site", site_id).limit(1000).execute().data or []
    return {x["said"]: x["means"] or {} for x in got}


def _same_place(zones: dict, near: dict, text: str) -> list:
    """The zones under which the same sheet writes this place, the closest wording first. A rare word says more than a common one."""
    words = {p: set(p.split()) for p in near}
    df = Counter(w for ws in words.values() for w in ws)
    mine = {w for w in tc.norm(text).split() if len(w) > 1}
    score: Counter = Counter()
    for p, ws in words.items():
        s = sum(1 / df[w] ** 0.5 for w in ws & mine)
        for z, n in near[p].items() if s >= 0.3 else ():
            score[z] = max(score[z], s * (1 + min(n, 9) / 100))
    for z, x in zones.items():
        if any(len(w) > 3 and w in mine for v in [x["name"], *(x.get("aliases") or [])] for w in tc.norm(v).split()):
            score[z] += 0.2
    top = max(score.values(), default=0)
    return [z for z, s in score.most_common(3) if s >= top / 2]


def _like(zones: dict, z: str) -> list:
    names = {}
    for x in zones.values():
        for w in [x["name"], *(x.get("aliases") or [])]:
            names.setdefault(tc.norm(w), x["id"])
    close = difflib.get_close_matches(z, list(names), n=6, cutoff=0.45)
    inside = [n for n in names if n and (n in z or z in n)] if len(z) > 2 else []
    return list(dict.fromkeys(names[n] for n in [*inside, *close]))[:3]


def bucket(t: dict) -> str:
    return f"{t['off']}|{t['dir']}|{t['shift']}|{'+'.join(sorted(t['zones']))}"


# ── against the plan ────────────────────────────────────────────────────────
def _snap(t: dict) -> dict:
    return {k: t[k] for k in ("k", "dir", "off", "shift", "zones", "n", "points", "kind", "depart", "dur")}


def _sig(t: dict) -> tuple:
    return t["dir"], t["off"], t["shift"], tuple(sorted(t["zones"])), t["n"], tuple(sorted((p.get("z") or "", p["name"], p["n"]) for p in t["points"]))


def _common(a: dict, b: dict) -> int:
    x, y = Counter(), Counter()
    for t, c in ((a, x), (b, y)):
        for p in t["points"]:
            c[tc.norm(p["name"])] += p["n"]
    return sum((x & y).values())


def rows_of(org_id: str, site_id: str, day: date, fresh: bool = False) -> dict:
    """{row id: (plan day, row)} of everything this site's sheet of `day` has in the plan."""
    out = {}
    for i in (-1, 0, 1):
        d = tp.get_day(org_id, day + timedelta(days=i), fresh=fresh)
        for r in d.rows.values():
            if r.get("site_id") == site_id and (r.get("sheet") or {}).get("date") == day.isoformat():
                out[r["id"]] = (d.day, r)
    return out


def _union(refs: tc.Refs, site_id: str, snaps: list, cfg: dict) -> dict:
    """One row that carries several of the sheet's trips."""
    if len(snaps) == 1:
        return snaps[0]
    units: Counter = Counter()
    for s in snaps:
        for p in s["points"]:
            units[(p.get("z") or s["zones"][0], p["name"])] += p["n"]
    zs = list(dict.fromkeys(z for s in snaps for z in s["zones"]))
    n, a = sum(s["n"] for s in snaps), snaps[0]
    pts = _points(units, len(zs) > 1)
    depart, dur = measure(refs, site_id, zs, a["dir"], a["shift"], len({p["name"] for p in pts}), cfg)
    return {**a, "zones": zs, "n": n, "points": pts, "kind": kind_of(n, cfg), "depart": depart, "dur": dur}


def fields(refs: tc.Refs, t: dict) -> dict:
    return {"direction": t["dir"], "expected": t["n"], "points": t["points"], "zone_ids": t["zones"], "name": refs.zones_name(t["zones"]), "vehicle_kind": t["kind"], "shift_min": t["shift"]}


def busy(r: dict) -> bool:
    """Has a person already done something with this trip?"""
    return bool(r.get("driver_id") or r.get("vehicle_id") or r.get("pub") or r.get("locked") or r.get("note"))


def compare(refs: tc.Refs, site_id: str, day: date, trips: list, cur: dict, answers: Optional[dict] = None, import_id: Optional[str] = None) -> dict:
    """{ops: {plan day: [changes]}, added, changed, removed, asks} — only what is different."""
    ans = answers or {}
    cfg = tc.settings(refs.org_id)["sheet"]
    old: dict = {}
    for rid, (d, r) in cur.items():
        for s in r["sheet"]["of"]:
            old.setdefault(s["k"], {"snap": s, "rows": []})["rows"].append(rid)
    # which of the old trips is which of the new ones
    left_o, left_n = dict(old), {t["k"]: t for t in trips}
    pair: dict = {}

    def match(group, ok=lambda a, b: True):
        by: dict = defaultdict(lambda: ([], []))
        for k, o in left_o.items():
            by[group(o["snap"])][0].append(k)
        for k, t in left_n.items():
            by[group(t)][1].append(k)
        for os, ns in by.values():
            if not os or not ns:
                continue
            for _, _, a, b in sorted(((-_common(left_o[a]["snap"], left_n[b]), abs(left_o[a]["snap"]["n"] - left_n[b]["n"]), a, b) for a in os for b in ns)):
                if a in left_o and b in left_n and ok(left_o[a]["snap"], left_n[b]):
                    pair[a] = b
                    left_o.pop(a)
                    left_n.pop(b)
    new = dict(left_n)
    match(_sig)
    match(bucket)
    match(lambda t: (t["dir"], t["off"], t["shift"]), lambda a, b: _common(a, b) * 2 >= max(a["n"], b["n"]))

    ops: dict = defaultdict(list)
    added, changed, removed, asks = [], [], [], []
    used = {*old}
    say = lambda s, **x: {"dir": s["dir"], "off": s["off"], "shift": s["shift"], "zones": s["zones"], "n": s["n"], "kind": s["kind"], **x}
    who = lambda ids: next((cur[i][1]["driver_id"] for i in ids if cur[i][1].get("driver_id")), None)
    now_of = {rid: list(r["sheet"]["of"]) for rid, (_, r) in cur.items()}     # what each row will stand for
    touched: set = set()
    gone: set = set()
    take: set = set()

    for a, b in pair.items():
        o, t = old[a], new[b]
        if _sig(o["snap"]) == _sig(t):
            continue
        fresh = {**_snap(t), "k": a}
        rids = o["rows"]
        if len(rids) > 1:                                    # a person divided this trip: they say what happens now
            q = f"changed:{a}:{t['n']}"
            if ans.get(q) not in ("take", "keep"):
                asks.append({**say(t), "id": q, "kind": "changed", "rows": [], "was": o["snap"]["n"], "driver_id": who(rids)})
                continue
            for i in rids:
                now_of[i] = [fresh if s["k"] == a else s for s in now_of[i]]
                touched.add(i)
            if ans[q] == "keep":
                take |= set(rids)
            else:
                gone |= set(rids[1:])
        else:
            now_of[rids[0]] = [fresh if s["k"] == a else s for s in now_of[rids[0]]]
            touched.add(rids[0])
        changed.append(say(t, was=o["snap"]["n"], was_zones=o["snap"]["zones"], driver_id=who(rids)))
    for a, o in left_o.items():
        rids = o["rows"]
        alone = [i for i in rids if len(now_of[i]) == 1]
        if any(busy(cur[i][1]) for i in alone):
            q = f"gone:{a}"
            if ans.get(q) not in ("take", "keep"):
                asks.append({**say(o["snap"]), "id": q, "kind": "gone", "rows": [], "driver_id": who(rids), "told": any(cur[i][1].get("pub") for i in rids)})
                continue
            if ans[q] == "keep":                             # from now on it is an ordinary trip added by hand
                for i in rids:
                    now_of[i] = [s for s in now_of[i] if s["k"] != a]
                    touched.add(i)
                    take.add(i)
                continue
        for i in rids:
            now_of[i] = [s for s in now_of[i] if s["k"] != a]
            touched.add(i)
            if not now_of[i]:
                gone.add(i)
        removed.append(say(o["snap"], driver_id=who(rids)))

    for i in touched:
        d, r = cur[i]
        if i in gone:
            ops[d].append(drop(r))
            continue
        of = now_of[i]
        if not of:
            ops[d].append({"id": i, "set": {"sheet": None, "sheet_key": None, "source": "extra"}})
            continue
        s = {"sheet": {"date": day.isoformat(), "of": of}, "import_id": import_id}
        if i not in take:
            was, t = _union(refs, site_id, r["sheet"]["of"], cfg), _union(refs, site_id, of, cfg)
            s.update(fields(refs, t))
            if r["depart_min"] == was["depart"]:             # a time moved by hand stays where it was put
                s["depart_min"] = t["depart"]
            if r["duration_min"] == was["dur"]:
                s["duration_min"] = t["dur"]
        s = {k: v for k, v in s.items() if r.get(k) != v}
        if s:
            ops[d].append({"id": i, "set": s})
    for t in sorted(left_n.values(), key=lambda t: (t["off"], t["shift"], t["dir"])):
        b, i = bucket(t), 1
        while f"{b}|{i}" in used:
            i += 1
        used.add(f"{b}|{i}")
        ops[day + timedelta(days=t["off"])].append(_fresh(refs, site_id, day, {**_snap(t), "k": f"{b}|{i}"}, import_id))
        added.append(say(t))
    key = lambda x: (x["off"], x["shift"], x["dir"])
    return {"ops": {d: c for d, c in ops.items() if c}, "added": added, "changed": sorted(changed, key=key), "removed": sorted(removed, key=key), "asks": asks}


def _fresh(refs: tc.Refs, site_id: str, day: date, snap: dict, import_id: Optional[str]) -> dict:
    """The change that puts one trip of the sheet in the plan: no driver, no bus, nobody told."""
    return {"new": {"id": str(uuid.uuid4()), "source": "sheet", "site_id": site_id, "import_id": import_id, "depart_min": snap["depart"], "duration_min": snap["dur"], "duration_est": True,
                    "sheet_key": f"{day.isoformat()}|{snap['k']}", "sheet": {"date": day.isoformat(), "of": [snap]}, **fields(refs, snap)}}


def drop(r: dict) -> dict:
    """Take a row out; one the driver was told about is cancelled instead, so he can be told that too."""
    return {"id": r["id"], "set": {"status": "cancelled", "cancel_reason": "sheet"}} if r.get("pub") else {"id": r["id"], "del": True}


# ── the file between upload and save: numbers only, in memory, for an hour ──
_drafts: dict = {}
_lock = threading.Lock()
DRAFT_S = 3600


def _keep(org_id: str, user_id: str, d: dict) -> str:
    now = time.monotonic()
    with _lock:
        for k in [k for k, v in _drafts.items() if now - v["at"] > DRAFT_S]:
            _drafts.pop(k)
        while len(_drafts) >= 40:
            _drafts.pop(min(_drafts, key=lambda k: _drafts[k]["at"]))
        token = uuid.uuid4().hex
        _drafts[token] = {**d, "org": org_id, "user": user_id, "at": now}
    return token


def draft(org_id: str, user_id: str, token: str) -> dict:
    d = _drafts.get(token)
    if not d or d["org"] != org_id or d["user"] != user_id or time.monotonic() - d["at"] > DRAFT_S:
        raise tc.bad("انتهت مهلة هذا الملف. اختره مرة أخرى.", "This file has expired. Choose it again.", 410)
    d["at"] = time.monotonic()
    return d


def upload(refs: tc.Refs, user_id: str, raw: bytes, file_name: str) -> dict:
    if not live_sites(refs):
        raise tc.bad("أضف مواقع العمل من الإعدادات أولًا.", "Add your work sites in Settings first.")
    names: dict = {}
    facts = read(raw, file_name, names)
    asked = {r for s in live_sites(refs) for q in build(refs, s["id"], facts)["questions"] for r in _shown_rows(q)}
    text = f"{re.sub(r'[_]+', ' ', file_name)} | {facts['title']}"
    token = _keep(refs.org_id, user_id, {"facts": facts, "hash": hashlib.sha256(raw).hexdigest(), "file": tc.clean(file_name)[:160], "names": {r: n for r, n in names.items() if r in asked}})
    d = guess_date(file_name.rsplit(".", 1)[0]) or guess_date(facts["title"])
    return {"token": token, "file": tc.clean(file_name)[:160], "site_id": guess_site(refs, text), "date": d.isoformat() if d else None}


# ── what is saved for a site and a day ──────────────────────────────────────
def latest(org_id: str, site_id: str, day: date) -> Optional[dict]:
    r = tc.rows(supabase.table("tr_imports").select("*").eq("org_id", org_id).eq("site_id", site_id).eq("sheet_date", day.isoformat()).eq("status", "active")
                .order("version", desc=True).limit(1))
    return r[0] if r else None


def _known(imp: Optional[dict]) -> dict:
    return {a["id"]: a["value"] for a in (imp or {}).get("answers") or []}


def clean_answers(v) -> dict:
    out = {}
    for k, x in (v or {}).items():
        if isinstance(k, str) and len(k) < 300 and (isinstance(x, str) and len(x) < 90 or isinstance(x, int) and not isinstance(x, bool) and 0 <= x < 1440):
            out[k] = x
    return out


def look(refs: tc.Refs, user_id: str, token: str, site_id: str, day: date, answers: Optional[dict] = None, fresh: bool = False) -> dict:
    """What saving would do. Nothing is written."""
    tc.need(site_id in refs.sites, 400, "Unknown site.")
    f = draft(refs.org_id, user_id, token)
    prev = latest(refs.org_id, site_id, day)
    ans = {**_known(prev), **clean_answers(answers)}
    b = build(refs, site_id, f["facts"], ans)
    cur = rows_of(refs.org_id, site_id, day, fresh=fresh)
    imp_id = str(uuid.uuid4())
    c = compare(refs, site_id, day, b["trips"], cur, ans, imp_id)
    asks = b["questions"] + c["asks"]
    same = bool(prev) and (prev["file_hash"] == f["hash"] and ans == _known(prev) or not c["ops"]) and {q["id"] for q in asks} == {q["id"] for q in prev["open"] or []}
    other = [s["name"] for s in live_sites(refs) if s["id"] != site_id and build(refs, s["id"], f["facts"], {})["counts"]["known"] > 80] if b["counts"]["known"] < 50 else []
    return {"draft": f, "prev": prev, "built": b, "diff": c, "asks": asks, "answers": ans, "same": same, "id": imp_id, "other": other}


def _shown_rows(q: dict) -> list:
    """The rows of a question that the screen names one by one."""
    return q["rows"][:4]


def _names(asks: list, names: Optional[dict]) -> dict:
    """{row: name} for the rows that are still a question, and for no other. This is the only place where an employee's name is kept: it helps the
    person who answers to know whom the row is about, and it is erased with the question."""
    names = {str(k): v for k, v in (names or {}).items()}
    return {str(r): names[str(r)] for q in asks for r in _shown_rows(q) if str(r) in names}


def forget_names(older: date, org_id: Optional[str] = None) -> None:
    """The names of sheets whose day is well over, answered or not."""
    q = supabase.table("tr_imports").update({"names": None}).lt("sheet_date", older.isoformat()).not_.is_("names", "null")
    (q.eq("org_id", org_id) if org_id else q).execute()


def _ask_rows(asks: list) -> int:
    return len({r for q in asks for r in q["rows"]}) + sum(1 for q in asks if not q["rows"])


def view(refs: tc.Refs, x: dict, site_id: str, day: date) -> dict:
    p, c = x["prev"], x["diff"]
    asked = {q["id"] for q in x["asks"]}
    return {"site_id": site_id, "date": day.isoformat(), "file": x["draft"]["file"], "counts": {**x["built"]["counts"], "ask_rows": _ask_rows(x["asks"])}, "missing": x["built"]["missing"], "again": x["draft"]["facts"].get("again") or [],
            "sheet": x["draft"]["facts"].get("sheet"), "others": x["draft"]["facts"].get("others") or [], "questions": x["asks"], "names": _names(x["asks"], x["draft"].get("names")),
            "answered": {k: v for k, v in x["answers"].items() if k not in asked}, "same": x["same"], "other_site": x["other"][0] if x["other"] else None,
            "prev": {"version": p["version"], "file": p["file_name"], "at": p["created_at"], "by": p["created_by_name"]} if p else None,
            "diff": {k: c[k] for k in ("added", "changed", "removed")} if p else None,
            "changes": sum(len(v) for v in c["ops"].values())}


def _answer_log(before: list, ans: dict, asks_before: dict, who: dict) -> list:
    """Every answer with who gave it and when; older ones keep theirs."""
    had = {a["id"]: a for a in before or []}
    now = tc.now_utc().isoformat()
    out = []
    for k, v in ans.items():
        if k in had and had[k]["value"] == v:
            out.append(had[k])
        else:
            q = asks_before.get(k) or {}
            out.append({"id": k, "kind": k.split(":", 1)[0], "rows": q.get("rows") or [], "text": q.get("text"), "value": v, "by": who.get("id"), "by_name": who.get("name"), "at": now})
    return out


def _learn(refs: tc.Refs, site_id: str, who: dict, ans: dict, facts: dict) -> None:
    """A spelling or a note a person explained once is never asked about again."""
    notes = facts.get("notes") or {}
    said = {k: [None, None] if ans["note:" + k] == "skip" else str(ans["note:" + k]).split("|") for k in notes if "note:" + k in ans}
    if said:
        old, zones = _notes_said(refs.org_id, site_id), zones_of(refs, site_id)
        rows = [{"org_id": refs.org_id, "kind": "note", "site": site_id, "said": k, "means": {"in": v[0], "out": v[1]}, "updated_by": who.get("id"), "updated_at": tc.now_utc().isoformat()}
                for k, v in said.items() if len(v) == 2 and all(z is None or z in zones for z in v) and old.get(k) != {"in": v[0], "out": v[1]}]
        if rows:
            supabase.table("tr_said").upsert(rows, on_conflict="org_id,kind,site,said").execute()
    add: dict = defaultdict(list)
    for k, v in ans.items():
        z = refs.zones.get(v) if k.startswith("spell:") and isinstance(v, str) else None
        n = k[6:]
        if z and n in facts["spell"] and n not in {tc.norm(w) for w in [z["name"], *(z.get("aliases") or [])]}:
            add[z["id"]].append(facts["spell"][n]["text"])
    for zid, words in add.items():
        supabase.table("tr_zones").update({"aliases": [*(refs.zones[zid].get("aliases") or []), *words]}).eq("id", zid).eq("org_id", refs.org_id).execute()
    if add:
        tc.forget(refs.org_id)


def _parts(ops: dict, who: dict, batch: str, source: str, note: Optional[str]) -> list:
    return [{"date": d.isoformat(), "batch": batch, "actor": who.get("id"), "actor_name": who.get("name"), "source": source, "note": note, "log": True, "changes": c}
            for d, c in sorted(ops.items())]


def _send(org_id: str, site_id: str, day: date, base: int, **p) -> dict:
    got = tc.rpc("tr_sheet_apply", {"p": {"org": org_id, "site": site_id, "date": day.isoformat(), "base": base, **p}})
    for i in (-1, 0, 1):
        tp.forget_day(org_id, day + timedelta(days=i))
    if not got.get("ok"):
        raise tc.bad("غيّر شخص آخر هذا اليوم قبلك. راجع الأرقام ثم احفظ مرة أخرى.", "Someone else changed this day just before you. Look at the numbers, then save again.", 409)
    return got


def save(refs: tc.Refs, user: dict, token: str, site_id: str, day: date, answers: Optional[dict]) -> dict:
    who = tc.actor(user)
    first = look(refs, user["id"], token, site_id, day, {})          # the questions as they were, for the log
    x = look(refs, user["id"], token, site_id, day, answers, fresh=True)
    if x["same"]:
        return {"same": True, "version": x["prev"]["version"], "days": [], "open": len(x["asks"])}
    facts, prev, batch = x["draft"]["facts"], x["prev"], str(uuid.uuid4())
    ops = x["diff"]["ops"]
    days = sorted({d.isoformat() for d in ops} | ({day.isoformat()} if not ops else set()))
    row = {"id": x["id"], "file_name": x["draft"]["file"], "file_hash": x["draft"]["hash"], "counts": {**x["built"]["counts"], "ask_rows": _ask_rows(x["asks"])},
           "data": {k: v for k, v in facts.items() if k not in ("title", "sheet", "others")}, "open": x["asks"], "answers": _answer_log((prev or {}).get("answers"), x["answers"], {q["id"]: q for q in first["asks"]}, who),
           "names": _names(x["asks"], x["draft"].get("names")) or None, "batch_id": batch, "days": days, "created_by": who["id"], "created_by_name": who["name"]}
    got = _send(refs.org_id, site_id, day, prev["version"] if prev else 0, **{"import": row}, parts=_parts(ops, who, batch, "sheet", x["draft"]["file"]))
    supabase.table("tr_imports").update({"names": None}).eq("org_id", refs.org_id).eq("site_id", site_id).eq("sheet_date", day.isoformat()).neq("id", got["id"]).not_.is_("names", "null").execute()
    _learn(refs, site_id, who, x["answers"], facts)
    return {"same": False, "id": got["id"], "version": got["version"], "days": days, "open": len(x["asks"]),
            "added": len(x["diff"]["added"]), "changed": len(x["diff"]["changed"]), "removed": len(x["diff"]["removed"])}


def _of(org_id: str, iid: str) -> dict:
    r = tc.rows(supabase.table("tr_imports").select("*").eq("org_id", org_id).eq("id", iid).limit(1))
    tc.need(bool(r) and r[0]["status"] == "active", 404, "This sheet is no longer in the plan.")
    last = latest(org_id, r[0]["site_id"], date.fromisoformat(r[0]["sheet_date"]))
    if last["id"] != iid:
        raise tc.bad("رُفعت نسخة أحدث من هذا الشيت.", "A newer version of this sheet was uploaded.", 409)
    return r[0]


def answer(refs: tc.Refs, user: dict, iid: str, answers: dict) -> dict:
    """Questions answered after the sheet was saved: the same upload, a little more complete."""
    who = tc.actor(user)
    imp = _of(refs.org_id, iid)
    day = date.fromisoformat(imp["sheet_date"])
    ans = {**_known(imp), **clean_answers(answers)}
    b = build(refs, imp["site_id"], imp["data"], ans)
    c = compare(refs, imp["site_id"], day, b["trips"], rows_of(refs.org_id, imp["site_id"], day, fresh=True), ans, iid)
    asks = b["questions"] + c["asks"]
    days = sorted({*imp["days"], *(d.isoformat() for d in c["ops"])})
    _send(refs.org_id, imp["site_id"], day, imp["version"], parts=_parts(c["ops"], who, imp["batch_id"], "sheet", "answer"),
          patch={"id": iid, "answers": _answer_log(imp["answers"], ans, {q["id"]: q for q in imp["open"]}, who), "open": asks, "days": days,
                 "counts": {**b["counts"], "ask_rows": _ask_rows(asks)}})
    names = _names(asks, imp.get("names"))
    if names != (imp.get("names") or {}):
        supabase.table("tr_imports").update({"names": names or None}).eq("org_id", refs.org_id).eq("id", iid).execute()
    _learn(refs, imp["site_id"], who, ans, imp["data"])
    return {"id": iid, "open": asks, "days": days}


def undo(refs: tc.Refs, user: dict, iid: str) -> dict:
    """Take one upload out of both plan days, and nothing else. What it replaced comes back."""
    imp = _of(refs.org_id, iid)
    day = date.fromisoformat(imp["sheet_date"])
    log = tc.all_rows(lambda: supabase.table("tr_changes").select("id, plan_date, plan_id, before, after").eq("org_id", refs.org_id).eq("batch_id", imp["batch_id"]).order("id"))
    cur = rows_of(refs.org_id, imp["site_id"], day, fresh=True)
    days = {d: tp.get_day(refs.org_id, d) for d in {date.fromisoformat(x["plan_date"]) for x in log}}
    by: dict = defaultdict(list)
    for x in log:
        by[(x["plan_date"], x["plan_id"])].append(x)
    ops: dict = defaultdict(list)
    done: set = set()
    keys = lambda r: {s["k"] for s in ((r or {}).get("sheet") or {}).get("of") or []}
    out_keys: set = set()                                    # trips only this upload brought
    fixed: set = set()                                       # trips that go back to what they were
    for xs in by.values():
        if xs[0]["before"] is None:
            for x in xs:
                out_keys |= keys(x["after"])
    for (pd, rid), xs in by.items():
        d = date.fromisoformat(pd)
        now = days[d].rows.get(rid)
        first, last = xs[0], xs[-1]
        if now:                                              # joined by hand since: the other trip in it stands alone again
            mine = {k for x in xs for r in (x["before"], x["after"]) for k in keys(r)} | out_keys
            ops[d] += [_fresh(refs, imp["site_id"], day, s, now.get("import_id")) for s in ((now.get("sheet") or {}).get("of") or []) if s["k"] not in mine]
        if first["before"] is None:
            if now:
                ops[d].append(drop(now))
            done.add(rid)
            continue
        back: dict = {}
        for x in xs:
            for k, v in x["before"].items():
                back.setdefault(k, v)
        if last["after"] is None:
            if not now:
                ops[d].append({"new": {**last["before"], **back}})
        elif now:
            ops[d].append({"id": rid, "set": back})
        fixed |= {s["k"] for s in (back.get("sheet") or {}).get("of") or []}
        done.add(rid)
    for rid, (d, r) in cur.items():                          # pieces a person made afterwards out of those trips
        if rid in done:
            continue
        rest = [s for s in r["sheet"]["of"] if s["k"] not in out_keys and s["k"] not in fixed]
        if not rest:
            ops[d].append(drop(r))
        elif len(rest) < len(r["sheet"]["of"]):
            t = _union(refs, imp["site_id"], rest, tc.settings(refs.org_id)["sheet"])
            ops[d].append({"id": rid, "set": {"sheet": {**r["sheet"], "of": rest}, **fields(refs, t)}})
    batch = str(uuid.uuid4())
    who = tc.actor(user)
    _send(refs.org_id, imp["site_id"], day, imp["version"], parts=_parts(ops, who, batch, "sheet_undo", imp["file_name"]),
          patch={"id": iid, "status": "undone", "undone_at": tc.now_utc().isoformat(), "undone_by": who["id"]})
    supabase.table("tr_changes").update({"reverted_by": batch}).eq("org_id", refs.org_id).eq("batch_id", imp["batch_id"]).execute()
    supabase.table("tr_imports").update({"names": None}).eq("org_id", refs.org_id).eq("id", iid).execute()
    return {"days": sorted(d.isoformat() for d in ops) or imp["days"], "removed": sum(1 for c in ops.values() for x in c if x.get("del"))}


def of_day(org_id: str, day: date) -> list:
    """The sheets whose trips are in this plan day (its own, and yesterday's: its last departures are this morning)."""
    got = tc.rows(supabase.table("tr_imports").select("id, site_id, sheet_date, version, file_name, counts, open, names, days, batch_id, created_at, created_by_name").eq("org_id", org_id)
                  .eq("status", "active").gte("sheet_date", (day - timedelta(days=1)).isoformat()).lte("sheet_date", (day + timedelta(days=1)).isoformat())
                  .order("sheet_date", desc=True).order("version", desc=True))
    top: dict = {}
    for r in got:
        top.setdefault((r["site_id"], r["sheet_date"]), r)
    return [r for r in top.values() if r["sheet_date"] == day.isoformat() or day.isoformat() in (r["days"] or [])]


# ── by hand: add, divide, join ──────────────────────────────────────────────
def new_row(refs: tc.Refs, n: dict) -> dict:
    """A trip a person adds: a site, a direction, the shift's hour, zones and a number of people. No line."""
    site = refs.sites.get(n.get("site_id"))
    tc.need(site is not None, 400, "Unknown site.")
    cfg = tc.settings(refs.org_id)["sheet"]
    zs = [z for z in n.get("zone_ids") or [] if z in zones_of(refs, site["id"])]
    if not zs:
        raise tc.bad("اختر المنطقة.", "Choose the zone.")
    h, people = n.get("shift_min"), n.get("expected")
    if not isinstance(h, int) or not 0 <= h < 1800:
        raise tc.bad("اختر الساعة.", "Choose the hour.")
    if not isinstance(people, int) or not 1 <= people <= 200:
        raise tc.bad("اكتب عدد الأشخاص.", "Type the number of people.")
    direction = "out" if n.get("direction") == "out" else "in"
    shift = 1440 + h if h < cfg["cutoff_min"] else h
    depart, dur = measure(refs, site["id"], zs, direction, shift, 1, cfg)
    kind = n.get("vehicle_kind") if n.get("vehicle_kind") in ("bus", "car") else kind_of(people, cfg)
    return {"direction": direction, "depart_min": depart, "duration_min": dur, "duration_est": True, "expected": people, "source": "extra", "site_id": site["id"], "zone_ids": zs,
            "name": refs.zones_name(zs), "shift_min": shift, "vehicle_kind": kind, "note": tc.clean(n.get("note")) or None, "driver_id": n.get("driver_id"), "vehicle_id": n.get("vehicle_id")}


def _units(r: dict) -> dict:
    z0 = (r.get("zone_ids") or [""])[0]
    u: Counter = Counter()
    for p in r.get("points") or []:
        u[(p.get("z") or z0, p["name"])] += p["n"]
    short = (r.get("expected") or 0) - sum(u.values())
    if short > 0:                                            # people nobody wrote a point for
        u[(z0, "")] += short
    return dict(u)


def _part(refs: tc.Refs, r: dict, units: dict, cfg: dict) -> dict:
    zs = [z for z in r.get("zone_ids") or [] if any(k[0] == z for k in units)] or (r.get("zone_ids") or [])
    n = sum(units.values())
    named = any(k[1] for k in units)
    return {"expected": n, "zone_ids": zs, "points": _points(units, len(zs) > 1) if named else None, "name": refs.zones_name(zs) or r.get("name"), "vehicle_kind": kind_of(n, cfg)}


def split(refs: tc.Refs, day: date, rid: str, who: dict, n: Optional[int] = None) -> dict:
    """One trip becomes two vehicles. The first keeps the driver; the second waits for one."""
    d = tp.get_day(refs.org_id, day)
    r = d.rows.get(rid)
    tc.need(r is not None and r["status"] == "planned", 404, "This trip is no longer in the plan.")
    if not r.get("site_id") or (r.get("expected") or 0) < 2:
        raise tc.bad("لا يمكن تقسيم رحلة فيها شخص واحد.", "A trip with one person cannot be divided.")
    cfg = tc.settings(refs.org_id)["sheet"]
    u = _units(r)
    total = sum(u.values())
    if n:                                                    # the person said how many ride in the second one
        tc.need(1 <= n < total, 400, "Bad number of people.")
        a, b = dict(u), {}
        for k in sorted(u, key=lambda k: (u[k], k)):
            t = min(a[k], n - sum(b.values()))
            if t > 0:
                b[k] = t
                a[k] -= t
        a = {k: v for k, v in a.items() if v}
    else:
        a, b = pack(u, math.ceil(total / 2))[:2]
    one, two = _part(refs, r, a, cfg), _part(refs, r, b, cfg)
    copy = {k: r.get(k) for k in ("direction", "depart_min", "duration_min", "duration_est", "site_id", "import_id", "sheet_key", "sheet", "shift_min", "source", "client_id", "price")}
    return tp._rpc_apply(d, [{"id": rid, "set": one, "was": {"expected": r.get("expected")}}, {"new": {"id": str(uuid.uuid4()), **copy, **two}}], who, source="split")


def join(refs: tc.Refs, day: date, ids: list, who: dict) -> dict:
    """Two trips of the same hour and direction ride in one vehicle."""
    d = tp.get_day(refs.org_id, day)
    rs = [d.rows.get(i) for i in ids]
    tc.need(len(set(ids)) == 2 and all(r is not None and r["status"] == "planned" for r in rs), 404, "This trip is no longer in the plan.")
    a, b = sorted(rs, key=lambda r: (not r.get("pub"), not r.get("driver_id"), -(r.get("expected") or 0)))
    if not a.get("site_id") or a.get("site_id") != b.get("site_id") or a["direction"] != b["direction"] or a.get("shift_min") != b.get("shift_min"):
        raise tc.bad("يمكن دمج رحلتين لنفس الموقع والساعة والاتجاه فقط.", "Only two trips of the same site, hour and direction can be joined.")
    if b.get("pub") or b.get("trip_id"):
        raise tc.bad("الرحلة الثانية نُشرت لسائقها. ألغها أولًا.", "The second trip was already sent to its driver. Cancel it first.", 409)
    cfg = tc.settings(refs.org_id)["sheet"]
    u = dict(Counter(_units(a)) + Counter(_units(b)))
    zs = list(dict.fromkeys([*(a.get("zone_ids") or []), *(b.get("zone_ids") or [])]))
    one = _part(refs, {**a, "zone_ids": zs}, u, cfg)
    depart, dur = measure(refs, a["site_id"], one["zone_ids"], a["direction"], a["shift_min"], len(one["points"] or [0]), cfg)
    s = {**one, **({"depart_min": depart, "duration_min": dur} if a.get("duration_est") else {})}
    of = {x["k"]: x for r in (a, b) for x in (r.get("sheet") or {}).get("of") or []}
    if of:
        s["sheet"] = {**(a.get("sheet") or b["sheet"]), "of": list(of.values())}
        s["import_id"], s["sheet_key"] = a.get("import_id") or b.get("import_id"), a.get("sheet_key") or b.get("sheet_key")
    if not a.get("driver_id") and b.get("driver_id"):
        s.update(driver_id=b["driver_id"], vehicle_id=b.get("vehicle_id") or a.get("vehicle_id"))
    return tp._rpc_apply(d, [{"id": a["id"], "set": s, "was": {"expected": a.get("expected")}}, {"id": b["id"], "del": True}], who, source="join")


# ── the sites and their zones ───────────────────────────────────────────────
def _spot(b: dict, f: dict) -> None:
    for k, lim in (("lat", 90), ("lng", 180)):
        if k in b:
            try:
                f[k] = float(b[k]) if b[k] not in (None, "") else None
            except (TypeError, ValueError):
                f[k] = None
            tc.need(f[k] is None or abs(f[k]) <= lim, 400, "Bad place.")


def _words(v) -> list:
    out: dict = {}
    for w in v or []:
        t = tc.clean(w)[:80]
        if tc.norm(t):
            out.setdefault(tc.norm(t), t)
    return list(out.values())[:200]


def save_site(refs: tc.Refs, body: dict, who: dict, sid: Optional[str] = None) -> dict:
    tc.need(sid is None or sid in refs.sites, 404, "Site not found.")
    f: dict = {}
    if "name" in body or sid is None:
        f["name"] = tc.clean(body.get("name"))[:120]
        if not f["name"]:
            raise tc.bad("اكتب اسم الموقع.", "Type the site's name.")
        if any(tc.norm(s["name"]) == tc.norm(f["name"]) and s["id"] != sid for s in live_sites(refs)):
            raise tc.bad("هذا الموقع موجود من قبل.", "This site already exists.", 409)
    if "words" in body:
        f["words"] = _words(body["words"])
    if "address" in body:
        f["address"] = tc.clean(body["address"])[:200] or None
    if "archived" in body:
        f["archived_at"] = tc.now_utc().isoformat() if body["archived"] else None
    _spot(body, f)
    if sid:
        row = supabase.table("tr_sites").update(f).eq("id", sid).eq("org_id", refs.org_id).execute().data[0]
    else:
        row = supabase.table("tr_sites").insert({**f, "org_id": refs.org_id, "created_by": who.get("id")}).execute().data[0]
    tc.forget(refs.org_id)
    return row


def save_zone(refs: tc.Refs, body: dict, who: dict, zid: Optional[str] = None) -> dict:
    old = refs.zones.get(zid) if zid else None
    tc.need(zid is None or old is not None, 404, "Zone not found.")
    site_id = old["site_id"] if old else body.get("site_id")
    tc.need(site_id in refs.sites, 400, "Unknown site.")
    mates = {k: z for k, z in zones_of(refs, site_id).items() if k != zid}
    f: dict = {}
    if "name" in body or old is None:
        f["name"] = tc.clean(body.get("name"))[:120]
        if not tc.norm(f["name"]):
            raise tc.bad("اكتب اسم المنطقة.", "Type the zone's name.")
    if "aliases" in body:
        f["aliases"] = _words(body["aliases"])
    known = _speller(mates)
    for w in [f.get("name"), *(f.get("aliases") or [])]:
        o = known(tc.norm(w)) if w else None
        if o:
            raise tc.bad(f"«{w}» مكتوبة في منطقة {mates[o]['name']}.", f"“{w}” already belongs to {mates[o]['name']}.", 409)
    _spot(body, f)
    if "lat" in body:
        f["approx"] = bool(body.get("approx", False)) and f.get("lat") is not None
    if "reserved_name" in body:                              # who it is reserved for: his name stands in the group list
        f["reserved_name"] = tc.clean(body["reserved_name"])[:60] or None
    for k in ("far", "reserved"):                            # read by the engine that hands the trips out
        if k in body:
            f[k] = bool(body[k])
    if "archived" in body:
        f["archived_at"] = tc.now_utc().isoformat() if body["archived"] else None
    for k in ("always_with", "fits_with"):
        if k in body:
            f[k] = [z for z in dict.fromkeys(body[k] or []) if z in mates]
    if f.get("always_with") and "fits_with" in f:
        f["fits_with"] = [z for z in f["fits_with"] if z not in f["always_with"]]
    if zid:
        row = supabase.table("tr_zones").update(f).eq("id", zid).eq("org_id", refs.org_id).execute().data[0]
    else:
        row = supabase.table("tr_zones").insert({**f, "org_id": refs.org_id, "site_id": site_id, "created_by": who.get("id")}).execute().data[0]
    for k in ("always_with", "fits_with"):                   # what shares with me, I share with
        if k not in f:
            continue
        for o, z in mates.items():
            has, want = row["id"] in (z.get(k) or []), o in f[k]
            if has != want:
                supabase.table("tr_zones").update({k: [x for x in z.get(k) or [] if x != row["id"]] + ([row["id"]] if want else [])}).eq("id", o).eq("org_id", refs.org_id).execute()
    tc.forget(refs.org_id)
    if old and f.get("name") and f["name"] != old["name"]:
        _rename(tc.refs(refs.org_id), zid, who)
    return row


def _rename(refs: tc.Refs, zid: str, who: dict) -> None:
    """Trips from today on carry the zone's new name."""
    got = tc.all_rows(lambda: supabase.table("tr_trips").select("id, plan_date, zone_ids").eq("org_id", refs.org_id).gte("plan_date", tc.today().isoformat())
                      .contains("zone_ids", f'["{zid}"]').order("id"))
    by: dict = defaultdict(list)
    for r in got:
        by[date.fromisoformat(r["plan_date"])].append({"id": r["id"], "set": {"name": refs.zones_name(r["zone_ids"])}})
    for d, c in by.items():
        tp._rpc_apply(tp.get_day(refs.org_id, d), c, who, source="zones", log_it=False)
