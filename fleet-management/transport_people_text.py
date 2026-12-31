"""TRANSPORT MODULE — drivers from a pasted text, as a company writes them on WhatsApp.

read(text, refs)      one row for each driver: name, bus number, area, hours, mobile, in any order, with whatever is missing left out
read_hours(phrase)    (start from, start to, end from, end to) in minutes after midnight; past 1440 is the next morning

One line for each driver, or a few lines for each: both are read. The number with 11 digits is a mobile, "8 or 9 to 8 or 9" is the
hours, the other number is the bus, and of the words that are left the first is the name and the second is the area. Nothing is
saved here: the rows go through the same preview as an Excel file, where a person sees each field and may correct it.
"""

from __future__ import annotations

import re
from typing import Optional

import transport_core as tc

_FOLD = str.maketrans({"أ": "ا", "إ": "ا", "آ": "ا", "ٱ": "ا", "ى": "ي", "ة": "ه"})
_AM = r"(?:صباحا|الصبح|صبح|فجرا|الفجر|ص|am)"
_PM = r"(?:مساء|المغرب|العصر|عصرا|الظهر|ظهرا|العشاء|ظ|م|pm)"
_NIGHT = r"(?:بالليل|ليلا|الليل)"
_T = rf"(?:الساعه\s*)?(\d{{1,2}})(?:[:.](\d{{2}}))?(?!\d)\s*({_AM}|{_PM}|{_NIGHT})?(?![^\W\d_])"
_SIDE = rf"{_T}(?:\s*(?:او|or|/)\s*{_T})?"
_TO = r"(?:الي|لحد|لغايه|حتي|ل|to|until)"
HOURS = [re.compile(rf"(?:(?:من|from)\s*)?(?<!\d){_SIDE}\s*{to}\s*{_SIDE}", re.I) for to in (_TO, r"[-–—]")]
PHONE = re.compile(r"(?<!\d)(?:(?:\+|00)?20[\s-]?)?0?1[0125](?:[\s-]?\d){8}(?!\d)")
BUS = [re.compile(r"(?:(?:الباص|باص|اتوبيس|ميكروباص|العربيه|عربيه|السياره|سياره|bus|رقم|no)[\s:#.]*)+(\d{1,6})(?!\d)", re.I), re.compile(r"(?<!\d)(\d{2,6})(?!\d)")]
CAR = re.compile(r"(?:عربيه|عربيته|عربيته ال|سياره|سيارته)\s*(?:ال)?(?:ملاكي|خاصه)")
NAME_IS = {"الاسم", "اسم", "اسم السائق", "اسم السواق", "السائق", "السواق", "name", "driver"}
AREA_IS = {"السكن", "سكن", "ساكن", "ساكن في", "المنطقه", "منطقه", "بيبات", "بيبات في", "المبيت", "مبيت", "مكان المبيت", "مكان السكن", "العنوان", "area", "home"}
SKIP = {"الباص", "باص", "رقم الباص", "رقم", "المواعيد", "مواعيد", "الميعاد", "مواعيد العمل", "الشغل", "شغال", "ساعات العمل", "الساعات", "الورديه", "ورديه", "الشيفت", "شيفت", "العربيه", "عربيه",
        "الموبايل", "موبايل", "رقم الموبايل", "التليفون", "تليفون", "ت", "م", "من", "في", "ل", "الي", "و", "bus", "hours", "phone", "mobile"}
HEAD = re.compile(r"(?:السائقين|السواقين|سائقين|سواقين|drivers|السلام عليكم)", re.I)


def _twin(s: str) -> str:
    """The same length as the text, with the letters people mix up written one way."""
    return tc.en_digits(s).translate(_FOLD).lower()


def _clean(line: str) -> str:
    t = tc.clean(line.replace("\t", " | "))
    t = "".join(c for c in t if c != "ـ" and not "\u064b" <= c <= "\u065f")
    t = re.sub(r"^\[[^\]]*\]\s*[^:]{1,40}:\s*", "", t)                       # "[31/12, 8:12 PM] somebody: " of a copied message
    return re.sub(r"[^\w\s:/.,،؛;()|+\-–—#]", " ", t)


