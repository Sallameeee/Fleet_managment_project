"""Driver-app releases (in-app updates) and phone readiness reports.

PLATFORM (super admin, `manage_app_releases`; `view_all` bypasses):
  POST   /admin/app-releases/upload-urls     signed upload URLs, one per <= 40 MB part
  POST   /admin/app-releases/inspect         the backend reads the uploaded APK itself
  POST   /admin/app-releases                 create (draft or published) from an inspection
  GET    /admin/app-releases                 releases + who runs which version
  PATCH  /admin/app-releases/{id}            notes / mandatory / min build / publish-unpublish
  DELETE /admin/app-releases/{id}            row + its stored parts
  DELETE /admin/app-releases/uploads/{uid}   cancel an unfinished upload

APP (any signed-in app user):
  GET  /app/update?build=N                   newest published release above N (or null)
  POST /app/update-events                    offered / downloaded / installed / failed …

DRIVER / MANAGER (org-scoped; both modules, same rule):
  POST /drivers/me/readiness                 the driver app's latest readiness check
  GET  /drivers/{driver_id}/readiness        the full check, for the driver profile

Releases are platform-level: org users never see or change them. The APK lives
in the PRIVATE bucket `app-releases`; the app only ever gets short-lived signed
URLs. Everything here is new (migration 051) and degrades to "no update / no
readiness" when 051 is not applied yet.
"""

from __future__ import annotations

import hashlib
import logging
import os
import re
import tempfile
import uuid
from datetime import datetime, timezone
from typing import List, Literal, Optional

from fastapi import APIRouter, Depends, HTTPException, Query, status
from pydantic import BaseModel, Field

import apk_inspect
import demo_runner
import readiness_logic
import releases_logic as rl
from auth import get_current_user, require_permission, require_role, require_super_permission
from database import supabase

log = logging.getLogger("app_updates")
router = APIRouter(tags=["app-updates"])

_admin = require_super_permission("manage_app_releases")
_HEX32 = re.compile(r"^[0-9a-f]{32}$")
_UUID = re.compile(r"^[0-9a-f]{8}-[0-9a-f]{4}-[0-9a-f]{4}-[0-9a-f]{4}-[0-9a-f]{12}$")
DOWNLOAD_URL_TTL_S = 2 * 3600


def _missing(exc: Exception) -> bool:
    s = str(exc)
    return "PGRST205" in s or "42P01" in s or "does not exist" in s or "Could not find the table" in s


def _bucket():
    return supabase.storage.from_(rl.BUCKET)


def _now() -> datetime:
    return datetime.now(timezone.utc)


# ── platform: upload + inspect + create ─────────────────────────────────────

class UploadUrlsIn(BaseModel):
    size: int = Field(..., gt=0, le=rl.MAX_APK_BYTES)
    filename: Optional[str] = Field(None, max_length=200)


@router.post("/admin/app-releases/upload-urls")
def upload_urls(body: UploadUrlsIn, _a: dict = Depends(_admin)):
    """One signed upload URL per part. The browser PUTs each slice of the APK
    straight to Storage (no 120 MB request through this server)."""
    if body.filename and not body.filename.lower().endswith(".apk"):
        raise HTTPException(status_code=422, detail="Choose an .apk file.")
    upload_id = uuid.uuid4().hex
    parts = []
    try:
        for i, (start, end) in enumerate(rl.part_ranges(body.size)):
            path = rl.upload_part_path(upload_id, i)
            s = _bucket().create_signed_upload_url(path)
            parts.append({"index": i, "path": path, "url": s["signed_url"], "start": start, "end": end})
    except Exception as exc:  # noqa: BLE001
        log.warning("signed upload url failed: %s", exc)
        raise HTTPException(status_code=503, detail="Storage is not ready for app releases (bucket app-releases). Try again later.")
    return {"upload_id": upload_id, "part_size": rl.PART_SIZE, "parts": parts}


class InspectIn(BaseModel):
    upload_id: str
    part_count: int = Field(..., ge=1, le=16)


