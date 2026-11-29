"""App releases (in-app updates) + phone readiness — through the REAL FastAPI app
(in-memory DB + in-memory Storage, no network, qa_ fixtures only).

  * apk_inspect reads package / version / min SDK / signer from a synthetic APK
    (binary manifest + v2 signing block built here), and the real release APK
    when it exists on this machine
  * update rules: up to date, optional, mandatory, a skipped mandatory release
    stays mandatory, below min_supported_build
  * full flow: upload URLs -> parts -> inspect -> create -> /app/update (signed
    part URLs, mandatory for the phone) -> update events -> unpublish -> delete
  * permissions: only a super admin with manage_app_releases (or view_all);
    org owners / drivers get 403; a different signer needs explicit confirmation
  * readiness: driver posts, manager sees it in /drivers + /drivers/{id}/readiness,
    another org (School vs University) never sees it
"""

import hashlib
import io
import os
import struct
import sys
import unittest
import zipfile

HERE = os.path.dirname(os.path.abspath(__file__))
sys.path.insert(0, os.path.dirname(HERE))
sys.path.insert(0, HERE)
os.environ["LIFECYCLE_SWEEP"] = "0"

import fake_supabase  # noqa: E402

DB = fake_supabase.install()

from fastapi import HTTPException, Request  # noqa: E402
from fastapi.testclient import TestClient  # noqa: E402

import apk_inspect  # noqa: E402
import auth  # noqa: E402
import main  # noqa: E402
import releases_logic as rl  # noqa: E402

PKG = "com.fleet.fleet_driver_app"
ORG_U, ORG_S = "11111111-0000-4000-8000-0000000000a1", "22222222-0000-4000-8000-0000000000b2"
DRV_U, MGR_U, DRV_S, MGR_S = ("aaaaaaaa-0000-4000-8000-0000000000d1", "aaaaaaaa-0000-4000-8000-0000000000e1",
                              "bbbbbbbb-0000-4000-8000-0000000000d2", "bbbbbbbb-0000-4000-8000-0000000000e2")
PROFILES = {
    "drv_u": {"id": DRV_U, "org_id": ORG_U, "role": "driver", "permissions": {}, "is_active": True, "name": "qa_ driver U", "username": "qa_drv_u"},
    "mgr_u": {"id": MGR_U, "org_id": ORG_U, "role": "owner", "permissions": {}, "is_active": True, "name": "qa_ owner U"},
    "drv_s": {"id": DRV_S, "org_id": ORG_S, "role": "driver", "permissions": {}, "is_active": True, "name": "qa_ driver S", "username": "qa_drv_s"},
    "mgr_s": {"id": MGR_S, "org_id": ORG_S, "role": "owner", "permissions": {}, "is_active": True, "name": "qa_ owner S"},
}
SUPERS = {
    "root": {"id": "99999999-0000-4000-8000-000000000001", "name": "qa_ root", "permissions": {"view_all": True}, "is_active": True},
    "rel": {"id": "99999999-0000-4000-8000-000000000002", "name": "qa_ releases", "permissions": {"manage_app_releases": True}, "is_active": True},
    "fin": {"id": "99999999-0000-4000-8000-000000000003", "name": "qa_ finance", "permissions": {"view_finance": True}, "is_active": True},
}


def fake_user(request: Request) -> dict:
    who = request.headers.get("x-test-user", "")
    if who not in PROFILES:
        raise HTTPException(status_code=401 if not who else 403, detail="not an org user")
    return PROFILES[who]


def fake_super(request: Request) -> dict:
    who = request.headers.get("x-test-user", "")
    if who not in SUPERS:
        raise HTTPException(status_code=403, detail="Super admin access required.")
    return SUPERS[who]


CLIENT = TestClient(main.app)


