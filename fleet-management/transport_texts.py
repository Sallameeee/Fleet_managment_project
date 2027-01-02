"""TRANSPORT MODULE — the texts a dispatcher copies and pastes himself: the list for the company's group and one message for each driver.

Nothing is sent from here, and nothing leaves before a person confirms the day: until then the texts can be read, not copied. Each step
is a row of tr_messages with a mark of what the text said, so that when a trip changes afterwards, the screen can name the people who
hold an old message and the text has to be confirmed again:
  channel 'confirm'        status 'confirmed' or 'withdrawn', one row for the whole day, body = {by, marks: {person or site: mark}}
  channel 'copy'           status 'copied'
  channel 'whatsapp_link'  status 'opened': WhatsApp was opened with the text, which does not prove that it was sent
  channel 'manual'         status 'sent' or 'not_sent': what the person says he did

A list follows the sheet, not the plan day: the departures of 3 to 8 AM are in tomorrow's plan, and they still belong to today's
sheet. They come last, under a line that says they are after midnight, and they stay without names there. They get their drivers with
tomorrow's plan, and then they are a second list beside tomorrow's own: the departures of the sheet before, with their names. One
confirmation covers both lists of a day. A driver's message follows his shift in the same way: these trips come first in it.

Where somebody works in a driver's place that day (tr_stand_ins), his name stands everywhere the driver's would."""

from __future__ import annotations

import hashlib
import json
from datetime import date, timedelta
from typing import Optional

import transport_core as tc
import transport_hired as hired
import transport_msgs as msgs
import transport_plan as tp
import transport_rules as rules
import transport_sheet as sheet
import transport_stations as stations
from database import supabase
from dispatch_engine.travel import SLOW, speed

FACE, HALF = "🕛🕐🕑🕒🕓🕔🕕🕖🕗🕘🕙🕚", "🕧🕜🕝🕞🕟🕠🕡🕢🕣🕤🕥🕦"
WORD = {"in": "حضور", "out": "انصراف"}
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
    return " ".join(s.translate(stations.SAME).split())


def _zones(refs: tc.Refs, r: dict) -> str:
    return " و".join(sorted((refs.zones[z]["name"] for z in r.get("zone_ids") or [] if z in refs.zones), key=_fold)) or refs.row_name(r)


def _points(r: dict) -> list:
    """The points as the employees wrote them, once each: one place is often written two ways ("الحصري", "الحصرى", "- Nasr City" after it)."""
    out: dict = {}
    for p in r.get("points") or []:
        name = stations.shown(p.get("name"))
        if name:
            x = out.setdefault(stations.key(name), [name, 0])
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


