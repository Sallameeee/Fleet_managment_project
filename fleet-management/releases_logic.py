"""In-app update rules (pure; unit-tested in tests/test_releases.py).

  pick_update(current_build, releases)  which published release this phone should
                                         get, and whether it is MANDATORY for it.
  part_count(size) / part_ranges(size)  how an APK is split into storage parts.
  sign_inspection / read_inspection     the backend's own inspection of an upload,
                                         carried to "create release" as a signed
                                         token so the client cannot change it.

Mandatory rule: an update is mandatory for a phone when ANY published release
newer than the phone's build is marked mandatory (skipping a mandatory release
never makes it optional), or when the phone's build is below the newest
release's min_supported_build. Mandatory only blocks STARTING a new trip; a
trip already running is never interrupted (the app enforces that).
"""

from __future__ import annotations

import os
import time
from typing import Iterable, Optional

import jwt

PART_SIZE = 40 * 1024 * 1024  # <= the project's 50 MB per-object Storage limit
BUCKET = "app-releases"
PACKAGE_NAME = os.getenv("APP_PACKAGE_NAME", "com.fleet.fleet_driver_app")
MAX_APK_BYTES = 400 * 1024 * 1024

_SECRET = os.getenv("IMPERSONATION_SECRET") or os.getenv("SUPABASE_SERVICE_KEY") or "dev-only"
_INSPECT_TTL = 6 * 3600


def published(releases: Iterable[dict], platform: str = "android") -> list[dict]:
    rs = [r for r in releases if r.get("status") == "published" and (r.get("platform") or "android") == platform]
    return sorted(rs, key=lambda r: int(r["build_number"]), reverse=True)


def pick_update(current_build: Optional[int], releases: Iterable[dict], platform: str = "android") -> Optional[dict]:
    """The newest published release above `current_build` (None = up to date),
    with `mandatory` computed for THIS phone."""
    rs = published(releases, platform)
    if not rs:
        return None
    cur = int(current_build or 0)
    newest = rs[0]
    if int(newest["build_number"]) <= cur:
        return None
    newer = [r for r in rs if int(r["build_number"]) > cur]
    mandatory = any(bool(r.get("mandatory")) for r in newer) or cur < int(newest.get("min_supported_build") or 0)
    why = None
    if mandatory:
        why = "below_min_supported" if cur < int(newest.get("min_supported_build") or 0) else "mandatory_release"
    return {**newest, "mandatory_for_device": mandatory, "mandatory_reason": why, "skipped_releases": len(newer) - 1}


def part_count(size: int, part_size: Optional[int] = None) -> int:
    part_size = part_size or PART_SIZE
    if size <= 0:
        raise ValueError("size must be positive")
    return (size + part_size - 1) // part_size


def part_ranges(size: int, part_size: Optional[int] = None) -> list[tuple[int, int]]:
    """[(start, end_exclusive), ...] for every part, in order."""
    part_size = part_size or PART_SIZE
    return [(i * part_size, min(size, (i + 1) * part_size)) for i in range(part_count(size, part_size))]


def upload_part_path(upload_id: str, i: int) -> str:
    return f"uploads/{upload_id}/part-{i:03d}"


def release_part_path(build: int, i: int) -> str:
    return f"releases/{build}/part-{i:03d}"


def sign_inspection(facts: dict) -> str:
    now = int(time.time())
    return jwt.encode({"purpose": "apk_inspection", "facts": facts, "iat": now, "exp": now + _INSPECT_TTL}, _SECRET, algorithm="HS256")


def read_inspection(token: str) -> dict:
    """The facts, or ValueError (expired / tampered / not an inspection token)."""
    try:
        p = jwt.decode(token, _SECRET, algorithms=["HS256"])
    except Exception as exc:  # noqa: BLE001
        raise ValueError(f"inspection token invalid: {exc}")
    if p.get("purpose") != "apk_inspection" or not isinstance(p.get("facts"), dict):
        raise ValueError("inspection token invalid: wrong purpose")
    return p["facts"]


def adoption(rows: Iterable[dict]) -> list[dict]:
    """Drivers per app build (from device_readiness rows), newest build first."""
    by: dict = {}
    for r in rows:
        b = r.get("app_build")
        key = (int(b) if b is not None else -1, r.get("app_version") or "")
        by.setdefault(key, 0)
        by[key] += 1
    out = [{"app_build": None if k[0] < 0 else k[0], "app_version": k[1] or None, "drivers": n} for k, n in by.items()]
    return sorted(out, key=lambda x: -1 if x["app_build"] is None else x["app_build"], reverse=True)
