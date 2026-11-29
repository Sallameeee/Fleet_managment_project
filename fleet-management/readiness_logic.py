"""Phone readiness reports from the driver app (pure; tests/test_readiness.py).

The app runs a short "is this phone ready to track a trip?" check before Start
trip, from the menu, and while a trip runs. It reports every item:

  {"key": "location_on", "status": "ok" | "fix" | "warn" | "confirmed" | "unknown" | "skipped",
   "blocking": true|false, "detail": "<short, optional>"}

ok         ready.
confirmed  the driver said "I did it" for a switch Android cannot read (OEM autostart).
fix        needs fixing (the app shows "Fix it").
warn       works, but worse (low battery, battery saver, ...).
unknown    the phone could not tell.
skipped    the driver chose to go on without fixing it.

A phone is READY when no BLOCKING item is outside {ok, confirmed}.
"""

from __future__ import annotations

import re
from datetime import datetime, timedelta, timezone
from typing import Iterable, Optional

# The app's checks, in display order. `blocking` = tracking is impossible without it.
ITEMS: dict[str, bool] = {
    "location_on": True,
    "location_permission": True,
    "location_accuracy": False,
    "location_always": False,
    "notifications": False,
    "battery_optimization": False,
    "autostart": False,
    "battery_saver": False,
    "battery_level": False,
    "internet": False,
    "auto_time": False,
    "app_update": False,  # becomes blocking when the update is mandatory
}
STATUSES = {"ok", "fix", "warn", "confirmed", "unknown", "skipped"}
GOOD = {"ok", "confirmed"}
CONTEXTS = {"pre_trip", "menu", "trip", "launch"}
STALE_AFTER = timedelta(days=7)

_KEY = re.compile(r"^[a-z][a-z0-9_]{0,31}$")


def clean_items(items: Iterable[dict]) -> list[dict]:
    """Keep well-formed items (known or future keys), one per key, bounded."""
    out: list[dict] = []
    seen: set[str] = set()
    for it in items or []:
        if not isinstance(it, dict):
            continue
        key = str(it.get("key") or "")
        status = str(it.get("status") or "")
        if not _KEY.match(key) or status not in STATUSES or key in seen:
            continue
        seen.add(key)
        detail = it.get("detail")
        out.append({
            "key": key,
            "status": status,
            "blocking": bool(it.get("blocking", ITEMS.get(key, False))),
            **({"detail": str(detail)[:120]} if detail not in (None, "") else {}),
        })
        if len(out) >= 24:
            break
    return out


def summarize(items: list[dict]) -> dict:
    blocking = [i for i in items if i["blocking"] and i["status"] not in GOOD]
    warnings = [i for i in items if not i["blocking"] and i["status"] not in GOOD]
    return {"ready": not blocking, "blocking_count": len(blocking), "warning_count": len(warnings)}


def state(row: Optional[dict], now: Optional[datetime] = None) -> str:
    """Dashboard badge: 'ready' | 'warnings' | 'not_ready' | 'stale' | 'never'."""
    if not row:
        return "never"
    now = now or datetime.now(timezone.utc)
    try:
        at = datetime.fromisoformat(str(row.get("checked_at")).replace("Z", "+00:00"))
        if at.tzinfo is None:
            at = at.replace(tzinfo=timezone.utc)
    except ValueError:
        return "never"
    if now - at > STALE_AFTER:
        return "stale"
    if not row.get("ready"):
        return "not_ready"
    return "warnings" if int(row.get("warning_count") or 0) > 0 else "ready"


def summary_for_list(row: Optional[dict], latest_build: Optional[int] = None, now: Optional[datetime] = None) -> dict:
    """Compact readiness for the drivers list column."""
    if not row:
        return {"state": "never"}
    b = row.get("app_build")
    return {
        "state": state(row, now),
        "checked_at": row.get("checked_at"),
        "ready": bool(row.get("ready")),
        "blocking_count": int(row.get("blocking_count") or 0),
        "warning_count": int(row.get("warning_count") or 0),
        "app_version": row.get("app_version"),
        "app_build": b,
        "outdated": bool(latest_build and b is not None and int(b) < int(latest_build)),
        "phone_model": row.get("phone_model"),
    }
