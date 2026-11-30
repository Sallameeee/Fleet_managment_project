"""Admin password reset — through the REAL FastAPI app (in-memory DB, Supabase
Auth calls replaced, qa_ fixtures only).

  * password: easy to type (lowercase + digits, no 0/o/1/l/i), 3 groups of 4
  * same-org admins with the right permission only; another org (University vs
    School) is a 404; owners only by a super admin; never yourself
  * every reset: password set, all sessions revoked, one audit row WITHOUT the
    password; sign-in details match the app's sign-in screen
  * rate limits per account and per admin
"""

import json
import os
import re
import sys
import unittest

HERE = os.path.dirname(os.path.abspath(__file__))
sys.path.insert(0, os.path.dirname(HERE))
sys.path.insert(0, HERE)
os.environ["LIFECYCLE_SWEEP"] = "0"

import fake_supabase  # noqa: E402

DB = fake_supabase.install()

from fastapi import HTTPException, Request  # noqa: E402
from fastapi.testclient import TestClient  # noqa: E402

import account_reset  # noqa: E402
import auth  # noqa: E402
import main  # noqa: E402

ORG_U, ORG_S = "11111111-0000-4000-8000-00000000a0a1", "22222222-0000-4000-8000-00000000b0b2"


def _p(pid, org, role, perms=None, **kw):
    return {"id": pid, "org_id": org, "role": role, "permissions": perms or {}, "is_active": True,
            "name": f"qa_ {pid}", "email": f"{pid}@qa.example.com", **kw}


PROFILES = {
    "owner_u": _p("owner_u", ORG_U, "owner"),
    "mgr_drv_u": _p("mgr_drv_u", ORG_U, "manager", {"manage_drivers": True}),
    "viewer_u": _p("viewer_u", ORG_U, "viewer", {"view_reports": True}),
    "drv_u": _p("drv_u", ORG_U, "driver", username="qa_drv_u", email="qa_drv_u@org.fleet.local", phone="0102-555-1212"),
    "stu_u": _p("stu_u", ORG_U, "passenger"),
    "staff_u": _p("staff_u", ORG_U, "dispatcher", username="qa_disp_u"),
    "owner_s": _p("owner_s", ORG_S, "owner"),
    "sup_s": _p("sup_s", ORG_S, "driver", username="qa_sup_s"),
    "parent_s": _p("parent_s", ORG_S, "passenger"),
}
SUPERS = {
    "root": {"id": "super_root", "name": "qa_ root", "permissions": {"view_all": True}, "is_active": True},
    "orgs": {"id": "super_orgs", "name": "qa_ orgs", "permissions": {"manage_orgs": True}, "is_active": True},
    "fin": {"id": "super_fin", "name": "qa_ finance", "permissions": {"view_finance": True}, "is_active": True},
}


def fake_user(request: Request) -> dict:
    who = request.headers.get("x-test-user", "")
    if who not in PROFILES:
        raise HTTPException(status_code=403, detail="not an org user")
    return dict(PROFILES[who])


def fake_super(request: Request) -> dict:
    who = request.headers.get("x-test-user", "")
    if who not in SUPERS:
        raise HTTPException(status_code=403, detail="Super admin access required.")
    return SUPERS[who]


CLIENT = TestClient(main.app)
CALLS = {"set": [], "revoke": []}


def H(who):
    return {"x-test-user": who, "Authorization": f"Bearer {who}"}