class _Overrides:
    """Install this module's fake auth only while its tests run (the FastAPI app
    and its dependency_overrides are shared with the other test modules)."""

    @classmethod
    def setUpClass(cls):
        cls._saved = dict(main.app.dependency_overrides)
        main.app.dependency_overrides[auth.get_current_user] = fake_user
        main.app.dependency_overrides[auth.require_super_admin] = fake_super

    @classmethod
    def tearDownClass(cls):
        main.app.dependency_overrides.clear()
        main.app.dependency_overrides.update(cls._saved)


def H(who):
    return {"x-test-user": who, "Authorization": f"Bearer {who}"}


# ── in-memory Storage ───────────────────────────────────────────────────────

class FakeBucket:
    def __init__(self, store, name):
        self.store, self.name = store, name

    def create_signed_upload_url(self, path):
        return {"signed_url": f"https://fake.storage/upload/{self.name}/{path}?token=t", "token": "t", "path": path}

    def download(self, path):
        if (self.name, path) not in self.store.objects:
            raise Exception("Object not found")
        return self.store.objects[(self.name, path)]

    def move(self, a, b):
        self.store.objects[(self.name, b)] = self.store.objects.pop((self.name, a))
        return {"message": "ok"}

    def remove(self, paths):
        for p in paths:
            self.store.objects.pop((self.name, p), None)
        return []

    def create_signed_urls(self, paths, ttl):
        return [{"path": p, "signedURL": f"https://fake.storage/sign/{self.name}/{p}?ttl={ttl}"} for p in paths]

    def create_signed_url(self, path, ttl):
        return {"signedURL": f"https://fake.storage/sign/{self.name}/{path}?ttl={ttl}"}


class FakeStorage:
    def __init__(self):
        self.objects = {}

    def from_(self, name):
        return FakeBucket(self, name)


DB.storage = FakeStorage()


# ── a synthetic APK (binary manifest + v2 signing block) ────────────────────

def _u32(n):
    return struct.pack("<I", n)


def _lp(b):
    return _u32(len(b)) + b


def axml(package, version_name, version_code, min_sdk=24):
    strings = ["versionCode", "versionName", "minSdkVersion", "package", "manifest", "uses-sdk", package, version_name,
               "http://schemas.android.com/apk/res/android"]
    sdata = b""
    offs = []
    for s in strings:
        offs.append(len(sdata))
        sdata += struct.pack("<H", len(s)) + s.encode("utf-16-le") + b"\x00\x00"
    while len(sdata) % 4:
        sdata += b"\x00"
    pool_hdr = 28
    pool = struct.pack("<HHIIIIII", 1, pool_hdr, pool_hdr + 4 * len(strings) + len(sdata), len(strings), 0, 0,
                       pool_hdr + 4 * len(strings), 0) + b"".join(_u32(o) for o in offs) + sdata
    resmap = struct.pack("<HHI", 0x180, 8, 8 + 12) + struct.pack("<III", 0x0101021B, 0x0101021C, 0x0101020C)
    ns = 8

    def attr(name_idx, dtype, data, raw=0xFFFFFFFF):
        return struct.pack("<IIIHBBI", ns, name_idx, raw, 8, 0, dtype, data)

    def elem(name_idx, attrs):
        body = struct.pack("<IIHHHHHH", 0xFFFFFFFF, name_idx, 20, 20, len(attrs), 0, 0, 0) + b"".join(attrs)
        return struct.pack("<HHIII", 0x102, 16, 16 + len(body), 1, 0xFFFFFFFF) + body

    manifest = elem(4, [attr(0, 0x10, version_code), attr(1, 0x03, 7, raw=7), struct.pack("<IIIHBBI", 0xFFFFFFFF, 3, 6, 8, 0, 0x03, 6)])
    uses = elem(5, [attr(2, 0x10, min_sdk)])
    body = pool + resmap + manifest + uses
    return struct.pack("<HHI", 3, 8, 8 + len(body)) + body


