"""TRANSPORT MODULE — reading a pasted list ("أحمد - القرية الذكية - باص 12").

One assignment per line, in any order, small spelling differences allowed.
Deterministic: no AI, the same text always gives the same answer. Every line
says how sure it is; a doubtful one lists the possibilities and is never applied
until the dispatcher picks one.

How a line is read: the time, the direction and the bus are taken out by their
shape; the rest is cut into runs of words, and each run is compared with every
driver's and every line's name (letters that look alike are the same letter, a
word may differ by a letter or two, a rare word counts more than "محمد").
"""

from __future__ import annotations

import math
import re
from typing import Optional

import transport_core as tc

NOISE = {"خط", "باص", "اتوبيس", "سواق", "سائق", "كابتن", "الاسطي", "اسطي", "استاذ", "ا", "عم", "مع", "علي_خط", "line", "driver", "bus", "رحله", "العربيه", "عربيه"}
# "خطة الأحد", "جدول بكره ٢٧/١٢": the title of a list, not one of its lines
TITLE = {"خطه", "جدول", "توزيع", "توزيعه", "كشف", "يوم", "بكره", "غدا", "اليوم", "النهارده", "بتاريخ", "تاريخ", "السلام", "عليكم", "صباح", "الخير", "يا", "شباب", "السبت", "الاحد", "الاثنين",
         "الاتنين", "الثلاثاء", "التلات", "الاربعاء", "الاربع", "الخميس", "الجمعه", "plan", "schedule", "for", "tomorrow", "today", "sunday", "monday", "tuesday", "wednesday", "thursday", "friday", "saturday"}
IN_WORDS = {"ذهاب", "رايح", "صباحي", "صباحا", "in", "morning"}
OUT_WORDS = {"عوده", "راجع", "رجوع", "مسايي", "مساء", "انصراف", "out", "return", "evening"}


def words_of(s) -> list:
    """Compared words of a name; "عبد الله" and "عبدالله", "أبو بكر" and "أبوبكر" are one word."""
    return re.sub(r"\b(عبد|ابو|ام) (?=\w)", r"\1", tc.norm(s)).split()


def _dist(a: str, b: str, cap: int) -> int:
    if abs(len(a) - len(b)) > cap:
        return cap + 1
    prev = list(range(len(b) + 1))
    for i, x in enumerate(a, 1):
        cur = [i]
        for j, y in enumerate(b, 1):
            cur.append(min(prev[j] + 1, cur[-1] + 1, prev[j - 1] + (x != y)))
        if min(cur) > cap:
            return cap + 1
        prev = cur
    return prev[-1]


def similar(a: str, b: str) -> float:
    """1 = the same word, 0 = different words."""
    if a == b:
        return 1.0
    a2, b2 = (w[2:] if w.startswith("ال") and len(w) > 4 else w for w in (a, b))
    if a2 == b2:
        return 0.97
    n = max(len(a2), len(b2))
    if min(len(a2), len(b2)) < 3 or a2.isdigit() or b2.isdigit():
        return 0.0
    cap = 1 if n <= 5 else 2
    d = _dist(a2, b2, cap)
    return 0.0 if d > cap else round(1 - d / n * 0.9, 3)


class Book:
    """Names of one kind (drivers or lines) ready to be compared."""

    def __init__(self, items: list):                     # [(id, name, extra names)]
        self.names = {i: [words_of(n) for n in [name, *more] if tc.norm(n)] for i, name, more in items}
        df: dict = {}
        for alts in self.names.values():
            for w in {w for a in alts for w in a}:
                df[w] = df.get(w, 0) + 1
        n = max(1, len(self.names))
        self.weight = {w: 0.35 + math.log(1 + n / c) for w, c in df.items()}
        self.vocab = list(df)
        self._sim: dict = {}

    def near(self, w: str) -> dict:
        if w not in self._sim:
            self._sim[w] = {v: s for v in self.vocab if (s := similar(w, v)) >= 0.7}
        return self._sim[w]

    def score(self, words: list) -> list:
        """[(points, fullness, sureness, id)] of everything that explains ALL these words, best first."""
        nears = [self.near(w) for w in words]
        if not words or not all(nears):
            return []
        out = []
        for i, alts in self.names.items():
            best = None
            for name in alts:
                used, pts, sure = set(), 0.0, 1.0
                for nr in nears:
                    hit = max(((nr[v], k) for k, v in enumerate(name) if k not in used and v in nr), default=None)
                    if hit is None:
                        break
                    used.add(hit[1])
                    pts += self.weight[name[hit[1]]] * hit[0]
                    sure = min(sure, hit[0])
                else:
                    full = sum(self.weight[name[k]] for k in used) / sum(self.weight[w] for w in name)
                    order = 0.02 if [k for k in sorted(used)] == list(range(len(used))) else 0.0
                    cand = (round(pts, 3), round(full + order, 3), sure, i)
                    best = max(best, cand) if best else cand
            if best:
                out.append(best)
        return sorted(out, key=lambda c: (-c[0], -c[1]))


