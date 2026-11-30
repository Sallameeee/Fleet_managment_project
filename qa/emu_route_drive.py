"""Drive the qa_ route with mock GPS (test-only): a real phone over USB through
Android test providers (PHONE_SERIAL set; the shell holds android:mock_location),
otherwise the emulator console.

  python qa/emu_route_drive.py start          # phone: add the test providers
  python qa/emu_route_drive.py park [s]       # stand at qa_Stop A
  python qa/emu_route_drive.py leave          # wait 40 s at A, then drive to B (departure)
  python qa/emu_route_drive.py finish [wait]  # B -> C -> D, then stand at D `wait` s (default 200)
  python qa/emu_route_drive.py stop           # phone: remove the test providers (ALWAYS at the end)

The qa route (qa/setup_fixtures.py, New Cairo): A 30.0300,31.4700 -> D 30.0405,31.4835, ~550 m apart.
One fix every 2 s; ~11 m/s while driving; a few metres of jitter while standing.
"""
import math
import os
import random
import subprocess
import sys
import time

import emu_gps_drive as eg

SERIAL = os.getenv("PHONE_SERIAL") or os.getenv("EMU_SERIAL", "emulator-5554")
PHONE = bool(os.getenv("PHONE_SERIAL"))
STOPS = [(30.0300, 31.4700), (30.0335, 31.4745), (30.0370, 31.4790), (30.0405, 31.4835)]
STEP_S = 2.0
MPS = 11.0


_n = {"fixes": 0}


def fix(lat, lng):
    # HyperOS / Play services drop the test providers now and then: re-register
    # them ONLY when they are gone (re-adding a live test provider replaces it and
    # drops every app registered on it).
    if PHONE and _n["fixes"] % 5 == 0:
        out = subprocess.run([eg.ADB, "-s", SERIAL, "shell", r"dumpsys location | grep -c 'provider \[mock\]'"],
                             capture_output=True, text=True, timeout=20).stdout.strip()
        if not out.isdigit() or int(out) < 3:
            eg.phone_start(SERIAL)
    _n["fixes"] += 1
    eg.fix(lat, lng, None if PHONE else SERIAL)


def stand(p, seconds):
    t_end = time.time() + seconds
    while time.time() < t_end:
        j = 3 / 111320
        fix(p[0] + random.uniform(-j, j), p[1] + random.uniform(-j, j))
        time.sleep(STEP_S)


def drive(a, b):
    dist = math.hypot((b[0] - a[0]) * 111320, (b[1] - a[1]) * 111320 * math.cos(math.radians(a[0])))
    n = max(1, int(dist / (MPS * STEP_S)))
    for i in range(1, n + 1):
        fix(a[0] + (b[0] - a[0]) * i / n, a[1] + (b[1] - a[1]) * i / n)
        time.sleep(STEP_S)


if __name__ == "__main__":
    cmd = sys.argv[1]
    if PHONE:
        eg.PHONE["proc"] = SERIAL
    if cmd == "start":
        eg.phone_start(SERIAL)
    elif cmd == "stop":
        eg.phone_stop(SERIAL)
    elif cmd == "park":
        stand(STOPS[0], float(sys.argv[2]) if len(sys.argv) > 2 else 20)
    elif cmd == "leave":
        stand(STOPS[0], 40)
        drive(STOPS[0], STOPS[1])
        stand(STOPS[1], 20)
    elif cmd == "finish":
        drive(STOPS[1], STOPS[2])
        stand(STOPS[2], 20)
        drive(STOPS[2], STOPS[3])
        stand(STOPS[3], float(sys.argv[2]) if len(sys.argv) > 2 else 200)
    print("done", cmd, flush=True)
