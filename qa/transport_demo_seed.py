"""Create (or complete) the DEMO employee-transport company on the live database.

  python qa/transport_demo_seed.py        run with fleet-management's own Python

Needs qa/out/tr_routes.json and tr_drives.json (transport_demo_routes.py,
transport_demo_drives.py). Safe to run again: what exists is kept. It only ever
touches the organisation it created itself (slug nawras-demo, is_demo = true).
Logins go to docs/demo-logins.local.md and .secrets/ (both gitignored), never printed.
"""
import json, os, random, secrets, sys
from datetime import timedelta
from pathlib import Path
ROOT = Path(__file__).resolve().parents[1]
BE = ROOT / "fleet-management"
sys.path[:0] = [str(BE), str(BE / "demo_data")]
os.chdir(BE)
os.environ["LIFECYCLE_SWEEP"] = "0"
import alert_delivery
alert_delivery.start = lambda *a, **k: None
import main, transport_places as P
import transport_core as tc, transport_people as people
from auth import require_super_admin, mint_impersonation_token
from database import supabase
from fastapi.testclient import TestClient

SLUG, NAME = "nawras-demo", "قافلة النورس لنقل الموظفين"
LOGINS = ROOT / ".secrets" / "demo_logins.json"
STATE = ROOT / "qa/out/tr_demo.json"
ROADS = json.loads((ROOT / "qa/out/tr_routes.json").read_text(encoding="utf8"))
DRIVES = json.loads((ROOT / "qa/out/tr_drives.json").read_text(encoding="utf8"))
api = TestClient(main.app)
rnd = random.Random(20261226)
say = lambda *a: print(*a, flush=True)
FIRST = "أحمد محمد محمود مصطفى إبراهيم خالد حسن حسين علي عمرو طارق ياسر وليد هاني سامح أشرف عادل جمال ناصر رضا مجدي صبري شعبان رمضان سيد عبدالله كريم إسلام هشام تامر وائل سعيد فتحي حمدي عصام أيمن ماجد نبيل صلاح فوزي ربيع بيومي عماد شريف باسم حاتم مدحت سمير جابر عبدالرحمن".split()
MID = "السيد عبدالحميد محمود فتحي أحمد عبدالعزيز سالم رجب عطية حسن شوقي منصور عبدالفتاح مرسي جمعة إسماعيل خليل بدوي عيد فرج عبدالمنعم زكي حلمي نصر سعد رشاد لطفي صابر توفيق غريب".split()
LAST = "الشافعي عويس بدران الجوهري سلامة أبوزيد القاضي خضر الدسوقي شحاتة عثمان الفقي حجازي النجار عوض البنا قنديل درويش الصاوي هلال عمارة رزق الشيمي مبروك طلبة غنيم حماد الطوخي سرحان عفيفي".split()
sp = lambda n: " ".join(("عبد " + w[3:]) if w.startswith("عبد") and len(w) > 5 else ("أبو " + w[3:]) if w.startswith("أبو") and len(w) > 4 else w for w in n.split())
MODELS = {49: ["مرسيدس 500", "إم سي في 600", "هيونداي يونيفرس"], 28: ["تويوتا كوستر", "ميتسوبيشي روزا"], 14: ["تويوتا هايس", "هيونداي H350"]}
CONTRACTORS = ["مكتب أبو السباع", "مكتب نجمة القناطر", "مكتب الجمّال"]


def must(r, what):
    if r.status_code >= 300:
        raise SystemExit(f"{what}: {r.status_code} {r.text[:300]}")
    return r.json()


def ins(table, rows, n=200):
    out = []
    for part in tc.chunks(rows, n):
        out += supabase.table(table).insert(part).execute().data
    return out