def _hours_at(low: str):
    return next((m for rx in HOURS for m in [rx.search(low)] if m), None)


def _may_be(h: str, mm: Optional[str], word: Optional[str], end: bool) -> list:
    """The minutes a written hour may mean: one if it says which half of the day, both if it does not."""
    n, m = int(h), int(mm or 0)
    if n > 24 or m > 59:
        return []
    if n > 12 or n == 0:
        return [n % 24 * 60 + m]
    am, pm = n % 12 * 60 + m, n % 12 * 60 + m + 720
    if not word:
        return [am, pm]
    if re.fullmatch(_AM, word):
        return [am]
    if re.fullmatch(_NIGHT, word):
        return [am if n == 12 or n < 5 else pm]
    return [am, pm] if n == 12 and word in ("م", "pm") and end else [pm]     # many write midnight as 12 م


def read_hours(phrase) -> Optional[tuple]:
    low = _twin(_clean(str(phrase or "")))
    m = _hours_at(low)
    if not m:
        return None
    g = [m.groups()[i:i + 3] for i in range(0, 12, 3)]
    s1, s2, e1, e2 = (_may_be(*x, end=i > 1) if x[0] else None for i, x in enumerate(g))
    best = None
    for s in s1 or []:
        for e in e1 or []:
            e += 1440 if e <= s else 0
            n = (e - s) / 60                                                 # a day of work begins in the morning and is about twelve hours, unless they say so
            cost = abs(n - 12) * 0.3 + (0 if 240 <= s < 720 else 1 if s == 720 else 2 if s > 720 else 3) + (6 if not 6 <= n <= 16 else 0)
            if best is None or cost < best[0]:
                best = (cost, s, e)
    if not best:
        return None
    _, s, e = best
    near = lambda opts, x: min((o + d for o in opts for d in (0, 1440)), key=lambda v: abs(v - x)) if opts else x       # noqa: E731
    a, b = near(s2, s), near(e2, e)
    return min(s, a), max(s, a), min(e, b), max(e, b)


def _items(line: str) -> tuple:
    """([(kind, value)] in the order written, private car)"""
    low, got = _twin(line), []

    def cut(m, kind, value) -> None:
        nonlocal low, line
        got.append((m.start(), kind, value))
        gap = "|" + " " * (m.end() - m.start() - 1)
        low, line = low[:m.start()] + gap + low[m.end():], line[:m.start()] + gap + line[m.end():]
    if m := PHONE.search(low):
        cut(m, "phone", re.sub(r"\D", "", m[0]))
    car = CAR.search(low)
    if car:
        cut(car, "car", True)
    named = BUS[0].search(low)
    if named and not (h := _hours_at(low)) or named and named.end() <= h.start() + 1:
        cut(named, "bus", named[1])
    if m := _hours_at(low):
        cut(m, "hours", line[m.start():m.end()].strip())
    if not any(k == "bus" for _, k, _ in got) and (m := BUS[0].search(low) or BUS[1].search(low) or re.search(r"(?<!\d)(\d)(?!\d)", low)):
        cut(m, "bus", m[1])
    want = "text"
    for m in re.finditer(r"[^|,،؛;/()+:#.\-–—]+", line):
        t = tc.clean(m[0])
        k = _twin(t)
        if not re.search(r"[^\W\d_]{2}", k):
            continue
        if k in NAME_IS or k in AREA_IS:
            want = "name" if k in NAME_IS else "area"
            continue
        if x := re.search(r"\s+و?(?:مواعيده|شغله|شغال|بيشتغل|ساعاته)$", k):
            t, k = t[:x.start()], k[:x.start()]
        if k in SKIP:
            continue
        if x := re.match(r"(?:ساكن في|ساكن|بيبات في|بيبات|السكن|سكن|المنطقه|منطقه|من)\s+(?=\S{2})", k):
            t, want = t[x.end():], "area"
        elif x := re.match(r"(?:كابتن|الاسطي|اسطي|السائق|السواق|الاسم)\s+(?=\S{2})", k):
            t, want = t[x.end():], "name"
        got.append((m.start(), want, t))
        want = "text"
    return [(k, v) for _, k, v in sorted(got, key=lambda x: x[0])], bool(car)


