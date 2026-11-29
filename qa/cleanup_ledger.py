"""Delete ONLY the qa_ fixtures recorded in one ledger (QA_LEDGER) — the ones a
session created with setup_fixtures.py — plus the trips their drivers drove.
Unlike cleanup.py it never touches other qa_ fixtures in the same qa orgs.
DRY-RUN by default; --apply deletes. Before deleting, each trip's server-side
summary (qa/trip_check.py) is saved to qa/out/evidence/<trip>.txt.

  QA_LEDGER=session2_fixtures.json python qa/cleanup_ledger.py [--apply]

Safety: every target must be in the ledger or hang off a ledger driver, every
name must start with qa_, and non-qa counts are printed before and after.
"""
import argparse
import os
import subprocess
import sys
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parent))
from qa_lib import auth_admin, load_ledger, sb, sb_count  # noqa: E402

TRIP_CHILDREN = ["location_pings", "alerts", "stop_events", "stop_visits", "trip_heartbeats", "trip_performance",
                 "attendance", "trip_events"]
HERE = Path(__file__).resolve().parent


def inl(xs):
    return "(" + ",".join(xs) + ")"


def real_counts():
    return {
        "profiles(non-qa)": sb_count("profiles?select=id&username=not.ilike.qa_*"),
        "routes(non-qa)": sb_count("routes?select=id&name=not.ilike.qa_*"),
        "vehicles(non-qa)": sb_count("vehicles?select=id&bus_number=not.ilike.qa_*"),
        "passengers(non-qa)": sb_count("passengers?select=id&name=not.ilike.qa_*"),
        "trips(all)": sb_count("trips?select=id"),
    }


def safe_delete(path, apply):
    if not apply:
        return
    try:
        sb("DELETE", path)
    except Exception as exc:
        msg = str(exc)
        if "does not exist" in msg or "42P01" in msg or "PGRST205" in msg:
            return  # table not in this database
        raise


