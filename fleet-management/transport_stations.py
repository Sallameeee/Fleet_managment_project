"""TRANSPORT MODULE — the lines of a company that works from sheets: the stations of its zones in order, where each one is and how sure we are.

A sheet gives a trip its pickup points as names with a count. A line, drawn by the office, says where those names are and in what
order the bus passes them on its way to the work site. Together they give a trip its stations, their times and its road.

Nothing here makes a trip or changes the plan: the day comes from the sheet only, and the drivers are still shared out as before.
Nothing is guessed either: a station without a place has no time, a place somebody is not sure of says so, and a name that is on no
line stays a name.

Kept in tr_said, in rows of our own that its other readers do not see: kind 'place', site 'line:<work site>', said = the line's id,
means = {name, zones, stops, road, by, rev}."""

from __future__ import annotations

import logging
import re
import uuid
from collections import Counter, defaultdict
from datetime import date, timedelta
from typing import Any, Optional

import transport_core as tc
import transport_lines as tl
import transport_plan as tp
import transport_rules as rules
import transport_sheet as sheet
from database import supabase

log = logging.getLogger("transport_stations")
KIND, AT = "place", "line:"
MAX_STOPS = 60
SEEN_DAYS = 21
SAME = {ord(a): b for a, b in zip("أإآىة", ("ا", "ا", "ا", "ي", "ه"))}


# ── one place, written in several ways ──────────────────────────────────────
def shown(name: Any) -> str:
    """The point as it is read: without the English area some sheets put after it."""
    t = str(name or "").strip()
    return re.sub(r"\s+-\s+[A-Za-z&. ]+$", "", t) or t


def key(name: Any) -> str:
    """The form two writings of one place share: alef and ya shapes, the article and the English area after it do not matter."""
    return re.sub(r"\bال", "", " ".join(shown(name).translate(SAME).split()))


# ── the lines ───────────────────────────────────────────────────────────────
def lines(org_id: str) -> list:
    """Every saved line of the company, its stations in the order of the way to the work site."""
    got = tc.rows(supabase.table("tr_said").select("site, said, means, updated_at").eq("org_id", org_id).eq("kind", KIND).like("site", AT + "%").order("updated_at").limit(1000))
    return sorted(({**(r["means"] or {}), "id": r["said"], "site_id": r["site"][len(AT):], "at": r["updated_at"]} for r in got), key=lambda x: tc.norm(x.get("name")))


def _stops(given: list) -> list:
    out, names = [], set()
    for i, s in enumerate(given[:MAX_STOPS], 1):
        name = tc.clean(s.get("name"))[:120]
        if not tc.norm(name):
            raise tc.bad(f"المحطة رقم {tc.ar_digits(i)} بلا اسم.", f"Station {i} has no name.")
        if key(name) in names:
            raise tc.bad(f"المحطة «{name}» مكررة في الخط.", f"“{name}” is on the line twice.")
        also = [w for w in dict.fromkeys(tc.clean(w)[:120] for w in s.get("also") or []) if tc.norm(w) and key(w) != key(name)][:30]
        names.add(key(name))
        la, ln = s.get("lat"), s.get("lng")
        has = la is not None and ln is not None
        if has and not (21.5 <= float(la) <= 32 and 24.5 <= float(ln) <= 37):
            raise tc.bad(f"موقع المحطة «{name}» خارج مصر.", f"“{name}” is placed outside Egypt.")
        out.append({"id": str(s.get("id") or uuid.uuid4())[:40], "name": name, "also": also, "lat": round(float(la), 6) if has else None, "lng": round(float(ln), 6) if has else None,
                    "sure": bool(s.get("sure")) and has, "note": tc.clean(s.get("note"))[:200] or None})
    for s in out:                                            # one writing means one station
        for w in s["also"]:
            if key(w) in names:
                raise tc.bad(f"«{w}» مكتوبة لمحطتين في الخط.", f"“{w}” is written for two stations of the line.")
            names.add(key(w))
    return out


