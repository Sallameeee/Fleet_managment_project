"""Edit Logs — manager settings for what gets logged (per event type: on/off +
threshold). Org-scoped, module-aware (the catalog is filtered to the caller's
module), shared implementation for school and university.

  GET   /log-settings   -> catalog rows merged with the org's saved values
  PATCH /log-settings   -> {type: {enabled?, threshold?, duration_s?}}

Gated on manage_settings (it is organization configuration). Detection in
routers/trips.py reads the same effective settings on every ping batch.
"""

from typing import Dict, Optional

from fastapi import APIRouter, Depends, HTTPException, status
from pydantic import BaseModel

from auth import require_permission
from capacity_logic import org_module
from database import supabase
from log_settings_logic import catalog_for_module, effective_log_settings, validate_and_merge

router = APIRouter(prefix="/log-settings", tags=["log-settings"])


class LogTypePatch(BaseModel):
    enabled: Optional[bool] = None
    threshold: Optional[float] = None
    duration_s: Optional[int] = None


def _view(org_id: str, module: str) -> dict:
    eff = effective_log_settings(org_id, module)
    rows = []
    for e in catalog_for_module(module):
        v = eff[e["type"]]
        rows.append(
            {
                "type": e["type"],
                "label": e["label"],
                "label_ar": e.get("label_ar"),
                "unit": e["unit"],
                "threshold_kind": e["threshold_kind"],
                "help": e["help"],
                "help_ar": e.get("help_ar"),
                "min": e.get("min"),
                "max": e.get("max"),
                "enabled": v["enabled"],
                "threshold": v["threshold"],
                "duration_s": v["duration_s"],
                "has_duration": e.get("duration_s") is not None,
                "default_threshold": e["default_threshold"],
                "explicit": v["explicit"],
                "notifiable": bool(e.get("notifiable")),
                "notify": v.get("notify"),
            }
        )
    return {"module": module, "configurable": eff["_configurable"], "events": rows}


@router.get("")
def get_log_settings(current_user: dict = Depends(require_permission("manage_settings"))):
    org_id = current_user["org_id"]
    return _view(org_id, org_module(org_id))


@router.patch("")
def patch_log_settings(
    body: Dict[str, LogTypePatch],
    current_user: dict = Depends(require_permission("manage_settings")),
):
    org_id = current_user["org_id"]
    module = org_module(org_id)
    patch = {t: v.model_dump(exclude_none=True) for t, v in body.items()}
    try:
        merged = validate_and_merge(org_id, module, patch)
    except LookupError as exc:
        raise HTTPException(status_code=status.HTTP_400_BAD_REQUEST, detail=str(exc))
    except ValueError as exc:
        raise HTTPException(status_code=status.HTTP_400_BAD_REQUEST, detail=str(exc))
    try:
        supabase.table("organizations").update({"log_settings": merged}).eq("id", org_id).execute()
    except Exception as exc:
        raise HTTPException(status_code=status.HTTP_400_BAD_REQUEST, detail=f"Could not save log settings: {exc}")
    # Keep the legacy org-wide alert_rules rows (Alerts page) in step so the two
    # screens never disagree about the org-wide speeding / off-route limits.
    _sync_legacy_rules(org_id, merged)
    return _view(org_id, module)


def _sync_legacy_rules(org_id: str, merged: dict) -> None:
    """Best-effort: mirror enabled/threshold of speeding & off_route onto the
    org-wide (target_kind='all') alert_rules rows, creating none if absent."""
    try:
        rows = (
            supabase.table("alert_rules")
            .select("id, type, target_kind")
            .eq("org_id", org_id)
            .eq("target_kind", "all")
            .in_("type", ["speeding", "off_route"])
            .execute()
            .data
        )
        for r in rows:
            s = merged.get(r["type"])
            if not isinstance(s, dict):
                continue
            upd = {"is_active": bool(s.get("enabled", True))}
            if s.get("threshold") is not None:
                upd["threshold"] = s["threshold"]
            supabase.table("alert_rules").update(upd).eq("id", r["id"]).execute()
    except Exception:
        pass


# ── Automatic trips (auto_trip.py): reminders, automatic start / end ─────────
# Stored in organizations.log_settings.auto_trip; same permission as Edit Logs.
import auto_trip  # noqa: E402


def _auto_view(org_id: str) -> dict:
    try:
        rows = supabase.table("organizations").select("log_settings").eq("id", org_id).limit(1).execute().data
        ls = (rows[0].get("log_settings") or {}) if rows else {}
    except Exception:
        ls = {}
    saved = ls.get("auto_trip") if isinstance(ls, dict) and isinstance(ls.get("auto_trip"), dict) else {}
    return {"settings": auto_trip.config(saved), "defaults": auto_trip.DEFAULTS,
            "bounds": {k: {"min": lo, "max": hi} for k, (lo, hi) in auto_trip.BOUNDS.items()}}


@router.get("/auto-trip")
def get_auto_trip(current_user: dict = Depends(require_permission("manage_settings"))):
    return _auto_view(current_user["org_id"])


@router.patch("/auto-trip")
def patch_auto_trip(body: Dict[str, object], current_user: dict = Depends(require_permission("manage_settings"))):
    org_id = current_user["org_id"]
    try:
        rows = supabase.table("organizations").select("log_settings").eq("id", org_id).limit(1).execute().data
    except Exception as exc:
        raise HTTPException(status_code=status.HTTP_400_BAD_REQUEST, detail=f"Could not load settings: {exc}")
    ls = dict((rows[0].get("log_settings") or {}) if rows else {})
    try:
        ls["auto_trip"] = auto_trip.validate_patch(ls.get("auto_trip") if isinstance(ls.get("auto_trip"), dict) else {}, body)
    except ValueError as exc:
        raise HTTPException(status_code=status.HTTP_400_BAD_REQUEST, detail=str(exc))
    try:
        supabase.table("organizations").update({"log_settings": ls}).eq("id", org_id).execute()
    except Exception as exc:
        raise HTTPException(status_code=status.HTTP_400_BAD_REQUEST, detail=f"Could not save settings: {exc}")
    return _auto_view(org_id)