def tight(refs: tc.Refs, cfg: dict, day: date) -> set:
    """The trips the company calls hard: the driver went the same way for the shift before, at most `hard_gap_min` earlier, and this one is
    driven in the crowded hours. That is how its own lists use the mark; a short pause alone is common and says little."""
    by: dict = {}
    for add in (0, 1440):
        for r in tp.get_day(refs.org_id, day + timedelta(days=add // 1440)).rows.values():
            if rules.live(r) and r.get("driver_id") and r.get("shift_min") is not None:
                by.setdefault(r["driver_id"], []).append((add + r["shift_min"], r))
    out, gap = set(), cfg["dispatch"]["hard_gap_min"]
    for mine in by.values():
        mine.sort(key=lambda x: (x[0], x[1]["id"]))
        for (before, p), (shift, r) in zip(mine, mine[1:]):
            if p["direction"] == r["direction"] and p.get("site_id") == r.get("site_id") and 0 < shift - before <= gap and speed(r["depart_min"]) == SLOW:
                out.add(r["id"])
    return out


def reserved(refs: tc.Refs, r: dict) -> Optional[str]:
    """Who the trip's zone is reserved for, when nobody was put on it by hand."""
    if r.get("driver_id") or r.get("outside"):
        return None
    return next((z["reserved_name"] for z in (refs.zones.get(i) for i in r.get("zone_ids") or []) if z and z.get("reserved") and z.get("reserved_name")), None)


def marks(refs: tc.Refs, cfg: dict, r: dict, hard: set) -> str:
    """What the company writes after a name."""
    d = refs.drivers.get(r.get("driver_id")) or {}
    return " ".join(m for m, on in ((CAR_ON_BUS, d.get("private_car") and _bus(r, cfg)), (FAR, any((refs.zones.get(z) or {}).get("far") for z in r.get("zone_ids") or [])), (TIGHT, r["id"] in hard)) if on)


DAWN = "dawn:"                          # before a site's id: the key of its second list


def _of_sheet(refs: tc.Refs, site_id: str, day: date) -> list:
    """[(minutes to add, trip)] of this site's sheet of `day`: 1440 for a trip that the next plan day drives."""
    return [((d - day).days * 1440, r) for d, r in sheet.rows_of(refs.org_id, site_id, day).values() if rules.live(r)]


def group(refs: tc.Refs, cfg: dict, site_id: str, day: date, dawn: bool = False) -> Optional[dict]:
    """Everything of this site's sheet of `day`, and what a person added for it. A trip without a driver says who has it: the person its zone is
    reserved for, or its outside vehicle, by name or by number. The sheet's departures that the next plan day drives have no driver's name here.
    dawn: only those departures, with the names and the vehicles of the next plan day, which is the day that gives them out."""
    rows = [(add, r) for add, r in _of_sheet(refs, site_id, day) if add > 0 or not dawn]
    if not dawn:
        rows += [(0, r) for r in tp.get_day(refs.org_id, day).rows.values() if r.get("site_id") == site_id and not (r.get("sheet") or {}).get("date") and rules.live(r)]
    rows = [(add + (r["shift_min"] if r.get("shift_min") is not None else r["depart_min"]), add, r if dawn or add <= 0 else {**r, "driver_id": None, "outside": False}) for add, r in rows]
    if not rows:
        return None
    hard, drives = tight(refs, cfg, day), day + timedelta(days=dawn)
    cars = {t["trip"]: v for v in hired.of_day(refs.org_id, drives) for t in v["trips"]}
    site = refs.sites[site_id]["name"]
    out, late, last = [f"*انصرافات {site}*", f"*{msgs.day_ar(day)}*"] if dawn else [f"*{msgs.day_ar(day)}*", f"*{site}*"], False, None
    for m, _add, r in sorted(rows, key=lambda x: (x[0] >= 1440, x[2]["direction"] == "out", x[0], *_written(refs, x[2]))):
        if m >= 1440 and not late:
            late = True
            out += ["", night(day + timedelta(days=1))]
        if (m, r["direction"]) != last:
            last = (m, r["direction"])
            out += ["", title(r["direction"], m)]
        v = None if r.get("driver_id") else cars.get(r["id"])
        name = refs.name_on(r.get("driver_id"), drives) or reserved(refs, r) or (v and (v["name"] or f"{msgs.HIRED} {tc.ar_digits(v['n'])}")) or ""
        who = name or " ".join(x for x in (msgs.BUS if _bus(r, cfg) else "", msgs.HIRED if r.get("outside") else "") if x)      # a line with a name does not say what he drives
        out.append(" ".join(x for x in (_zones(refs, r), who, marks(refs, cfg, r, hard) if name else "") if x))
    nobody = [r["id"] for _m, add, r in rows if (dawn or add <= 0) and not r.get("driver_id") and not r.get("outside") and not reserved(refs, r) and not (cars.get(r["id"]) or {}).get("name")]
    bare = [i for i in nobody if i not in cars]
    text = "\n".join(out)
    return {"key": DAWN + site_id if dawn else site_id, "site": site_id, "sheet": day.isoformat(), "dawn": dawn, "text": text, "mark": _mark(text), "trips": len(rows), "bare": len(bare),
            "later": 0 if dawn else sum(add > 0 for _m, add, _r in rows), "outside": sum(bool(r.get("outside")) for _m, _a, r in rows),
            "unnamed": len({cars[i]["n"] for i in nobody if i in cars}), "unnamed_trips": len(nobody) - len(bare)}


def lists(refs: tc.Refs, cfg: dict, day: date) -> tuple:
    """(the lists of a day, the sites whose second list cannot be made): the early departures of the sheet before this day's own list, as they
    are driven. A site with a sheet of this day and none of the day before says so."""
    out, without, before = [], [], day - timedelta(days=1)
    for i in refs.sites:
        own, dawn = group(refs, cfg, i, day), group(refs, cfg, i, before, dawn=True)
        out += [g for g in (own, dawn) if g]
        if own and not dawn and _of_sheet(refs, i, day) and not _of_sheet(refs, i, before):
            without.append(i)
    return out, without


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


def _stops(plan: Optional[dict], direction: str) -> list:
    """The stations in the order of the way, for a trip whose line is saved. A time is written only when the place is certain and the whole
    agrees with the trip's own times: a driver is never told a time that somebody still has to check."""
    if not plan or not plan["lines"] or not any(s["state"] in ("sure", "review", "none") for s in plan["stops"]):
        return []
    clock = lambda s: f"{tc.hm12(s['at'])} " if s["at"] is not None and s["state"] == "sure" and not plan["over"] else ""
    out = ["الركوب بالترتيب:" if direction == "in" else "النزول بالترتيب:"] + [f"- {clock(s)}{s['name']} ({tc.ar_digits(s['n'])})" for s in plan["stops"]]
    return out + [f"الوصول {tc.hm12(plan['end'])}"] * (direction == "in") + ["المواعيد تقديرية"] * any(clock(s) for s in plan["stops"])


def trip(refs: tc.Refs, r: dict, start: int, plan: Optional[dict] = None) -> list:
    """One trip in short lines, as they are read on a phone. plan: its stations, when its line is saved."""
    add = start - r["depart_min"]
    zone, site = _zones(refs, r), (refs.sites.get(r.get("site_id")) or {}).get("name") or ""
    way = f"من {zone} إلى {site}" if r["direction"] == "in" else f"من {site} إلى {zone}"
    out = [title(r["direction"], (r["shift_min"] if r.get("shift_min") is not None else r["depart_min"]) + add), way if site and site != zone else zone,
           f"التحرك {tc.hm12(start)}" + (f"، {people(r['expected'])}" if r.get("expected") else "")]
    points, stops = _points(r), _stops(plan, r["direction"])
    if stops:
        out += stops
    elif points:
        out.append(("الركوب: " if r["direction"] == "in" else "النزول: ") + "، ".join(f"{name} ({tc.ar_digits(n)})" if len(points) > 1 else name for name, n in points))
    if r.get("note"):
        out.append(f"ملاحظة: {r['note']}")
    return out


def driver(refs: tc.Refs, did: str, day: date, mine: list, after: list, of=lambda r: None) -> dict:
    d = refs.drivers.get(did) or {}
    shifts = _shifts([(r["depart_min"], r) for r in mine], [(r["depart_min"] + 1440, r) for r in after])
    trips = [x for s in shifts for x in s]
    buses = list(dict.fromkeys(str((refs.vehicles.get(r.get("vehicle_id")) or {}).get("no") or "") for _m, r in trips))
    buses = [b for b in buses if b]
    name = refs.name_on(did, day)
    out = [f"*{name}*", f"*{msgs.day_ar(day)}*"]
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
            out += ["", *trip(refs, r, m, of(r))]
            if len(buses) > 1 and r.get("vehicle_id"):
                out.append(f"{msgs.BUS} {(refs.vehicles.get(r['vehicle_id']) or {}).get('no') or ''}")
    return {"driver": did, "name": name, "for": d.get("name") or "" if refs.stand_in(did, day) else None, "bus": buses[0] if buses else None, "trips": len(trips), "from": trips[0][0] if trips else None, "text": "\n".join(out), "mark": _said(mine, of, refs.stand_in(did, day))}


def outsider(refs: tc.Refs, name: str, day: date, mine: list, n: Optional[int] = None, of=lambda r: None) -> dict:
    """The same message for a person from outside the company whose name was written on a vehicle."""
    out, dark = [f"*{name}*", f"*{msgs.day_ar(day)}*"], False
    mine = sorted(mine, key=lambda r: (r["depart_min"], r["id"]))
    for r in mine:
        if r["depart_min"] >= 1440 and not dark:
            dark = True
            out += ["", night(day + timedelta(days=1))]
        out += ["", *trip(refs, r, r["depart_min"], of(r))]
    if not mine:
        out += ["", "لا توجد لك رحلات في هذا اليوم."]
    return {"driver": f"hired:{name}", "name": name, "n": n, "hired": True, "bus": None, "trips": len(mine), "from": mine[0]["depart_min"] if mine else None, "text": "\n".join(out), "mark": _said(mine, of)}


def _said(mine: list, of=lambda r: None, by: Optional[str] = None) -> str:
    # what makes a copied message old: this day's own trips. Those of the next plan day come with that day's messages.
    same = [[r["direction"], r.get("shift_min"), r["depart_min"], r.get("vehicle_id"), r.get("site_id"), r.get("zone_ids"), r.get("expected"), r.get("points"), r.get("note")] for r in sorted(mine, key=lambda r: (r["depart_min"], r["id"]))]
    lined = [s for r in sorted(mine, key=lambda r: (r["depart_min"], r["id"])) for s in [_stops(of(r), r["direction"])] if s]
    return _mark([same, lined, by] if by else [same, lined] if lined else same)


# ── what the screen asks for ────────────────────────────────────────────────
TOLD = ("copied", "opened", "marked_sent")                   # after any of these he may hold the text


def _log(org_id: str, day: date) -> tuple:
    """(the last confirmation: {marks, by}, when, {key: what was done with that text})."""
    got = tc.all_rows(lambda: supabase.table("tr_messages").select("id, driver_id, channel, status, reason, provider_id, body, created_at").eq("org_id", org_id).eq("plan_date", day.isoformat())
                      .in_("channel", ["copy", "confirm", "whatsapp_link", "manual"]).not_.is_("reason", "null").order("created_at").order("id"))
    sure, done = None, {}
    for x in got:
        if x["channel"] == "confirm":
            sure = x if x["status"] == "confirmed" else None
            continue
        h = done.setdefault(x["driver_id"] or x["provider_id"], {"told": set(), "copied": None, "opened": None, "sent": None})
        if x["status"] in TOLD:
            h["told"].add(x["reason"])
        if x["status"] in ("copied", "opened"):
            h[x["status"]] = (x["reason"], x["created_at"])
        elif x["channel"] == "manual":
            h["sent"] = (x["reason"], x["created_at"]) if x["status"] == "marked_sent" else None
    return json.loads(sure["body"]) if sure else {}, sure and sure["created_at"], done


def of_day(org_id: str, day: date) -> dict:
    """Every text of a day, each with where it stands:
      wait     nobody confirmed the day yet
      changed  an older text was confirmed or left the office; this one has to be confirmed, and sent again when he was told (again)
      ready    confirmed, and not marked as sent yet
      sent     confirmed, and the person says he sent it"""
    refs, cfg, book = tc.refs(org_id), tc.settings(org_id), stations.lines(org_id)
    plans: dict = {}

    def of(r: dict) -> Optional[dict]:
        if book and r["id"] not in plans:
            plans[r["id"]] = stations.trip(refs, cfg, r, book)
        return plans.get(r["id"])
    by: dict = {}
    for i in (0, 1):
        for r in tp.get_day(org_id, day + timedelta(days=i)).rows.values():
            if rules.live(r) and r.get("driver_id") and not r.get("run_id"):
                by.setdefault(r["driver_id"], ([], []))[i].append(r)
    last, sure_at, done = _log(org_id, day)
    sure = last.get("marks") or {}

    def state(k: str, got: dict) -> dict:
        h, m = done.get(k) or {"told": set(), "copied": None, "opened": None, "sent": None}, got["mark"]
        again = bool(h["told"] - {m})                        # another text of this day is, or may be, in his hands
        now = lambda x: x[1] if x and x[0] == m else None
        s = ("sent" if now(h["sent"]) else "ready") if sure.get(k) == m else "changed" if k in sure or again else "wait"
        return {**got, "state": s, "again": again and s != "sent", "copied_at": now(h["copied"]), "opened_at": now(h["opened"]), "sent_at": now(h["sent"]) if s == "sent" else None}
    # somebody who has no trips any more but may hold an old message has to hear it
    keep = lambda d: d["trips"] or d["again"]
    held = {k for k, h in done.items() if h["told"] and k in refs.drivers}
    drivers = [d for d in (state(k, driver(refs, k, day, *by.get(k, ([], [])), of=of)) for k in {*(k for k, v in by.items() if v[0]), *held}) if keep(d)]
    rows, named = tp.get_day(org_id, day).rows, {f"hired:{v['name']}": v for v in hired.of_day(org_id, day) if v["name"]}
    for k in {*named, *(k for k, h in done.items() if h["told"] and str(k).startswith("hired:"))}:      # a person whose name was taken off again still holds the old message
        v = named.get(k) or {"trips": [], "n": None}
        x = state(k, outsider(refs, k[6:], day, [rows[t["trip"]] for t in v["trips"] if t["trip"] in rows], v["n"], of))
        if keep(x):
            drivers.append(x)
    for d in drivers:                                        # where the button opens WhatsApp: on his own number, or not at all without one
        phone = None if d.get("hired") or d.get("for") else tc.wa_phone((refs.drivers.get(d["driver"]) or {}).get("phone"))
        d |= {"phone": bool(phone), "wa": (msgs.wa_url(refs, phone, "") or "").partition("?")[0] or None if phone else None}
    made, without = lists(refs, cfg, day)
    groups = [state(g["key"], g) | {"wa": "https://wa.me/"} for g in made]
    every = [*groups, *drivers]
    return {"day": day.isoformat(), "groups": groups, "no_dawn": without, "drivers": sorted(drivers, key=lambda d: (d["from"] is None, d["from"], d["name"])), "confirmed_at": sure_at,
            "confirmed_by": last.get("by"), "open": sum(x["state"] in ("wait", "changed") for x in every), "assigned": any(v[0] for v in by.values()) or bool(named)}


def confirm(org_id: str, day: date, user: dict, seen: dict, undo: bool = False) -> dict:
    """The person approves the day's assignment as he sees it. Only then may its texts leave the office."""
    if not undo:
        x = of_day(org_id, day)
        if not x["assigned"]:
            raise tc.bad("لا توجد رحلات لها سائق في هذا اليوم بعد.", "No trip of this day has a driver yet.")
        now = {(g.get("driver") or g["key"]): g["mark"] for g in [*x["groups"], *x["drivers"]]}
        if now != seen:
            raise tc.bad("تغيّرت الرحلات الآن. راجع الرسائل ثم أكّد.", "The trips have just changed. Look at the messages again, then confirm.", 409)
    supabase.table("tr_messages").insert({"org_id": org_id, "driver_id": None, "plan_date": day.isoformat(), "plan_ids": [], "channel": "confirm", "kind": "day", "body": "" if undo else json.dumps({"by": tc.actor(user)["name"], "marks": seen}, ensure_ascii=False),
                                          "status": "withdrawn" if undo else "confirmed", "reason": "day", "provider_id": None, "created_by": user["id"]}).execute()
    return of_day(org_id, day)


def held_back(org_id: str, day: date, did: str, rows: list) -> bool:
    """A sheet's trips may not be told to their driver yet, by any door: the day is not confirmed, or it changed since. Or never, when
    somebody else works in his place that day."""
    if tc.refs(org_id).stand_in(did, day):
        return True
    if not any(r.get("site_id") and not r.get("run_id") for r in rows):
        return False
    got = next((d for d in of_day(org_id, day)["drivers"] if d["driver"] == did), None)
    return not got or got["state"] not in ("ready", "sent")


DID = {"copied": ("copy", "copied"), "opened": ("whatsapp_link", "opened"), "sent": ("manual", "marked_sent"), "not_sent": ("manual", "unmarked")}


def record(org_id: str, day: date, user: dict, what: str, key: str, mark: str, did: str) -> dict:
    """What a person did with a text: copied it, opened WhatsApp with it, or says that he sent it. Refused before the day is confirmed, and
    when the trips changed between showing the text and using it."""
    x = of_day(org_id, day)
    got = next((g for g in x["drivers" if what == "driver" else "groups"] if g["driver" if what == "driver" else "key"] == key), None)
    if not got or got["mark"] != mark:
        raise tc.bad("تغيّرت الرحلات الآن. راجع الرسالة من جديد.", "The trips have just changed. Read the message again.", 409)
    if got["state"] not in ("ready", "sent"):
        raise tc.bad("أكّد توزيع اليوم أولًا، ثم أرسل رسائله.", "Confirm the day first, then send its messages.", 409)
    own = what == "driver" and not key.startswith("hired:")
    channel, status = DID[did]
    supabase.table("tr_messages").insert({"org_id": org_id, "driver_id": key if own else None, "plan_date": day.isoformat(), "plan_ids": [], "channel": channel, "kind": "hired" if key.startswith("hired:") else what,
                                          "body": got["text"] if did != "not_sent" else "", "status": status, "reason": mark, "provider_id": None if own else key, "created_by": user["id"]}).execute()
    return {"ok": True, "at": tc.now_utc().isoformat()}
