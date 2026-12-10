"""Create (or complete) the two DEMO organisations on production.

  python qa/demo_seed.py              organisations, routes, people, riders, settings
  python qa/demo_seed.py --profiles   only (re)build the routes' road limits

Run with fleet-management's own Python (venv). Everything is created through
the app's own endpoints, in this process, as a platform admin / the new
organisation's admin, so validation and defaults are the product's. Safe to run
again: what exists is kept. It only ever touches organisations it created
itself (slug ofoq-demo / alwaha-demo, is_demo = true).

Logins are written to .secrets/demo_logins.json (gitignored), never printed.
The routes (demo_data/routes.json) follow real roads: geometry from OSRM /
OpenStreetMap, ODbL.
"""
import json
import os
import random
import secrets
import sys
import time
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
BE = ROOT / "fleet-management"
sys.path.insert(0, str(BE))
os.chdir(BE)
os.environ["LIFECYCLE_SWEEP"] = "0"
for line in (ROOT / "fleet-dashboard" / ".env.local").read_text(encoding="utf-8").splitlines():
    if line.startswith("NEXT_PUBLIC_MAPBOX_TOKEN="):
        os.environ.setdefault("MAPBOX_TOKEN", line.split("=", 1)[1].strip().strip('"'))

import speed_profile  # noqa: E402

speed_profile.schedule_build = lambda *a, **k: False      # built below, one by one
import route_guidance  # noqa: E402

route_guidance.schedule_build = lambda *a, **k: False
import alert_delivery  # noqa: E402

alert_delivery.start = lambda *a, **k: None
import demo_runner  # noqa: E402
import demo_sim  # noqa: E402
import features  # noqa: E402
import main  # noqa: E402
from auth import mint_impersonation_token, require_super_admin  # noqa: E402
from database import supabase  # noqa: E402
from fastapi.testclient import TestClient  # noqa: E402

LOGINS = ROOT / ".secrets" / "demo_logins.json"
ROUTES = json.loads((BE / "demo_data" / "routes.json").read_text(encoding="utf-8"))
api = TestClient(main.app)
rnd = random.Random(20261210)

ORGS = {
    "university": {
        "name": "Ofoq University (Demo)", "slug": "ofoq-demo", "address": "التجمع الخامس، القاهرة الجديدة", "phone": "01000000100",
        "owner": ("مروة الشاذلي", "admin"), "dispatcher": ("حسام البدري", "dispatch"),
        "drivers": ["محمود عبد الرازق", "أشرف السيد عوض", "كريم فتحي سالم", "وائل محمد حنفي", "سامح جابر نصر", "إيهاب رمضان علي", "طارق حلمي شوقي", "ياسر عبد الغني"],
        "start": {"u1_in": "07:30", "u2_in": "07:40", "u3_in": "07:20", "u1_out": "15:00", "u2_out": "15:15", "u3_out": "15:30"},
        "rank": ["u1_in", "u3_in", "u2_in", "u1_out", "u3_out", "u2_out"], "plate": "ن ق ل", "seats": [50, 50, 33, 50, 33, 28, 50, 33],
    },
    "school": {
        "name": "Al Waha School (Demo)", "slug": "alwaha-demo", "address": "الشيخ زايد، الجيزة", "phone": "01000000200",
        "owner": ("نجلاء رأفت", "admin"), "dispatcher": ("أحمد سمير خليل", "transport"),
        "drivers": ["هناء محمود سعيد", "رضا عبد الحميد", "منى إبراهيم فرج", "عبير صلاح الدين", "سهام عبد الله", "إيمان حسن بكر", "نهى طلعت عمر"],
        "bus_drivers": ["عم سعيد منصور", "جمال عبد العال", "فوزي الدسوقي", "ناصر عبد الفتاح", "مجدي حسنين", "رجب السعدني", "عادل أبو زيد"],
        "start": {"s1_in": "06:50", "s2_in": "06:35", "s3_in": "06:45", "s1_out": "14:30", "s3_out": "14:40"},
        "rank": ["s1_in", "s3_out", "s2_in", "s3_in", "s1_out"], "plate": "ط ص ر", "seats": [26, 26, 33, 26, 26, 33, 26],
    },
}
STUDENTS_U = ["يوسف طارق", "Mariam Hany", "عمر الشناوي", "ندى وليد", "Ahmed Sherif", "هاجر سامي", "كريم ماجد", "Farida Nabil", "مصطفى عادل", "رنا الجمال",
              "Seif Mostafa", "آية حسام", "زياد عماد", "Nour Khaled", "ملك رامي", "حازم فؤاد", "Laila Samir", "باسم نادر", "شهد أيمن", "Omar Fathy",
              "ياسمين عزت", "مازن حاتم", "Habiba Tamer", "علي الديب", "إسراء جمال", "Youssef Ramy", "دينا شوقي", "مروان سليم", "Jana Ehab", "طه محمود",
              "سلمى رفعت", "Adham Wael", "نورهان سعد", "فادي جرجس", "Mina Adel", "بسنت أشرف", "حسن المصري", "Rowan Ashraf", "عبد الرحمن نبيل", "تقى ياسر",
              "Karim Hesham", "مي عصام"]