def main_():
    st = json.loads(STATE.read_text(encoding="utf8")) if STATE.exists() else {}
    keep = lambda: STATE.write_text(json.dumps(st, ensure_ascii=False), encoding="utf8")
    logins = json.loads(LOGINS.read_text(encoding="utf8")) if LOGINS.exists() else {}
    save = lambda: LOGINS.write_text(json.dumps(logins, ensure_ascii=False, indent=2), encoding="utf8")
    row = supabase.table("organizations").select("id, is_demo, module").eq("slug", SLUG).limit(1).execute().data
    if row and (not row[0]["is_demo"] or row[0]["module"] != "transport"):
        raise SystemExit("not our demo organisation: stopping")
    if not row:
        adm = supabase.table("super_admins").select("*").eq("is_active", True).limit(1).execute().data[0]
        main.app.dependency_overrides[require_super_admin] = lambda: adm
        pw = f"Owner-{secrets.randbelow(9000) + 1000}-{secrets.choice(['Nile', 'Palm', 'Delta', 'Lotus', 'Siwa'])}"
        d = must(api.post("/organizations", json={"name": NAME, "username": "owner", "password": pw, "address": "القاهرة", "phone": "01000000300", "slug": SLUG,
                                                  "plan": "enterprise", "module": "transport", "enabled_features": [], "max_devices": 200, "monthly_fee": 0}), "organisation")
        main.app.dependency_overrides.clear()
        oid = d["organization"]["id"]
        supabase.table("organizations").update({"is_demo": True}).eq("id", oid).execute()
        supabase.table("profiles").update({"name": "كريم الألفي"}).eq("org_id", oid).eq("role", "owner").execute()
        logins["transport"] = {"owner": {"login": f"owner@{SLUG}", "password": pw}}
        save()
    else:
        oid = row[0]["id"]
    say("organisation", oid)
    owner = supabase.table("profiles").select("id").eq("org_id", oid).eq("role", "owner").limit(1).execute().data[0]["id"]
    H = {"Authorization": "Bearer " + mint_impersonation_token(owner, oid, owner)["token"]}
    T = logins["transport"]
    for role, uname, name in (("dispatcher", "dispatch", "منى فاروق"), ("viewer", "viewer", "شريف نجيب")):
        if role not in T:
            d = must(api.post("/transport/team", headers=H, json={"name": name, "username": uname, "role": role}), role)
            T[role] = {"login": d["login"], "password": d["password"]}
            save()
    say("team ready")

    if "clients" not in st:
        cl = ins("tr_clients", [{"org_id": oid, "name": c[0], "contact_name": n, "allow_mixing": i in (4, 8)} for i, (c, n) in enumerate(zip(P.CLIENTS, ["هالة منير", "سامي رؤوف", "داليا عزت", "حسام نظمي", "رانيا كمال", "فادي حليم", "نهى صادق", "عمر البكري", "لمياء شكري"]))])
        by = {x["name"]: x["id"] for x in cl}
        st["clients"] = [by[c[0]] for c in P.CLIENTS]
        sh = ins("tr_shifts", [{"org_id": oid, "name": "صباحية", "start_min": 480, "end_min": 1020}, {"org_id": oid, "name": "مسائية", "start_min": 960, "end_min": 1470}, {"org_id": oid, "name": "ليلية", "start_min": 1140, "end_min": 1799}])
        st["shifts"] = {x["name"]: x["id"] for x in sh}
        keep()
    # lines wanted
    L = []
    for ci, (cname, site, days, shifts) in enumerate(P.CLIENTS):
        for si, (sname, arr, leave, areas) in enumerate(shifts):
            for a in areas:
                L.append({"client": ci, "site": site, "days": days, "shift": sname, "arr": arr, "leave": leave, "area": a, "second": si > 0})
    for i, x in enumerate(L):
        size = rnd.choices([49, 28, 14], [5, 4, 1])[0]
        x.update(seats=size, expected=None if i in (17, 43, 71, 96) else max(5, round(size * rnd.uniform(.55, .93))),
                 name=f"{P.SITES[x['site']][0]} – {P.AREAS[x['area']][0]}" + ("" if x["shift"] == "صباحية" else f" ({x['shift'][:-1]})"))
    if "vehicles" not in st:
        sizes = [x["seats"] for x in L if not (x["site"] == "cargo" and x["second"])]
        spare = [49] * 7 + [28] * 7 + [14] * 2
        order = list(range(1, len(sizes) + len(spare) + 1))
        rnd.shuffle(order)
        letters = ["س ط ن", "ع ب ق", "ر ص ل", "م ن ج", "ط ف د", "ن ه و", "ق ى ر", "د ل ص"]
        vs = []
        for no, cap in zip(order, sizes + spare):
            real = {49: 49, 28: rnd.choice([26, 28, 33]) if cap == 28 else 28, 14: 14}[cap]
            vs.append({"org_id": oid, "bus_number": str(no), "capacity": max(real, 28 if cap == 28 else real), "plate_number": f"{rnd.choice(letters)} {rnd.randrange(1000, 9999)}", "is_active": True})
        got = ins("vehicles", vs)
        by = {v["bus_number"]: v for v in got}
        st["vehicles"] = [by[str(n)]["id"] for n in order]
        t = tc.today()
        ins("tr_vehicles", [{"vehicle_id": v["id"], "org_id": oid, "plate_norm": tc.norm_plate(v["plate_number"]), "model": rnd.choice(MODELS[49 if v["capacity"] > 40 else 28 if v["capacity"] > 20 else 14]),
                             "ownership": o, "contractor": rnd.choice(CONTRACTORS) if o != "owned" else None, "licence_expiry": (t + timedelta(days=rnd.randrange(40, 700))).isoformat()}
                            for v in got for o in [rnd.choices(["owned", "subcontractor"], [7, 3])[0]]])
        keep()
    say("vehicles", len(st["vehicles"]))
    if "drivers" not in st:
        n = len(st["vehicles"]) + 2
        names = set()
        while len(names) < n:
            f, m, l = rnd.choice(FIRST), rnd.choice(MID), rnd.choice(LAST)
            if f != m:
                names.add(sp(f"{f} {m} {l}"))
        names = sorted(names)
        rnd.shuffle(names)
        areas = [x["area"] for x in L if not (x["site"] == "cargo" and x["second"])]
        areas += [rnd.choice(list(P.AREAS)) for _ in range(n - len(areas))]
        t = tc.today()
        items = []
        for i, nm in enumerate(names):
            a = P.AREAS[areas[i]]
            sub = rnd.random() < .28
            stop = rnd.choice(a[1])
            items.append({"name": nm, "phone": f"0100000{1001 + i}", "licence_type": "first" if rnd.random() < .72 or i < 70 else "second", "licence_expiry": (t + timedelta(days=rnd.randrange(35, 1100))).isoformat(),
                          "employment": "subcontractor" if sub else "employee", "contractor": rnd.choice(CONTRACTORS) if sub else None, "home_name": a[0],
                          "home_lat": round(stop[1] + rnd.uniform(-.006, .006), 5), "home_lng": round(stop[2] + rnd.uniform(-.006, .006), 5)})
        have = {d["phone_norm"]: d["id"] for d in tc.refs(oid, fresh=True).drivers.values()}
        res = people.add_drivers(tc.refs(oid, fresh=True), [x for x in items if x["phone"] not in have])
        say("drivers added", sum(r["ok"] for r in res), "failed", [r for r in res if not r["ok"]][:3])
        have = {d["phone_norm"]: d["id"] for d in tc.refs(oid, fresh=True).drivers.values()}
        if len(have) < n:
            raise SystemExit("some drivers failed: run again")
        st["drivers"] = [have[x["phone"]] for x in items]
        keep()
    say("drivers", len(st["drivers"]))
    if "routes" not in st:
        st["routes"] = {}
        keys = sorted({f"{x['area']}>{x['site']}" for x in L})
        rows, meta = [], []
        for k in keys:
            for way in ("in", "out"):
                r, d = ROADS[f"{k}:{way}"], DRIVES[f"{k}:{way}"]
                rows.append({"org_id": oid, "name": f"{P.SITES[k.split('>')[1]][0]} – {P.AREAS[k.split('>')[0]][0]} ({'ذهاب' if way == 'in' else 'عودة'})", "geometry": {"type": "LineString", "coordinates": r["coords"]},
                             "total_km": r["km"], "est_minutes": round(d["end"] / 60 * 1.04) + 1, "start_time": "06:00:00", "is_active": True})
                meta.append((f"{k}:{way}", r, d))
        for part in range(0, len(rows), 20):
            got = supabase.table("routes").insert(rows[part:part + 20]).execute().data
            for g, (k, r, d) in zip(got, meta[part:part + 20]):
                assert abs(float(g["total_km"]) - r["km"]) < .02
                st["routes"][k] = {"id": g["id"], "min": g["est_minutes"]}
            keep()
    say("routes", len(st["routes"]))
    if "lines" not in st:
        st["lines"] = []
        rows, runs, stops = [], [], []
        crew = {}
        ci = 0
        for i, x in enumerate(L):
            if x["site"] == "cargo" and x["second"]:
                c = crew[("cargo", x["area"])]
            else:
                c = (st["drivers"][ci], st["vehicles"][ci])
                ci += 1
            crew.setdefault((x["site"], x["area"]), c)
            x["crew"] = c
            km = ROADS[f"{x['area']}>{x['site']}:in"]["km"]
            rows.append({"org_id": oid, "client_id": st["clients"][x["client"]], "code": f"L-{i + 1:03d}", "name": x["name"], "days": x["days"], "min_seats": x["seats"] if x["seats"] != 28 else 26,
                         "expected": x["expected"], "price": round((260 + km * 11) * {49: 1.35, 28: 1, 14: .72}[x["seats"]] / 10) * 10, "shift_id": st["shifts"][x["shift"]],
                         "default_driver_id": c[0], "default_vehicle_id": c[1]})
        got = {g["code"]: g["id"] for g in ins("tr_lines", rows)}
        done = set()
        for i, x in enumerate(L):
            lid = got[f"L-{i + 1:03d}"]
            st["lines"].append({"id": lid, "area": x["area"], "site": x["site"], "second": x["second"]})
            for way in ("in", "out"):
                k = f"{x['area']}>{x['site']}:{way}"
                rt = st["routes"][k]
                dep = (x["arr"] - 5 - rt["min"]) // 5 * 5 if way == "in" else x["leave"] + 10
                runs.append({"org_id": oid, "line_id": lid, "direction": way, "route_id": rt["id"], "depart_min": dep, "duration_min": rt["min"]})
                if k in done:
                    continue
                done.add(k)
                v = {int(z["id"]): z["arrive"] for z in DRIVES[k]["visits"]}
                n = len(ROADS[k]["stops"])
                for j, s in enumerate(ROADS[k]["stops"]):
                    m = round(v.get(j, 0) / 60 * 1.04) if j < n - 1 else rt["min"]
                    stops.append({"route_id": rt["id"], "name": s["name"], "stop_order": j + 1, "lat": s["lat"], "lng": s["lng"], "dwell_minutes": 0 if j in (0, n - 1) else 1, "arrival_time": tc.hm(dep + m) + ":00"})
                supabase.table("routes").update({"start_time": tc.hm(dep) + ":00"}).eq("id", rt["id"]).execute()
        ins("route_stops", stops)
        ins("tr_runs", runs)
        keep()
    say("lines", len(st["lines"]))
    if "extras" not in st:
        t = tc.today()
        D, V = st["drivers"], st["vehicles"]
        r = tc.refs(oid, fresh=True)
        lines = {(x["area"], x["site"]): x["id"] for x in st["lines"] if not x["second"]}
        ins("tr_absences", [{"org_id": oid, "kind": "driver", "subject_id": D[-2], "from_date": (t - timedelta(days=2)).isoformat(), "to_date": (t + timedelta(days=9)).isoformat(), "reason": "annual", "note": None},
                            {"org_id": oid, "kind": "vehicle", "subject_id": V[-1], "from_date": (t - timedelta(days=4)).isoformat(), "to_date": (t + timedelta(days=6)).isoformat(), "reason": "service", "note": "تغيير ناقل الحركة"}])
        pf = lambda **k: {"driver_id": None, "vehicle_id": None, "client_id": None, "line_id": None, "note": None, "org_id": oid, "created_by": owner, "created_by_name": "كريم الألفي", **k}
        ins("tr_prefs", [pf(kind="never", driver_id=D[len(D) - 9], client_id=st["clients"][3], note="طلب العميل عدم إرساله بعد شكوى في أكتوبر"),
                         pf(kind="prefer", driver_id=D[2], client_id=st["clients"][0], note="يعرف الموظفين والمحطات جيدًا"),
                         pf(kind="avoid", driver_id=D[30], line_id=lines[("shubra", "tenth")], note="المسافة بعيدة عن سكنه"),
                         pf(kind="note", client_id=st["clients"][6], note="الدخول من بوابة 2 فقط، ومعه تصريح الدخول"),
                         pf(kind="note", line_id=lines[("helio", "smart")], note="ينتظر دقيقتين عند ميدان الحجاز لأن فيه موظفة على كرسي متحرك")])
        st["extras"] = True
        keep()
    tc.forget(oid)
    say("done")


main_()