class ResetApi(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        cls._saved = dict(main.app.dependency_overrides)
        main.app.dependency_overrides[auth.get_current_user] = fake_user
        main.app.dependency_overrides[auth.require_super_admin] = fake_super
        cls._set, cls._revoke = account_reset.set_password, account_reset.revoke_all_sessions
        account_reset.set_password = lambda uid, pw: CALLS["set"].append((uid, pw))
        account_reset.revoke_all_sessions = lambda email, pw: CALLS["revoke"].append((email, pw)) or True

    @classmethod
    def tearDownClass(cls):
        main.app.dependency_overrides.clear()
        main.app.dependency_overrides.update(cls._saved)
        account_reset.set_password, account_reset.revoke_all_sessions = cls._set, cls._revoke

    def setUp(self):
        DB.reset()
        CALLS["set"].clear()
        CALLS["revoke"].clear()
        DB.tables["organizations"] = [
            {"id": ORG_U, "name": "qa_ Reset University", "slug": "qa-reset-uni", "module": "university"},
            {"id": ORG_S, "name": "qa_ Reset School", "slug": "qa-reset-school", "module": "school"},
        ]
        DB.tables["profiles"] = [dict(p) for p in PROFILES.values()]
        DB.tables["passengers"] = [{"id": "kid_s", "org_id": ORG_S, "parent_id": "parent_s", "parent_phone": "0111-222-3333"}]
        DB.tables["audit_log"] = []

    def reset(self, who, target, admin=False):
        path = f"/admin/accounts/{target}/reset-password" if admin else f"/accounts/{target}/reset-password"
        return CLIENT.post(path, headers=H(who))

    def test_password_is_easy_to_type_and_random(self):
        seen = set()
        for _ in range(300):
            pw = account_reset.generate_password()
            self.assertRegex(pw, r"^[a-z2-9]{4}-[a-z2-9]{4}-[a-z2-9]{4}$")
            self.assertFalse(set(pw) & set("01oli"), pw)
            seen.add(pw)
        self.assertEqual(len(seen), 300)

    def test_owner_resets_driver_full_flow(self):
        r = self.reset("owner_u", "drv_u")
        self.assertEqual(r.status_code, 200, r.text)
        d = r.json()
        self.assertEqual((d["kind"], d["audience"], d["org_code"], d["username"]), ("username", "driver", "qa-reset-uni", "qa_drv_u"))
        self.assertIsNone(d["email"])  # the synthetic login email is never shown
        self.assertEqual(d["phone"], "0102-555-1212")
        self.assertTrue(d["signed_out"])
        self.assertRegex(d["password"], r"^[a-z2-9]{4}(-[a-z2-9]{4}){2}$")
        self.assertEqual(CALLS["set"], [("drv_u", d["password"])])
        self.assertEqual(CALLS["revoke"], [("qa_drv_u@org.fleet.local", d["password"])])
        audit = DB.tables["audit_log"]
        self.assertEqual(len(audit), 1)
        self.assertEqual((audit[0]["actor_id"], audit[0]["action"], audit[0]["target"], audit[0]["org_id"]),
                         ("owner_u", "account.password_reset", "drv_u", ORG_U))
        self.assertNotIn(d["password"], json.dumps(audit, default=str))

    def test_never_across_organizations_or_modules(self):
        for who, target in (("owner_s", "drv_u"), ("owner_s", "stu_u"), ("owner_u", "sup_s"), ("owner_u", "parent_s")):
            r = self.reset(who, target)
            self.assertEqual(r.status_code, 404, (who, target, r.text))
            self.assertEqual(CLIENT.get(f"/accounts/{target}/sign-in", headers=H(who)).status_code, 404)
        self.assertEqual(CALLS["set"], [])
        self.assertEqual(DB.tables["audit_log"], [])

    def test_permission_per_role(self):
        self.assertEqual(self.reset("mgr_drv_u", "drv_u").status_code, 200)
        self.assertEqual(self.reset("mgr_drv_u", "stu_u").status_code, 403)    # needs manage_passengers
        self.assertEqual(self.reset("mgr_drv_u", "staff_u").status_code, 403)  # needs manage_users
        self.assertEqual(self.reset("viewer_u", "drv_u").status_code, 403)
        self.assertEqual(self.reset("mgr_drv_u", "owner_u").status_code, 403)  # owner: super admin only
        self.assertEqual(self.reset("owner_u", "owner_u").status_code, 400)    # never yourself
        self.assertEqual(self.reset("owner_u", "staff_u").status_code, 200)
        self.assertEqual(len(CALLS["set"]), 2)
        # The details tell the dashboard whether to offer the button.
        self.assertFalse(CLIENT.get("/accounts/owner_u/sign-in", headers=H("owner_u")).json()["can_reset"])
        self.assertTrue(CLIENT.get("/accounts/drv_u/sign-in", headers=H("mgr_drv_u")).json()["can_reset"])
        self.assertEqual(CLIENT.get("/accounts/stu_u/sign-in", headers=H("mgr_drv_u")).status_code, 403)
        self.assertEqual(CLIENT.get("/accounts/drv_u/sign-in", headers=H("viewer_u")).status_code, 403)

    def test_super_admin_any_account(self):
        self.assertEqual(self.reset("fin", "drv_u", admin=True).status_code, 403)
        self.assertEqual(self.reset("owner_u", "drv_u", admin=True).status_code, 403)  # org owner is not a super admin
        r = self.reset("orgs", "owner_s", admin=True)
        self.assertEqual(r.status_code, 200, r.text)
        self.assertEqual(self.reset("root", "sup_s", admin=True).json()["audience"], "supervisor")
        self.assertEqual(DB.tables["audit_log"][0]["meta"]["actor_kind"], "super_admin")

    def test_parent_signs_in_by_email(self):
        d = CLIENT.get("/accounts/parent_s/sign-in", headers=H("owner_s")).json()
        self.assertEqual((d["kind"], d["audience"], d["email"], d["org_code"], d["username"]),
                         ("email", "parent", "parent_s@qa.example.com", None, None))
        self.assertEqual(d["phone"], "0111-222-3333")
        self.assertNotIn("password", d)
        self.assertEqual(CLIENT.get("/accounts/stu_u/sign-in", headers=H("owner_u")).json()["audience"], "student")

    def test_rate_limits(self):
        for _ in range(account_reset.RESETS_PER_TARGET):
            self.assertEqual(self.reset("owner_u", "drv_u").status_code, 200)
        r = self.reset("owner_u", "drv_u")
        self.assertEqual(r.status_code, 429)
        self.assertIn("Please wait", r.json()["detail"])
        # Per admin: fill the window with resets of other accounts.
        for i in range(account_reset.RESETS_PER_ACTOR - account_reset.RESETS_PER_TARGET):
            DB.tables["audit_log"].append({"id": 1000 + i, "actor_id": "owner_u", "action": account_reset.AUDIT_ACTION,
                                           "target": f"other{i}", "created_at": DB.tables["audit_log"][0]["created_at"]})
        self.assertEqual(self.reset("owner_u", "staff_u").status_code, 429)
        self.assertEqual(self.reset("owner_s", "sup_s").status_code, 200)  # another admin is not affected
        self.assertEqual(len(CALLS["set"]), account_reset.RESETS_PER_TARGET + 1)


if __name__ == "__main__":
    unittest.main()