def _best(book: Book, segs: list, taken: Optional[tuple] = None) -> Optional[dict]:
    """The run of words (inside one segment) that explains the most of a name."""
    top = None
    for si, words in enumerate(segs):
        for a in range(len(words)):
            for b in range(a + 1, min(len(words), a + 6) + 1):
                if taken and taken[0] == si and a < taken[2] and taken[1] < b:
                    continue
                got = book.score(words[a:b])
                if got and (top is None or got[0][0] > top["got"][0][0] + 1e-6):
                    top = {"span": (si, a, b), "got": got, "words": words[a:b]}
    return top


def _rejoin(book: Book, segs: list) -> list:
    """"العبور – العباسية": a line's own name may hold the sign that also separates the parts. Put such a name together again."""
    i = 0
    while i < len(segs) - 1:
        x, y, hit = segs[i], segs[i + 1], None
        for a in range(max(0, len(x) - 4), len(x)):
            for k in range(1, min(len(y), 5) + 1):
                got = book.score(x[a:] + y[:k])
                if got and got[0][1] >= 0.99 and got[0][2] >= 0.8 and (hit is None or got[0][0] > hit[0]):
                    hit = (got[0][0], a, k)
        if hit:
            _, a, k = hit
            new = [w for w in (x[:a], x[a:] + y[:k], y[k:]) if w]
            segs = segs[:i] + new + segs[i + 2:]
            i += 1 if a else 0
        i += 1
    return segs


def _judge(top: Optional[dict], prefer: Optional[set] = None) -> Optional[dict]:
    if not top:
        return None
    got = top["got"]
    first = got[0]
    ties = [g for g in got if g[0] >= first[0] - 0.05]
    exact = [g for g in ties if g[1] >= 0.99]
    pick, conf = first, "check"
    if len(exact) == 1:
        pick, conf = exact[0], "sure" if exact[0][2] >= 0.9 else "check"
    elif len(got) == 1 and first[2] >= 0.97:             # nobody else has this word at all
        conf = "sure"
    elif len(ties) == 1:
        conf = "sure" if first[2] >= 0.88 and (first[1] >= 0.45 or len(top["words"]) >= 2) else "check"
    elif prefer:
        near = [g for g in ties if g[3] in prefer]
        if len(near) == 1:                               # "أحمد" on the line Ahmed usually drives: likely, still asked
            pick = near[0]
    rest = [g[3] for g in got if g[3] != pick[3] and g[0] >= first[0] * 0.6][:5]
    return {"id": pick[3], "conf": conf, "alts": rest, "text": " ".join(top["words"])}


TIME_RE = re.compile(r"(?<!\d)(\d{1,2})\s*[:٫]\s*(\d{2})(?!\d)\s*(صباحا|مساء|ص|م|am|pm)?|(?<!\d)(\d{1,2})\s*(صباحا|مساء|ص|م|am|pm)(?!\w)", re.I)
BUS_RE = re.compile(r"(?:باص|اتوبيس|أتوبيس|الباص|عربية|سيارة|bus|#)\s*(?:رقم\s*)?#?\s*([\w\-]*\d[\w\-]*)", re.I)