def _road(stops: list, site: Optional[dict]) -> Optional[dict]:
    """The road through the stations that have a place, to the work site. None when there is no road to draw."""
    at = [s for s in stops if s["lat"] is not None]
    end = [site] if site and site.get("lat") is not None and site.get("lng") is not None else []
    pts = [(p["lat"], p["lng"]) for p in at + end]
    if len(pts) < 2:
        return None
    d = tl.directions(pts)
    if d:
        return {"coords": d["coords"], "km": d["km"], "rough": False}
    # no answer from the map: straight pieces, and the screen says so
    km = sum((rules.km_between({"lat": a[0], "lng": a[1]}, {"lat": b[0], "lng": b[1]}) or 0) * 1.35 for a, b in zip(pts, pts[1:]))
    return {"coords": [[ln, la] for la, ln in pts], "km": round(km, 2), "rough": True}


def save(refs: tc.Refs, body: dict, who: dict, lid: Optional[str] = None, *, have: Optional[list] = None) -> dict:
    have = lines(refs.org_id) if have is None else have
    old = next((x for x in have if x["id"] == lid), None) if lid else None
    tc.need(lid is None or old is not None, 404, "Line not found.")
    if old and body.get("rev") is not None and body["rev"] != old.get("rev"):
        raise tc.bad("عدّل شخص آخر هذا الخط الآن. افتحه من جديد ثم عدّل.", "Somebody has just changed this line. Open it again, then edit.", 409)
    site_id = old["site_id"] if old else body.get("site_id")
    tc.need(any(s["id"] == site_id for s in sheet.live_sites(refs)), 400, "Unknown site.")
    name = tc.clean(body["name"] if "name" in body else (old or {}).get("name"))[:120]
    if not tc.norm(name):
        raise tc.bad("اكتب اسم الخط.", "Type the line's name.")
    mates = [x for x in have if x["site_id"] == site_id and x["id"] != lid]
    if any(tc.norm(x["name"]) == tc.norm(name) for x in mates):
        raise tc.bad(f"يوجد خط باسم «{name}».", f"There is already a line called “{name}”.", 409)
    zones = [z for z in dict.fromkeys(body["zones"] if "zones" in body else (old or {}).get("zones") or []) if z in sheet.zones_of(refs, site_id)]
    for x in mates:
        both = [z for z in zones if z in (x.get("zones") or [])]
        if both:
            raise tc.bad(f"منطقة {refs.zones[both[0]]['name']} على خط «{x['name']}».", f"{refs.zones[both[0]]['name']} is already on the line “{x['name']}”.", 409)
    stops = _stops(body["stops"]) if "stops" in body else (old or {}).get("stops") or []
    same = old and [(s["id"], s["lat"], s["lng"]) for s in old.get("stops") or [] if s["lat"] is not None] == [(s["id"], s["lat"], s["lng"]) for s in stops if s["lat"] is not None]
    road = old.get("road") if same and old.get("road") and not old["road"].get("rough") else _road(stops, refs.sites.get(site_id))
    lid = lid or str(uuid.uuid4())
    means = {"name": name, "zones": zones, "stops": stops, "road": road, "by": who.get("name"), "rev": ((old or {}).get("rev") or 0) + 1}
    row = {"org_id": refs.org_id, "kind": KIND, "site": AT + site_id, "said": lid, "means": means, "updated_at": tc.now_utc().isoformat(), "updated_by": who.get("id")}
    supabase.table("tr_said").upsert(row, on_conflict="org_id,kind,site,said").execute()
    return {**means, "id": lid, "site_id": site_id, "at": row["updated_at"]}


def remove(refs: tc.Refs, lid: str) -> None:
    old = next((x for x in lines(refs.org_id) if x["id"] == lid), None)
    tc.need(old is not None, 404, "Line not found.")
    supabase.table("tr_said").delete().eq("org_id", refs.org_id).eq("kind", KIND).eq("site", AT + old["site_id"]).eq("said", lid).execute()


def seen(refs: tc.Refs, site_id: str) -> dict:
    """{zone: [{name, n}]} — the pickup points that the sheets of the last weeks wrote, the busiest first. They help to fill a line."""
    since = (tc.today() - timedelta(days=SEEN_DAYS)).isoformat()
    got = tc.all_rows(lambda: supabase.table("tr_trips").select("zone_ids, points").eq("org_id", refs.org_id).eq("site_id", site_id).gte("plan_date", since).not_.is_("points", "null").order("id"))
    by: dict = defaultdict(Counter)
    names: dict = {}
    for r in got:
        for p in r["points"] or []:
            z, k = p.get("z") or (r["zone_ids"] or [None])[0], key(p.get("name"))
            if z and k:
                by[z][k] += p.get("n") or 0
                names.setdefault(k, shown(p["name"]))
    return {z: [{"name": names[k], "n": n} for k, n in c.most_common(200)] for z, c in by.items()}


