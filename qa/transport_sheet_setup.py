"""Load a company's work sites, zones, buses and drivers from a JSON file kept outside the repository.

  fleet-management/venv/Scripts/python.exe qa/transport_sheet_setup.py <org-slug> <reference.json> [--dry-run]
  fleet-management/venv/Scripts/python.exe qa/transport_sheet_setup.py <org-slug> <places.json> --places [--dry-run]

--places only puts a rough point on the map where each bus sleeps: the file maps the name of an area to
its middle ({"overnight_areas_approx": {area: [lat, lng] | null}}, or the mapping itself), and a driver whose
overnight place has that name gets it, marked as approximate. A point that a person placed is never touched.

Safe to run again: what is there is matched by name and only its differences are
written. A phone, a number of seats or working hours missing from the file stay empty;
the run counts them. Nothing is sent to anyone and no driver gets an app code.

What it reads (several names are accepted for most keys, see `pick`; a list of things
may also be a mapping of name -> thing):
  sites:   [{name, name_ar, file_words, lat, lng, zones: [{name, written_in_sheet, approx_centre: [lat, lng]}],
             always_together: [[zone, zone]], together_when_total_fits: [[zone, zone]]}]
  drivers: [{name, also_written, bus_no, phone, work_from_min: [a, b], work_to_min: [a, b],
             work_text, sleeps_in, lat, lng, car_only}]
  buses:   [{no, plate, seats}]      optional: buses named by the drivers are created too
"""
import json, os, sys
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
BE = ROOT / "fleet-management"
NAME = ("name_ar", "name", "zone", "site", "driver")
WORDS = ("aliases", "spellings", "all_spellings", "other_spellings", "variants", "also_written", "written_in_sheet")
MISSING = object()


def stop(msg: str):
    raise SystemExit("stopped: " + msg)


def pick(d: dict, *keys, default=MISSING, where=""):
    """The first of these keys that the file uses."""
    for k in keys:
        if k in d:
            return d[k]
    if default is not MISSING:
        return default
    stop(f"{where} needs one of {', '.join(keys)}; it has: {', '.join(map(str, d))}")


def listed(v, where: str) -> list:
    """A list of things, or a mapping of name -> thing."""
    if isinstance(v, dict):
        return [{"name": k, **(x if isinstance(x, dict) else {"aliases": x} if isinstance(x, list) else {})} for k, x in v.items()]
    if isinstance(v, list):
        return [x if isinstance(x, dict) else {"name": x} for x in v]
    stop(f"{where} should be a list")


def spot(d: dict) -> tuple:
    c = pick(d, "center", "centre", "location", "place", "approx_center", "approx_centre", "approx_location", "coordinates", default=None)
    if isinstance(c, dict):
        d = {**d, **c}
    elif isinstance(c, (list, tuple)) and len(c) == 2:
        return round(float(c[0]), 6), round(float(c[1]), 6)
    la, ln = pick(d, "lat", "latitude", default=None), pick(d, "lng", "lon", "longitude", default=None)
    return (round(float(la), 6), round(float(ln), 6)) if la is not None and ln is not None else (None, None)


def pair(v) -> tuple:
    if v is None or v == []:
        return None, None
    v = v if isinstance(v, (list, tuple)) else [v]
    return int(min(v)), int(max(v))


def places(data: dict, oid: str, tc, people, dry: bool) -> None:
    """The middle of an area for every driver whose bus sleeps there."""
    areas = {tc.norm(k): v for k, v in pick(data, "overnight_areas_approx", "areas", default=data).items() if isinstance(v, (list, tuple)) and len(v) == 2}
    n = {"placed": 0, "already there": 0, "placed by a person, left alone": 0, "no area in the file": 0, "no overnight place written": 0}
    for did, d in sorted(tc.refs(oid, True).drivers.items()):
        if d["status"] == "removed":
            continue
        at = areas.get(tc.norm(d.get("home_name")))
        have = d.get("home_lat") is not None and d.get("home_lng") is not None
        if have and not d.get("home_approx"):
            n["placed by a person, left alone"] += 1
        elif not at:
            n["no area in the file" if d.get("home_name") else "no overnight place written"] += 1
        elif have and abs(d["home_lat"] - at[0]) < 1e-6 and abs(d["home_lng"] - at[1]) < 1e-6:
            n["already there"] += 1
        else:
            n["placed"] += 1
            if not dry:
                people.edit_driver(tc.refs(oid), did, {"home_lat": float(at[0]), "home_lng": float(at[1]), "home_approx": True})
    print("dry run, nothing written" if dry else "done")
    for k, v in n.items():
        print(f"  {k}: {v}")