def _latest_published() -> Optional[dict]:
    try:
        rows = (supabase.table("app_releases").select("*").eq("status", "published").eq("platform", "android")
                .order("build_number", desc=True).limit(1).execute().data)
    except Exception as exc:  # noqa: BLE001
        if _missing(exc):
            return None
        raise
    return rows[0] if rows else None


@router.post("/admin/app-releases/inspect")
def inspect_upload(body: InspectIn, _a: dict = Depends(_admin)):
    """Download the uploaded parts, join them, and read the APK: SHA-256, size,
    package, version name/code, min SDK, signer. Returns a signed inspection
    token that `create` requires (so these facts cannot be edited client-side)."""
    if not _HEX32.match(body.upload_id):
        raise HTTPException(status_code=422, detail="Unknown upload.")
    parts = []
    fd, tmp = tempfile.mkstemp(suffix=".apk")
    try:
        with os.fdopen(fd, "wb") as out:
            for i in range(body.part_count):
                path = rl.upload_part_path(body.upload_id, i)
                try:
                    data = _bucket().download(path)
                except Exception:  # noqa: BLE001
                    raise HTTPException(status_code=400, detail=f"Part {i + 1} of {body.part_count} is missing — upload the file again.")
                out.write(data)
                parts.append({"index": i, "size": len(data), "sha256": hashlib.sha256(data).hexdigest()})
        try:
            facts = apk_inspect.inspect_apk(tmp)
        except apk_inspect.ApkError as exc:
            raise HTTPException(status_code=422, detail=str(exc))
    finally:
        try:
            os.remove(tmp)
        except OSError:
            pass
    prev = _latest_published()
    build = int(facts.get("version_code") or 0)
    exists = False
    try:
        exists = bool(supabase.table("app_releases").select("id").eq("platform", "android").eq("build_number", build).limit(1).execute().data)
    except Exception as exc:  # noqa: BLE001
        if not _missing(exc):
            raise
    inspection = {**facts, "upload_id": body.upload_id, "parts": parts}
    return {
        **facts,
        "parts": parts,
        "package_ok": facts.get("package_name") == rl.PACKAGE_NAME,
        "expected_package": rl.PACKAGE_NAME,
        "build_exists": exists,
        "previous": None if not prev else {"version": prev["version"], "build_number": prev["build_number"], "signer_sha256": prev.get("signer_sha256")},
        "signer_status": apk_inspect.signer_status(facts.get("signer_sha256"), (prev or {}).get("signer_sha256")),
        "newer_than_previous": (prev is None) or build > int(prev["build_number"]),
        "inspection_token": rl.sign_inspection(inspection),
    }


class ReleaseIn(BaseModel):
    inspection_token: str
    notes_ar: str = Field("", max_length=2000)
    notes_en: str = Field("", max_length=2000)
    mandatory: bool = False
    min_supported_build: int = Field(0, ge=0)
    publish: bool = True
    confirm_signer_change: bool = False


def _remove_parts(paths: list[str]) -> None:
    if not paths:
        return
    try:
        _bucket().remove(paths)
    except Exception as exc:  # noqa: BLE001
        log.warning("could not remove %d storage parts: %s", len(paths), exc)