# ── a trip's stations ───────────────────────────────────────────────────────
def _where(x: Optional[dict]) -> Optional[dict]:
    return {"lat": x["lat"], "lng": x["lng"]} if x and x.get("lat") is not None and x.get("lng") is not None else None


def trip(refs: tc.Refs, cfg: dict, r: dict, book: list) -> Optional[dict]:
    """The stations of one trip in order, each with its people and the time the bus is there, and when the trip reaches its end.

    The times are worked back from the trip's own arrival (or on from its own departure, for the way home) with the same estimate that gave
    the trip its minutes (transport_sheet.measure): the drive at that hour and `stop_min` at each station. They are estimates and are
    shown as such. `over`: the minutes by which the stations need more than the trip was given.
    None for a trip without pickup points."""
    want: dict = {}
    for p in r.get("points") or []:
        k = key(p.get("name"))
        if k:
            z = p.get("z") or (r.get("zone_ids") or [None])[0]
            x = want.setdefault((z, k), {"name": shown(p["name"]), "n": 0, "zone": z})
            x["n"] += p.get("n") or 0
    if not want:
        return None
    site, out_way, end = refs.sites.get(r.get("site_id")), r["direction"] == "out", r["depart_min"] + r["duration_min"]
    of_zone = {z: x for x in book if x["site_id"] == r.get("site_id") for z in x.get("zones") or []}
    here = _where(site)
    zones = list(dict.fromkeys(z for z, _ in want))
    if here:                                                 # two areas in one bus: the far one first, as everywhere else
        zones.sort(key=lambda z: -(rules.km_between(_where(refs.zones.get(z)), here) or 0))
    got, loose, used = [], [], []
    for z in zones:
        line = of_zone.get(z)
        if line and line not in used:
            used.append(line)
    for line in used:
        for s in line["stops"]:
            known = {key(s["name"]), *map(key, s.get("also") or [])}
            mine = [want.pop(k) for k in list(want) if k[0] in line["zones"] and k[1] in known]
            if mine:
                got.append({"name": s["name"], "n": sum(m["n"] for m in mine), "zone": mine[0]["zone"], "lat": s["lat"], "lng": s["lng"], "state": "none" if s["lat"] is None else "sure" if s["sure"] else "review", "at": None})
    for (z, _k), m in sorted(want.items(), key=lambda x: (zones.index(x[0][0]), -x[1]["n"], x[1]["name"])):
        loose.append({"name": m["name"], "n": m["n"], "zone": z, "lat": None, "lng": None, "state": "off_line" if z in of_zone else "no_line", "at": None})
    dwell, over = cfg["sheet"]["stop_min"], 0
    if here:
        # the way to work, backwards from the end; the way home is the same road the other way
        t, nxt = float(r["depart_min"] if out_way else end), None
        for s in reversed(got):
            if s["lat"] is None:                             # it stops there too, somewhere between its neighbours
                t += dwell if out_way else -dwell
                continue
            leg = rules.drive_min(s, nxt or here, t) or 0
            if out_way:
                t += leg
                s["at"] = round(t)
                t += dwell
            else:
                t -= leg + dwell
                s["at"] = round(t)
            nxt = s
        timed = [s["at"] for s in got if s["at"] is not None]
        if timed:
            over = max(0, max(timed) - end) if out_way else max(0, r["depart_min"] - min(timed))
    if out_way:
        got.reverse()
        loose.reverse()
    return {"stops": got + loose, "end": end, "over": over, "lines": [x["id"] for x in used], "timed": bool(got) and all(s["at"] is not None for s in got) and not loose}


def of_day(org_id: str, day: date) -> dict:
    """{trip: its stations} for a plan day."""
    refs, cfg, book = tc.refs(org_id), tc.settings(org_id), lines(org_id)
    out = {r["id"]: trip(refs, cfg, r, book) for r in tp.get_day(org_id, day).rows.values() if rules.live(r) and r.get("site_id") and r.get("points")}
    return {"day": day.isoformat(), "trips": {k: v for k, v in out.items() if v}}


