"""Riders app — sharing a child with a second parent or guardian (School).

The parent is the account the school linked the child to (passengers.parent_id).
They invite another adult with a one-time code; accepting creates (or signs in
to) that adult's own rider account and links it to the child or children:

  * a guardian sees the bus live, the day's trips and the history, and gets
    the same notifications as the parent;
  * may say "won't ride" (permission `absences`, on unless the parent turns it off);
  * may ask for a one-day bus change (permission `requests`, off unless turned on);
  * never invites, and never sees or manages the other guardians.

The parent can remove a guardian at any time, a guardian can leave, and the
school's admin sees every link and can remove any. Codes are kept only as a
hash, expire after 7 days, work once, and only together with the e-mail the
parent typed — a code that leaks is not enough on its own.
"""
from __future__ import annotations

import hashlib
import logging
import time
import re
import secrets
from datetime import datetime, timedelta, timezone
from typing import Optional

import rider_logic as rl
import rider_runtime as rt
from database import supabase

log = logging.getLogger("rider.family")

ALPHABET = "ABCDEFGHJKMNPQRSTUVWXYZ23456789"   # no 0/O, 1/I/L: read out over the phone without mistakes
MAX_ATTEMPTS = 6                               # a wrong e-mail against one code this many times locks the code
EMAIL_RE = re.compile(r"^[^@\s]+@[^@\s]+\.[^@\s]+$")
CHILD_COLS = "id, name, grade, class_name, route_id, drop_off_stop, parent_id"


class FamilyError(Exception):
    def __init__(self, status: int, message: str, code: str = "family"):
        super().__init__(message)
        self.status, self.message, self.code = status, message, code


_avail: Optional[bool] = None
_avail_at = 0.0


def available() -> bool:
    """Migration 068 applied? A "no" is asked again at most once a minute, so
    the bus updates do not pay for the check before the migration is run."""
    global _avail, _avail_at
    if _avail or (_avail is False and time.monotonic() - _avail_at < 60):
        return bool(_avail)
    try:
        supabase.table("guardian_links").select("id").limit(1).execute()
        _avail = True
    except Exception:
        _avail = False
    _avail_at = time.monotonic()
    return bool(_avail)


def _now() -> datetime:
    return datetime.now(timezone.utc)


def new_code() -> str:
    raw = "".join(secrets.choice(ALPHABET) for _ in range(8))
    return raw[:4] + "-" + raw[4:]


def norm_code(code: Optional[str]) -> str:
    return "".join(ch for ch in (code or "").upper() if ch in ALPHABET)


def code_hash(code: Optional[str]) -> str:
    return hashlib.sha256(("routemind-guardian:" + norm_code(code)).encode()).hexdigest()


def _children_rows(q_builder) -> list:
    """Run a passengers query with the part-2 columns, falling back when
    migration 068 is not applied yet."""
    try:
        return q_builder(CHILD_COLS + ", return_route_id, return_stop").execute().data or []
    except Exception:
        return q_builder(CHILD_COLS).execute().data or []


# ── who follows which child ─────────────────────────────────────────────────
def links_of_guardian(user_id: str) -> list:
    def f():
        if not available():
            return []
        try:
            return (supabase.table("guardian_links").select("id, student_id, permissions, relation, invited_by, created_at")
                    .eq("guardian_id", user_id).eq("status", "active").execute().data) or []
        except Exception:
            return []
    return rt._cached(f"gl:{user_id}", 20, f)


def guardians_of(student_ids: list) -> dict:
    """{student_id: [guardian profile ids]} — active links only."""
    ids = sorted({s for s in student_ids if s})
    if not ids or not available():
        return {}

    def f():
        out: dict = {}
        try:
            for r in (supabase.table("guardian_links").select("student_id, guardian_id")
                      .in_("student_id", ids).eq("status", "active").execute().data) or []:
                out.setdefault(r["student_id"], []).append(r["guardian_id"])
        except Exception:
            return {}
        return out
    return rt._cached("go:" + hashlib.sha1(",".join(ids).encode()).hexdigest()[:16], 30, f)