# ── Importance levels (event_engine.py): when an event is yellow / red ───────
# Stored in organizations.log_settings.severity; same permission as Edit Logs.
# Shared by both modules; the types listed are the module's own catalog types.
import event_engine  # noqa: E402
from alert_text import type_label  # noqa: E402


def _severity_types(module: str) -> set:
    """Types whose importance levels the org can adjust: its module's catalog
    types, plus wrong_way (shared stop-progression rule, logged for both
    modules without an Edit Logs row of its own)."""
    return {e["type"] for e in catalog_for_module(module)} | {"wrong_way"}


def _severity_view(org_id: str, module: str) -> dict:
    try:
        rows = supabase.table("organizations").select("log_settings").eq("id", org_id).limit(1).execute().data
        ls = (rows[0].get("log_settings") or {}) if rows else {}
    except Exception:
        ls = {}
    saved = ls.get("severity") if isinstance(ls, dict) and isinstance(ls.get("severity"), dict) else {}
    eff = event_engine.merge_rules(saved)
    allowed = _severity_types(module)
    types = []
    for t, words in event_engine.RULE_WORDS.items():
        if t not in allowed:
            continue
        types.append({
            "type": t, "label": type_label(t, "en"), "label_ar": type_label(t, "ar"),
            "measures": [{"key": k, "label": w[0], "label_ar": w[1],
                          "min": event_engine.RULE_BOUNDS[t][k][0], "max": event_engine.RULE_BOUNDS[t][k][1]}
                         for k, w in words.items()],
            "yellow": eff[t]["yellow"], "red": eff[t]["red"],
            "default_yellow": event_engine.DEFAULT_RULES[t]["yellow"], "default_red": event_engine.DEFAULT_RULES[t]["red"],
            "explicit": t in saved,
            # Speeding (study item 1): the bus top speed and the stricter numbers on low-limit roads.
            "extra": [{"key": k, "label": w[0], "label_ar": w[1], "min": event_engine.EXTRA_BOUNDS[t][k][0],
                       "max": event_engine.EXTRA_BOUNDS[t][k][1], "value": (eff[t].get("extra") or {}).get(k),
                       "default": event_engine.DEFAULT_EXTRA[t][k]}
                      for k, w in event_engine.EXTRA_WORDS.get(t, {}).items()],
            "graded": t in event_engine.GRADED and event_engine.graded_enabled(),
        })
    import schedule as sched
    win = sched.window(org_id)
    return {"policy_enabled": event_engine.policy_enabled(), "types": types,
            # Task 3: when a bus counts as early / on time / late (labels only).
            "schedule": {"early_min": win["early_min"], "late_min": win["late_min"],
                         "default_early_min": sched.EARLY_MIN, "default_late_min": sched.LATE_MIN,
                         "bounds": sched.WINDOW_BOUNDS}}


@router.get("/severity")
def get_severity(current_user: dict = Depends(require_permission("manage_settings"))):
    org_id = current_user["org_id"]
    return _severity_view(org_id, org_module(org_id))


@router.patch("/severity")
def patch_severity(body: Dict[str, object], current_user: dict = Depends(require_permission("manage_settings"))):
    """{type: {yellow|red: {value?, minutes?}}} — null switches a measure off.
    {"reset": ["speeding", ...]} puts types back to the defaults."""
    org_id = current_user["org_id"]
    module = org_module(org_id)
    try:
        rows = supabase.table("organizations").select("log_settings").eq("id", org_id).limit(1).execute().data
    except Exception as exc:
        raise HTTPException(status_code=status.HTTP_400_BAD_REQUEST, detail=f"Could not load settings: {exc}")
    ls = dict((rows[0].get("log_settings") or {}) if rows else {})
    current = ls.get("severity") if isinstance(ls.get("severity"), dict) else {}
    body = dict(body or {})
    reset = body.pop("reset", None) or []
    win = body.pop("schedule", None)
    if win is not None:
        import schedule as sched
        try:
            ls["schedule"] = {**(ls.get("schedule") if isinstance(ls.get("schedule"), dict) else {}),
                              **sched.validate_window(win if isinstance(win, dict) else {})}
        except ValueError as exc:
            raise HTTPException(status_code=status.HTTP_400_BAD_REQUEST, detail=str(exc))
        sched.forget_window(org_id)
    allowed = _severity_types(module)
    for t in list(body) + list(reset):
        if t not in allowed:
            raise HTTPException(status_code=status.HTTP_400_BAD_REQUEST, detail=f"'{t}' is not an event type of this organization.")
    current = {k: v for k, v in current.items() if k not in reset}
    try:
        ls["severity"] = event_engine.validate_rules(body, current)
    except ValueError as exc:
        raise HTTPException(status_code=status.HTTP_400_BAD_REQUEST, detail=str(exc))
    try:
        supabase.table("organizations").update({"log_settings": ls}).eq("id", org_id).execute()
    except Exception as exc:
        raise HTTPException(status_code=status.HTTP_400_BAD_REQUEST, detail=f"Could not save: {exc}")
    event_engine.forget_rules(org_id)
    return _severity_view(org_id, module)
