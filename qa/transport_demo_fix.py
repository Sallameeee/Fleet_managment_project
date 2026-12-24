"""Repairs three demo roads whose base drive was cut short, re-drives their past trips, and marks a handful of past trips as missed. Safe to run again."""
from tr_lib import *
import warnings; warnings.filterwarnings("ignore")
sys.path.insert(0, str(ROOT / "qa"))
import transport_core as tc, transport_sim as sim, transport_rating as rating
import demo_sim, uuid
from datetime import date
from importlib import util
P = ROOT / "qa/out"
s = util.spec_from_file_location("dd", ROOT / "qa/transport_demo_drives.py"); dd = util.module_from_spec(s); s.loader.exec_module(dd)
st = json.loads((P / "tr_demo.json").read_text(encoding="utf8")); roads = json.loads((P / "tr_routes.json").read_text(encoding="utf8")); drives = json.loads((P / "tr_drives.json").read_text(encoding="utf8"))
demo_sim.MAX_PLAN_S = 14000
refs = tc.refs(ORG, fresh=True)
run_of = {r["route_id"]: r for r in refs.runs.values()}
bad = [k for k, d in drives.items() if k in st["routes"] and len(d["visits"]) < len(roads[k]["stops"])]
print("cut short:", bad)
for k in bad:
    _, d = dd.one((k, roads[k])); assert "error" not in d and len(d["visits"]) == len(roads[k]["stops"]), d.get("error")
    rid, n = st["routes"][k]["id"], len(d["visits"])
    run = run_of[rid]; mins = run["duration_min"]; f = mins * 60 / d["visits"][-1]["arrive"]
    print(k, "drive", round(d["visits"][-1]["arrive"] / 60), "min, planned", mins)
    supabase.table("tr_demo_drives").upsert({"route_id": rid, "org_id": ORG, "end_s": d["end"], "visits": d["visits"], "track": d["track"]}).execute()
    start = tc.rows(supabase.table("routes").select("start_time").eq("id", rid))[0]["start_time"] or "06:00"
    h, m = map(int, start.split(":")[:2])
    for j, z in enumerate(tc.rows(supabase.table("route_stops").select("id,stop_order").eq("route_id", rid).order("stop_order"))):
        supabase.table("route_stops").update({"arrival_time": tc.hm(h * 60 + m + round(d["visits"][j]["arrive"] * f / 60)) + ":00"}).eq("id", z["id"]).execute()
    drives[k] = d
(P / "tr_drives.json").write_text(json.dumps(drives, ensure_ascii=False), encoding="utf8")
rids = [st["routes"][k]["id"] for k in (bad or ["marg>tenth:in", "qalyub>tenth:in", "qalyub>tenth:out"])]
if "redo" in sys.argv or bad:
    todo = tc.rows(supabase.table("tr_trips").select("*").eq("org_id", ORG).eq("sim", False).in_("route_id", rids).not_.is_("ended_at", "null").limit(1000))
    print("again:", len(todo), "trips")
    sim._warm(ORG, set(rids))
    for i, x in enumerate(todo):
        day = date.fromisoformat(x["plan_date"])
        got = sim.drive_row(ORG, day, x, "history", f"h{day}")
        old = x["trip_id"]
        supabase.table("trips").insert(got["trip"]).execute()
        supabase.table("tr_tracks").insert(got["track"]).execute()
        by = x["facts"].get("confirmed_by")
        supabase.table("tr_trips").update({**got["row"], "facts": {**got["row"]["facts"], **({"confirmed_by": by} if by else {})}}).eq("id", x["id"]).execute()
        supabase.table("trips").delete().eq("id", old).eq("org_id", ORG).execute()
        if i % 20 == 0: print(i, x["plan_date"], round(got["row"]["facts"].get("delay_s") or 0), flush=True)
# a few days really went wrong: nobody could be found in time
if not tc.rows(supabase.table("tr_trips").select("id").eq("org_id", ORG).eq("outcome", "missed").limit(1)):
    cov = tc.rows(supabase.table("tr_trips").select("id,plan_date,direction,line_id,driver_id,trip_id,cover,facts,pub").eq("org_id", ORG).eq("sim", False).eq("direction", "in").not_.is_("cover", "null").order("plan_date").limit(400))
    late_word = [x for x in cov if (x["cover"] or {}).get("kind") == "driver"]
    pick = [late_word[i] for i in (3, len(late_word) // 3, len(late_word) // 2 + 1, len(late_word) - 5)]
    for x in pick:
        supabase.table("tr_trips").update({"outcome": "missed", "driver_id": None, "trip_id": None, "started_at": None, "ended_at": None, "seen_at": None, "confirmed_at": None, "sent_at": None, "cover": None,
                                           "facts": {"why": "no_driver"}, "pub": {**(x["pub"] or {}), "driver_id": None}}).eq("id", x["id"]).execute()
        supabase.table("trips").delete().eq("id", x["trip_id"]).eq("org_id", ORG).execute()
        print("missed", x["plan_date"], refs.lines[x["line_id"]]["name"])
t = time.time(); print("ratings", rating.refresh(ORG, weeks=4) if "weeks" in rating.refresh.__code__.co_varnames else rating.refresh(ORG), round(time.time() - t), "s")
