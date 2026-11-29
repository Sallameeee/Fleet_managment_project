"""Drive the driver app on a real phone over adb (qa_ accounts only).

  python qa/phone_ui.py login <org_slug> <ledger_key>     # e.g. login qa-longrun-uni drv1
  python qa/phone_ui.py shot <name>                         # screenshot to the scratch dir
  python qa/phone_ui.py tap <x> <y>                         # physical pixels

Credentials come from the qa_ ledger (QA_LEDGER) and are never printed.
Coordinates are for a 1080x2460 screen (Redmi 12).
"""
import os
import subprocess
import sys
import time
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parent))

ADB = os.path.join(os.environ.get("LOCALAPPDATA", ""), "Android", "Sdk", "platform-tools", "adb.exe")
SERIAL = os.environ.get("PHONE", "32db220c7d74")
SHOTS = Path(os.environ.get("SHOTS", "."))
SPECIAL = set("!&|;<>()$`\\\"' *?#~%")


def sh(*a, timeout=30):
    return subprocess.run([ADB, "-s", SERIAL, "shell", *a], capture_output=True, text=True, timeout=timeout).stdout


def typ(t):
    sh("input", "text", "".join("\\" + c if c in SPECIAL else c for c in t))


def tap(x, y, wait=0.8):
    sh("input", "tap", str(int(x)), str(int(y)))
    time.sleep(wait)


def shot(name):
    p = SHOTS / f"{name}.png"
    with open(p, "wb") as f:
        f.write(subprocess.run([ADB, "-s", SERIAL, "exec-out", "screencap", "-p"], capture_output=True, timeout=30).stdout)
    print(p)


def clear_field():
    sh("input", "keyevent", "KEYCODE_MOVE_END")
    sh("input", "keyevent", *(["KEYCODE_DEL"] * 70))


def login(slug, key, ys=(1291, 1483, 1675), sign_in_y=2050):
    """Field y positions (physical px) with the error banner shown; pass others
    for a fresh screen. The keyboard is closed after every field so the layout
    does not move between taps."""
    from qa_lib import load_ledger
    o = load_ledger()["orgs"][slug][key]
    for y, val in zip(ys, (o["username"], slug, o["password"])):
        tap(541, y)
        clear_field()
        typ(val)
        sh("input", "keyevent", "KEYCODE_BACK")
        time.sleep(0.8)
    tap(541, sign_in_y, wait=6)


if __name__ == "__main__":
    cmd = sys.argv[1]
    if cmd == "login":
        login(sys.argv[2], sys.argv[3])
    elif cmd == "shot":
        shot(sys.argv[2])
    elif cmd == "tap":
        tap(float(sys.argv[2]), float(sys.argv[3]))
