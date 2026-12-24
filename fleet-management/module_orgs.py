"""Which organisations belong to the TRANSPORT module (cached).

The background jobs shared by University and School pick "the newest N trips of
all organisations". A transport company runs hundreds of trips a day and has its
own jobs (transport_engine.py, transport_rating.py), so those shared jobs leave
its rows out: University and School trips are never delayed by it."""

from __future__ import annotations

import logging
import time

from database import supabase

log = logging.getLogger("module_orgs")
TTL_S = 120.0
_cache: dict = {"at": -1e9, "ids": []}


def transport_ids() -> list:
    if time.monotonic() - _cache["at"] < TTL_S:
        return _cache["ids"]
    try:
        rows = supabase.table("organizations").select("id").eq("module", "transport").execute().data or []
        _cache.update(at=time.monotonic(), ids=[r["id"] for r in rows])
    except Exception as exc:
        log.warning("transport orgs not read: %s", str(exc)[:120])
        _cache["at"] = time.monotonic() - TTL_S + 10   # try again soon, keep what we know
    return _cache["ids"]


def is_transport(org_id) -> bool:
    return str(org_id) in _cache["ids"] or str(org_id) in transport_ids()


def forget() -> None:
    _cache["at"] = -1e9


def without_transport(q, col: str = "org_id"):
    ids = transport_ids()
    return q.not_.in_(col, ids) if ids else q