def build_apk(package=PKG, version_name="1.3.1", version_code=5, cert=b"qa-release-cert-DER", pad=0):
    buf = io.BytesIO()
    with zipfile.ZipFile(buf, "w", zipfile.ZIP_DEFLATED) as z:
        z.writestr("AndroidManifest.xml", axml(package, version_name, version_code))
        z.writestr("classes.dex", b"dex\n035\x00" + os.urandom(64))
        if pad:
            z.writestr("assets/pad.bin", os.urandom(pad), compress_type=zipfile.ZIP_STORED)
    data = buf.getvalue()
    if cert is None:
        return data
    signed_data = _lp(b"") + _lp(_lp(cert))
    signer = _lp(signed_data) + _lp(b"") + _lp(b"pubkey")
    value = _lp(_lp(signer))
    pair = struct.pack("<Q", len(value) + 4) + _u32(0x7109871A) + value
    size = len(pair) + 8 + 16
    block = struct.pack("<Q", size) + pair + struct.pack("<Q", size) + b"APK Sig Block 42"
    eocd = data.rfind(b"PK\x05\x06")
    (cd,) = struct.unpack_from("<I", data, eocd + 16)
    out = bytearray(data[:cd] + block + data[cd:])
    e2 = eocd + len(block)
    struct.pack_into("<I", out, e2 + 16, cd + len(block))
    return bytes(out)


def write_tmp(data):
    import tempfile
    fd, p = tempfile.mkstemp(suffix=".apk")
    with os.fdopen(fd, "wb") as f:
        f.write(data)
    return p


class ApkInspect(unittest.TestCase):
    def test_synthetic_apk(self):
        data = build_apk(version_name="1.3.1", version_code=5)
        p = write_tmp(data)
        try:
            info = apk_inspect.inspect_apk(p)
        finally:
            os.remove(p)
        self.assertEqual(info["package_name"], PKG)
        self.assertEqual(info["version_name"], "1.3.1")
        self.assertEqual(info["version_code"], 5)
        self.assertEqual(info["min_sdk"], 24)
        self.assertEqual(info["sha256"], hashlib.sha256(data).hexdigest())
        self.assertEqual(info["size_bytes"], len(data))
        self.assertEqual(info["signer_sha256"], hashlib.sha256(b"qa-release-cert-DER").hexdigest())
        self.assertEqual(info["signature_scheme"], "v2")

    def test_unsigned_and_not_an_apk(self):
        p = write_tmp(build_apk(cert=None))
        try:
            self.assertIsNone(apk_inspect.inspect_apk(p)["signer_sha256"])
        finally:
            os.remove(p)
        p = write_tmp(b"this is not a zip at all")
        try:
            with self.assertRaises(apk_inspect.ApkError):
                apk_inspect.inspect_apk(p)
        finally:
            os.remove(p)
        buf = io.BytesIO()
        with zipfile.ZipFile(buf, "w") as z:
            z.writestr("readme.txt", "hi")
        p = write_tmp(buf.getvalue())
        try:
            with self.assertRaisesRegex(apk_inspect.ApkError, "AndroidManifest"):
                apk_inspect.inspect_apk(p)
        finally:
            os.remove(p)

    def test_signer_status(self):
        self.assertEqual(apk_inspect.signer_status("ab", None), "first")
        self.assertEqual(apk_inspect.signer_status("ab", "AB"), "match")
        self.assertEqual(apk_inspect.signer_status("ab", "cd"), "different")
        self.assertEqual(apk_inspect.signer_status(None, "cd"), "unsigned")

    def test_real_release_apk_when_present(self):
        real = r"C:\Users\ibrah\RouteMind_DEMO\RouteMind_Fleet_Driver_v1.2.0+3_release.apk"
        if not os.path.exists(real):
            self.skipTest("real APK not on this machine")
        info = apk_inspect.inspect_apk(real)
        self.assertEqual((info["package_name"], info["version_name"], info["version_code"]), (PKG, "1.2.0", 3))
        self.assertEqual(len(info["signer_sha256"]), 64)


def rel(build, mandatory=False, min_build=0, status="published"):
    return {"id": f"r{build}", "platform": "android", "build_number": build, "version": f"1.{build}.0",
            "mandatory": mandatory, "min_supported_build": min_build, "status": status}


