"""TRANSPORT MODULE — the texts a dispatcher copies and pastes himself: the list for the company's group and one message for each driver.

Nothing is sent from here. What was copied is written in tr_messages (channel 'copy', status 'copied') with a mark of what it said,
so that when a trip changes afterwards, the screen can name the drivers who hold an old message.

A list follows the sheet, not the plan day: the departures of 3 to 8 AM are in tomorrow's plan, and they still belong to today's
sheet. They come last, under a line that says they are after midnight. A driver's message follows his shift in the same way."""

from __future__ import annotations

import hashlib
import json
import re
from datetime import date, timedelta
from typing import Optional

import transport_core as tc
import transport_msgs as msgs
import transport_plan as tp
import transport_rules as rules
import transport_sheet as sheet
from database import supabase

FACE, HALF = "🕛🕐🕑🕒🕓🕔🕕🕖🕗🕘🕙🕚", "🕧🕜🕝🕞🕟🕠🕡🕢🕣🕤🕥🕦"
WORD = {"in": "حضور", "out": "انصراف"}
_SAME = {ord(a): b for a, b in zip("أإآىة", ("ا", "ا", "ا", "ي", "ه"))}
SAME_SHIFT = 5 * 60                     # a longer break than this between two trips is sleep, not waiting


def people(n: int) -> str:
    return "موظف واحد" if n == 1 else "موظفان" if n == 2 else f"{tc.ar_digits(n)} {'موظفين' if 3 <= n % 100 <= 10 else 'موظفًا'}"


def hour(m: int) -> str:
    """"٩ صباحاً", "٥:٣٠ مساءً": the way the company writes an hour."""
    h, x = divmod(m % 1440, 60)
    t = tc.ar_digits(h % 12 or 12) + (":" + tc.ar_digits(f"{x:02d}") if x else "")
    return f"{t} {'منتصف الليل' if h == 0 and not x else 'صباحاً' if h < 12 else 'ظهراً' if h == 12 else 'مساءً'}"


def title(direction: str, m: int) -> str:
    return f"*{(HALF if m % 60 >= 30 else FACE)[m % 1440 // 60 % 12]} {WORD[direction]} {hour(m)}*"


def night(day: date) -> str:
    """The line before the trips that are after midnight. day: the day they fall on."""
    return f"*بعد منتصف الليل، فجر {msgs.day_ar(day)}*"


def _fold(s: str) -> str:
    return " ".join(s.translate(_SAME).split())


def _zones(refs: tc.Refs, r: dict) -> str:
    return " و".join(sorted((refs.zones[z]["name"] for z in r.get("zone_ids") or [] if z in refs.zones), key=_fold)) or refs.row_name(r)


def _points(r: dict) -> list:
    """The points as the employees wrote them, once each: one place is often written two ways ("الحصري", "الحصرى", "- Nasr City" after it)."""
    out: dict = {}
    for p in r.get("points") or []:
        name = re.sub(r"\s+-\s+[A-Za-z&. ]+$", "", (p.get("name") or "").strip()) or (p.get("name") or "").strip()
        if name:
            x = out.setdefault(re.sub(r"\bال", "", _fold(name)), [name, 0])
            x[1] += p.get("n") or 0
    return sorted(out.values(), key=lambda x: -x[1]) if r.get("points") else []


def _written(refs: tc.Refs, r: dict) -> tuple:
    """Where a zone stands in the list. The company puts "م -" or "و -" before a zone in its sheet to place it when it sorts, so the
    order is that of the name as the sheet writes it."""
    names = [next((a for a in z.get("aliases") or [] if " - " in a), None) or z["name"] for z in (refs.zones.get(i) for i in r.get("zone_ids") or []) if z]
    return min((tuple(_fold(n).split()) for n in names), default=(refs.row_name(r),)), -(r.get("expected") or 0), r["id"]


def _bus(r: dict, cfg: dict) -> bool:
    return (r.get("vehicle_kind") or ("car" if r.get("expected") is not None and r["expected"] < cfg["sheet"]["bus_from"] else "bus")) == "bus"


def _mark(x) -> str:
    return hashlib.sha256(json.dumps(x, ensure_ascii=False, sort_keys=True).encode()).hexdigest()[:20]


# ── the list for the group ──────────────────────────────────────────────────
CAR_ON_BUS, FAR, TIGHT = "🚗", "✌️", "😡"
TIGHT_MIN = 5                           # fewer spare minutes than this after his trip before