def main() -> None:
    args = [a for a in sys.argv[1:] if not a.startswith("--")]
    dry = "--dry-run" in sys.argv
    if len(args) != 2:
        stop("give the company's slug and the path of the JSON file")
    path = Path(args[1]).resolve()
    if not path.is_file():
        stop("the JSON file is not there")
    if ROOT in path.parents:
        stop("the JSON file must stay outside the repository")
    data = json.loads(path.read_text(encoding="utf-8-sig"))

    sys.path[:0] = [str(BE)]
    os.chdir(BE)
    os.environ["LIFECYCLE_SWEEP"] = "0"
    from database import supabase
    import logging
    logging.getLogger("httpx").setLevel(logging.WARNING)
    import transport_core as tc, transport_people as people, transport_sheet as sheet

    org = supabase.table("organizations").select("id, module").eq("slug", args[0]).limit(1).execute().data
    if not org or org[0]["module"] != "transport":
        stop("no transport company has this slug")
    oid, who = org[0]["id"], {"id": None, "name": "setup"}
    if "--places" in sys.argv:
        return places(data, oid, tc, people, dry)
    now = lambda: tc.refs(oid, True)
    same = lambda a, b: tc.norm(a) == tc.norm(b)
    count = {k: [0, 0, 0] for k in ("sites", "zones", "buses", "drivers")}        # created, changed, already right

    def put(kind: str, old, body: dict, add, edit):
        """Create it, or write only the fields that differ."""
        diff = body if old is None else {k: v for k, v in body.items() if (old.get(k) or None) != (v or None)}
        count[kind][0 if old is None else 1 if diff else 2] += 1
        if dry or not diff:
            return old["id"] if old else None
        return add(body) if old is None else (edit(old["id"], diff), old["id"])[1]

    have = tc.settings(oid)["sheet"]
    for key, field, per in (("max_per_vehicle", "seats", 1), ("car_below", "bus_from", 1), ("plan_day_cutoff_hour", "cutoff_min", 60),
                            ("arrive_before_shift_min", "before_min", 1), ("depart_after_shift_max_min", "leave_within_min", 1)):
        v = (data.get("rules") or {}).get(key)
        if v is not None and v * per != have[field]:
            print(f"  note: the file says {key} = {v}; the company's setting is {have[field] / per:g}. Change it in Settings if the file is right.")

    # sites and zones
    for s in listed(pick(data, "sites", where="the file"), "sites"):
        name, (la, ln) = tc.clean(pick(s, *NAME, where="a site")), spot(s)
        words = [w for w in pick(s, "words", "file_words", "file_name_words", "name_words", "match", *WORDS, default=[name, s.get("name")]) if w and tc.norm(w)]
        old = next((x for x in sheet.live_sites(now()) if same(x["name"], name)), None)
        sid = put("sites", old, {"name": name, "words": sheet._words(words), "lat": la, "lng": ln},
                  lambda b: sheet.save_site(now(), b, who)["id"], lambda i, b: sheet.save_site(now(), b, who, i))
        ids: dict = {}
        zones = listed(pick(s, "zones", where=f"site {name}"), "zones")
        for z in zones:
            zn, (za, zo) = tc.clean(pick(z, *NAME, where="a zone")), spot(z)
            r = now()
            mine = sheet.zones_of(r, sid) if sid else {}
            old = next((x for x in mine.values() if same(x["name"], zn)), None)
            extra = sheet._words([w for w in pick(z, *WORDS, default=[]) or [] if not same(w, zn)])
            if old:                                            # what people taught it since stays, and a place a person moved stays moved
                extra = sheet._words([*(old.get("aliases") or []), *extra])
            body = {"name": zn, "aliases": extra}
            if za is not None and not (old and old.get("lat") is not None and not old.get("approx")):
                body |= {"lat": za, "lng": zo, "approx": bool(pick(z, "approx", "approximate", default=True))}
            ids[tc.norm(zn)] = put("zones", old, body, lambda b: sheet.save_zone(now(), {**b, "site_id": sid}, who)["id"], lambda i, b: sheet.save_zone(now(), b, who, i))
            for w in extra:
                ids.setdefault(tc.norm(w), ids[tc.norm(zn)])
        for field, key in (("always_with", "always_together"), ("fits_with", "together_when_total_fits")):
            groups = pick(s, key, default=None)
            if groups is None:
                groups = data.get(key) or []
                groups = groups.get(name, []) if isinstance(groups, dict) else groups
            groups = [groups] if groups and isinstance(groups[0], str) else groups
            for g in groups:
                g = pick(g, "zones", where=key) if isinstance(g, dict) else g
                lost = [w for w in g if tc.norm(w) not in ids]
                if lost:
                    stop(f"{key} of {name} names a zone that is not in its list")
                if dry or not sid:
                    continue
                for w in g:
                    z = now().zones[ids[tc.norm(w)]]
                    want = {ids[tc.norm(o)] for o in g} - {z["id"]}
                    if not want <= set(z.get(field) or []):
                        sheet.save_zone(now(), {field: [*(z.get(field) or []), *sorted(want - set(z.get(field) or []))]}, who, z["id"])

    # buses, then drivers
    drivers = listed(pick(data, "drivers", where="the file"), "drivers")
    bus_of = lambda d: tc.en_digits(tc.clean(pick(d, "bus", "bus_no", "bus_number", "vehicle", default=None) or ""))
    buses = {tc.norm(b["no"]): b for b in ({"no": tc.en_digits(tc.clean(pick(x, "no", "number", "bus", "bus_no", *NAME, where="a bus"))),
                                            "plate": pick(x, "plate", default=None), "seats": pick(x, "seats", "capacity", default=None)}
                                           for x in listed(pick(data, "buses", "vehicles", default=[]), "buses"))}
    for d in drivers:
        if bus_of(d):
            buses.setdefault(tc.norm(bus_of(d)), {"no": bus_of(d), "plate": None, "seats": None})
    for b in buses.values():
        old = next((x for x in now().vehicles.values() if same(x["no"], b["no"]) and x["status"] != "removed"), None)
        body = {k: v for k, v in b.items() if v is not None} if old else b
        put("buses", old, body, lambda x: people.save_bus(now(), x), lambda i, x: people.save_bus(now(), x, i))
    empty = {"phone": 0, "hours": 0, "place": 0}
    for d in drivers:
        name, r, (la, ln) = tc.clean(pick(d, *NAME, where="a driver")), now(), spot(d)
        lo, hi = pick(d, "work_from_min", default=None), pick(d, "work_to_min", default=None)
        phone = pick(d, "phone", "mobile", default=None)
        body = {"name": name, "phone": phone, "name_aliases": [w for w in pick(d, *WORDS, default=[]) or [] if not same(w, name)],
                "work_text": pick(d, "work_text", "work_as_written", "hours_as_written", "hours_text", "works", default=None),
                "home_name": pick(d, "overnight", "overnight_place", "overnight_area", "bus_sleeps_at", "home_name", "home", "sleeps_in", default=None),
                "home_lat": la, "home_lng": ln, "private_car": bool(pick(d, "private_car", "drives_private_car", "car_only", default=False)),
                "notes": pick(d, "notes", "note", default=None)}
        body["work_start_min"], body["work_start_max"] = pair(lo)
        body["work_end_min"], body["work_end_max"] = pair(hi)
        if bus_of(d):
            body["usual_vehicle_id"] = next((x["id"] for x in r.vehicles.values() if same(x["no"], bus_of(d)) and x["status"] != "removed"), None)
        empty["phone"] += not phone
        empty["hours"] += lo is None and hi is None
        empty["place"] += not body["home_name"]
        old = next((x for x in r.drivers.values() if same(x["name"], name) and x["status"] != "removed"), None)
        if old:                                               # never wipe what the office typed since
            body = {k: v for k, v in body.items() if v not in (None, [], False)}
            if old.get("notes"):                              # a note is in somebody's own words: the first one stays
                body.pop("notes", None)
        put("drivers", old, body, lambda b: (people.add_driver(now(), b), tc.forget(oid)), lambda i, b: people.edit_driver(now(), i, b))

    print("dry run, nothing written" if dry else "done")
    for k, (new, chg, ok) in count.items():
        print(f"  {k}: {new} created, {chg} changed, {ok} already right")
    print(f"  drivers left without a phone: {empty['phone']}, without hours: {empty['hours']}, without a place for the bus: {empty['place']}")


if __name__ == "__main__":
    main()