@router.post("/admin/app-releases", status_code=status.HTTP_201_CREATED)
def create_release(body: ReleaseIn, admin: dict = Depends(_admin)):
    try:
        f = rl.read_inspection(body.inspection_token)
    except ValueError:
        raise HTTPException(status_code=400, detail="This upload check has expired. Upload the APK again.")
    if f.get("package_name") != rl.PACKAGE_NAME:
        raise HTTPException(status_code=422, detail=f"This APK is not the driver app ({f.get('package_name')}).")
    build = int(f.get("version_code") or 0)
    if build <= 0 or not f.get("version_name"):
        raise HTTPException(status_code=422, detail="This APK has no version.")
    if body.min_supported_build > build:
        raise HTTPException(status_code=422, detail="The minimum supported build cannot be newer than this release.")
    prev = _latest_published()
    if apk_inspect.signer_status(f.get("signer_sha256"), (prev or {}).get("signer_sha256")) == "different" and not body.confirm_signer_change:
        raise HTTPException(status_code=409, detail="This APK is signed with a DIFFERENT key than the current release. Phones will refuse it as an update.")
    try:
        if supabase.table("app_releases").select("id").eq("platform", "android").eq("build_number", build).limit(1).execute().data:
            raise HTTPException(status_code=409, detail=f"Build {build} already exists. Raise the build number and upload again.")
    except HTTPException:
        raise
    except Exception as exc:  # noqa: BLE001
        if _missing(exc):
            raise HTTPException(status_code=503, detail="App releases are not set up on the server yet (migration 051).")
        raise
    parts_out = []
    moved: list[str] = []
    try:
        for p in f["parts"]:
            src = rl.upload_part_path(f["upload_id"], int(p["index"]))
            dst = rl.release_part_path(build, int(p["index"]))
            _bucket().move(src, dst)
            moved.append(dst)
            parts_out.append({"index": int(p["index"]), "path": dst, "size": int(p["size"]), "sha256": p["sha256"]})
    except Exception as exc:  # noqa: BLE001
        log.warning("moving parts failed: %s", exc)
        _remove_parts(moved)
        raise HTTPException(status_code=503, detail="Could not store the APK. Upload it again.")
    now = _now().isoformat()
    row = {
        "platform": "android",
        "package_name": f["package_name"],
        "version": f["version_name"],
        "build_number": build,
        "min_supported_build": body.min_supported_build,
        "mandatory": body.mandatory,
        "notes_ar": body.notes_ar.strip(),
        "notes_en": body.notes_en.strip(),
        "apk_path": f"releases/{build}/",
        "parts": parts_out,
        "sha256": f["sha256"],
        "size_bytes": int(f["size_bytes"]),
        "signer_sha256": f.get("signer_sha256"),
        "status": "published" if body.publish else "draft",
        "published_at": now if body.publish else None,
        "created_by": admin.get("id"),
    }
    try:
        created = supabase.table("app_releases").insert(row).execute().data
    except Exception as exc:  # noqa: BLE001
        _remove_parts(moved)
        raise HTTPException(status_code=409 if "duplicate" in str(exc).lower() else 503, detail="Could not save the release.")
    return created[0] if created else row


@router.delete("/admin/app-releases/uploads/{upload_id}")
def cancel_upload(upload_id: str, part_count: int = Query(1, ge=1, le=16), _a: dict = Depends(_admin)):
    if not _HEX32.match(upload_id):
        raise HTTPException(status_code=422, detail="Unknown upload.")
    _remove_parts([rl.upload_part_path(upload_id, i) for i in range(part_count)])
    return {"removed": part_count}


class ReleasePatch(BaseModel):
    notes_ar: Optional[str] = Field(None, max_length=2000)
    notes_en: Optional[str] = Field(None, max_length=2000)
    mandatory: Optional[bool] = None
    min_supported_build: Optional[int] = Field(None, ge=0)
    status: Optional[Literal["draft", "published"]] = None


def _get_release(release_id: str) -> dict:
    if not _UUID.match(release_id or ""):
        raise HTTPException(status_code=404, detail="No such release.")
    try:
        rows = supabase.table("app_releases").select("*").eq("id", release_id).limit(1).execute().data
    except Exception as exc:  # noqa: BLE001
        if _missing(exc):
            raise HTTPException(status_code=404, detail="No such release.")
        raise
    if not rows:
        raise HTTPException(status_code=404, detail="No such release.")
    return rows[0]


@router.patch("/admin/app-releases/{release_id}")
def update_release(release_id: str, body: ReleasePatch, _a: dict = Depends(_admin)):
    r = _get_release(release_id)
    patch = {k: v for k, v in body.model_dump().items() if v is not None}
    if "min_supported_build" in patch and patch["min_supported_build"] > int(r["build_number"]):
        raise HTTPException(status_code=422, detail="The minimum supported build cannot be newer than this release.")
    for k in ("notes_ar", "notes_en"):
        if k in patch:
            patch[k] = patch[k].strip()
    if patch.get("status") == "published" and r["status"] != "published":
        patch["published_at"] = _now().isoformat()
    if not patch:
        return r
    out = supabase.table("app_releases").update(patch).eq("id", release_id).execute().data
    return out[0] if out else {**r, **patch}


