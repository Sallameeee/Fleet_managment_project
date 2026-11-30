"""READ-ONLY: replay every real finished trip in production through the driver
evaluation, organisation by organisation, and print what it would say.

  cd fleet-management && venv/Scripts/python.exe ../qa/replay_scoring.py

Only SELECTs (driver_scoring_runtime.collect never writes). Raw positions are
never printed; the full result goes to qa/out/scoring_replay.json (gitignored).
"""
import json
import os
import sys
from collections import Counter
from datetime import datetime, timezone
from pathlib import Path

ROOT = Path(__file__).resolve().parent.parent
sys.path.insert(0, str(ROOT / "fleet-management"))
os.chdir(ROOT / "fleet-management")
os.environ.setdefault("LIFECYCLE_SWEEP", "0")

import driver_scoring as ds  # noqa: E402
import driver_scoring_runtime as rt  # noqa: E402
from database import supabase  # noqa: E402


def main():
    now = datetime.now(timezone.utc)
    orgs = supabase.table("organizations").select("id, slug, name, module, log_settings").execute().data
    trips = supabase.table("trips").select("id, org_id, assignment_id, driver_id, route_id, started_at, status") \
        .in_("status", ["completed", "cancelled"]).order("started_at", desc=False).execute().data
    out = {"at": now.isoformat(), "orgs": []}
    for o in orgs:
        mine = [t for t in trips if t["org_id"] == o["id"]]
        if not mine:
            continue
        measures = []
        for t in mine:
            got = rt.collect(t["id"])
            if got:
                measures.append(got["measures"])
        cfg = rt.org_cfg(o["id"], o)
        asg = supabase.table("assignments").select("id, driver_id, bus_driver_id, route_id, trip_date, start_time, end_time, created_at") \
            .eq("org_id", o["id"]).execute().data
        # evaluate as of now with a window long enough to see every real trip (read-only replay)
        cfg_all = {**cfg, "window_weeks": 30}
        ev = ds.evaluate(measures, module=o.get("module") or "university", cfg=cfg_all, as_of=now, assignments=asg,
                         trips=[{**t} for t in mine])
        res = ev["trips"]
        status = Counter(r["status"] for r in res.values())
        excl = Counter(x for r in res.values() for x in r["excluded"])
        crit = Counter(c for r in res.values() if r["status"] == "scored" for c in r["criteria"])
        facts = Counter(f["code"] for r in res.values() if r["status"] == "scored" for f in r["facts"])
        decs = Counter(d["code"] + (":" + d["why"] if d.get("why") else "") for r in res.values() for d in r["decisions"])
        raw_speed = sum(1 for m in measures if not m.get("simulated") for _ in [0]
                        if any(v > cfg["speed_limit_kmh"] for _, v in (m.get("speed") or [])))
        print(f"\n== {o['slug']} ({o.get('module')}): {len(mine)} finished trips")
        print(f"   trips: {dict(status)}; excluded because: {dict(excl)}")
        print(f"   criteria measured (trips): {dict(crit)}")
        print(f"   facts: {dict(facts)}")
        print(f"   decisions: {dict(decs)}")
        print(f"   missed assignments: {len(ev['missed'])}")
        for s in ev["subjects"]:
            print(f"   {s['kind']} {str(s['id'])[:8]}: {s['status']} trips={s['trips']} score={s['score']} provisional={s['provisional']} "
                  f"stars={s['stars']} | {s['headline']['en']}")
        out["orgs"].append({"slug": o["slug"], "module": o.get("module"), "trips": len(mine), "status": dict(status),
                            "excluded": dict(excl), "criteria": dict(crit), "facts": dict(facts), "decisions": dict(decs),
                            "missed": len(ev["missed"]), "trips_with_any_fast_reading": raw_speed,
                            "subjects": [{k: s[k] for k in ("kind", "status", "trips", "score", "provisional", "stars", "headline")} |
                                         {"id": str(s["id"])[:8], "criteria": {c: v["score"] for c, v in s["criteria"].items()}}
                                         for s in ev["subjects"]]})
    path = ROOT / "qa" / "out" / "scoring_replay.json"
    path.write_text(json.dumps(out, ensure_ascii=False, indent=1, default=str), encoding="utf-8")
    print(f"\nwritten {path}")


if __name__ == "__main__":
    main()
