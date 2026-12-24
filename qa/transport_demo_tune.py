"""Fine-tunes the demo transport company so a normal day is clean and the arranged scenes are natural. Safe to run again."""
from tr_lib import *
import warnings; warnings.filterwarnings("ignore")
sys.path.insert(0, str(ROOT / "qa"))
import transport_core as tc, transport_engine as eng, transport_rules as rules, transport_track as tt
from importlib import util
def load(n):
    s = util.spec_from_file_location(n, ROOT / f"qa/{n}.py"); m = util.module_from_spec(s); return s, m
P = ROOT / "qa/out"
st = json.loads((P / "tr_demo.json").read_text(encoding="utf8")); roads = json.loads((P / "tr_routes.json").read_text(encoding="utf8")); drives = json.loads((P / "tr_drives.json").read_text(encoding="utf8"))
refs = tc.refs(ORG, fresh=True)
by = {l["code"]: l for l in refs.lines.values()}
def road_builder():
    src = (ROOT / "qa/transport_demo_routes.py").read_text(encoding="utf8").rsplit("\nmain()", 1)[0]
    ns = {"__file__": str(ROOT / "qa/transport_demo_routes.py"), "__name__": "rb"}; exec(compile(src, "rb", "exec"), ns); return ns
def driver_maker():
    s, m = load("transport_demo_drives"); s.loader.exec_module(m); return m.one
def main_():
    # 1. licences fit the buses, buses fit the lines
    fix = 0
    for l in refs.lines.values():
        d, v = refs.drivers[l["default_driver_id"]], refs.vehicles[l["default_vehicle_id"]]
        if (v["seats"] or 0) > 26 and d.get("licence_type") != "first":
            supabase.table("tr_drivers").update({"licence_type": "first"}).eq("profile_id", d["id"]).execute(); fix += 1
        want = {}
        if (l.get("min_seats") or 0) > v["seats"]: want["min_seats"] = v["seats"]
        if (l.get("expected") or 0) > v["seats"]: want["expected"] = v["seats"] - 3
        if want: supabase.table("tr_lines").update(want).eq("id", l["id"]).execute(); fix += 1
    for i, did in enumerate(st["drivers"][-18:]):                    # the reserve drives anything
        if i % 5: supabase.table("tr_drivers").update({"licence_type": "first"}).eq("profile_id", did).execute()
    print("fixed", fix)
    # 2. Abbasiya → Smart Village: one stop fewer, so the whole line lies on the road of the Tenth District line
    rb, one = road_builder(), driver_maker()
    for way in ("in", "out"):
        k = f"ramses>smart:{way}"
        r = roads[k]
        if any(s["name"] == "أرض المعارض" for s in r["stops"]):
            names = [(s["name"], s["lat"], s["lng"]) for s in r["stops"] if s["name"] != "أرض المعارض"]
            roads[k] = rb["build"](names); _, d = one((k, roads[k])); assert "error" not in d, d
            drives[k] = d
            rid = st["routes"][k]["id"]; r = roads[k]
            mins = round(d["end"] / 60 * 1.04) + 1
            supabase.table("routes").update({"geometry": {"type": "LineString", "coordinates": r["coords"]}, "total_km": r["km"], "est_minutes": mins}).eq("id", rid).execute()
            supabase.table("route_stops").delete().eq("route_id", rid).execute()
            v = {int(z["id"]): z["arrive"] for z in d["visits"]}; n = len(r["stops"])
            st["routes"][k]["min"] = mins
            supabase.table("route_stops").insert([{"route_id": rid, "name": s["name"], "stop_order": j + 1, "lat": s["lat"], "lng": s["lng"], "dwell_minutes": 0 if j in (0, n - 1) else 1,
                                                   "arrival_time": tc.hm(360 + (round(v.get(j, 0) / 60 * 1.04) if j < n - 1 else mins)) + ":00"} for j, s in enumerate(r["stops"])]).execute()
            supabase.table("routes").update({"start_time": "06:00:00"}).eq("id", rid).execute()
            supabase.table("tr_runs").update({"duration_min": mins}).eq("route_id", rid).execute()
            supabase.table("tr_demo_drives").upsert({"route_id": rid, "org_id": ORG, "end_s": d["end"], "visits": d["visits"], "track": d["track"]}).execute()
            for f, x in (("tr_routes", roads), ("tr_drives", drives), ("tr_demo", st)): (P / f"{f}.json").write_text(json.dumps(x, ensure_ascii=False), encoding="utf8")
            print(k, "rebuilt", r["km"], "km", mins, "min")
    # 3. both lines start work at 9:00; the first leaves at 7:10, the second when the first passes by
    H, U = by["L-003"], by["L-011"]
    rh, ru = next(r for r in refs.runs_of[H["id"]] if r["direction"] == "in"), next(r for r in refs.runs_of[U["id"]] if r["direction"] == "in")
    sh, su = eng.road_of(ORG, rh["route_id"])[1], tc.rows(supabase.table("route_stops").select("*").eq("route_id", ru["route_id"]).order("stop_order"))
    line = eng.road_of(ORG, rh["route_id"])[3]
    import gps_filter
    dr = drives["nasr2>smart:in"]; pts = tt.unpack(dr["track"]); k = rh["duration_min"] * 60 / dr["visits"][-1]["arrive"]
    f = su[0]; t = min(pts, key=lambda p: eng.dist_m(p[1], p[2], f["lat"], f["lng"]))
    passing = 430 + t[0] * k / 60
    dep = round(passing + 1)
    print("H passes U's first stop at", tc.hm(passing), "→ U leaves", tc.hm(dep), [s["name"] for s in su], [s["name"] for s in sh])
    supabase.table("tr_runs").update({"depart_min": 430}).eq("id", rh["id"]).execute()
    supabase.table("tr_runs").update({"depart_min": dep}).eq("id", ru["id"]).execute()
    supabase.table("tr_lines").update({"expected": 33}).eq("id", H["id"]).execute()
    supabase.table("tr_lines").update({"expected": 12, "min_seats": 14}).eq("id", U["id"]).execute()
    for r in refs.runs_of[H["id"]] + refs.runs_of[U["id"]]:
        if r["direction"] == "out": supabase.table("tr_runs").update({"depart_min": 1090}).eq("id", r["id"]).execute()
    tc.forget(ORG)
main_()