@router.delete("/admin/app-releases/{release_id}")
def delete_release(release_id: str, _a: dict = Depends(_admin)):
    r = _get_release(release_id)
    _remove_parts([p["path"] for p in (r.get("parts") or []) if p.get("path")])
    supabase.table("app_releases").delete().eq("id", release_id).execute()
    return {"deleted": release_id, "build_number": r["build_number"]}


@router.get("/admin/app-releases")
def list_releases(_a: dict = Depends(_admin)):
    """Every release (newest first) with update outcomes, plus which driver runs
    which version (latest readiness report per driver), across all orgs."""
    try:
        releases = supabase.table("app_releases").select("*").order("build_number", desc=True).execute().data
    except Exception as exc:  # noqa: BLE001
        if _missing(exc):
            return {"available": False, "releases": [], "adoption": [], "drivers": [], "package_name": rl.PACKAGE_NAME}
        raise
    try:
        ready = supabase.table("device_readiness").select(
            "driver_id, org_id, checked_at, app_version, app_build, phone_model, manufacturer, android_version, ready"
        ).execute().data
        ready = [d for d in ready if d.get("org_id") not in demo_runner.org_ids()]  # virtual phones are not installs
    except Exception:  # noqa: BLE001
        ready = []
    events: list = []
    try:
        events = supabase.table("app_update_events").select("release_id, event, reason, occurred_at").order(
            "occurred_at", desc=True).limit(2000).execute().data
    except Exception:  # noqa: BLE001
        events = []
    by_rel: dict = {}
    for e in events:
        rid = e.get("release_id")
        if not rid:
            continue
        s = by_rel.setdefault(rid, {"offered": 0, "downloaded": 0, "installed": 0, "failed": 0, "last_failure": None})
        ev = e["event"]
        if ev in ("verify_failed", "failed"):
            s["failed"] += 1
            if not s["last_failure"]:
                s["last_failure"] = e.get("reason")
        elif ev in s:
            s[ev] += 1
    on_build: dict = {}
    for d in ready:
        if d.get("app_build") is not None:
            on_build[int(d["app_build"])] = on_build.get(int(d["app_build"]), 0) + 1
    names: dict = {}
    orgs: dict = {}
    ids = list({d["driver_id"] for d in ready})
    if ids:
        for p in supabase.table("profiles").select("id, name, username").in_("id", ids).execute().data:
            names[p["id"]] = p
        oids = list({d["org_id"] for d in ready if d.get("org_id")})
        for o in supabase.table("organizations").select("id, name, module").in_("id", oids).execute().data:
            orgs[o["id"]] = o
    latest = next((int(r["build_number"]) for r in releases if r["status"] == "published"), None)
    drivers = sorted(
        [{
            "driver_id": d["driver_id"],
            "name": (names.get(d["driver_id"]) or {}).get("name"),
            "username": (names.get(d["driver_id"]) or {}).get("username"),
            "org_name": (orgs.get(d.get("org_id")) or {}).get("name"),
            "module": (orgs.get(d.get("org_id")) or {}).get("module"),
            "app_version": d.get("app_version"),
            "app_build": d.get("app_build"),
            "phone_model": d.get("phone_model"),
            "manufacturer": d.get("manufacturer"),
            "android_version": d.get("android_version"),
            "checked_at": d.get("checked_at"),
            "up_to_date": latest is None or (d.get("app_build") is not None and int(d["app_build"]) >= latest),
        } for d in ready],
        key=lambda x: (x["up_to_date"], x["org_name"] or "", x["name"] or ""),
    )
    out = []
    for r in releases:
        out.append({**{k: v for k, v in r.items() if k != "parts"}, "part_count": len(r.get("parts") or []),
                    "drivers_on_build": on_build.get(int(r["build_number"]), 0), "outcomes": by_rel.get(r["id"])})
    return {"available": True, "releases": out, "adoption": rl.adoption(ready), "drivers": drivers,
            "latest_build": latest, "package_name": rl.PACKAGE_NAME}


# ── app: update check + outcomes ────────────────────────────────────────────

