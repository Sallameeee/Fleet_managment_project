"""Drive the live /demo API as a demo org admin (logins from the gitignored
.secrets/demo_logins.json; nothing secret is printed).
python qa/demo_live.py <university|school> overview
python qa/demo_live.py <university|school> start <scenario> [route name fragment] ...
python qa/demo_live.py <university|school> stop <run_id>
python qa/demo_live.py <university|school> get <path>        (any GET as that admin)
python qa/demo_live.py student|parent get <path>            (rider endpoints)
"""
import json, sys
import httpx

BASE = "https://fleetmanagmentproject-production-1bd7d791.up.railway.app"
import os
L = json.load(open(os.path.join(os.path.dirname(os.path.abspath(__file__)), "..", ".secrets", "demo_logins.json"), encoding="utf-8"))
who, cmd, *rest = sys.argv[1:]
c = httpx.Client(base_url=BASE, timeout=60)
if who in ("student", "parent"):
    acc = L["university" if who == "student" else "school"][who]
    r = c.post("/auth/passenger/login", json={"email": acc["login"], "password": acc["password"]})
else:
    acc = L[who]["admin"]
    r = c.post("/auth/login", json={"login": acc["login"], "password": acc["password"]})
r.raise_for_status()
c.headers["Authorization"] = "Bearer " + r.json()["access_token"]

if cmd == "get":
    r = c.get(rest[0])
    print(r.status_code)
    def strip(x):
        if isinstance(x, dict):
            return {k: ("<line>" if k in ("geometry", "coordinates", "line", "path") else strip(v)) for k, v in x.items()}
        if isinstance(x, list):
            return [strip(v) for v in x]
        return x
    print(json.dumps(strip(r.json()), ensure_ascii=False, indent=None)[: int(rest[1]) if len(rest) > 1 else 6000])
elif cmd == "overview":
    d = c.get("/demo").json()
    print("worker", d.get("worker"))
    for o in d.get("organizations", []):
        print(o["name"], o["module"], "schedule", o["schedule_enabled"])
        for rt in o["routes"]:
            print("  route", rt["rank"], rt["direction"], rt["name"], rt["id"][:8], len(rt["scenarios"]), "scenarios", sorted(set(json.loads(json.dumps(rt["scenarios"]))) ^ set(d["scenarios"])))
        for k in ("running", "next", "recent"):
            for x in o[k]:
                print(f"  {k:<7} {x['scenario']:<18} {x['status']:<8} {x['route_name']} {x['bus_number']} {x['driver_name']} TR-{x['trip_number']} {x['scheduled_start'][11:16]} {x['phone']} {x['error'] or ''}")
elif cmd == "start":
    d = c.get("/demo").json()
    o = d["organizations"][0]
    sc = rest[0]
    rid = None
    if len(rest) > 1:
        rid = next(rt["id"] for rt in o["routes"] if rest[1] in rt["name"] or rt["id"].startswith(rest[1]))
    r = c.post("/demo/runs", json={"org_id": o["id"], "scenario": sc, "route_id": rid})
    print(r.status_code, r.text[:300])
elif cmd == "fleet":
    o = c.get("/demo").json()["organizations"][0]
    r = c.post("/demo/fleet", json={"org_id": o["id"]})
    print(r.status_code, r.text[:300])
elif cmd == "stop":
    r = c.post(f"/demo/runs/{rest[0]}/stop")
    print(r.status_code, r.text[:300])
