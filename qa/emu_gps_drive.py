"""Feed a REALISTIC mock drive to the Android emulator's GPS (not a perfect line).

Drives the stops of a qa_ route in order (coordinates read with a GET from
Supabase, or given with --stops "lat,lng;lat,lng;..."), via `adb emu geo fix`
once per second:

  * gaussian position noise (sigma --noise m, default 8 m), clipped at 3 sigma
  * speed that varies around --kmh (traffic: slow-downs, a red-light stop)
  * a dwell at each stop (--dwell s), parked with GPS jitter
  * a stop driven straight through when listed in --through (1-based)
  * one multipath spike (~1.2 km) per leg with probability --spike
  * --overshoot m: stop pins sometimes 20-40 m off the road (the bus stops beside it)

Usage:
  python qa/emu_gps_drive.py --route <route_id> [--kmh 40] [--dwell 75] [--through 3]
  python qa/emu_gps_drive.py --stops "30.03,31.47;30.0335,31.4745" --kmh 35

Only touches the emulator (adb). Read-only against Supabase.
"""

import argparse
import math
import os
import random
import subprocess
import sys
import time
from pathlib import Path

ADB = os.path.join(os.environ.get("LOCALAPPDATA", ""), "Android", "Sdk", "platform-tools", "adb.exe")
EARTH = 6_371_000.0


def offset(lat, lng, north_m, east_m):
    return (lat + math.degrees(north_m / EARTH),
            lng + math.degrees(east_m / (EARTH * math.cos(math.radians(lat)))))


def dist(a, b):
    p1, p2 = math.radians(a[0]), math.radians(b[0])
    dp, dl = p2 - p1, math.radians(b[1] - a[1])
    h = math.sin(dp / 2) ** 2 + math.cos(p1) * math.cos(p2) * math.sin(dl / 2) ** 2
    return 2 * EARTH * math.asin(min(1.0, math.sqrt(h)))


PHONE = {"proc": None, "providers": ("gps", "network", "fused")}


def phone_start(serial):
    """Real phone: Android test providers (the shell holds android:mock_location).
    One `adb shell` call per fix (~150 ms) — a piped persistent shell did not
    execute reliably on HyperOS. Fixes carry an accuracy."""
    cmds = "; ".join(f"cmd location providers add-test-provider {pr}; cmd location providers set-test-provider-enabled {pr} true"
                     for pr in PHONE["providers"])
    subprocess.run([ADB, "-s", serial, "shell", cmds], capture_output=True, timeout=30)
    PHONE["proc"] = serial


def phone_stop(serial):
    subprocess.run([ADB, "-s", serial, "shell", "; ".join(f"cmd location providers remove-test-provider {pr}"
                                                         for pr in PHONE["providers"])], capture_output=True, timeout=20)


ACC = {"value": 8.0}


def fix(lat, lng, serial=None):
    p = PHONE["proc"]
    if p is not None:
        acc = ACC["value"]
        cmds = "; ".join(f"cmd location providers set-test-provider-location {pr} --location {lat:.7f},{lng:.7f} --accuracy {acc:.1f}"
                         for pr in PHONE["providers"])
        subprocess.run([ADB, "-s", p, "shell", cmds], capture_output=True, timeout=10)
        return
    cmd = [ADB] + (["-s", serial] if serial else []) + ["emu", "geo", "fix", f"{lng:.7f}", f"{lat:.7f}"]
    subprocess.run(cmd, capture_output=True, timeout=10)


def route_stops(route_id):
    sys.path.insert(0, str(Path(__file__).resolve().parent))
    from qa_lib import sb  # noqa: E402
    rows = sb("GET", f"route_stops?select=name,lat,lng,stop_order&route_id=eq.{route_id}&order=stop_order")
    return [(r["lat"], r["lng"], r["name"]) for r in rows]