KIDS = [("عائلة الشريف", ["ليلى", "عمر"]), ("عائلة منصور", ["آدم"]), ("عائلة حلمي", ["مريم", "يحيى"]), ("عائلة بدوي", ["حمزة"]), ("عائلة رشدي", ["جنى"]),
        ("عائلة صبري", ["ياسين", "تاليا"]), ("عائلة فهمي", ["نور"]), ("عائلة زكي", ["سليم"]), ("عائلة الجندي", ["فريدة", "مالك"]), ("عائلة لطفي", ["كنزي"]),
        ("عائلة عامر", ["زين"]), ("عائلة شاهين", ["حلا", "أنس"]), ("عائلة مراد", ["رقية"]), ("عائلة سويلم", ["يوسف"]), ("عائلة النجار", ["سيلين"]),
        ("عائلة غالي", ["كيرلس", "مارينا"]), ("عائلة حجازي", ["عبد الله"]), ("عائلة الفقي", ["ملك"]), ("عائلة وهبة", ["ياسمين"]), ("عائلة توفيق", ["إياد", "لارا"]),
        ("عائلة عثمان", ["خديجة"]), ("عائلة بهجت", ["عمر"]), ("عائلة سليمان", ["فارس"]), ("عائلة رمزي", ["جودي"]), ("عائلة الحسيني", ["علي", "حسن"]),
        ("عائلة ناجي", ["سارة"]), ("عائلة كامل", ["مازن"]), ("عائلة عياد", ["مينا"])]
FATHERS = ["أحمد", "محمد", "خالد", "شريف", "تامر", "هشام", "وليد", "عماد"]


def say(*a):
    print(*a, flush=True)


def must(r, what):
    if r.status_code >= 300:
        raise SystemExit(f"{what}: {r.status_code} {r.text[:300]}")
    return r.json()


def password(prefix):
    return f"{prefix}-{secrets.randbelow(9000) + 1000}-{secrets.choice(['Nile', 'Palm', 'Delta', 'Lotus', 'Siwa', 'Luxor'])}"


def load():
    return json.loads(LOGINS.read_text(encoding="utf-8")) if LOGINS.exists() else {}


def save(d):
    LOGINS.parent.mkdir(exist_ok=True)
    LOGINS.write_text(json.dumps(d, ensure_ascii=False, indent=2), encoding="utf-8")


def organisation(mod, c, logins):
    row = supabase.table("organizations").select("id, is_demo").eq("slug", c["slug"]).limit(1).execute().data
    if row:
        if not row[0]["is_demo"]:
            raise SystemExit(f"{c['slug']} exists and is not a demo organisation: stopping")
        return row[0]["id"]
    admin = supabase.table("super_admins").select("*").eq("name", "Ibrahim").limit(1).execute().data[0]
    main.app.dependency_overrides[require_super_admin] = lambda: admin
    pw = password("Admin")
    toggles = [k for k, v in features.FEATURES.items() if not v["core"] and v["module"] in ("both", mod)]
    d = must(api.post("/organizations", json={"name": c["name"], "username": c["owner"][1], "password": pw, "address": c["address"], "phone": c["phone"],
                                              "slug": c["slug"], "plan": "enterprise", "module": mod, "enabled_features": toggles, "max_devices": 30, "monthly_fee": 0}), "organisation")
    main.app.dependency_overrides.clear()
    oid = d["organization"]["id"]
    supabase.table("organizations").update({"is_demo": True}).eq("id", oid).execute()
    supabase.table("profiles").update({"name": c["owner"][0]}).eq("org_id", oid).eq("role", "owner").execute()
    logins.setdefault(mod, {})["admin"] = {"login": f"{c['owner'][1]}@{c['slug']}", "password": pw}
    save(logins)
    return oid