def visible_children(user: dict) -> list:
    """Every child this account follows: its own (access 'parent') and the
    ones shared with it (access 'guardian'), each with its permissions."""
    org_id, uid = user["org_id"], user["id"]
    own = _children_rows(lambda cols: supabase.table("passengers").select(cols).eq("org_id", org_id).eq("parent_id", uid))
    out = [{**c, "access": "parent", "permissions": {"absences": True, "requests": True, "share": True}} for c in own]
    links = links_of_guardian(uid)
    if links:
        have = {c["id"] for c in out}
        by_student = {l["student_id"]: l for l in links if l["student_id"] not in have}
        if by_student:
            ids = list(by_student)
            for c in _children_rows(lambda cols: supabase.table("passengers").select(cols).eq("org_id", org_id).in_("id", ids)):
                l = by_student[c["id"]]
                out.append({**c, "access": "guardian", "link_id": l["id"], "relation": l.get("relation"),
                            "permissions": {**rl.guardian_perms(l.get("permissions")), "share": False}})
    out.sort(key=lambda c: (c.get("access") != "parent", (c.get("name") or "").lower()))
    return out


def child_for(user: dict, student_id: str) -> Optional[dict]:
    return next((c for c in visible_children(user) if c["id"] == student_id), None)


def can(user: dict, student_id: str, perm: str) -> bool:
    c = child_for(user, student_id)
    return bool(c and (c.get("permissions") or {}).get(perm))


def forget_user(user_id: str) -> None:
    rt.forget(f"gl:{user_id}")
    rt.forget("go:")


# ── the family page (parent) and "shared with me" (guardian) ────────────────
def _names(ids: list) -> dict:
    ids = sorted({i for i in ids if i})
    if not ids:
        return {}
    try:
        return {p["id"]: p for p in (supabase.table("profiles").select("id, name, email").in_("id", ids).execute().data or [])}
    except Exception:
        return {}


def _label(p: Optional[dict]) -> Optional[str]:
    if not p:
        return None
    n = (p.get("name") or "").strip()
    return n if n and "@" not in n else (p.get("email") or n or None)


def family(user: dict) -> dict:
    """What Account, Family and sharing shows."""
    st = rt.settings(user["org_id"])
    kids = visible_children(user)
    own = [k for k in kids if k["access"] == "parent"]
    shared = [k for k in kids if k["access"] == "guardian"]
    out = {"ready": available(), "enabled": bool(st.get("sharing")), "max": st.get("sharing_max") or 0,
           "children": [], "invites": [], "shared_with_me": []}
    if not available():
        return out
    own_ids = [k["id"] for k in own]
    links = []
    if own_ids:
        try:
            links = (supabase.table("guardian_links").select("id, student_id, guardian_id, relation, permissions, created_at")
                     .in_("student_id", own_ids).eq("status", "active").order("created_at", desc=False).execute().data) or []
        except Exception:
            links = []
    people = _names([l["guardian_id"] for l in links] + [k.get("parent_id") for k in shared])
    for k in own:
        out["children"].append({
            "id": k["id"], "name": k.get("name"),
            "guardians": [{"link_id": l["id"], "name": _label(people.get(l["guardian_id"])), "relation": l.get("relation"),
                           "permissions": rl.guardian_perms(l.get("permissions")), "since": l.get("created_at")}
                          for l in links if l["student_id"] == k["id"]],
        })
    try:
        inv = (supabase.table("guardian_invites").select("id, student_ids, name, email, relation, permissions, expires_at, created_at")
               .eq("invited_by", user["id"]).eq("status", "pending").gt("expires_at", _now().isoformat())
               .order("created_at", desc=True).limit(20).execute().data) or []
    except Exception:
        inv = []
    names = {k["id"]: k.get("name") for k in own}
    out["invites"] = [{"id": i["id"], "name": i.get("name"), "email": i.get("email"), "relation": i.get("relation"),
                       "children": [names.get(s) for s in (i.get("student_ids") or []) if names.get(s)],
                       "permissions": rl.guardian_perms(i.get("permissions")), "expires_at": i.get("expires_at")} for i in inv]
    out["shared_with_me"] = [{"link_id": k.get("link_id"), "student_id": k["id"], "name": k.get("name"),
                              "parent": _label(people.get(k.get("parent_id"))), "relation": k.get("relation"),
                              "permissions": {x: v for x, v in (k.get("permissions") or {}).items() if x in rl.GUARDIAN_PERMS}}
                             for k in shared]
    return out


def _active_count(student_id: str) -> int:
    try:
        return len((supabase.table("guardian_links").select("id").eq("student_id", student_id).eq("status", "active")
                    .execute().data) or [])
    except Exception:
        return 0