@router.get("/app/update")
def app_update(build: int = Query(..., ge=0, le=10_000_000), platform: str = Query("android"),
               current_user: dict = Depends(get_current_user)):
    """Newest published release above `build`, with short-lived download URLs
    for its parts (in order). `mandatory` is computed for THIS phone."""
    try:
        rows = supabase.table("app_releases").select("*").eq("status", "published").eq("platform", platform).execute().data
    except Exception as exc:  # noqa: BLE001
        if _missing(exc):
            return {"current_build": build, "update": None}
        raise
    u = rl.pick_update(build, rows, platform)
    if not u:
        return {"current_build": build, "update": None}
    parts = sorted(u.get("parts") or [], key=lambda p: int(p["index"]))
    urls: dict = {}
    try:
        signed = _bucket().create_signed_urls([p["path"] for p in parts], DOWNLOAD_URL_TTL_S)
        for s in signed:
            urls[s.get("path")] = s.get("signedURL") or s.get("signedUrl")
    except Exception as exc:  # noqa: BLE001
        log.warning("signed download urls failed: %s", exc)
    if len(urls) < len(parts) or not all(urls.get(p["path"]) for p in parts):
        try:
            for p in parts:
                if not urls.get(p["path"]):
                    s = _bucket().create_signed_url(p["path"], DOWNLOAD_URL_TTL_S)
                    urls[p["path"]] = s.get("signedURL") or s.get("signedUrl")
        except Exception:  # noqa: BLE001
            return {"current_build": build, "update": None, "error": "download_unavailable"}
    return {
        "current_build": build,
        "update": {
            "id": u["id"],
            "version": u["version"],
            "build_number": u["build_number"],
            "mandatory": u["mandatory_for_device"],
            "mandatory_reason": u["mandatory_reason"],
            "notes_ar": u.get("notes_ar") or "",
            "notes_en": u.get("notes_en") or "",
            "size_bytes": u["size_bytes"],
            "sha256": u["sha256"],
            "published_at": u.get("published_at"),
            "parts": [{"index": int(p["index"]), "size": int(p["size"]), "sha256": p["sha256"], "url": urls[p["path"]]} for p in parts],
        },
    }


UpdateEvent = Literal["offered", "later", "download_started", "downloaded", "verify_failed", "install_started", "installed", "failed"]


class UpdateEventIn(BaseModel):
    event: UpdateEvent
    release_id: Optional[str] = None
    from_build: Optional[int] = Field(None, ge=0)
    to_build: Optional[int] = Field(None, ge=0)
    reason: Optional[str] = Field(None, max_length=300)
    at: Optional[datetime] = None


class UpdateEventsIn(BaseModel):
    events: List[UpdateEventIn] = Field(..., min_length=1, max_length=50)


@router.post("/app/update-events")
def post_update_events(body: UpdateEventsIn, current_user: dict = Depends(get_current_user)):
    now = _now()
    rows = []
    for e in body.events:
        at = e.at or now
        if at.tzinfo is None:
            at = at.replace(tzinfo=timezone.utc)
        rows.append({
            "user_id": current_user["id"],
            "org_id": current_user.get("org_id"),
            "release_id": e.release_id if e.release_id and _UUID.match(e.release_id) else None,
            "from_build": e.from_build,
            "to_build": e.to_build,
            "event": e.event,
            "reason": (e.reason or None),
            "occurred_at": min(at, now).isoformat(),
        })
    try:
        supabase.table("app_update_events").insert(rows).execute()
    except Exception as exc:  # noqa: BLE001
        if _missing(exc):
            return {"stored": 0}
        if "foreign key" in str(exc).lower():
            for r in rows:
                r["release_id"] = None
            supabase.table("app_update_events").insert(rows).execute()
        else:
            raise HTTPException(status_code=503, detail="Could not store update events; retry later.")
    return {"stored": len(rows)}


# ── driver readiness ────────────────────────────────────────────────────────

class ReadinessItemIn(BaseModel):
    key: str = Field(..., max_length=32)
    status: str = Field(..., max_length=16)
    blocking: bool = False
    detail: Optional[str] = Field(None, max_length=200)