def parse(text: str, refs: tc.Refs, rows: list) -> list:
    """[{n, text, state, line, driver, bus, time, direction}] for every non-empty line of the paste."""
    drivers = Book([(d["id"], d["name"], []) for d in refs.drivers.values() if d["status"] != "removed"])
    lines = Book([(x["id"], x["name"], [x["code"], f"{x['name']} {x['code']}"]) for x in refs.lines.values() if not x.get("archived_at")])
    buses = {tc.norm(v["no"]).replace(" ", ""): v["id"] for v in refs.vehicles.values() if v["status"] != "removed"}
    plates = {v["plate_norm"]: v["id"] for v in refs.vehicles.values() if v.get("plate_norm") and v["status"] != "removed"}
    usual: dict = {}
    for r in rows:
        for d in (r.get("driver_id"), (r.get("base") or {}).get("driver_id")):
            if d:
                usual.setdefault(r.get("line_id") or r["id"], set()).add(d)
    out = []
    for n, raw in enumerate(text.splitlines(), 1):
        t = tc.en_digits(tc.clean(raw)).strip(" •*-–—\t.")
        if not t or not re.search(r"\w", t):
            continue
        t = re.sub(r"^\d{1,3}\s*[\).\-:]\s+", "", t)      # "1) ", "2. "
        item = {"n": n, "text": tc.clean(raw), "time": None, "direction": None, "bus": None, "line": None, "driver": None}
        m = BUS_RE.search(t)
        if m:
            key = tc.norm(m.group(1)).replace(" ", "")
            vid = buses.get(key) or next((v for k, v in buses.items() if k.lstrip("0") == key.lstrip("0")), None)
            item["bus"] = {"id": vid, "conf": "sure" if vid else "unknown", "text": m.group(1), "alts": []}
            t = t[:m.start()] + " - " + t[m.end():]
        m = TIME_RE.search(t)
        if m:
            item["time"] = tc.parse_time(m.group(0))
            t = t[:m.start()] + " - " + t[m.end():]
        for p, vid in plates.items():
            if item["bus"] is None and len(p) >= 5 and p in tc.norm(t).replace(" ", ""):
                item["bus"] = {"id": vid, "conf": "sure", "text": p, "alts": []}
        segs = []
        for part in re.split(r"\s*(?:[-–—،,|/\\;؛:\t]|->|=>|\s{3,}|←|→)\s*", t):
            ws = []
            for w in words_of(part):
                if w in IN_WORDS:
                    item["direction"] = "in"
                elif w in OUT_WORDS:
                    item["direction"] = "out"
                elif w not in NOISE:
                    ws.append(w)
            if ws:
                segs.append(ws)
        if all(w in TITLE or w.isdigit() for ws in segs for w in ws) and not item["bus"]:
            continue
        segs = _rejoin(lines, segs)
        if item["bus"] is None:                          # a bare bus number between the names
            for ws in segs:
                if len(ws) == 1 and ws[0] in buses and not lines.score(ws):
                    item["bus"] = {"id": buses[ws[0]], "conf": "sure", "text": ws[0], "alts": []}
                    segs.remove(ws)
                    break
        a, b = _best(drivers, segs), _best(lines, segs)
        if a and b and a["span"][0] == b["span"][0] and a["span"][1] < b["span"][2] and b["span"][1] < a["span"][2]:
            # the same words look like both: give them to the better match and read the other from what is left
            if a["got"][0][0] * a["got"][0][1] >= b["got"][0][0] * b["got"][0][1]:
                b = _best(lines, segs, a["span"])
            else:
                a = _best(drivers, segs, b["span"])
        if item["bus"] is None:                          # "… مصطفى جابر 12": a bus number left at the end
            for si, ws in enumerate(segs):
                for k, w in enumerate(ws):
                    if w in buses and not any(x and x["span"][0] == si and x["span"][1] <= k < x["span"][2] for x in (a, b)):
                        item["bus"] = {"id": buses[w], "conf": "sure", "text": w, "alts": []}
        item["line"] = _judge(b)
        item["driver"] = _judge(a, usual.get((item["line"] or {}).get("id")))
        parts = [x for x in (item["line"], item["driver"], item["bus"]) if x]
        if not item["line"] or not (item["driver"] or item["bus"]):
            item["state"] = "unknown"
        else:
            item["state"] = "sure" if all(p["conf"] == "sure" for p in parts) else "check"
        out.append(item)
    return out