def _pending_for(student_id: str) -> int:
    try:
        rows = (supabase.table("guardian_invites").select("id, student_ids").eq("status", "pending")
                .gt("expires_at", _now().isoformat()).contains("student_ids", [student_id]).execute().data) or []
        return len(rows)
    except Exception:
        return 0


def create_invite(user: dict, student_ids: list, name: Optional[str], email: str, relation: Optional[str],
                  permissions: Optional[dict]) -> dict:
    if not available():
        raise FamilyError(503, "Sharing is not set up yet (migration 068).", "not_ready")
    org_id = user["org_id"]
    st = rt.settings(org_id)
    if not st.get("sharing"):
        raise FamilyError(403, "Your school has turned sharing off.", "off")
    email = (email or "").strip().lower()
    if not EMAIL_RE.match(email) or len(email) > 160:
        raise FamilyError(422, "Please enter a valid e-mail address.", "email")
    me = _names([user["id"]]).get(user["id"]) or {}
    if (me.get("email") or "").strip().lower() == email:
        raise FamilyError(422, "That is your own e-mail. Enter the other person's e-mail.", "self")
    own = {k["id"]: k for k in visible_children(user) if k["access"] == "parent"}
    ids = [s for s in dict.fromkeys(student_ids or []) if s]
    if not ids:
        ids = list(own)
    if not ids or any(s not in own for s in ids):
        raise FamilyError(404, "Only children linked to your account can be shared.", "child")
    cap = int(st.get("sharing_max") or 0)
    for s in ids:
        if _active_count(s) + _pending_for(s) >= cap:
            raise FamilyError(409, f"{own[s].get('name')} is already shared with the most people your school allows ({cap}).", "full")
    rel = relation if relation in rl.RELATIONS else None
    code = new_code()
    expires = _now() + timedelta(days=rl.INVITE_DAYS)
    row = {"org_id": org_id, "invited_by": user["id"], "student_ids": ids, "name": (name or "").strip()[:80] or None,
           "email": email, "relation": rel, "permissions": rl.guardian_perms(permissions), "code_hash": code_hash(code),
           "expires_at": expires.isoformat()}
    saved = supabase.table("guardian_invites").insert(row).execute().data
    return {"id": (saved or [{}])[0].get("id"), "code": code, "expires_at": expires.isoformat(), "email": email,
            "name": row["name"], "children": [own[s].get("name") for s in ids], "permissions": row["permissions"]}


def cancel_invite(user: dict, invite_id: str) -> None:
    rows = (supabase.table("guardian_invites").select("id").eq("id", invite_id).eq("invited_by", user["id"])
            .eq("status", "pending").limit(1).execute().data)
    if not rows:
        raise FamilyError(404, "Invitation not found.", "invite")
    supabase.table("guardian_invites").update({"status": "cancelled"}).eq("id", invite_id).execute()


def _end_link(link: dict, status: str, by: str) -> None:
    supabase.table("guardian_links").update({"status": status, "ended_at": _now().isoformat(), "ended_by": by}) \
        .eq("id", link["id"]).eq("status", "active").execute()
    forget_user(link["guardian_id"])


def _link(link_id: str) -> Optional[dict]:
    rows = (supabase.table("guardian_links").select("id, org_id, student_id, guardian_id, status, permissions")
            .eq("id", link_id).limit(1).execute().data)
    return rows[0] if rows and rows[0].get("status") == "active" else None


def remove_link(user: dict, link_id: str, *, admin: bool = False) -> dict:
    """The child's parent (or the school's admin) stops a guardian's access."""
    l = _link(link_id)
    if not l or l["org_id"] != user["org_id"]:
        raise FamilyError(404, "This person is no longer linked.", "link")
    if not admin:
        own = {k["id"] for k in visible_children(user) if k["access"] == "parent"}
        if l["student_id"] not in own:
            raise FamilyError(403, "Only the child's parent can remove someone.", "forbidden")
    _end_link(l, "removed", user["id"])
    _tell_removed(l)
    return {"removed": True}


def leave(user: dict, link_id: str) -> dict:
    l = _link(link_id)
    if not l or l["guardian_id"] != user["id"]:
        raise FamilyError(404, "This sharing has already ended.", "link")
    _end_link(l, "left", user["id"])
    return {"left": True}


