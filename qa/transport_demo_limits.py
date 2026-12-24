import sys
"""Road speed limits for the demo company's roads (real OpenStreetMap signs). The roads share most of
Greater Cairo's main corridors, so the map is fetched once per tile, kept on disk, and reused."""
import json, sys, time, math, urllib.request, urllib.parse
from pathlib import Path
from tr_lib import *
import speed_profile as spf, speed_limits as SL, gps_filter
CACHE = ROOT / "qa/out/osm_tiles"; CACHE.mkdir(exist_ok=True)
Z = 0.03
HOSTS = ["https://overpass.openstreetmap.fr/api/interpreter", "https://overpass-api.de/api/interpreter", "https://overpass.private.coffee/api/interpreter", "https://overpass.kumi.systems/api/interpreter"]
def tile(ix, iy, tries=40):
    f = CACHE / f"{ix}_{iy}.json"
    if f.exists(): return json.loads(f.read_text(encoding="utf8"))
    s, w = iy * Z, ix * Z
    q = f'[out:json][timeout:60];way({s:.4f},{w:.4f},{s+Z:.4f},{w+Z:.4f})["highway"~"^({spf.HW_ALL})$"];out tags geom qt;'
    for n in range(tries):
        h = HOSTS[n % 4]
        try:
            with urllib.request.urlopen(urllib.request.Request(h, data=urllib.parse.urlencode({"data": q}).encode(), headers={"User-Agent": spf.UA}), timeout=75) as r:
                d = json.loads(r.read().decode("utf8"))
            if "elements" in d and not str(d.get("remark") or "").lower().startswith("runtime"):
                ways = {str(e["id"]): {"tags": e.get("tags") or {}, "geometry": [g for g in e.get("geometry") or [] if g]} for e in d["elements"] if e["type"] == "way"}
                f.write_text(json.dumps(ways, ensure_ascii=False), encoding="utf8"); time.sleep(1.5); return ways
        except Exception as e:
            print("  ", h[8:30], str(e)[:60], flush=True)
        time.sleep(min(60, 4 + 3 * n))
    raise RuntimeError("tile failed")
def near(coords):
    pts = spf._resample(coords, 60.0)
    cell = {(int(p[0] / .002), int(p[1] / .002)) for p in pts}
    cell = {(a + i, b + j) for a, b in cell for i in (-1, 0, 1) for j in (-1, 0, 1)}
    out = {}
    for ix, iy in sorted({(math.floor(p[0] / Z), math.floor(p[1] / Z)) for p in pts}):
        for k, w in tile(ix, iy).items():
            g = w["geometry"]
            hit = any((int(p["lon"] / .002), int(p["lat"] / .002)) in cell for p in g) or any(
                (int((a["lon"] + (b["lon"] - a["lon"]) * t) / .002), int((a["lat"] + (b["lat"] - a["lat"]) * t) / .002)) in cell for a, b in zip(g, g[1:]) for t in (.25, .5, .75))
            if hit: out[int(k)] = w
    return out
if __name__ == "__main__":
    st = json.load(open(ROOT / "qa/out/tr_demo.json", encoding="utf8"))
    ids = [v["id"] for v in st["routes"].values()]
    have = {r["route_id"] for i in range(0, len(ids), 80) for r in supabase.table("route_speed_profiles").select("route_id, status").in_("route_id", ids[i:i+80]).in_("status", ["ready"]).execute().data}
    todo = [i for i in ids if i not in have]; print(len(ids), "roads,", len(have), "ready", flush=True)
    geo = {}
    for i in range(0, len(todo), 40):
        for r in supabase.table("routes").select("id, geometry").in_("id", todo[i:i+40]).execute().data: geo[r["id"]] = gps_filter.route_line_coords(r["geometry"])
    need = sorted({(math.floor(p[0] / Z), math.floor(p[1] / Z)) for c in geo.values() for p in spf._resample(c, 60.0)})
    print("tiles", len(need), "on disk", sum((CACHE / f"{a}_{b}.json").exists() for a, b in need), flush=True)
    for n, (a, b) in enumerate(need):
        if not (CACHE / f"{a}_{b}.json").exists():
            t = time.time(); w = tile(a, b); print(n, "/", len(need), len(w), "ways", round(time.time() - t), "s", flush=True)
    if len(sys.argv) > 1: k = int(sys.argv[1]); todo = todo[k:] + todo[:k]      # another process may start further on
    for n, i in enumerate(todo):
        if supabase.table("route_speed_profiles").select("route_id").eq("route_id", i).eq("status", "ready").execute().data: continue
        ways = near(geo[i]); r = spf.build(i, "demo", fetch_osm_fn=lambda c: ways)
        print(n, r.get("status"), r.get("coverage") or r, flush=True)