def main():
    ap = argparse.ArgumentParser()
    ap.add_argument("--apply", action="store_true")
    a = ap.parse_args()
    led = load_ledger()
    before = real_counts()
    plan = {"trips": [], "assignments": [], "passengers": [], "routes": [], "vehicles": [], "profiles": []}
    for slug, o in led.get("orgs", {}).items():
        users = [o[k]["id"] for k in ("manager", "drv1", "drv2", "drvoff") if o.get(k, {}).get("id")]
        profs = sb("GET", f"profiles?select=id,username,email&id=in.{inl(users)}") if users else []
        pax_email = (o.get("passenger") or {}).get("email")
        if pax_email:
            profs += sb("GET", f"profiles?select=id,username,email&email=eq.{pax_email}")
        for p in profs:
            who = p.get("username") or p.get("email") or ""
            assert who.startswith("qa_"), f"refusing non-qa profile {who}"
        plan["profiles"] += profs
        pax_parent = [p["id"] for p in profs if p.get("email") == pax_email]
        if pax_parent:
            for s in sb("GET", f"passengers?select=id,name&parent_id=in.{inl(pax_parent)}"):
                assert s["name"].startswith("qa_"), s
                plan["passengers"].append(s)
        if users:
            plan["trips"] += sb("GET", f"trips?select=id,org_id,status,started_at&driver_id=in.{inl(users)}")
            plan["assignments"] += sb("GET", f"assignments?select=id,trip_date&driver_id=in.{inl(users)}")
        for k in ("route",):
            if o.get(k, {}).get("id"):
                r = sb("GET", f"routes?select=id,name&id=eq.{o[k]['id']}")
                assert all(x["name"].startswith("qa_") for x in r), r
                plan["routes"] += r
        for k in ("vehicle", "vehicle2"):
            if o.get(k, {}).get("id"):
                v = sb("GET", f"vehicles?select=id,bus_number&id=eq.{o[k]['id']}")
                assert all(x["bus_number"].startswith("qa_") for x in v), v
                plan["vehicles"] += v
        if o.get("route", {}).get("id"):  # trips on the ledger route by anyone (should be none)
            extra = sb("GET", f"trips?select=id,org_id,status,started_at&route_id=eq.{o['route']['id']}")
            known = {t["id"] for t in plan["trips"]}
            plan["trips"] += [t for t in extra if t["id"] not in known]
        if o.get("route", {}).get("id"):
            ra = sb("GET", f"assignments?select=id,trip_date&route_id=eq.{o['route']['id']}")
            known = {x["id"] for x in plan["assignments"]}
            plan["assignments"] += [x for x in ra if x["id"] not in known]
    print("TRIPS:", [(t["id"][:8], t["status"], t["started_at"][:16]) for t in plan["trips"]])
    print("ASSIGNMENTS:", len(plan["assignments"]), " PASSENGERS:", [p["name"] for p in plan["passengers"]])
    print("ROUTES:", [r["name"] for r in plan["routes"]], " VEHICLES:", [v["bus_number"] for v in plan["vehicles"]])
    print("PROFILES:", [p.get("username") or p.get("email") for p in plan["profiles"]])
    print("NON-QA COUNTS BEFORE:", before)

    ev = HERE / "out" / "evidence"
    os.makedirs(ev, exist_ok=True)
    for t in plan["trips"]:
        tid = t["id"]
        n = {c: sb_count(f"{c}?select=id&trip_id=eq.{tid}") for c in TRIP_CHILDREN if c != "trip_events"}
        print(f"  trip {tid[:8]}: " + ", ".join(f"{k}={v}" for k, v in n.items() if v))
        if a.apply:
            out = subprocess.run([sys.executable, str(HERE / "trip_check.py"), tid], capture_output=True, text=True,
                                 env={**os.environ, "PYTHONIOENCODING": "utf-8"})
            (ev / f"{tid}.txt").write_text(out.stdout + out.stderr, encoding="utf-8")
            for c in TRIP_CHILDREN:
                safe_delete(f"{c}?trip_id=eq.{tid}", True)
            safe_delete(f"notifications?related_id=eq.{tid}", True)
            sb("DELETE", f"trips?id=eq.{tid}")
    if a.apply:
        if plan["assignments"]:
            aids = inl([x["id"] for x in plan["assignments"]])
            # trip_not_started manager notifications point at the assignment (anomalies.py)
            safe_delete(f"notifications?related_id=in.{aids}", True)
            sb("DELETE", f"assignments?id=in.{aids}")
        for s in plan["passengers"]:
            safe_delete(f"attendance?student_id=eq.{s['id']}", True)
            safe_delete(f"change_requests?student_id=eq.{s['id']}", True)
            sb("DELETE", f"passengers?id=eq.{s['id']}")
        for r in plan["routes"]:
            sb("DELETE", f"route_stops?route_id=eq.{r['id']}")
            sb("DELETE", f"routes?id=eq.{r['id']}")
        for v in plan["vehicles"]:
            sb("DELETE", f"vehicles?id=eq.{v['id']}")
        pids = [p["id"] for p in plan["profiles"]]
        if pids:
            for c in ("alerts", "location_pings", "trip_heartbeats", "trip_performance"):
                safe_delete(f"{c}?driver_id=in.{inl(pids)}", True)
            safe_delete(f"driver_group_members?driver_id=in.{inl(pids)}", True)
            safe_delete(f"notification_reads?user_id=in.{inl(pids)}", True)
            safe_delete(f"notifications?recipient_id=in.{inl(pids)}", True)
        for p in plan["profiles"]:
            sb("DELETE", f"profiles?id=eq.{p['id']}")
            try:
                auth_admin("DELETE", f"users/{p['id']}")
            except Exception as exc:
                print("  auth delete", p["id"][:8], str(exc)[:80])
        after = real_counts()
        print("NON-QA COUNTS AFTER: ", after)
        same = {k: v for k, v in after.items() if k != "trips(all)"} == {k: v for k, v in before.items() if k != "trips(all)"}
        print("real data untouched:", same, f"(trips {before['trips(all)']} -> {after['trips(all)']}, "
              f"expected -{len(plan['trips'])})")
        print(f"APPLIED. Evidence: {ev}")
    else:
        print("DRY-RUN (pass --apply to delete)")


if __name__ == "__main__":
    main()
