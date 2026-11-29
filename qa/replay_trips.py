"""READ-ONLY regression: replay real past trips through the stop rule BEFORE
Part 5 (origin/main) and AFTER (working tree), side by side with what was
stored at the time (stop_visits).

  python qa/replay_trips.py [--limit 46] [--trip <id> ...]

Only GETs (service key). Nothing is written to the database. Raw positions are
never printed or committed — the output is per-stop verdicts only; the full
result goes to qa/out/replay.json (gitignored).
"""
import argparse
import json
import os
import sys
from pathlib import Path

ROOT = Path(__file__).resolve().parent.parent
sys.path.insert(0, str(ROOT / "qa"))
sys.path.insert(0, str(ROOT / "fleet-management"))
sys.path.insert(0, str(ROOT / "fleet-management" / "tests"))

from qa_lib import sb  # noqa: E402
import gps_filter as gf  # noqa: E402
import stop_progress as sp  # noqa: E402
import scenarios as scn  # noqa: E402

SHORT = {"visited": "V", "passed": "P", "skipped": "S", None: "-"}


def org_cfg(org_id, cache={}):
    if org_id not in cache:
        rows = sb("GET", f"organizations?select=log_settings&id=eq.{org_id}")
        ls = (rows[0].get("log_settings") if rows else None) or {}
        cache[org_id] = ls.get("stop_progress") if isinstance(ls, dict) else None
    return cache[org_id]


def pings(trip_id):
    out, off = [], 0
    while True:
        rows = sb("GET", f"location_pings?select=lat,lng,recorded_at,speed,accuracy&trip_id=eq.{trip_id}"
                         f"&order=recorded_at&limit=1000&offset={off}")
        out += rows
        if len(rows) < 1000:
            return out
        off += 1000


def replay(rule, stops, fixes, overrides):
    acc, _ = gf.filter_fixes(fixes)
    cfg = rule.config(overrides)
    st = rule.new_state()
    log = []
    for f in acc:
        st, ds = rule.step(st, stops, f, cfg)
        log += ds
    if fixes:
        st, ds = rule.finalize(st, stops, fixes[-1]["recorded_at"], cfg)
        log += ds
    return [st["stops"].get(s["id"], {}).get("status") for s in stops], log, len(acc)


def main():
    ap = argparse.ArgumentParser()
    ap.add_argument("--limit", type=int, default=46)
    ap.add_argument("--trip", nargs="*")
    a = ap.parse_args()
    before = scn.load_before()
    if a.trip:
        trips = [sb("GET", f"trips?select=id,org_id,route_id,started_at&id=eq.{t}")[0] for t in a.trip]
    else:
        trips = sb("GET", f"trips?select=id,org_id,route_id,started_at&status=eq.completed&order=started_at.desc&limit={a.limit}")
    results, changed = [], 0
    for t in trips:
        if not t.get("route_id"):
            continue
        stops = sb("GET", f"route_stops?select=id,name,lat,lng,stop_order&route_id=eq.{t['route_id']}&order=stop_order")
        fixes = [f for f in pings(t["id"]) if f.get("lat") is not None]
        if len(stops) < 1 or len(fixes) < 20:
            continue
        for f in fixes:
            if f.get("speed") is not None:
                f["speed"] = float(f["speed"])
        ov = org_cfg(t["org_id"])
        b, _, n_acc = replay(before, stops, fixes, ov)
        aft, log, _ = replay(sp, stops, fixes, ov)
        stored = {v["stop_id"]: v["status"] for v in
                  sb("GET", f"stop_visits?select=stop_id,status&trip_id=eq.{t['id']}")}
        st = [stored.get(s["id"]) for s in stops]
        diff = [i for i in range(len(stops)) if b[i] != aft[i]]
        changed += bool(diff)
        why = {stops[i]["id"]: [d["message"] for d in log if d.get("stop_id") == stops[i]["id"]
                                and d["type"] in ("stop_arrived", "stop_passed", "stop_skipped")][:1] for i in diff}
        results.append({"trip": t["id"], "started_at": t["started_at"], "fixes": len(fixes), "accepted": n_acc,
                        "stops": len(stops), "before": b, "after": aft, "stored": st,
                        "changed": [{"stop": stops[i]["name"], "before": b[i], "after": aft[i], "why": why[stops[i]["id"]]} for i in diff]})
        line = "".join(SHORT[x] for x in b) + " -> " + "".join(SHORT[x] for x in aft)
        print(f"{t['id'][:8]} {t['started_at'][:10]} fixes={len(fixes):>5} stops={len(stops):>2}  {line:<40} stored="
              + "".join(SHORT.get(x, "?") for x in st) + ("" if not diff else f"   CHANGED {len(diff)}"))
        for c in results[-1]["changed"]:
            print(f"     {c['stop']}: {c['before']} -> {c['after']}  {c['why'][0] if c['why'] else ''}")
    out = ROOT / "qa" / "out" / "replay.json"
    os.makedirs(out.parent, exist_ok=True)
    out.write_text(json.dumps(results, indent=1), encoding="utf-8")
    print(f"{len(results)} trips replayed, {changed} with a changed verdict -> {out}")


if __name__ == "__main__":
    main()
