"""Plain-language text for the DRIVER APP's events in Trip debug (Part 5).

The app sends short machine types ('gate.impossible_speed', 'gps.stall',
'lifecycle.paused' ...) with data and sometimes a message. `describe()` turns
them into one sentence an admin can read without knowing the code; the app's
own message, when it sent one, is kept after it. Unknown types fall back to
the app's message or the type itself — never an error.
"""
from __future__ import annotations

from typing import Optional


def _n(v, nd=0):
    try:
        f = float(v)
    except (TypeError, ValueError):
        return "?"
    return str(round(f)) if nd == 0 else f"{f:.{nd}f}"


def _prov(d: dict) -> str:
    return {"fused": "Google fused location", "location_manager": "phone GPS (LocationManager)"}.get(
        str(d.get("provider")), str(d.get("provider") or "GPS"))


GATE = {
    "duplicate": lambda d: "Phone repeated a GPS fix it already sent — ignored for the live marker.",
    "same_timestamp": lambda d: "Two different positions with the same time — the later one is ignored.",
    "impossible_speed": lambda d: (f"GPS jump ignored: reaching it would need {_n(d.get('implied_kmh'))} km/h "
                                   f"({_n(d.get('dist_m'))} m in {_n(d.get('elapsed_s'))} s)."),
    "low_accuracy": lambda d: f"GPS fix too inaccurate (±{_n(d.get('accuracy_m') or d.get('accuracy'))} m) — ignored.",
    "before_trip_start": lambda d: "GPS fix older than the trip start — ignored.",
}

LIFECYCLE = {
    "resumed": "Driver opened the app (foreground).",
    "paused": "App went to the background (tracking continues in the service).",
    "inactive": "App lost focus (call, notification shade, app switcher).",
    "detached": "App screen was closed (the tracking service keeps running).",
    "hidden": "App is hidden (screen off or another app on top).",
}


def describe(type_: str, data: Optional[dict] = None, message: Optional[str] = None) -> str:
    d = data or {}
    t = type_ or ""
    head, _, tail = t.partition(".")
    text: Optional[str] = None
    if head == "gate":
        f = GATE.get(tail)
        text = f(d) if f else f"GPS fix rejected ({tail})."
    elif t == "gps.first_fix":
        text = f"First GPS fix of the trip after {_n(d.get('after_s'))} s from {_prov(d)} (±{_n(d.get('accuracy'))} m)."
    elif t == "gps.sampled":
        text = f"GPS sample: ±{_n(d.get('accuracy'))} m, {_n((d.get('speed') or 0) * 3.6)} km/h, from {_prov(d)}."
    elif t == "gps.stream_start":
        text = f"Started listening to {_prov(d)}" + (f" (restart #{d.get('restarts')})." if d.get("restarts") else ".")
    elif t == "gps.stall":
        text = "No GPS fix for a while — the app restarted the location stream."
    elif t == "gps.error":
        text = f"Location error from {_prov(d)}."
    elif t == "queue.sent":
        text = f"Uploaded {d.get('count', '?')} buffered fixes ({_n(d.get('ms'))} ms; {d.get('sent_total', '?')} this trip)."
    elif t == "queue.error":
        st = d.get("status")
        text = f"Upload failed{f' (HTTP {st})' if st else ''} — fixes stay in the phone's buffer and are retried."
    elif t == "queue.server_rejected":
        text = f"Server refused {d.get('count', '?')} fixes (bad data) — set aside, not retried."
    elif t == "queue.enqueue_error":
        text = "Could not save a GPS fix in the phone's buffer."
    elif head == "stop":
        nice = {"arrived": "Phone: arrived at the stop", "passed": "Phone: drove past the stop",
                "skipped": "Phone: stop skipped", "entered": "Phone: entered the stop radius",
                "departed": "Phone: left the stop", "upgraded": "Phone: stop status upgraded",
                "waiting_over": "Phone: the planned wait at this stop is over",
                "server_adopted": "Phone took the server's stop progress"}.get(tail)
        text = nice or f"Phone stop decision: {tail}"
        if tail == "server_adopted":
            text += f" (next stop #{_n(d.get('from'))} -> #{_n(d.get('to'))})."
    elif t == "svc.started":
        text = ("Tracking service resumed after a restart" if d.get("resumed") else "Tracking service started") + \
               f" ({d.get('stops', '?')} stops, next #{_n((d.get('next_index') or 0) + 1)})."
    elif t == "svc.restarted":
        text = "Tracking service was killed and restarted by the watchdog."
    elif t == "svc.stopped":
        text = (f"Tracking stopped ({d.get('reason', '?')}): {d.get('fixes', '?')} fixes recorded, "
                f"{d.get('sent', '?')} uploaded, {d.get('gps_restarts', 0)} GPS restarts.")
    elif t == "app.start":
        text = f"Driver app {d.get('version', '?')} (build {d.get('build', '?')}) on {d.get('os', '?')} {d.get('os_version', '')}".strip() + "."
    elif t == "perm.location":
        text = (f"Location permission: {d.get('permission', '?')}; location services "
                f"{'ON' if d.get('location_service_on') else 'OFF — the phone cannot give a position'}.")
    elif t == "perm.location_always":
        text = f"Background location ('Allow all the time'): {d.get('status', '?')}."
    elif t == "perm.location_when_in_use":
        text = f"Location while using the app: {d.get('status', '?')}."
    elif t == "perm.location_accuracy":
        text = f"Precise location: {d.get('status', '?')}."
    elif t == "perm.battery_opt":
        text = ("App is exempt from battery optimisation." if d.get("exempt")
                else "Battery optimisation is ON for the app — the phone may stop tracking in the background.")
    elif t == "perm.autostart_prompt":
        text = "Driver was shown the Autostart setting (Xiaomi/Oppo/Vivo) so the phone may restart tracking."
    elif head == "lifecycle":
        text = LIFECYCLE.get(tail, f"App state: {tail}.")
    elif t == "progress.save_error":
        text = "Could not save stop progress on the phone."
    if text is None:
        return message or t
    if message and message not in text:
        return f"{text} — {message}"
    return text
