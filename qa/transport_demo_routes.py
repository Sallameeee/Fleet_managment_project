"""Roads for the demo transport company: every line, both ways, on real roads.
Writes qa/out/tr_routes.json (local cache). Uses the dashboard's public map token."""
import json, math, sys, time, urllib.parse, urllib.request
from concurrent.futures import ThreadPoolExecutor
from pathlib import Path
ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT / "fleet-management" / "demo_data"))
import transport_places as P
TOKEN = next(l.split("=", 1)[1].strip().strip('"') for l in (ROOT / "fleet-dashboard/.env.local").read_text(encoding="utf8").splitlines() if l.startswith("NEXT_PUBLIC_MAPBOX_TOKEN="))
OUT = ROOT / "qa/out/tr_routes.json"

def km(a, b):
    return math.hypot((a[0]-b[0])*110.9, (a[1]-b[1])*96.3)

def ask(pts):
    xy = ";".join(f"{b:.6f},{a:.6f}" for a, b in pts)
    q = urllib.parse.urlencode({"access_token": TOKEN, "geometries": "geojson", "overview": "full", "annotations": "speed,maxspeed,distance", "continue_straight": "true"})
    for n in range(5):
        try:
            with urllib.request.urlopen(f"https://api.mapbox.com/directions/v5/mapbox/driving/{xy}?{q}", timeout=30) as r:
                d = json.loads(r.read())
            return d["routes"][0], [w["location"] for w in d["waypoints"]]
        except Exception as e:
            time.sleep(4*(n+1)); err = e
    raise RuntimeError(str(err)[:120])

def near(coords, p):
    """(distance km, index, point) of the nearest place on the road"""
    best = (9e9, 0, None)
    for i in range(len(coords)-1):
        (x1, y1), (x2, y2) = coords[i], coords[i+1]
        ax, ay, bx, by, px, py = x1*96.3, y1*110.9, x2*96.3, y2*110.9, p[1]*96.3, p[0]*110.9
        L = (bx-ax)**2+(by-ay)**2
        t = 0 if L == 0 else max(0, min(1, ((px-ax)*(bx-ax)+(py-ay)*(by-ay))/L))
        qx, qy = ax+t*(bx-ax), ay+t*(by-ay)
        d = math.hypot(px-qx, py-qy)
        if d < best[0]: best = (d, i+t, (qy/110.9, qx/96.3))
    return best

def build(names):
    """names: [(name, lat, lng)] in driving order. Stops close to the road stand ON it; far ones pull the road to them."""
    via = {0, len(names)-1}
    for _ in range(len(names)):
        order = sorted(via)
        r, wp = ask([names[i][1:] for i in order])
        coords = r["geometry"]["coordinates"]
        pos = {i: near(coords, names[i][1:]) for i in range(len(names))}
        far = [i for i in range(len(names)) if i not in via and pos[i][0] > 0.45]
        if not far: break
        via.add(max(far, key=lambda i: pos[i][0]))
    pts = []
    for i, n in enumerate(names):
        pos_i = near(coords, (wp[order.index(i)][1], wp[order.index(i)][0])) if i in via else pos[i]
        pts.append((pos_i[1], n[0], round(pos_i[2][0], 6), round(pos_i[2][1], 6)))
    pts[0] = (0.0, *pts[0][1:]); pts[-1] = (len(coords)-1.0, *pts[-1][1:])
    pts.sort(key=lambda p: p[0])
    an = [l["annotation"] for l in r["legs"]]
    sp = [round(v*3.6, 1) for a in an for v in a["speed"]]
    mx = [m.get("speed") if m.get("unit") == "km/h" else None for a in an for m in a["maxspeed"]]
    return {"coords": [[round(x, 6), round(y, 6)] for x, y in coords], "stops": [{"i": p[0], "name": p[1], "lat": p[2], "lng": p[3]} for p in pts],
            "km": round(r["distance"]/1000, 2), "min": round(r["duration"]/60, 1), "speed": sp, "max": mx}

def ratio(v):
    pts = [(x["lat"], x["lng"]) for x in v["stops"]]
    return v["km"]/max(.1, sum(km(a, b) for a, b in zip(pts, pts[1:])))

def tidy(k, names, v):
    """Drop the pickup that forces a detour (never the first or the gate; keep at least 3 stops)."""
    while ratio(v) > 1.6 and len(names) > 3:
        ends = {0, len(names)-1}
        tries = [(build(names[:i]+names[i+1:]), i) for i in range(len(names)) if i not in ends]
        best, i = min(tries, key=lambda t: t[0]["km"])
        if best["km"] > v["km"]*0.86: break
        print("  ", k, "without", names[i][0], v["km"], "->", best["km"], flush=True)
        names = names[:i]+names[i+1:]; v = best
    v["tidy"] = True
    return v

def main():
    have = json.loads(OUT.read_text(encoding="utf8")) if OUT.exists() else {}
    jobs = {}
    for cname, site, days, shifts in P.CLIENTS:
        s = P.SITES[site]
        for sh in shifts:
            for a in sh[3]:
                st = [tuple(x) for x in P.AREAS[a][1]]
                gate = (s[1], s[2], s[3])
                if km(st[0][1:], gate[1:]) < km(st[-1][1:], gate[1:]): st = st[::-1]
                jobs[f"{a}>{site}:in"] = st + [gate]
                jobs[f"{a}>{site}:out"] = [gate] + st[::-1]
    todo = [k for k in jobs if k not in have]
    print(len(jobs), "roads,", len(todo), "to build", flush=True)
    def one(k):
        try: return k, build(jobs[k])
        except Exception as e: return k, str(e)
    with ThreadPoolExecutor(2) as ex:
        for k, v in ex.map(one, todo):
            if isinstance(v, str): print("FAIL", k, v); continue
            have[k] = v
    for k in jobs:
        if k in have and ratio(have[k]) > 1.6 and not have[k].get("tidy"): have[k] = tidy(k, jobs[k], have[k])
    OUT.write_text(json.dumps(have, ensure_ascii=False), encoding="utf8")
    for k in sorted(have):
        v = have[k]; pts = [(s["lat"], s["lng"]) for s in v["stops"]]
        crow = sum(km(a, b) for a, b in zip(pts, pts[1:]))
        if v["km"]/max(crow, .1) > 1.75 or len(v["speed"]) != len(v["coords"])-1: print("check", k, v["km"], "km vs", round(crow, 1), len(v["coords"]), v["min"])
    print("built", len(have), "size", OUT.stat().st_size//1024, "KB; km", round(sum(v["km"] for v in have.values())))
main()