class UpdateRules(unittest.TestCase):
    def test_up_to_date_and_drafts(self):
        self.assertIsNone(rl.pick_update(5, [rel(5), rel(4)]))
        self.assertIsNone(rl.pick_update(3, [rel(9, status="draft")]))
        self.assertIsNone(rl.pick_update(3, []))

    def test_optional(self):
        u = rl.pick_update(3, [rel(4), rel(5)])
        self.assertEqual(u["build_number"], 5)
        self.assertFalse(u["mandatory_for_device"])
        self.assertEqual(u["skipped_releases"], 1)

    def test_mandatory_and_skipped_mandatory(self):
        self.assertTrue(rl.pick_update(3, [rel(4, mandatory=True)])["mandatory_for_device"])
        u = rl.pick_update(3, [rel(4, mandatory=True), rel(5)])
        self.assertEqual(u["build_number"], 5)
        self.assertTrue(u["mandatory_for_device"])
        self.assertEqual(u["mandatory_reason"], "mandatory_release")
        # a phone already past the mandatory release: optional again
        self.assertFalse(rl.pick_update(4, [rel(4, mandatory=True), rel(5)])["mandatory_for_device"])

    def test_below_min_supported(self):
        u = rl.pick_update(3, [rel(6, min_build=4)])
        self.assertTrue(u["mandatory_for_device"])
        self.assertEqual(u["mandatory_reason"], "below_min_supported")
        self.assertFalse(rl.pick_update(4, [rel(6, min_build=4)])["mandatory_for_device"])

    def test_parts(self):
        self.assertEqual(rl.part_count(1), 1)
        self.assertEqual(rl.part_count(rl.PART_SIZE), 1)
        self.assertEqual(rl.part_count(rl.PART_SIZE + 1), 2)
        r = rl.part_ranges(124_693_760)
        self.assertEqual(len(r), 3)
        self.assertEqual(r[-1][1], 124_693_760)
        self.assertTrue(all(b - a <= rl.PART_SIZE for a, b in r))
        self.assertTrue(all(r[i][1] == r[i + 1][0] for i in range(len(r) - 1)))

    def test_inspection_token_tamper(self):
        tok = rl.sign_inspection({"version_code": 5})
        self.assertEqual(rl.read_inspection(tok)["version_code"], 5)
        with self.assertRaises(ValueError):
            rl.read_inspection(tok[:-3] + ("aaa" if not tok.endswith("aaa") else "bbb"))


def seed():
    DB.reset()
    DB.storage = FakeStorage()
    DB.tables["organizations"] = [
        {"id": ORG_U, "name": "qa_ Releases University", "module": "university"},
        {"id": ORG_S, "name": "qa_ Releases School", "module": "school"},
    ]
    DB.tables["profiles"] = [dict(p) for p in PROFILES.values()]
    DB.tables["trips"] = []
    DB.tables["vehicles"] = []
    DB.tables["app_releases"] = []
    DB.tables["device_readiness"] = []
    DB.tables["app_update_events"] = []


def upload(who, data, part_size=None):
    """Dashboard side: get URLs, PUT each slice (straight into fake Storage)."""
    old = rl.PART_SIZE
    if part_size:
        rl.PART_SIZE = part_size
    try:
        r = CLIENT.post("/admin/app-releases/upload-urls", json={"size": len(data), "filename": "driver.apk"}, headers=H(who))
    finally:
        rl.PART_SIZE = old
    if r.status_code != 200:
        return r, None
    j = r.json()
    for p in j["parts"]:
        DB.storage.objects[("app-releases", p["path"])] = data[p["start"]:p["end"]]
    return r, j


