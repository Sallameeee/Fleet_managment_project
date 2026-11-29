"""Phone condition switcher for the real-device tracking test (qa_ accounts only).

  python qa/phone_trip_test.py <action>

Actions (each prints a UTC timestamp so server-side checks can be matched):
  home            app to background (HOME key)
  front           bring the driver app to the front
  doze-on         battery shown unplugged + device forced into Doze (screen stays on: the phone has a PIN)
  doze-off        leave Doze, battery reset
  saver-on        battery saver ON           saver-off
  net-off         Wi-Fi OFF (mobile data is absent on this phone)   net-on
  recents         open Recents (then swipe the card away with input swipe)
  kill            force-stop the app process (OS kill), service included
  status          service/process/location request snapshot
Never presses POWER (a PIN would lock the phone for the rest of the night).
"""
import os
import subprocess
import sys
from datetime import datetime, timezone

ADB = os.path.join(os.environ.get("LOCALAPPDATA", ""), "Android", "Sdk", "platform-tools", "adb.exe")
S = os.environ.get("PHONE", "32db220c7d74")
PKG = os.environ.get("PKG", "com.fleet.fleet_driver_app")


def sh(cmd, timeout=30):
    r = subprocess.run([ADB, "-s", S, "shell", cmd], capture_output=True, text=True, timeout=timeout)
    return (r.stdout + r.stderr).strip()


def main(action):
    now = datetime.now(timezone.utc).strftime("%H:%M:%S")
    out = ""
    if action == "home":
        out = sh("input keyevent KEYCODE_HOME")
    elif action == "front":
        out = sh(f"monkey -p {PKG} -c android.intent.category.LAUNCHER 1")
    elif action == "doze-on":
        out = sh("dumpsys battery unplug; dumpsys deviceidle force-idle deep")
    elif action == "doze-off":
        out = sh("dumpsys deviceidle unforce; dumpsys battery reset")
    elif action == "saver-on":
        out = sh("settings put global low_power 1; cmd power set-mode 1")
    elif action == "saver-off":
        out = sh("cmd power set-mode 0; settings put global low_power 0")
    elif action == "net-off":
        out = sh("cmd wifi set-wifi-enabled disabled")
    elif action == "net-on":
        out = sh("cmd wifi set-wifi-enabled enabled")
    elif action == "recents":
        # The real gesture: open Recents; the card is then swiped up with
        # `adb shell input swipe` at the position read from a screenshot.
        out = sh("input keyevent KEYCODE_APP_SWITCH")
    elif action == "kill":
        out = sh(f"am force-stop {PKG}")
    elif action == "status":
        out = "\n".join([
            sh(f"pidof {PKG}") or "no process",
            sh(f"dumpsys activity services {PKG} | grep -E 'ServiceRecord|isForeground|foregroundServiceType' | head -4"),
            sh(f"dumpsys location | grep -E '{PKG}' | tail -2"),
            sh("dumpsys deviceidle get deep; settings get global low_power; cmd wifi status | head -1"),
        ])
    else:
        raise SystemExit(__doc__)
    print(f"[{now} UTC] {action}: {out[:600]}")


if __name__ == "__main__":
    main(sys.argv[1] if len(sys.argv) > 1 else "status")
