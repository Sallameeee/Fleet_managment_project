"""Which demo lines make the best scenes: an uncovered line a nearby bus can serve on its way, one a free driver should take, etc."""
from tr_lib import *
import transport_cover as cv, transport_plan as tp, transport_core as tc, transport_rules as rules
from datetime import timedelta
import warnings; warnings.filterwarnings("ignore")
refs = tc.refs(ORG); day = tc.today() + timedelta(days=1); d = tp.get_day(ORG, day)
code = lambda r: refs.lines[r["line_id"]]["code"] + " " + refs.lines[r["line_id"]]["name"]
rows = sorted((r for r in d.rows.values() if r["direction"] == "in" and r["status"] == "planned" and r["driver_id"]), key=lambda r: r["depart_min"])
out = []
for u in rows:
    if not 380 <= u["depart_min"] <= 500: continue
    now = tc.at(day, u["depart_min"] - 24)
    adds = [{"name": s["name"], "lat": s["lat"], "lng": s["lng"], "of": "added", "plan": u["depart_min"] + s["at_min"], "i": i} for i, s in enumerate(cv._stops(refs, u["route_id"]))]
    for h in rows:
        if h["id"] == u["id"] or not -60 <= h["depart_min"] - u["depart_min"] <= 10: continue
        mix = h["client_id"] != u["client_id"]
        if rules.km_between(refs.place(h["route_id"])["last"], refs.place(u["route_id"])["last"]) > 9: continue
        g = cv._merge(refs, d, u, h, adds, tc.at(day, 200), road=False)
        if g and g['extra_min'] <= 14 and g['added_late_min'] < 9 and g['pickup_late_min'] <= 12:
            s = g["seats"]; out.append((g["extra_min"] + 2 * max(0, g["pickup_late_min"]) , code(u), u["depart_min"], u["expected"], code(h), h["depart_min"], g["extra_min"], g["extra_km"], g["pickup_late_min"], g["added_late_min"], g["own_late_min"], s, "MIX" if mix else "", u["id"], h["id"]))
out.sort(key=lambda x: x[0]); print(len(out))
for x in out[:25]: print(x[1:-2])