def publish(who, data, part_size=None, **kw):
    _, up = upload(who, data, part_size)
    ins = CLIENT.post("/admin/app-releases/inspect", json={"upload_id": up["upload_id"], "part_count": len(up["parts"])}, headers=H(who))
    assert ins.status_code == 200, ins.text
    body = {"inspection_token": ins.json()["inspection_token"], "notes_ar": "حاجات جديدة", "notes_en": "New things", **kw}
    return ins, CLIENT.post("/admin/app-releases", json=body, headers=H(who))


class ReleasesApi(_Overrides, unittest.TestCase):
    def setUp(self):
        seed()

    def test_only_release_admins(self):
        apk = build_apk()
        for who in ("mgr_u", "drv_u", "fin"):
            r = CLIENT.post("/admin/app-releases/upload-urls", json={"size": len(apk)}, headers=H(who))
            self.assertEqual(r.status_code, 403, who)
            self.assertEqual(CLIENT.get("/admin/app-releases", headers=H(who)).status_code, 403, who)
        self.assertEqual(CLIENT.get("/admin/app-releases", headers=H("rel")).status_code, 200)
        self.assertEqual(CLIENT.get("/admin/app-releases", headers=H("root")).status_code, 200)

    def test_full_flow_split_parts(self):
        apk = build_apk(version_name="1.3.1", version_code=5, pad=300_000)
        ins, r = publish("rel", apk, part_size=128 * 1024, mandatory=False)
        self.assertEqual(r.status_code, 201, r.text)
        i = ins.json()
        self.assertTrue(i["package_ok"])
        self.assertEqual((i["version_name"], i["version_code"]), ("1.3.1", 5))
        self.assertEqual(i["signer_status"], "first")
        self.assertGreater(len(i["parts"]), 1)
        row = r.json()
        self.assertEqual(row["status"], "published")
        self.assertEqual(row["sha256"], hashlib.sha256(apk).hexdigest())
        self.assertEqual(row["size_bytes"], len(apk))
        # parts moved to releases/<build>/ and the upload area is empty
        keys = [k for k in DB.storage.objects if k[0] == "app-releases"]
        self.assertTrue(all(k[1].startswith("releases/5/") for k in keys))
        self.assertEqual(b"".join(DB.storage.objects[("app-releases", p["path"])] for p in row["parts"]), apk)

        # the app on build 3 gets it, optional
        u = CLIENT.get("/app/update", params={"build": 3}, headers=H("drv_u")).json()["update"]
        self.assertEqual((u["version"], u["build_number"], u["mandatory"]), ("1.3.1", 5, False))
        self.assertEqual([p["index"] for p in u["parts"]], list(range(len(row["parts"]))))
        self.assertTrue(all(p["url"].startswith("https://fake.storage/sign/") for p in u["parts"]))
        self.assertEqual(sum(p["size"] for p in u["parts"]), len(apk))
        # parents/students use the same app: they get it too
        self.assertIsNotNone(CLIENT.get("/app/update", params={"build": 3}, headers=H("mgr_s")).json()["update"])
        # up to date
        self.assertIsNone(CLIENT.get("/app/update", params={"build": 5}, headers=H("drv_u")).json()["update"])

        # mandatory toggle -> mandatory for build 3
        rid = row["id"]
        self.assertEqual(CLIENT.patch(f"/admin/app-releases/{rid}", json={"mandatory": True}, headers=H("rel")).status_code, 200)
        self.assertTrue(CLIENT.get("/app/update", params={"build": 3}, headers=H("drv_u")).json()["update"]["mandatory"])

        # update events from the app
        ev = [{"event": "offered", "release_id": rid, "from_build": 3, "to_build": 5},
              {"event": "verify_failed", "release_id": rid, "from_build": 3, "to_build": 5, "reason": "sha256 mismatch"},
              {"event": "installed", "release_id": rid, "from_build": 3, "to_build": 5}]
        self.assertEqual(CLIENT.post("/app/update-events", json={"events": ev}, headers=H("drv_u")).json()["stored"], 3)
        listed = CLIENT.get("/admin/app-releases", headers=H("rel")).json()
        o = listed["releases"][0]["outcomes"]
        self.assertEqual((o["offered"], o["installed"], o["failed"], o["last_failure"]), (1, 1, 1, "sha256 mismatch"))

        # unpublish -> nobody is offered it
        CLIENT.patch(f"/admin/app-releases/{rid}", json={"status": "draft"}, headers=H("rel"))
        self.assertIsNone(CLIENT.get("/app/update", params={"build": 3}, headers=H("drv_u")).json()["update"])

        # delete -> row + stored parts gone
        self.assertEqual(CLIENT.delete(f"/admin/app-releases/{rid}", headers=H("rel")).status_code, 200)
        self.assertEqual(DB.tables["app_releases"], [])
        self.assertEqual([k for k in DB.storage.objects if k[0] == "app-releases"], [])

    def test_rejects_wrong_package_duplicate_build_and_signer_change(self):
        ins, r = publish("rel", build_apk(package="com.other.app", version_code=5))
        self.assertFalse(ins.json()["package_ok"])
        self.assertEqual(r.status_code, 422)
        _, r = publish("rel", build_apk(version_code=5))
        self.assertEqual(r.status_code, 201, r.text)
        ins, r = publish("rel", build_apk(version_code=5))
        self.assertTrue(ins.json()["build_exists"])
        self.assertEqual(r.status_code, 409)
        # a different key: refused unless confirmed
        ins, r = publish("rel", build_apk(version_code=6, cert=b"some-other-key"))
        self.assertEqual(ins.json()["signer_status"], "different")
        self.assertEqual(r.status_code, 409)
        self.assertIn("DIFFERENT key", r.json()["detail"])
        _, r = publish("rel", build_apk(version_code=7, cert=b"some-other-key"), confirm_signer_change=True)
        self.assertEqual(r.status_code, 201)
        # min supported build newer than the release
        _, r = publish("rel", build_apk(version_code=8), min_supported_build=9)
        self.assertEqual(r.status_code, 422)

    def test_tampered_token_and_missing_part(self):
        r = CLIENT.post("/admin/app-releases", json={"inspection_token": "x.y.z"}, headers=H("rel"))
        self.assertEqual(r.status_code, 400)
        _, up = upload("rel", build_apk(pad=300_000), part_size=128 * 1024)
        DB.storage.objects.pop(("app-releases", up["parts"][1]["path"]))
        ins = CLIENT.post("/admin/app-releases/inspect", json={"upload_id": up["upload_id"], "part_count": len(up["parts"])}, headers=H("rel"))
        self.assertEqual(ins.status_code, 400)
        self.assertIn("missing", ins.json()["detail"])
        # cancel the upload removes what is left
        CLIENT.delete(f"/admin/app-releases/uploads/{up['upload_id']}", params={"part_count": len(up["parts"])}, headers=H("rel"))
        self.assertEqual([k for k in DB.storage.objects if k[0] == "app-releases"], [])

    def test_before_migration_051(self):
        DB.missing_tables.update({"app_releases", "device_readiness", "app_update_events"})
        self.assertIsNone(CLIENT.get("/app/update", params={"build": 3}, headers=H("drv_u")).json()["update"])
        self.assertFalse(CLIENT.get("/admin/app-releases", headers=H("rel")).json()["available"])
        r = CLIENT.post("/drivers/me/readiness", json={"items": [{"key": "location_on", "status": "ok", "blocking": True}]}, headers=H("drv_u"))
        self.assertEqual(r.status_code, 200)
        self.assertFalse(r.json()["stored"])
        self.assertEqual(CLIENT.get("/drivers", headers=H("mgr_u")).status_code, 200)