# ── from a file ─────────────────────────────────────────────────────────────
COLS = {"line": ("الخط", "اسم الخط", "line"), "zones": ("المناطق", "المنطقة", "zones", "zone"), "order": ("الترتيب", "ترتيب", "order"), "name": ("المحطة", "اسم المحطة", "station", "stop"), "also": ("أسماء أخرى", "اسماء اخرى", "also"),
        "place": ("الموقع", "الإحداثيات", "location", "place"), "sure": ("الحالة", "حالة الموقع", "status"), "note": ("ملاحظة", "ملاحظات", "note", "notes")}
SURE = {tc.norm(x) for x in ("مؤكد", "مؤكدة", "ok", "sure", "confirmed")}


def read_file(refs: tc.Refs, raw: bytes, site_id: str) -> dict:
    """The lines of an Excel file, one row for each station, and what a person should know before saving them. A place is sure only when the
    file says so in words."""
    wb = sheet._open_book(raw)
    try:
        col, rows = None, []
        for ws in wb.worksheets:
            for no, cells in zip(range(1, 5000), ws.iter_rows(values_only=True)):
                if col is None:
                    names = {tc.norm(c): i for i, c in enumerate(cells) if isinstance(c, str)}
                    got = {k: next((names[tc.norm(w)] for w in ws_ if tc.norm(w) in names), None) for k, ws_ in COLS.items()}
                    if got["line"] is not None and got["name"] is not None:
                        col = got
                    continue
                at = lambda k: cells[col[k]] if col[k] is not None and col[k] < len(cells) else None
                if tc.clean(at("line")) and tc.clean(at("name")):
                    rows.append((no, {k: at(k) for k in COLS}))
            if col:
                break
    finally:
        wb.close()
    if col is None or not rows:
        raise tc.bad("لم نجد الخطوط في الملف. يلزم عمودان على الأقل: «الخط» و«المحطة».", "No lines were found. The file needs at least the columns “Line” and “Station”.")
    zones = sheet.zones_of(refs, site_id)
    known, have, by = sheet._speller(zones), lines(refs.org_id), {}
    for no, v in rows:
        by.setdefault(tc.norm(v["line"]), []).append((no, v))
    taken = {z: x["name"] for x in have if x["site_id"] == site_id for z in x.get("zones") or []}
    out = []
    for k, rs in by.items():
        name, said, lost, mine = tc.clean(rs[0][1]["line"])[:120], [], [], []
        for _no, v in rs:
            said += [w for w in re.split(r"[،,;+\n]+", tc.clean(v["zones"])) if tc.norm(w)]
        for w in dict.fromkeys(tc.clean(w) for w in said or [name]):
            z = known(tc.norm(w))
            if z and z not in taken:
                mine += [z] if z not in mine else []
            else:                                            # no such zone, or it is on another line: said, not guessed
                lost.append(w)
        num = lambda v: int(float(tc.en_digits(v))) if re.fullmatch(r"\d+(\.0)?", tc.en_digits(tc.clean(v))) else None
        rs.sort(key=lambda x: (num(x[1]["order"]) is None, num(x[1]["order"]) or 0, x[0]))
        stops, twice = [], []
        for _no, v in rs:
            n, at = tc.clean(v["name"])[:120], tl.parse_place(v["place"])
            if any(key(s["name"]) == key(n) for s in stops):
                twice.append(n)
                continue
            stops.append({"name": n, "also": [w for w in (tc.clean(w) for w in re.split(r"[،,;\n]+", str(v["also"] or ""))) if tc.norm(w)], "lat": at[0] if at else None, "lng": at[1] if at else None, "sure": bool(at) and tc.norm(v["sure"]) in SURE, "note": tc.clean(v["note"])[:200] or None})
        for z in mine:
            taken[z] = name
        out.append({"name": name, "zones": mine, "lost": lost, "stops": stops[:MAX_STOPS], "twice": twice, "exists": any(x["site_id"] == site_id and tc.norm(x["name"]) == k for x in have)})
    return {"lines": out}


def save_file(refs: tc.Refs, site_id: str, given: list, who: dict) -> dict:
    """Saves the lines of a file that are not there yet. A line that is already saved stays as the office left it."""
    have, made, kept = lines(refs.org_id), 0, 0
    for x in given:
        if any(y["site_id"] == site_id and tc.norm(y["name"]) == tc.norm(x.get("name")) for y in have):
            kept += 1
            continue
        have.append(save(refs, {"site_id": site_id, "name": x.get("name"), "zones": x.get("zones") or [], "stops": x.get("stops") or []}, who, have=have))
        made += 1
    return {"made": made, "kept": kept}
