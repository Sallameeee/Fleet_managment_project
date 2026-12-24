"""One realistic base drive per demo road (speeds, bends, lights, stops) → qa/out/tr_drives.json."""
import json, sys, time, random
from pathlib import Path
from concurrent.futures import ProcessPoolExecutor
ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT / "fleet-management"))
ROADS, OUT = ROOT / "qa/out/tr_routes.json", ROOT / "qa/out/tr_drives.json"

def demo_sim_len(a, b):
    import math
    return math.hypot((a[0] - b[0]) * 96300, (a[1] - b[1]) * 110900)

def one(kv):
    import demo_sim, transport_track as tt
    k, r = kv
    n = len(r["coords"])
    spd, mx = r["speed"], r["max"]
    # what a bus really does on each segment: the map's usual speed there, a little under the sign, 80 at most
    eff, ch = [], 0.0
    for i in range(n - 1):
        kmh = round(min(85.0, max(18.0, spd[i] * 1.05)) / 5) * 5
        if not eff or eff[-1]["kmh"] != kmh:
            eff.append({"a": ch, "b": ch, "kmh": kmh})
        ch += demo_sim_len(r["coords"][i], r["coords"][i + 1])
        eff[-1]["b"] = ch
    stops = [{"id": str(i), "name": s["name"], "lat": s["lat"], "lng": s["lng"], "at": None, "dwell_s": 40} for i, s in enumerate(r["stops"])]
    try:
        d = demo_sim.drive(r["coords"], stops, eff, seed=sum(map(ord, k)) * 7 % 99991, cap_kmh=80.0, timetable=False, tail_s=60, pace=1.0)
    except Exception as e:
        return k, {"error": repr(e)[:200]}
    fx = [(f[0], f[1], f[2], f[3], f[4]) for f in d["fixes"]]
    return k, {"visits": d["visits"], "end": d["end_s"], "track": tt.pack(fx), "n": len(fx)}

if __name__ == "__main__":
    roads = json.loads(ROADS.read_text(encoding="utf8"))
    t = time.time()
    with ProcessPoolExecutor(6) as ex:
        out = dict(ex.map(one, roads.items(), chunksize=6))
    bad = {k: v["error"] for k, v in out.items() if "error" in v}
    print(len(out), "drives in", round(time.time() - t), "s; errors", len(bad), list(bad.items())[:2])
    OUT.write_text(json.dumps(out, ensure_ascii=False), encoding="utf8")
    if bad: sys.exit(1)
    for k in list(out)[:14]:
        v = out[k]
        print(k, "map says", roads[k]["min"], "min; drive", round(v["end"]/60, 1), "min;", v["n"], "points,", len(v["track"]), "bytes")