ITEMS_NOT_READY = [
    {"key": "location_on", "status": "ok", "blocking": True},
    {"key": "location_permission", "status": "fix", "blocking": True},
    {"key": "battery_optimization", "status": "fix", "blocking": False},
    {"key": "autostart", "status": "confirmed", "blocking": False},
    {"key": "battery_level", "status": "warn", "blocking": False, "detail": "15%"},
]


class Readiness(_Overrides, unittest.TestCase):
    def setUp(self):
        seed()

    def post(self, who, items, **kw):
        body = {"items": items, "context": "pre_trip", "manufacturer": "xiaomi", "phone_model": "Redmi 23053RN02Y",
                "android_version": "15", "sdk_int": 35, "app_version": "1.3.0", "app_build": 4, **kw}
        return CLIENT.post("/drivers/me/readiness", json=body, headers=H(who))

    def test_driver_reports_manager_sees(self):
        r = self.post("drv_u", ITEMS_NOT_READY)
        self.assertEqual(r.status_code, 200, r.text)
        self.assertEqual((r.json()["ready"], r.json()["blocking_count"], r.json()["warning_count"]), (False, 1, 2))
        d = next(x for x in CLIENT.get("/drivers", headers=H("mgr_u")).json()["drivers"] if x["id"] == DRV_U)
        self.assertEqual(d["readiness"]["state"], "not_ready")
        self.assertEqual(d["readiness"]["app_version"], "1.3.0")
        full = CLIENT.get(f"/drivers/{DRV_U}/readiness", headers=H("mgr_u")).json()
        self.assertEqual(full["readiness"]["phone_model"], "Redmi 23053RN02Y")
        self.assertEqual([i["key"] for i in full["readiness"]["items"]], [i["key"] for i in ITEMS_NOT_READY])
        # fixed -> one row, now ready with warnings
        fixed = [dict(i, status="ok") if i["key"] == "location_permission" else i for i in ITEMS_NOT_READY]
        self.assertTrue(self.post("drv_u", fixed).json()["ready"])
        self.assertEqual(len(DB.tables["device_readiness"]), 1)
        d = next(x for x in CLIENT.get("/drivers", headers=H("mgr_u")).json()["drivers"] if x["id"] == DRV_U)
        self.assertEqual(d["readiness"]["state"], "warnings")

    def test_school_and_university_stay_apart(self):
        self.post("drv_u", ITEMS_NOT_READY)
        self.post("drv_s", [{"key": "location_on", "status": "ok", "blocking": True}])
        self.assertEqual(CLIENT.get(f"/drivers/{DRV_U}/readiness", headers=H("mgr_s")).status_code, 404)
        self.assertEqual(CLIENT.get(f"/drivers/{DRV_S}/readiness", headers=H("mgr_u")).status_code, 404)
        ids_s = {x["id"] for x in CLIENT.get("/drivers", headers=H("mgr_s")).json()["drivers"]}
        self.assertEqual(ids_s, {DRV_S})
        self.assertEqual({r["org_id"] for r in DB.tables["device_readiness"]}, {ORG_U, ORG_S})

    def test_only_drivers_post_and_bad_items_dropped(self):
        self.assertEqual(self.post("mgr_u", ITEMS_NOT_READY).status_code, 403)
        r = self.post("drv_u", [{"key": "BAD KEY", "status": "ok"}, {"key": "x", "status": "maybe"}])
        self.assertEqual(r.status_code, 422)

    def test_outdated_flag(self):
        DB.tables["app_releases"].append({"id": "00000000-0000-4000-8000-0000000000f1", "platform": "android", "status": "published",
                                          "build_number": 6, "version": "1.3.2", "mandatory": False, "min_supported_build": 0})
        self.post("drv_u", ITEMS_NOT_READY)
        j = CLIENT.get("/drivers", headers=H("mgr_u")).json()
        self.assertEqual(j["latest_release"], {"build_number": 6, "version": "1.3.2"})
        d = next(x for x in j["drivers"] if x["id"] == DRV_U)
        self.assertTrue(d["readiness"]["outdated"])
        listed = CLIENT.get("/admin/app-releases", headers=H("root")).json()
        self.assertEqual(listed["drivers"][0]["name"], "qa_ driver U")
        self.assertFalse(listed["drivers"][0]["up_to_date"])


if __name__ == "__main__":
    unittest.main()