def update_permissions(user: dict, link_id: str, permissions: dict) -> dict:
    l = _link(link_id)
    own = {k["id"] for k in visible_children(user) if k["access"] == "parent"}
    if not l or l["student_id"] not in own:
        raise FamilyError(404, "This person is no longer linked.", "link")
    perms = rl.guardian_perms({**rl.guardian_perms(l.get("permissions")), **(permissions or {})})
    supabase.table("guardian_links").update({"permissions": perms}).eq("id", link_id).execute()
    forget_user(l["guardian_id"])
    return {"link_id": link_id, "permissions": perms}


def _tell_removed(link: dict) -> None:
    try:
        import rider_notify as rn
        rows = supabase.table("passengers").select("name").eq("id", link["student_id"]).limit(1).execute().data
        name = rl.first_name((rows or [{}])[0].get("name"))
        text = rl.text("guardian_removed", rl.SCHOOL, {"names": [name]})
        rn.emit_direct(link["org_id"], rl.SCHOOL, [{"user_id": link["guardian_id"], "kind": "guardian_removed", "text": text,
                                                    "dedup_key": f"guard_end:{link['id']}", "student_id": link["student_id"],
                                                    "urgent": False}])
    except Exception as exc:
        log.info("guardian removed note failed: %s", str(exc)[:120])


# ── accepting an invitation ─────────────────────────────────────────────────
def _invite_by_code(code: str) -> Optional[dict]:
    if len(norm_code(code)) != 8 or not available():
        return None
    rows = (supabase.table("guardian_invites").select("*").eq("code_hash", code_hash(code)).limit(1).execute().data)
    return rows[0] if rows else None


def _usable(inv: Optional[dict], email: str) -> dict:
    if not inv or inv.get("status") != "pending":
        raise FamilyError(404, "This invitation code is not valid. Check it, or ask for a new one.", "code")
    if (rl.parse_dt(inv.get("expires_at")) or _now()) <= _now():
        raise FamilyError(410, "This invitation has expired. Ask the parent to send a new one.", "expired")
    if int(inv.get("attempts") or 0) >= MAX_ATTEMPTS:
        raise FamilyError(423, "This invitation is locked after too many tries. Ask the parent to send a new one.", "locked")
    if (inv.get("email") or "").strip().lower() != (email or "").strip().lower():
        try:
            supabase.table("guardian_invites").update({"attempts": int(inv.get("attempts") or 0) + 1}).eq("id", inv["id"]).execute()
        except Exception:
            pass
        raise FamilyError(403, "Use the e-mail address the parent invited.", "email")
    return inv


def check_invite(code: str, email: str) -> dict:
    inv = _usable(_invite_by_code(code), email)
    o = rt.org(inv["org_id"])
    kids = (supabase.table("passengers").select("id, name").in_("id", inv.get("student_ids") or []).execute().data) or []
    inviter = _names([inv["invited_by"]]).get(inv["invited_by"])
    exists = bool((supabase.table("profiles").select("id").eq("email", inv["email"]).limit(1).execute().data))
    return {"ok": True, "school": o.get("name"), "children": [rl.first_name(k.get("name")) for k in kids],
            "invited_by": rl.first_name(_label(inviter)), "name": inv.get("name"), "expires_at": inv.get("expires_at"),
            "account_exists": exists}


def _link_up(inv: dict, guardian_id: str) -> list:
    rows = []
    for sid in inv.get("student_ids") or []:
        try:
            have = (supabase.table("guardian_links").select("id").eq("student_id", sid).eq("guardian_id", guardian_id)
                    .eq("status", "active").limit(1).execute().data)
            if have:
                continue
            kid = supabase.table("passengers").select("parent_id").eq("id", sid).limit(1).execute().data
            if kid and kid[0].get("parent_id") == guardian_id:
                continue  # already this child's parent
            rows.append({"org_id": inv["org_id"], "student_id": sid, "guardian_id": guardian_id, "invited_by": inv["invited_by"],
                         "invite_id": inv["id"], "relation": inv.get("relation"), "permissions": rl.guardian_perms(inv.get("permissions"))})
        except Exception:
            continue
    if rows:
        supabase.table("guardian_links").insert(rows).execute()
    supabase.table("guardian_invites").update({"status": "accepted", "accepted_by": guardian_id, "accepted_at": _now().isoformat()}) \
        .eq("id", inv["id"]).execute()
    forget_user(guardian_id)
    _tell_added(inv, guardian_id)
    return rows


