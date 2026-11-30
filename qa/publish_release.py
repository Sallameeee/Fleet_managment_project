"""Publish a driver-app APK through the SAME API as the dashboard's App releases
page: signed part uploads (<= 40 MB each) -> server-side inspection (SHA-256,
package, version, signer) -> create (published, optional).

Acts as the standing qa_ super admin (qa_superadmin_longrun@example.com) with a
short-lived signed test token; the manage_app_releases permission is granted
for the run and put back afterwards (the original permissions are printed and
restored in `finally`).

  python qa/publish_release.py <apk> --notes-ar "..." --notes-en "..." [--dry-run]
"""
import argparse
import hashlib
import os
import sys
import time

import httpx
import jwt

from qa_lib import API, SB_KEY, sb

QA_ADMIN_EMAIL = "qa_superadmin_longrun@example.com"


def main() -> int:
    ap = argparse.ArgumentParser()
    ap.add_argument("apk")
    ap.add_argument("--notes-ar", required=True)
    ap.add_argument("--notes-en", required=True)
    ap.add_argument("--dry-run", action="store_true", help="upload + inspect only, no release")
    a = ap.parse_args()
    data = open(a.apk, "rb").read()
    print(f"apk {len(data)} bytes sha256 {hashlib.sha256(data).hexdigest()}")
    admin = sb("GET", f"super_admins?select=id,email,permissions&email=eq.{QA_ADMIN_EMAIL}")[0]
    original = admin.get("permissions") or {}
    print("qa admin permissions before:", original)
    sb("PATCH", f"super_admins?id=eq.{admin['id']}", {"permissions": {**original, "manage_app_releases": True}})
    now = int(time.time())
    tok = jwt.encode({"sub": admin["id"], "act": "qa-harness", "imp": True, "iat": now, "exp": now + 1800},
                     os.getenv("IMPERSONATION_SECRET") or SB_KEY, algorithm="HS256")
    h = {"Authorization": f"Bearer {tok}"}
    c = httpx.Client(timeout=600)
    try:
        r = c.post(f"{API}/admin/app-releases/upload-urls", headers=h, json={"size": len(data), "filename": os.path.basename(a.apk)})
        r.raise_for_status()
        up = r.json()
        print("upload_id", up["upload_id"])
        for p in up["parts"]:
            chunk = data[p["start"]:p["end"]]
            pr = c.put(p["url"], content=chunk, headers={"Content-Type": "application/octet-stream", "x-upsert": "true"})
            print(f"part {p['index'] + 1}/{len(up['parts'])}: {len(chunk)} bytes -> {pr.status_code}")
            pr.raise_for_status()
        r = c.post(f"{API}/admin/app-releases/inspect", headers=h, json={"upload_id": up["upload_id"], "part_count": len(up["parts"])})
        r.raise_for_status()
        ins = r.json()
        print({k: ins.get(k) for k in ("package_name", "version_name", "version_code", "sha256", "signer_status",
                                       "newer_than_previous", "build_exists", "previous")})
        if not (ins["package_ok"] and ins["newer_than_previous"] and not ins["build_exists"] and ins["signer_status"] in ("match", "same", "first")):
            print("REFUSED: inspection not acceptable")
            c.delete(f"{API}/admin/app-releases/uploads/{up['upload_id']}", headers=h, params={"part_count": len(up["parts"])})
            return 2
        if a.dry_run:
            c.delete(f"{API}/admin/app-releases/uploads/{up['upload_id']}", headers=h, params={"part_count": len(up["parts"])})
            print("dry run: upload removed")
            return 0
        r = c.post(f"{API}/admin/app-releases", headers=h, json={"inspection_token": ins["inspection_token"], "notes_ar": a.notes_ar,
                                                                "notes_en": a.notes_en, "mandatory": False, "publish": True})
        print("create:", r.status_code, {k: r.json().get(k) for k in ("id", "version", "build_number", "status", "mandatory")} if r.status_code == 201 else r.text[:300])
        return 0 if r.status_code == 201 else 1
    finally:
        sb("PATCH", f"super_admins?id=eq.{admin['id']}", {"permissions": original})
        print("qa admin permissions restored:", sb("GET", f"super_admins?select=permissions&id=eq.{admin['id']}")[0]["permissions"])


if __name__ == "__main__":
    sys.exit(main())