def _is_head(items: list, line: str) -> bool:
    return not items or (HEAD.search(_twin(line)) is not None and not any(k in ("bus", "hours", "phone") for k, _ in items))


def places(refs: tc.Refs) -> dict:
    """{compared name: point or None} of every area this company already uses."""
    out: dict = {}
    for d in refs.drivers.values():
        if d.get("home_name"):
            p = (d["home_lat"], d["home_lng"]) if d.get("home_lat") is not None and d.get("home_lng") is not None else None
            k = tc.norm(d["home_name"])
            out[k] = out.get(k) or p
    for z in refs.zones.values():
        p = (z["lat"], z["lng"]) if z.get("lat") is not None and z.get("lng") is not None else None
        out[tc.norm(z["name"])] = p or out.get(tc.norm(z["name"]))
    return out


def read(text: str, refs: tc.Refs) -> list:
    """[{row, values}]: values holds only what was written."""
    known, lines = places(refs), []
    for raw in str(text or "").splitlines():
        line = _clean(raw)
        if not line.strip(" |"):
            lines.append(None)                                               # an empty line parts two drivers
            continue
        n = sum(1 for x in lines if x)
        line = re.sub(r"^\W*\d{1,3}\s*[-–.):]+\s*(?=[^\W\d_])", "", tc.en_digits(line))
        line = re.sub(rf"^\W*{n + 1}\s+(?=[^\W\d_])", "", line)
        items, _ = _items(line)
        if _is_head(items, line):
            continue
        out = []
        for k, v in items:                                                   # "name area" with nothing between them: cut where a known area begins
            w = v.split() if k == "text" else []
            j = next((j for j in range(1, len(w)) if tc.norm(" ".join(w[j:])) in known), None)
            out += [("text", " ".join(w[:j])), ("area", " ".join(w[j:]))] if j else [(k, v)]
        lines.append(out)
    full = [x for x in lines if x]
    has = lambda x, *ks: any(k in ks for k, _ in x)                          # noqa: E731
    word = lambda x: has(x, "text", "name")                                  # noqa: E731
    by_line = sum(1 for x in full if word(x) and has(x, "bus", "hours", "phone", "area", "car") or sum(k == "text" for k, _ in x) > 1) * 2 >= len(full) \
        or not any(has(x, "bus", "hours", "phone", "area", "car") for x in full)
    rows, cur, last = [], {}, None

    def close() -> None:
        nonlocal cur, last
        if cur:
            rows.append(cur)
        cur, last = {}, None
    FIELD = {"phone": "phone", "bus": "usual_bus", "hours": "hours", "car": "private_car"}
    for x in lines:
        if x is None:
            if not by_line:
                close()
            continue
        if by_line and word(x) and not (cur and "home_name" not in cur and all(k != "name" and (k != "text" or tc.norm(v) in known) for k, v in x)):
            close()
        for k, v in x:
            if k in FIELD:
                f = FIELD[k]
                if f in cur and f != "private_car":
                    if not by_line and last == "home_name" and cur.get("name"):      # what was taken for the area was the next driver's name
                        nxt = cur.pop("home_name")
                        close()
                        cur["name"] = nxt
                    else:
                        close()
                cur[f] = v
                last = f
                continue
            if k == "name" or (k == "text" and "name" not in cur):
                if "name" in cur:
                    close()
                cur["name"], last = v, "name"
            elif "home_name" not in cur and not (not by_line and last == "hours" and tc.norm(v) not in known and k == "text"):
                cur["home_name"], last = v, "home_name"
            elif by_line:
                cur["notes"] = f"{cur['notes']}، {v}" if cur.get("notes") else v
            else:
                close()
                cur["name"], last = v, "name"
    close()
    return [{"row": i, "values": r} for i, r in enumerate(rows, 1)]
