"""Admin password reset for app and dashboard accounts.

An admin presses one button; the backend:
  1. generates a password that is easy to read and type on a phone (lowercase
     letters and digits only, no look-alike characters, three groups of four:
     `k7mp-x4tr-9bnw`, about 59 bits of randomness);
  2. sets it on the Supabase Auth account and signs the person out of EVERY
     device (global logout), so the old password and old sessions stop working;
  3. writes one audit_log row (who, whom, when). The plain password is never
     stored or logged anywhere: it travels once, in the HTTP response.

Who may reset whom (org endpoint; super admins may reset any org account):
  driver / supervisor (role driver)       -> manage_drivers
  student / parent    (role passenger)    -> manage_passengers
  staff (admin, manager, dispatcher, ...) -> manage_users
  organization owner                      -> super admin only
  yourself                                -> never (use Change password)
Org owners hold every permission. The target must belong to the caller's own
organization, which also keeps University and School strictly apart.

Rate limits (counted from audit_log, so they hold across restarts/instances):
  per admin:   RESETS_PER_ACTOR resets per WINDOW
  per account: RESETS_PER_TARGET resets per WINDOW
"""

from __future__ import annotations

import logging
import os
import secrets
from datetime import datetime, timedelta, timezone
from typing import Optional

import httpx
from fastapi import HTTPException, status

from database import SUPABASE_URL, supabase

log = logging.getLogger("account_reset")

AUDIT_ACTION = "account.password_reset"
WINDOW = timedelta(minutes=15)
RESETS_PER_ACTOR = 10
RESETS_PER_TARGET = 3

# No 0/o, 1/l/i: nothing that reads two ways on a phone screen.
LETTERS = "abcdefghjkmnpqrstuvwxyz"
DIGITS = "23456789"
ALPHABET = LETTERS + DIGITS

STAFF_ROLES_PERMISSION = "manage_users"
ROLE_PERMISSION = {"driver": "manage_drivers", "passenger": "manage_passengers"}


def generate_password(groups: int = 3, size: int = 4) -> str:
    """Random password like `k7mp-x4tr-9bnw` (at least two letters and two digits)."""
    while True:
        chars = [secrets.choice(ALPHABET) for _ in range(groups * size)]
        if sum(c in DIGITS for c in chars) >= 2 and sum(c in LETTERS for c in chars) >= 2:
            return "-".join("".join(chars[i:i + size]) for i in range(0, len(chars), size))


def required_permission(role: Optional[str]) -> Optional[str]:
    """Org permission needed to reset an account with this role; None = not allowed."""
    if role == "owner":
        return None
    return ROLE_PERMISSION.get(role or "", STAFF_ROLES_PERMISSION)


# ── loading the target ────────────────────────────────────────────────────────

def load_target(profile_id: str, org_id: Optional[str] = None) -> dict:
    """The profile to reset. With org_id, a profile of another org is a plain 404
    (never reveals that it exists elsewhere)."""
    q = supabase.table("profiles").select("id, org_id, name, username, email, phone, role, is_active").eq("id", profile_id)
    if org_id is not None:
        q = q.eq("org_id", org_id)
    rows = q.limit(1).execute().data
    if not rows:
        raise HTTPException(status.HTTP_404_NOT_FOUND, "Account not found.")
    return rows[0]


def _org(org_id: Optional[str]) -> dict:
    if not org_id:
        return {}
    rows = supabase.table("organizations").select("id, name, slug, module").eq("id", org_id).limit(1).execute().data
    return rows[0] if rows else {}


def _phone(target: dict) -> Optional[str]:
    """The best phone number to send the credentials to (WhatsApp)."""
    if target.get("phone"):
        return target["phone"]
    if target.get("role") != "passenger":
        return None
    try:
        own = supabase.table("passengers").select("student_phone").eq("id", target["id"]).limit(1).execute().data
        if own and own[0].get("student_phone"):
            return own[0]["student_phone"]
        kids = supabase.table("passengers").select("parent_phone").eq("parent_id", target["id"]).limit(5).execute().data
        return next((k["parent_phone"] for k in kids if k.get("parent_phone")), None)
    except Exception:
        return None


def sign_in_details(target: dict) -> dict:
    """Everything the person types on the sign-in screen, except the password.

    kind "username": driver / supervisor (app) and staff (dashboard) sign in with
                     the organization code + username.
    kind "email":    students (University) and parents (School) sign in to the
                     app with their email.
    """
    org = _org(target.get("org_id"))
    role = target.get("role")
    module = org.get("module") or "university"
    if role == "passenger":
        kind, audience = "email", ("parent" if module == "school" else "student")
    elif role == "driver":
        kind, audience = "username", ("supervisor" if module == "school" else "driver")
    else:
        kind, audience = "username", "staff"
    login_email = target.get("email") or ""
    return {
        "id": target["id"],
        "name": target.get("name"),
        "role": role,
        "audience": audience,  # driver | supervisor | student | parent | staff
        "kind": kind,
        "module": module,
        "org_name": org.get("name"),
        "org_code": org.get("slug") if kind == "username" else None,
        "username": target.get("username") if kind == "username" else None,
        # A synthetic login email (username@org.fleet.local) is never shown.
        "email": login_email if kind == "email" else None,
        "phone": _phone(target),
        "is_active": target.get("is_active", True),
    }