def headers(oid):
    o = supabase.table("profiles").select("id").eq("org_id", oid).eq("role", "owner").limit(1).execute().data[0]["id"]
    return {"Authorization": "Bearer " + mint_impersonation_token(o, oid, o)["token"]}


def hm(mins):
    return f"{int(mins) // 60 % 24:02d}:{int(mins) % 60:02d}"


def timetable(r, start, eff):
    """Stop times a real bus keeps: a calm drive on the real limits, rounded up."""
    stops = [p for p in r["points"] if p["kind"] == "stop"]
    base = demo_sim.drive(r["coords"], [{"id": i, "name": s["name"], "lat": s["lat"], "lng": s["lng"], "at": None, "dwell_s": 0} for i, s in enumerate(stops)],
                          eff, seed=4, pace=0.88, timetable=False)
    out, shift = [], -base["visits"][0]["leave"]
    for v, s in zip(base["visits"], stops):
        k = v["k"]
        if k == 0:
            out.append((0, 0))
            continue
        wait = 0 if k == len(stops) - 1 else (2 if k == len(stops) - 2 else 1)
        arr = -(-(v["arrive"] + shift) // 60)
        out.append((int(arr), wait))
        if wait:
            shift += max(0, (arr + wait) * 60 + 10 - (v["leave"] + shift))
    return out


def routes(mod, c, oid, h):
    have = {x["name"]: x for x in supabase.table("routes").select("id, name").eq("org_id", oid).execute().data or []}
    ids = {}
    for r in [x for x in ROUTES if x["module"] == mod]:
        s0 = int(c["start"][r["key"]][:2]) * 60 + int(c["start"][r["key"]][3:])
        if r["name"] not in have:
            body = {"name": r["name"], "color": r["color"], "total_km": r["km"], "start_time": hm(s0), "est_minutes": 35,
                    "geometry": {"type": "LineString", "coordinates": r["coords"]},
                    "points": [{"kind": p["kind"], "name": p["name"], "lat": p["lat"], "lng": p["lng"], **({"dwell_minutes": 1} if p["kind"] == "stop" else {})} for p in r["points"]]}
            ids[r["key"]] = must(api.post("/routes", json=body, headers=h), r["key"])["id"]
            say("  route", r["key"], "created")
        else:
            ids[r["key"]] = have[r["name"]]["id"]
        rid = ids[r["key"]]
        prof = supabase.table("route_speed_profiles").select("status").eq("route_id", rid).limit(1).execute().data
        if not prof or prof[0]["status"] not in ("ready", "partial"):
            t = time.time()
            res = speed_profile.build(rid, "demo organisation")
            say("  limits", r["key"], res.get("status"), round(time.time() - t), "s", (res.get("coverage") or {}).get("tagged_pct"))
        g = supabase.table("route_guidance").select("status").eq("route_id", rid).limit(1).execute().data
        if not g:
            res = route_guidance.build(rid, "demo organisation")
            say("  guidance", r["key"], res.get("status"))
        # the timetable needs the limits, so it is saved now, through the editor's own endpoint
        st = supabase.table("route_stops").select("id, arrival_time").eq("route_id", rid).order("stop_order").execute().data
        if st and st[-1].get("arrival_time") is None:
            eff = demo_runner.limits_on(rid, r["coords"])
            tt = timetable(r, s0, eff)
            got = must(api.get("/routes", headers=h), "routes")
            full = next(x for x in (got["routes"] if isinstance(got, dict) else got) if x["id"] == rid)
            pts, k = [], 0
            for p in full["points"]:
                q = {x: p.get(x) for x in ("id", "kind", "name", "lat", "lng")}
                if p["kind"] == "stop":
                    q.update(arrival_time=hm(s0 + tt[k][0]), dwell_minutes=tt[k][1])
                    k += 1
                pts.append(q)
            must(api.patch(f"/routes/{rid}", headers=h, json={"name": r["name"], "color": r["color"], "total_km": r["km"], "start_time": hm(s0),
                                                              "est_minutes": tt[-1][0], "geometry": {"type": "LineString", "coordinates": r["coords"]}, "points": pts}), "timetable")
            say("  times", r["key"], [f"{a}+{w}" for a, w in tt])
    return ids


def people(mod, c, oid, h):
    users = {p["username"]: p for p in supabase.table("profiles").select("id, username, role").eq("org_id", oid).execute().data or []}
    logins = load()
    n, u = c["dispatcher"]
    if u not in users:
        pw = password("Staff")
        must(api.post("/users", headers=h, json={"name": n, "username": u, "password": pw, "role": "dispatcher", "phone": "01000000" + ("101" if mod == "university" else "201")}), "dispatcher")
        logins.setdefault(mod, {})["dispatcher"] = {"login": f"{u}@{c['slug']}", "password": pw}
        save(logins)
    drivers, buses, crew = [], [], []
    for i, name in enumerate(c["drivers"]):
        un = f"{'driver' if mod == 'university' else 'supervisor'}{i + 1}"
        if un not in users:
            body = {"name": name, "username": un, "password": demo_runner.driver_password(oid, un), "phone": f"010000003{i + 1:02d}" if mod == "university" else f"010000004{i + 1:02d}"}
            if mod == "university":
                body.update(license_number=f"DEMO-{4100 + i * 37}", license_start_date="2024-03-01", license_expiry_date="2027-03-01")
            else:
                body.update(national_id=f"0000000000{i + 1:04d}")
            must(api.post("/drivers", headers=h, json=body), un)
    drivers = [p["id"] for p in supabase.table("profiles").select("id, username").eq("org_id", oid).eq("role", "driver").order("username").execute().data]
    have = {v["bus_number"] for v in supabase.table("vehicles").select("bus_number").eq("org_id", oid).execute().data or []}
    for i, seats in enumerate(c["seats"]):
        num = f"{'U' if mod == 'university' else 'S'}-{i + 1:02d}"
        if num not in have:
            must(api.post("/vehicles", headers=h, json={"bus_number": num, "plate_number": f"{c['plate']} {1200 + i * 113 + (0 if mod == 'university' else 4000)}", "capacity": seats}), num)
    buses = [v["id"] for v in supabase.table("vehicles").select("id, bus_number").eq("org_id", oid).order("bus_number").execute().data]
    if mod == "school":
        got = {b["name"] for b in supabase.table("bus_drivers").select("name").eq("org_id", oid).execute().data or []}
        for i, name in enumerate(c["bus_drivers"]):
            if name not in got:
                must(api.post("/bus-drivers", headers=h, json={"name": name, "phone": f"010000005{i + 1:02d}", "license_number": f"DEMO-{7300 + i * 41}",
                                                               "license_start_date": "2023-09-01", "license_end_date": "2027-09-01"}), name)
        crew = [b["id"] for b in supabase.table("bus_drivers").select("id, name").eq("org_id", oid).order("created_at").execute().data]
    return drivers, buses, crew


def riders(mod, c, oid, h, rids):
    logins = load()
    n = supabase.table("passengers").select("id", count="exact").eq("org_id", oid).execute().count or 0
    if n:
        say("  riders already there:", n)
        return
    stops = {k: [s["name"] for s in supabase.table("route_stops").select("name").eq("route_id", v).order("stop_order").execute().data] for k, v in rids.items()}

    def stop_for(key):
        ss = stops[key]
        return rnd.choice(ss[1:] if key.endswith("_out") else ss[:-1])
    if mod == "university":
        keys = ["u1_in"] * 11 + ["u2_in"] * 8 + ["u3_in"] * 8 + ["u1_out"] * 6 + ["u2_out"] * 5 + ["u3_out"] * 4
        for i, name in enumerate(STUDENTS_U):
            key = keys[i % len(keys)]
            demo = i == 0
            email = "student@ofoq-demo.example" if demo else f"u{i + 1:03d}@ofoq-demo.example"
            must(api.post("/passengers", headers=h, json={"name": name, "email": email, "university_id": f"{2023 + i % 4}{1000 + i * 7}", "route_id": rids[key],
                                                         "drop_off_stop": stops[key][1] if demo else stop_for(key)}), email)
        logins["university"]["student"] = {"login": "student@ofoq-demo.example", "password": first_login("student@ofoq-demo.example", "Student")}
    else:
        morning, afternoon = ["s1_in", "s2_in", "s3_in"], ["s1_out", "s3_out"]
        j = 0
        for i, (fam, kids) in enumerate(KIDS):
            demo = i == 0
            email = "parent@alwaha-demo.example" if demo else f"p{i + 1:03d}@alwaha-demo.example"
            father = FATHERS[i % len(FATHERS)]
            family = fam.replace("عائلة ", "")
            for q, kid in enumerate(kids):
                key = ("s1_in" if q == 0 else "s3_out") if demo else (morning[j % 3] if j % 5 < 3 else afternoon[j % 2])
                j += 1
                g = (i * 3 + q * 4) % 9 + 1
                must(api.post("/passengers", headers=h, json={"name": f"{kid} {father} {family}", "email": email, "parent_email": email, "parent_phone": f"010000006{i + 1:02d}",
                                                             "route_id": rids[key], "grade": f"Grade {g}", "class_name": f"{g}{'AB'[i % 2]}",
                                                             "drop_off_stop": stops[key][1] if demo and q == 0 else (stops[key][4] if demo else stop_for(key))}), email)
            supabase.table("profiles").update({"name": f"{father} {family}"}).eq("org_id", oid).eq("email", email).execute()
        logins["school"]["parent"] = {"login": "parent@alwaha-demo.example", "password": first_login("parent@alwaha-demo.example", "Parent")}
    save(logins)
    say("  riders created")


def first_login(email, prefix):
    """The rider's own first sign-in: default password, then a new one."""
    from routers.passengers import DEFAULT_PASSENGER_PASSWORD
    d = must(api.post("/auth/passenger/login", json={"email": email, "password": DEFAULT_PASSENGER_PASSWORD}), "rider login")
    pw = password(prefix)
    must(api.post("/auth/change-password", headers={"Authorization": f"Bearer {d['access_token']}"}, json={"current_password": DEFAULT_PASSENGER_PASSWORD, "new_password": pw}), "rider password")
    return pw


def demo_settings(mod, c, oid, rids, crew):
    drivers, buses, bd = crew
    metas = {}
    for i, r in enumerate(x for x in ROUTES if x["module"] == mod):
        eff = demo_runner.limits_on(rids[r["key"]], r["coords"])
        path = demo_sim.Path(r["coords"])
        lim = demo_sim._limits(path, eff, 80.0)
        st = [p["ch"] for p in r["points"] if p["kind"] == "stop"]
        a, b = demo_sim._fast_stretch(path, lim, st, None, 2600.0)
        part = lim[int(a // 10): int(b // 10)]
        fast = sum(1 for x in part if x >= 70) * 10 >= 1500
        # morning and afternoon of one line share a crew, as in real life
        n = {"u1": 0, "u2": 1, "u3": 2, "s1": 0, "s2": 1, "s3": 2}[r["key"][:2]]
        metas[rids[r["key"]]] = {"key": r["key"], "rank": c["rank"].index(r["key"]) + 1, "direction": r["direction"], "stops": len(st), "detour": r["detour"], "fast_road": fast,
                                 "crew": {"driver_id": drivers[n], "vehicle_id": buses[n], **({"bus_driver_id": bd[n]} if bd else {})}}
        say("  ", r["key"], "fast" if fast else "-", round(a), round(b), "limits", sorted(set(part)))
    supabase.table("demo_settings").upsert({"org_id": oid, "routes": metas, "retention": demo_runner.DEFAULT_RETENTION}, on_conflict="org_id").execute()


def run():
    LOGINS_D = load()
    for mod, c in ORGS.items():
        say("==", c["name"])
        oid = organisation(mod, c, LOGINS_D)
        h = headers(oid)
        rids = routes(mod, c, oid, h)
        crew = people(mod, c, oid, h)
        riders(mod, c, oid, h, rids)
        demo_settings(mod, c, oid, rids, crew)
        LOGINS_D = load()
    say("done; logins in", LOGINS)


if __name__ == "__main__":
    run()
