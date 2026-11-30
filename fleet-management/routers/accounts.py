"""Sign-in details and one-click password reset for accounts an admin manages.

  GET  /accounts/{id}/sign-in          org admin: organization code + username
                                       (or email) the person signs in with
  POST /accounts/{id}/reset-password   org admin: new password, all devices
                                       signed out, audited, rate-limited
  GET  /admin/accounts/{id}/sign-in          super admin, any organization
  POST /admin/accounts/{id}/reset-password   super admin, any organization

Rules live in account_reset.py.
"""

from fastapi import APIRouter, Depends, HTTPException, status

import account_reset
from auth import get_current_user, require_super_permission

router = APIRouter(tags=["accounts"])


def _can_view(caller: dict, target: dict) -> bool:
    if target["id"] == caller.get("id") or caller.get("role") == "owner":
        return True
    perms = caller.get("permissions") or {}
    needed = account_reset.required_permission(target.get("role")) or account_reset.STAFF_ROLES_PERMISSION
    return perms.get(needed) is True


def _authorize_reset(caller: dict, target: dict) -> None:
    if target["id"] == caller.get("id"):
        raise HTTPException(status.HTTP_400_BAD_REQUEST, "Use Change password to change your own password.")
    needed = account_reset.required_permission(target.get("role"))
    if needed is None:
        raise HTTPException(status.HTTP_403_FORBIDDEN, "Only the platform administrator can reset the organization owner's password.")
    if caller.get("role") == "owner" or (caller.get("permissions") or {}).get(needed) is True:
        return
    raise HTTPException(status.HTTP_403_FORBIDDEN, f"You do not have permission to perform this action ({needed}).")


def _org_target(account_id: str, caller: dict) -> dict:
    if not caller.get("org_id"):
        raise HTTPException(status.HTTP_403_FORBIDDEN, "No organization is associated with this account.")
    return account_reset.load_target(account_id, caller["org_id"])


@router.get("/accounts/{account_id}/sign-in")
def sign_in_details(account_id: str, current_user: dict = Depends(get_current_user)):
    target = _org_target(account_id, current_user)
    if not _can_view(current_user, target):
        raise HTTPException(status.HTTP_403_FORBIDDEN, "You do not have permission to view this account.")
    try:
        _authorize_reset(current_user, target)
        can_reset = True
    except HTTPException:
        can_reset = False
    return {**account_reset.sign_in_details(target), "can_reset": can_reset}


@router.post("/accounts/{account_id}/reset-password")
def reset_password(account_id: str, current_user: dict = Depends(get_current_user)):
    target = _org_target(account_id, current_user)
    _authorize_reset(current_user, target)
    imp = current_user.get("impersonation") or {}
    return account_reset.reset(
        target, actor_id=current_user["id"], actor_kind="org_user", impersonated_by=imp.get("by"),
    )


@router.get("/admin/accounts/{account_id}/sign-in", tags=["super-admin"])
def admin_sign_in_details(account_id: str, _admin: dict = Depends(require_super_permission("manage_orgs"))):
    return {**account_reset.sign_in_details(account_reset.load_target(account_id)), "can_reset": True}


@router.post("/admin/accounts/{account_id}/reset-password", tags=["super-admin"])
def admin_reset_password(account_id: str, admin: dict = Depends(require_super_permission("manage_orgs"))):
    target = account_reset.load_target(account_id)
    return account_reset.reset(target, actor_id=admin["id"], actor_kind="super_admin")