# ── rate limit ────────────────────────────────────────────────────────────────

def _recent(column: str, value: str, since: datetime) -> int:
    rows = (
        supabase.table("audit_log").select("id").eq("action", AUDIT_ACTION).eq(column, value)
        .gte("created_at", since.isoformat()).limit(50).execute().data
    )
    return len(rows or [])


def check_rate_limit(actor_id: str, target_id: str, now: Optional[datetime] = None) -> None:
    since = (now or datetime.now(timezone.utc)) - WINDOW
    try:
        by_actor = _recent("actor_id", actor_id, since)
        by_target = _recent("target", target_id, since)
    except Exception as exc:
        log.warning("reset rate-limit lookup failed: %s", exc)
        raise HTTPException(status.HTTP_503_SERVICE_UNAVAILABLE, "The password could not be reset now. Please try again shortly.")
    minutes = int(WINDOW.total_seconds() // 60)
    if by_target >= RESETS_PER_TARGET:
        raise HTTPException(
            status.HTTP_429_TOO_MANY_REQUESTS,
            f"This password was reset {by_target} times in the last {minutes} minutes. Please wait before resetting it again.",
        )
    if by_actor >= RESETS_PER_ACTOR:
        raise HTTPException(
            status.HTTP_429_TOO_MANY_REQUESTS,
            f"You have reset {by_actor} passwords in the last {minutes} minutes. Please wait before resetting another.",
        )


# ── Supabase Auth calls (replaced in tests) ───────────────────────────────────

def set_password(user_id: str, password: str) -> None:
    supabase.auth.admin.update_user_by_id(user_id, {"password": password})


def revoke_all_sessions(login_email: str, password: str) -> bool:
    """Sign the account out everywhere: open one session with the NEW password,
    then log out with scope=global, which revokes every refresh token and session
    of the user (that one included). Access tokens die with their session."""
    anon = os.getenv("SUPABASE_ANON_KEY")
    try:
        resp = httpx.post(
            f"{SUPABASE_URL}/auth/v1/token", params={"grant_type": "password"},
            headers={"apikey": anon, "Content-Type": "application/json"},
            json={"email": login_email, "password": password}, timeout=15,
        )
        token = resp.json().get("access_token") if resp.status_code == 200 else None
        if not token:
            log.warning("reset: could not open a session to revoke (status %s)", resp.status_code)
            return False
        out = httpx.post(
            f"{SUPABASE_URL}/auth/v1/logout", params={"scope": "global"},
            headers={"apikey": anon, "Authorization": f"Bearer {token}"}, timeout=15,
        )
        return out.status_code in (200, 204)
    except Exception as exc:
        log.warning("reset: global sign-out failed: %s", exc)
        return False


# ── the reset ─────────────────────────────────────────────────────────────────

def reset(target: dict, *, actor_id: str, actor_kind: str, impersonated_by: Optional[str] = None) -> dict:
    """Reset `target`'s password. Returns the sign-in details plus the new
    password (shown once by the dashboard; never stored)."""
    if not target.get("email"):
        raise HTTPException(status.HTTP_400_BAD_REQUEST, "This account has no sign-in account to reset.")
    check_rate_limit(actor_id, target["id"])

    password = generate_password()
    try:
        set_password(target["id"], password)
    except Exception as exc:
        log.warning("reset: set password failed for %s: %s", target["id"], type(exc).__name__)
        raise HTTPException(status.HTTP_502_BAD_GATEWAY, "The password could not be changed. Please try again.")
    signed_out = revoke_all_sessions(target["email"], password)

    meta = {"role": target.get("role"), "actor_kind": actor_kind, "signed_out": signed_out}
    if impersonated_by:
        meta["impersonated_by"] = impersonated_by
    try:
        supabase.table("audit_log").insert({
            "actor_id": actor_id, "action": AUDIT_ACTION, "org_id": target.get("org_id"),
            "target": target["id"], "meta": meta,
            "created_at": datetime.now(timezone.utc).isoformat(),
        }).execute()
    except Exception as exc:
        log.warning("reset: audit insert failed for %s: %s", target["id"], exc)

    return {**sign_in_details(target), "password": password, "signed_out": signed_out}