def _tell_added(inv: dict, guardian_id: str) -> None:
    try:
        import rider_notify as rn
        kids = (supabase.table("passengers").select("name").in_("id", inv.get("student_ids") or []).execute().data) or []
        g = _label(_names([guardian_id]).get(guardian_id)) or inv.get("name")
        text = rl.text("guardian_added", rl.SCHOOL, {"names": [rl.first_name(k.get("name")) for k in kids], "guardian": g})
        rn.emit_direct(inv["org_id"], rl.SCHOOL, [{"user_id": inv["invited_by"], "kind": "guardian_added", "text": text,
                                                   "dedup_key": f"guard_add:{inv['id']}", "urgent": False}])
    except Exception as exc:
        log.info("guardian added note failed: %s", str(exc)[:120])


def accept_signed_in(user: dict, code: str) -> dict:
    """A rider who already has an account (e.g. a parent of a sibling at the
    same school) accepts while signed in."""
    me = _names([user["id"]]).get(user["id"]) or {}
    inv = _usable(_invite_by_code(code), me.get("email") or "")
    if inv["org_id"] != user["org_id"]:
        raise FamilyError(403, "This invitation is for a different school.", "org")
    added = _link_up(inv, user["id"])
    return {"accepted": True, "children": len(added)}


def accept_new(code: str, email: str, password: str, name: Optional[str]) -> str:
    """Accept on the sign-in screen. Creates the guardian's own account (or
    checks the password of an existing rider account with that e-mail) and
    links it. Returns the account's e-mail, ready for the normal sign-in."""
    email = (email or "").strip().lower()
    inv = _usable(_invite_by_code(code), email)
    if len(password or "") < 8:
        raise FamilyError(422, "Choose a password of at least 8 characters.", "password")
    prof = (supabase.table("profiles").select("id, role, org_id").eq("email", email).limit(1).execute().data)
    if prof:
        p = prof[0]
        if p.get("role") != "passenger" or p.get("org_id") != inv["org_id"]:
            raise FamilyError(409, "This e-mail already belongs to another account. Ask the parent to invite a different e-mail.", "taken")
        return email  # the caller signs in with the password (which proves it is theirs), then links
    try:
        auth = supabase.auth.admin.create_user({"email": email, "password": password, "email_confirm": True})
        uid = auth.user.id
    except Exception as exc:
        text = str(exc).lower()
        if "already" in text:
            raise FamilyError(409, "This e-mail already belongs to another account. Ask the parent to invite a different e-mail.", "taken")
        raise FamilyError(400, "The account could not be created. Please try again.", "create")
    try:
        supabase.table("profiles").insert({"id": uid, "org_id": inv["org_id"], "name": (name or "").strip()[:80] or inv.get("name") or email,
                                           "email": email, "username": email, "role": "passenger", "permissions": {},
                                           "is_active": True, "must_change_password": False}).execute()
    except Exception:
        try:
            supabase.auth.admin.delete_user(uid)
        except Exception:
            pass
        raise FamilyError(400, "The account could not be created. Please try again.", "create")
    return email


def link_after_login(code: str, email: str, user_id: str, org_id: str) -> None:
    inv = _usable(_invite_by_code(code), email)
    if inv["org_id"] != org_id:
        raise FamilyError(403, "This invitation is for a different school.", "org")
    _link_up(inv, user_id)


# ── the school's admin ──────────────────────────────────────────────────────
def admin_list(org_id: str) -> dict:
    if not available():
        return {"ready": False, "links": []}
    rows = (supabase.table("guardian_links").select("id, student_id, guardian_id, invited_by, relation, permissions, created_at")
            .eq("org_id", org_id).eq("status", "active").order("created_at", desc=True).limit(500).execute().data) or []
    kids = {}
    sids = list({r["student_id"] for r in rows})
    if sids:
        kids = {k["id"]: k for k in (supabase.table("passengers").select("id, name, grade, class_name").in_("id", sids).execute().data or [])}
    people = _names([r["guardian_id"] for r in rows] + [r.get("invited_by") for r in rows])
    return {"ready": True, "links": [
        {"id": r["id"], "student_id": r["student_id"], "student": (kids.get(r["student_id"]) or {}).get("name"),
         "grade": (kids.get(r["student_id"]) or {}).get("grade"), "class_name": (kids.get(r["student_id"]) or {}).get("class_name"),
         "guardian": _label(people.get(r["guardian_id"])), "guardian_email": (people.get(r["guardian_id"]) or {}).get("email"),
         "invited_by": _label(people.get(r.get("invited_by"))), "relation": r.get("relation"),
         "permissions": rl.guardian_perms(r.get("permissions")), "since": r.get("created_at")} for r in rows]}