def tight(refs: tc.Refs, cfg: dict, day: date) -> set:
    """The trips a driver can hardly make after the one before: he may be late on that one by less than TIGHT_MIN and still be in time.
    The road is the engine's own estimate."""
    by: dict = {}
    for add in (0, 1440):
        for r in tp.get_day(refs.org_id, day + timedelta(days=add // 1440)).rows.values():
            if rules.live(r) and r.get("driver_id"):
                by.setdefault(r["driver_id"], []).append((add + r["depart_min"], add, r))
    out, s = set(), cfg["sheet"]
    for mine in by.values():
        mine.sort(key=lambda x: (x[0], x[2]["id"]))
        for (start, _a, p), (_s, add, r) in zip(mine, mine[1:]):
            end = start + p["duration_min"]
            go = rules.drive_min(refs.ends(p).get("last"), refs.ends(r).get("first"), end) or 0
            latest = add + (r["depart_min"] if r.get("shift_min") is None else r["shift_min"] - s["before_min"] - r["duration_min"] if r["direction"] == "in" else r["shift_min"] + s["leave_within_min"])
            if latest - (end + cfg["turnaround_min"] + go) < TIGHT_MIN:
                out.add(r["id"])
    return out


def marks(refs: tc.Refs, cfg: dict, r: dict, hard: set) -> str:
    """What the company writes after a driver's name."""
    d = refs.drivers.get(r.get("driver_id"))
    if not d:
        return ""
    return " ".join(m for m, on in ((CAR_ON_BUS, d.get("private_car") and _bus(r, cfg)), (FAR, any((refs.zones.get(z) or {}).get("far") for z in r.get("zone_ids") or [])), (TIGHT, r["id"] in hard)) if on)


def group(refs: tc.Refs, cfg: dict, site_id: str, day: date) -> Optional[dict]:
    """Everything of this site's sheet of `day`, and what a person added for it."""
    rows = []
    for d, r in sheet.rows_of(refs.org_id, site_id, day).values():
        rows.append(((d - day).days * 1440, r))
    rows += [(0, r) for r in tp.get_day(refs.org_id, day).rows.values() if r.get("site_id") == site_id and not (r.get("sheet") or {}).get("date")]
    rows = [(add + (r["shift_min"] if r.get("shift_min") is not None else r["depart_min"]), add, r) for add, r in rows if rules.live(r)]
    if not rows:
        return None
    hard = tight(refs, cfg, day)
    out, late, last = [f"*{msgs.day_ar(day)}*", f"*{refs.sites[site_id]['name']}*"], False, None
    for m, _add, r in sorted(rows, key=lambda x: (x[0] >= 1440, x[2]["direction"] == "out", x[0], *_written(refs, x[2]))):
        if m >= 1440 and not late:
            late = True
            out += ["", night(day + timedelta(days=1))]
        if (m, r["direction"]) != last:
            last = (m, r["direction"])
            out += ["", title(r["direction"], m)]
        name = (refs.drivers.get(r.get("driver_id")) or {}).get("name") or ""            # a line with a name does not say what he drives
        out.append(" ".join(x for x in (_zones(refs, r), msgs.BUS if _bus(r, cfg) and not name else "", name or (msgs.HIRED if r.get("outside") else ""), marks(refs, cfg, r, hard)) if x))
    bare = [add for _m, add, r in rows if not r.get("driver_id") and not r.get("outside")]
    text = "\n".join(out)
    return {"site": site_id, "text": text, "mark": _mark(text), "trips": len(rows), "bare": len(bare), "bare_later": sum(a > 0 for a in bare), "outside": sum(bool(r.get("outside")) for _m, _a, r in rows)}


# ── one message for each driver ─────────────────────────────────────────────
def _shifts(day: list, after: list) -> list:
    """His trips of the day as (minute, trip), cut where he sleeps; the last shift goes on into the next plan day."""
    out: list = []
    for m, r in sorted(day, key=lambda x: x[0]):
        if out and m - (out[-1][-1][0] + rules.end_min(out[-1][-1][1]) - out[-1][-1][1]["depart_min"]) < SAME_SHIFT:
            out[-1].append((m, r))
        else:
            out.append([(m, r)])
    for m, r in sorted(after, key=lambda x: x[0]):
        if not out or m - (out[-1][-1][0] + rules.end_min(out[-1][-1][1]) - out[-1][-1][1]["depart_min"]) >= SAME_SHIFT:
            break
        out[-1].append((m, r))
    return out


def trip(refs: tc.Refs, r: dict, start: int) -> list:
    """One trip in short lines, as they are read on a phone."""
    add = start - r["depart_min"]
    zone, site = _zones(refs, r), (refs.sites.get(r.get("site_id")) or {}).get("name") or ""
    way = f"من {zone} إلى {site}" if r["direction"] == "in" else f"من {site} إلى {zone}"
    out = [title(r["direction"], (r["shift_min"] if r.get("shift_min") is not None else r["depart_min"]) + add), way if site and site != zone else zone,
           f"التحرك {tc.hm12(start)}" + (f"، {people(r['expected'])}" if r.get("expected") else "")]
    points = _points(r)
    if points:
        out.append(("الركوب: " if r["direction"] == "in" else "النزول: ") + "، ".join(f"{name} ({tc.ar_digits(n)})" if len(points) > 1 else name for name, n in points))
    if r.get("note"):
        out.append(f"ملاحظة: {r['note']}")
    return out


def driver(refs: tc.Refs, did: str, day: date, mine: list, after: list) -> dict:
    d = refs.drivers.get(did) or {}
    shifts = _shifts([(r["depart_min"], r) for r in mine], [(r["depart_min"] + 1440, r) for r in after])
    trips = [x for s in shifts for x in s]
    buses = list(dict.fromkeys(str((refs.vehicles.get(r.get("vehicle_id")) or {}).get("no") or "") for _m, r in trips))
    buses = [b for b in buses if b]
    out = [f"*{d.get('name') or ''}*", f"*{msgs.day_ar(day)}*"]
    if not trips:
        out += ["", "لا توجد لك رحلات في هذا اليوم."]
    elif buses:
        out.append(f"{msgs.CAR if d.get('private_car') else msgs.BUS} {' ثم '.join(buses)}")
    for i, s in enumerate(shifts):
        if len(shifts) > 1:                              # the end of last night's shift, then tonight's
            out += ["", f"*{'الفترة الأولى' if i == 0 else 'الفترة الثانية' if i == 1 else 'ثم'} من {tc.hm12(s[0][0])}*"]
        dark = False
        for m, r in s:
            if m >= 1440 and not dark:
                dark = True
                out += ["", night(day + timedelta(days=1))]
            out += ["", *trip(refs, r, m)]
            if len(buses) > 1 and r.get("vehicle_id"):
                out.append(f"{msgs.BUS} {(refs.vehicles.get(r['vehicle_id']) or {}).get('no') or ''}")
    # what makes a copied message old: this day's own trips. Those of the next plan day come with that day's messages.
    same = [[r["direction"], r.get("shift_min"), r["depart_min"], r.get("vehicle_id"), r.get("site_id"), r.get("zone_ids"), r.get("expected"), r.get("points"), r.get("note")] for r in sorted(mine, key=lambda r: (r["depart_min"], r["id"]))]
    return {"driver": did, "name": d.get("name") or "", "bus": buses[0] if buses else None, "trips": len(trips), "from": trips[0][0] if trips else None, "text": "\n".join(out), "mark": _mark(same)}


# ── what the screen asks for ────────────────────────────────────────────────
def of_day(org_id: str, day: date) -> dict:
    """Every text of a day, each with what became of it: new, copied, or changed since it was copied."""
    refs, cfg = tc.refs(org_id), tc.settings(org_id)
    by: dict = {}
    for i in (0, 1):
        for r in tp.get_day(org_id, day + timedelta(days=i)).rows.values():
            if rules.live(r) and r.get("driver_id") and not r.get("run_id"):
                by.setdefault(r["driver_id"], ([], []))[i].append(r)
    seen: dict = {}
    for x in tc.rows(supabase.table("tr_messages").select("driver_id, kind, reason, provider_id, created_at").eq("org_id", org_id).eq("plan_date", day.isoformat()).eq("channel", "copy").order("created_at")):
        seen[x["driver_id"] or x["provider_id"]] = x

    def state(key: str, got: dict) -> dict:
        x = seen.get(key)
        return {**got, "state": "new" if not x else "copied" if x["reason"] == got["mark"] else "changed", "copied_at": x and x["created_at"]}
    held = {k for k, x in seen.items() if x["driver_id"] and k in refs.drivers}
    drivers = [state(k, driver(refs, k, day, *by.get(k, ([], [])))) for k in {*(k for k, v in by.items() if v[0]), *held}]
    drivers = [d for d in drivers if d["trips"] or d["state"] == "changed"]
    groups = [state(i, g) for i in refs.sites for g in [group(refs, cfg, i, day)] if g]
    return {"day": day.isoformat(), "groups": groups, "drivers": sorted(drivers, key=lambda d: (d["from"] is None, d["from"], d["name"]))}


def copied(org_id: str, day: date, user: dict, what: str, key: str, mark: str) -> dict:
    """A person copied this text. If the day changed between showing and copying, he is told to look again."""
    x = of_day(org_id, day)
    got = next((g for g in x["drivers" if what == "driver" else "groups"] if g["driver" if what == "driver" else "site"] == key), None)
    if not got or got["mark"] != mark:
        raise tc.bad("تغيّرت الرحلات الآن. راجع الرسالة ثم انسخها.", "The trips have just changed. Read the message again, then copy it.", 409)
    supabase.table("tr_messages").insert({"org_id": org_id, "driver_id": key if what == "driver" else None, "plan_date": day.isoformat(), "plan_ids": [], "channel": "copy", "kind": what,
                                          "body": got["text"], "status": "copied", "reason": mark, "provider_id": None if what == "driver" else key, "created_by": user["id"]}).execute()
    return {"ok": True}
