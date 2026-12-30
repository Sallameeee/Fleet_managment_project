"""Compare the trips saved from each site's sheet with an expected list, row by row.

  fleet-management/venv/Scripts/python.exe qa/transport_sheet_check.py <org-slug> <reference.json>

Only reads. The file, kept outside the repository, is the one transport_sheet_setup.py
loads; every site in it may also hold
  sheet_date, totals: {employee_rows, arrivals, departures_sheet_day, departures_next_day, all, ...},
  rows_needing_a_person: {kind: [sheet rows]},
  expected: [{direction: in|out, shift_hour, plan_day: sheet day|next day, zones, trips, riders, vehicle}]
Zones are printed by their place in the site's list, never by name.
"""
import json, os, sys
from collections import Counter
from datetime import date, timedelta
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
BE = ROOT / "fleet-management"
sys.path[:0] = [str(BE), str(ROOT / "qa")]


def main() -> int:
    slug, path = sys.argv[1], Path(sys.argv[2]).resolve()
    data = json.loads(path.read_text(encoding="utf-8-sig"))
    os.chdir(BE)
    os.environ["LIFECYCLE_SWEEP"] = "0"
    import logging
    from database import supabase
    logging.getLogger("httpx").setLevel(logging.WARNING)
    import transport_core as tc, transport_sheet as sheet
    from transport_sheet_setup import NAME, listed, pick
    oid = supabase.table("organizations").select("id").eq("slug", slug).limit(1).execute().data[0]["id"]
    refs, bad = tc.refs(oid, True), 0
    for e in listed(pick(data, "sites", where="the file"), "sites"):
        if not e.get("expected"):
            continue
        site = next(s for s in sheet.live_sites(refs) if tc.norm(s["name"]) == tc.norm(pick(e, *NAME, where="a site")))
        day = date.fromisoformat(e["sheet_date"])
        zones = sheet.zones_of(refs, site["id"])
        order, known = list(zones), sheet._speller(zones)
        got = tc.all_rows(lambda: supabase.table("tr_trips").select("id, plan_date, direction, shift_min, zone_ids, expected, vehicle_kind, sheet, points").eq("org_id", oid)
                          .eq("site_id", site["id"]).in_("plan_date", [(day + timedelta(n)).isoformat() for n in (-1, 0, 1)]).not_.is_("import_id", "null").order("id"))
        got = [r for r in got if (r["sheet"] or {}).get("date") == day.isoformat()]
        off_day = lambda r: (date.fromisoformat(r["plan_date"]) - day).days
        have, want = {}, {}                                  # (direction, day, minute, zones) -> [trips, riders, cars]
        add = lambda to, k, *v: to.__setitem__(k, [a + b for a, b in zip(to.get(k, [0, 0, 0]), v)])
        for r in got:
            add(have, (r["direction"], off_day(r), r["shift_min"], frozenset(r["zone_ids"])), 1, r["expected"], int(r["vehicle_kind"] == "car"))
        for t in e["expected"]:
            nxt, h = t["plan_day"] != "sheet day", t["shift_hour"]
            m = h * 60 + (1440 if t["direction"] == "out" and not nxt and h * 60 < tc.settings(oid)["sheet"]["cutoff_min"] else 0)
            add(want, (t["direction"], int(nxt), m, frozenset(known(tc.norm(z)) or f"unknown {z}" for z in t["zones"])), t["trips"], t["riders"], t["trips"] * (t["vehicle"] == "car"))
        # a group of two zones in two vehicles may be saved as one vehicle for each zone
        for k in [k for k in want if len(k[3]) > 1]:
            for part in [h for h in have if h[:3] == k[:3] and h[3] < k[3] and h not in want]:
                add(have, k, *have.pop(part))
        off = sorted((k for k in {*have, *want} if have.get(k) != want.get(k)), key=lambda k: (k[1], k[0], k[2]))
        n = lambda d, o: sum(1 for r in got if r["direction"] == d and off_day(r) == o)
        seen = {"arrivals": n("in", 0) + n("in", -1), "departures_sheet_day": n("out", 0), "departures_next_day": n("out", 1), "all": len(got),
                "car_trips": sum(r["vehicle_kind"] == "car" for r in got), "riders_in": sum(r["expected"] for r in got if r["direction"] == "in"),
                "riders_out": sum(r["expected"] for r in got if r["direction"] == "out")}
        imp = supabase.table("tr_imports").select("counts, open, answers").eq("org_id", oid).eq("site_id", site["id"]).eq("sheet_date", day.isoformat()) \
            .eq("status", "active").order("version", desc=True).limit(1).execute().data
        seen["employee_rows"] = imp[0]["counts"]["people"] if imp else None
        print(f"{day}: {len(want)} expected groups, {'every one matches' if not off else f'{len(off)} DIFFER'}")
        for k in off[:25]:
            print(f"   {k[0]} day+{k[1]} {k[2] // 60:02d}:{k[2] % 60:02d} zones {sorted(order.index(z) if z in order else z for z in k[3])}: saved {have.get(k)}, expected {want.get(k)}  [trips, riders, cars]")
        for k, v in (e.get("totals") or {}).items():
            print(f"   {k}: saved {seen.get(k)}, expected {v}{'' if seen.get(k) == v else '   DIFFERS'}")
            bad += seen.get(k) != v
        asked = sorted(r for q in (imp[0]["open"] if imp else []) for r in q["rows"])
        rows = sorted(r for k, v in (e.get("rows_needing_a_person") or {}).items() if not k.lower().startswith("no need") for r in v)
        print(f"   rows still asked about: {asked}, expected {rows}{'' if asked == rows else '   DIFFERS (or answered since)'}")
        lost = sum(sum(p["n"] for p in r["points"] or []) != r["expected"] for r in got)
        print(f"   trips whose pickup points do not add up to their people: {lost}")
        bad += len(off) + lost
    return 1 if bad else 0


if __name__ == "__main__":
    sys.exit(main())