class ReadinessIn(BaseModel):
    items: List[ReadinessItemIn] = Field(..., min_length=1, max_length=24)
    context: Literal["pre_trip", "menu", "trip", "launch"] = "menu"
    trip_id: Optional[str] = None
    checked_at: Optional[datetime] = None
    manufacturer: Optional[str] = Field(None, max_length=64)
    phone_model: Optional[str] = Field(None, max_length=96)
    android_version: Optional[str] = Field(None, max_length=32)
    sdk_int: Optional[int] = Field(None, ge=0, le=1000)
    app_version: Optional[str] = Field(None, max_length=32)
    app_build: Optional[int] = Field(None, ge=0)


@router.post("/drivers/me/readiness")
def post_my_readiness(body: ReadinessIn, current_user: dict = Depends(require_role("driver"))):
    """Store the driver's latest phone readiness check (one row per driver)."""
    items = readiness_logic.clean_items([i.model_dump() for i in body.items])
    if not items:
        raise HTTPException(status_code=422, detail="No readable readiness items.")
    s = readiness_logic.summarize(items)
    now = _now()
    at = body.checked_at or now
    if at.tzinfo is None:
        at = at.replace(tzinfo=timezone.utc)
    trip_id = None
    if body.trip_id and _UUID.match(body.trip_id):
        try:
            t = supabase.table("trips").select("id").eq("id", body.trip_id).eq("driver_id", current_user["id"]).limit(1).execute().data
            trip_id = body.trip_id if t else None
        except Exception:  # noqa: BLE001
            trip_id = None
    row = {
        "driver_id": current_user["id"],
        "org_id": current_user["org_id"],
        "checked_at": min(at, now).isoformat(),
        "items": items,
        "context": body.context,
        "trip_id": trip_id,
        "manufacturer": body.manufacturer,
        "phone_model": body.phone_model,
        "android_version": body.android_version,
        "sdk_int": body.sdk_int,
        "app_version": body.app_version,
        "app_build": body.app_build,
        "updated_at": now.isoformat(),
        **s,
    }
    try:
        supabase.table("device_readiness").upsert(row, on_conflict="driver_id").execute()
    except Exception as exc:  # noqa: BLE001
        if _missing(exc):
            return {"stored": False, **s}
        raise HTTPException(status_code=503, detail="Could not store the readiness check; retry later.")
    return {"stored": True, **s}


def readiness_rows(org_id: str) -> dict:
    """driver_id -> device_readiness row for one org ({} before 051)."""
    try:
        rows = supabase.table("device_readiness").select(
            "driver_id, checked_at, ready, blocking_count, warning_count, app_version, app_build, phone_model, manufacturer, android_version"
        ).eq("org_id", org_id).execute().data
    except Exception:  # noqa: BLE001
        return {}
    return {r["driver_id"]: r for r in rows}


def latest_release_build() -> Optional[dict]:
    try:
        r = _latest_published()
    except Exception:  # noqa: BLE001
        return None
    return None if not r else {"build_number": int(r["build_number"]), "version": r["version"]}


@router.get("/drivers/{driver_id}/readiness")
def driver_readiness(driver_id: str, current_user: dict = Depends(require_permission("manage_drivers"))):
    org_id = current_user["org_id"]
    if not _UUID.match(driver_id or ""):
        raise HTTPException(status_code=404, detail="No such driver in your organization.")
    d = supabase.table("profiles").select("id, name, role").eq("id", driver_id).eq("org_id", org_id).limit(1).execute().data
    if not d or d[0].get("role") != "driver":
        raise HTTPException(status_code=404, detail="No such driver in your organization.")
    try:
        rows = supabase.table("device_readiness").select("*").eq("driver_id", driver_id).eq("org_id", org_id).limit(1).execute().data
    except Exception:  # noqa: BLE001
        rows = []
    latest = latest_release_build()
    row = rows[0] if rows else None
    return {
        "driver_id": driver_id,
        "readiness": row,
        "summary": readiness_logic.summary_for_list(row, latest and latest["build_number"]),
        "latest_release": latest,
    }