def main():
    ap = argparse.ArgumentParser()
    g = ap.add_mutually_exclusive_group(required=True)
    g.add_argument("--route")
    g.add_argument("--stops")
    ap.add_argument("--kmh", type=float, default=40)
    ap.add_argument("--dwell", type=float, default=75)
    ap.add_argument("--through", default="", help="1-based stop numbers to drive through without stopping")
    ap.add_argument("--noise", type=float, default=8.0)
    ap.add_argument("--spike", type=float, default=0.5)
    ap.add_argument("--lead", type=float, default=300, help="start this many metres before stop 1")
    ap.add_argument("--from-stop", type=int, default=1)
    ap.add_argument("--to-stop", type=int, default=0)
    ap.add_argument("--serial")
    ap.add_argument("--seed", type=int, default=7)
    ap.add_argument("--phone", help="real phone serial: use Android test providers instead of the emulator console")
    ap.add_argument("--providers", default="gps,network,fused", help="test providers to mock on the phone")
    ap.add_argument("--hold-after", action="store_true", help="keep the test providers after the drive")
    ap.add_argument("--hold", type=float, default=0, help="before driving, hold at the start for N seconds")
    a = ap.parse_args()
    if a.phone:
        PHONE["providers"] = tuple(x.strip() for x in a.providers.split(",") if x.strip())
        phone_start(a.phone)
    rnd = random.Random(a.seed)
    stops = route_stops(a.route) if a.route else [(float(x.split(",")[0]), float(x.split(",")[1]), f"stop {i + 1}")
                                                   for i, x in enumerate(a.stops.split(";"))]
    stops = stops[a.from_stop - 1:(a.to_stop or len(stops))]
    through = {int(x) for x in a.through.split(",") if x.strip()}

    def noisy(p):
        ACC["value"] = max(3.0, rnd.gauss(a.noise * 1.2, a.noise * 0.4))
        n = max(-3 * a.noise, min(3 * a.noise, rnd.gauss(0, a.noise)))
        e = max(-3 * a.noise, min(3 * a.noise, rnd.gauss(0, a.noise)))
        return offset(p[0], p[1], n, e)

    def emit(p):
        q = noisy(p)
        fix(q[0], q[1], a.serial)
        time.sleep(1.0)

    s0 = stops[0]
    # approach from the south-west, before stop 1
    pos = offset(s0[0], s0[1], -a.lead * 0.7, -a.lead * 0.7)
    for _ in range(int(a.hold)):
        q = offset(pos[0], pos[1], rnd.gauss(0, a.noise), rnd.gauss(0, a.noise))
        fix(q[0], q[1], a.serial)
        time.sleep(1.0)
    targets = [(s[0], s[1], s[2], a.from_stop + i) for i, s in enumerate(stops)]
    for lat, lng, name, num in targets:
        tgt = (lat, lng)
        d = dist(pos, tgt)
        print(f"-> {name} ({num}) {d:.0f} m", flush=True)
        spike_at = rnd.uniform(0.3, 0.7) * d if rnd.random() < a.spike and d > 400 else None
        travelled = 0.0
        red_light = rnd.uniform(0.4, 0.6) * d if d > 600 and rnd.random() < 0.5 else None
        while d > 3:
            v = max(2.0, rnd.gauss(a.kmh, a.kmh * 0.15)) / 3.6
            if d < 120 and num not in through:
                v = max(1.5, v * d / 120)  # brake into the stop
            if red_light is not None and travelled >= red_light:
                print("   red light 25 s", flush=True)
                for _ in range(25):
                    emit(pos)
                red_light = None
            step = min(v, d)
            f = step / d
            pos = (pos[0] + (tgt[0] - pos[0]) * f, pos[1] + (tgt[1] - pos[1]) * f)
            travelled += step
            d = dist(pos, tgt)
            if spike_at is not None and travelled >= spike_at:
                q = offset(pos[0], pos[1], 1200, 300)
                print("   spike", flush=True)
                fix(q[0], q[1], a.serial)
                time.sleep(1.0)
                spike_at = None
                continue
            emit(pos)
        if num in through:
            print(f"   drove through {name}", flush=True)
            continue
        print(f"   dwell {a.dwell:.0f} s at {name}", flush=True)
        for _ in range(int(a.dwell)):
            emit(pos)
    # roll away from the last stop
    last = stops[-1]
    for i in range(1, 40):
        emit(offset(last[0], last[1], i * 8.0, i * 2.0))
    print("done", flush=True)
    if a.phone and not a.hold_after:
        phone_stop(a.phone)


if __name__ == "__main__":
    main()
