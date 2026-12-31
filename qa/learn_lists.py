"""Loads old distributions of a company into tr_learned, and checks how the system reads their text.

  python qa/learn_lists.py FILE --org SLUG --site "SITE" [--check] [--save]

FILE is a JSON file that stays outside this repository:
  assignments  [{plan_day, direction: in|out, shift_hour, after_midnight, areas: [zone names], line_as_written, driver, trial_driver}]
  same_person       {spelling or "spelling / spelling": driver}
  different_people  [[name, name, …]]: names that look alike and are not the same person
  line_words        {spelling or "a / b": [zone names]}; a text instead of a list = a word that is only a detail
  raw_lists         [{plan_day, text}]: the same days as they were written, for --check

--check  reads raw_lists the way the page does and compares them with assignments, line by line
--save   remembers the spellings and stores the days; a day that is stored already is replaced
Without --save nothing is written. No name is printed unless --show is given.
"""
import argparse
import json
import os
import re
import sys
from collections import Counter
from datetime import date
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT / "fleet-management"))
ap = argparse.ArgumentParser()
ap.add_argument("file")
ap.add_argument("--org", required=True)
ap.add_argument("--site", required=True)
ap.add_argument("--check", action="store_true")
ap.add_argument("--save", action="store_true")
ap.add_argument("--show", action="store_true")
a = ap.parse_args()
DATA = json.loads(Path(a.file).read_text(encoding="utf-8"))
os.chdir(ROOT / "fleet-management")

import transport_core as tc                                   # noqa: E402
import transport_learn as learn                               # noqa: E402
from database import supabase                                 # noqa: E402

org = tc.rows(supabase.table("organizations").select("id").eq("slug", a.org).limit(1))[0]["id"]
refs = tc.refs(org, fresh=True)
site = next(s["id"] for s in refs.sites.values() if tc.norm(s["name"]) == tc.norm(a.site))
zone = {learn.norm(z["name"]): z["id"] for z in refs.zones.values() if z["site_id"] == site}
ours = {learn.norm(d["name"]): d["id"] for d in refs.drivers.values() if d["status"] != "removed"}
WHO = {"id": None, "name": "list"}
words = lambda k: [learn.norm(re.sub(r"\(.*?\)", " ", w)) for w in k.split("/")]          # noqa: E731


def spellings() -> list:
    out = []
    for k, name in (DATA.get("same_person") or {}).items():
        out += [{"kind": "driver", "said": w, "driver": ours[learn.norm(name)]} for w in words(k) if learn.norm(name) in ours and w not in ours]
    for group in DATA.get("different_people") or []:
        out += [{"kind": "driver", "said": learn.norm(n), "driver": None} for n in group if learn.norm(n) not in ours]
    for k, v in (DATA.get("line_words") or {}).items():
        out += [{"kind": "place", "said": w, "zones": [zone[learn.norm(z)] for z in v]} if isinstance(v, list) else {"kind": "detail", "said": w} for w in words(k)]
    for x in DATA["assignments"]:                            # the lines themselves say best what they mean
        w = learn.norm(x.get("line_as_written"))
        if w and w not in zone:
            out.append({"kind": "place", "said": w, "zones": [zone[learn.norm(z)] for z in x["areas"]]})
    return [x for x in {(x["kind"], x["said"]): x for x in out if x["said"]}.values()]


def minute(x: dict) -> int:
    return int(x["shift_hour"] * 60) + (1440 if x.get("after_midnight") else 0)


days: dict = {}
for x in DATA["assignments"]:
    did = ours.get(learn.norm(x["driver"])) if x["trial_driver"] else None
    if x["trial_driver"] and not did:
        sys.exit("a driver of the file is not in the system")
    days.setdefault(x["plan_day"], []).append({"direction": x["direction"], "shift_min": minute(x), "zone_ids": sorted(zone[learn.norm(z)] for z in x["areas"]), "driver_id": did})

if a.save:
    learn.remember(org, spellings(), None, site)
    for d, rows in sorted(days.items()):
        print(d, "stored", learn.keep(org, site, date.fromisoformat(d), rows, None, WHO))

if a.check:
    bad = 0
    for d in sorted({r["plan_day"] for r in DATA["raw_lists"]}):
        got = learn.read(refs, site, date.fromisoformat(d), "\n".join(r["text"] for r in DATA["raw_lists"] if r["plan_day"] == d), spellings())
        key = lambda s, m, z, w: (s, m, tuple(sorted(z)), w)                             # noqa: E731
        read = Counter(key(*x["at"], x["zones"], x["driver"]) for x in got["lines"] if x["ok"])
        want = Counter(key(x["direction"], x["shift_min"], x["zone_ids"], x["driver_id"]) for x in days[d])
        print(d, "lines read:", got["understood"], "of", len(got["lines"]), "| in the file:", sum(want.values()), "| only in the text:", sum((read - want).values()), "| only in the file:", sum((want - read).values()),
              "| not clear:", len(got["asks"]), "| lines without an hour:", len(got["no_hour"]), "| other names:", len(got["others"]))
        # in order as well: the file has the lines of the text in the text's own order
        if a.show:
            for x in got["asks"]:
                print("   ?", x["text"], x.get("ask"), x.get("ask_line"))
            for k in list((read - want)) + list((want - read)):
                print("   ", "text" if k in read - want else "file", k[0], k[1] / 60, [refs.zones[z]["name"] for z in k[2]], (refs.drivers.get(k[3]) or {}).get("name"))
        bad += sum((read - want).values()) + sum((want - read).values()) + len(got["asks"])
    print("every line matches" if not bad else f"{bad} differences")
