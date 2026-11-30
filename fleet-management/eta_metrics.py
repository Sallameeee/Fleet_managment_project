"""MEASURING THE ETA (pure functions; eta_runtime / routers/eta.py / the backtest).

* `accuracy_records()` — for one stop arrival: the predictions that were made
  30, 15, 10 and 5 minutes before the actual arrival (the snapshot closest to
  that moment, within +/- 90 s), per source, with the signed error
  (predicted - actual; positive = the bus came EARLIER than predicted).
* `route_accuracy()` — what eta_predict needs to calibrate and weight its
  sources: per source the median relative error (|error| / time-to-arrival),
  its median signed relative error (bias) and the spread left after removing
  that bias, over recent arrivals.
* `summarize()` — the numbers shown to admins: % of arrivals within +/- 2 min,
  mean absolute error, count; grouped as asked (route, stop, source, week ...).
"""
from __future__ import annotations

from datetime import datetime, timedelta, timezone
from typing import Iterable, Optional

HORIZONS = (30, 15, 10, 5)
SNAP_TOLERANCE_S = 90.0
WITHIN_S = 120.0
SOURCES = ("mapbox", "history", "live", "blended")


def _parse(t) -> datetime:
    if isinstance(t, datetime):
        return t if t.tzinfo else t.replace(tzinfo=timezone.utc)
    d = datetime.fromisoformat(str(t).replace("Z", "+00:00"))
    return d if d.tzinfo else d.replace(tzinfo=timezone.utc)


def accuracy_records(snaps: Iterable[dict], actual_at) -> list:
    """snaps: this stop's snapshots {made_at, mapbox_s, history_s, live_s,
    blended_s}. Returns [{horizon_min, source, made_at, predicted_at, error_s}]."""
    actual = _parse(actual_at)
    snaps = [s for s in snaps if _parse(s["made_at"]) < actual]
    out = []
    for h in HORIZONS:
        target = actual - timedelta(minutes=h)
        best, bd = None, None
        for s in snaps:
            d = abs((_parse(s["made_at"]) - target).total_seconds())
            if d <= SNAP_TOLERANCE_S and (bd is None or d < bd):
                best, bd = s, d
        if best is None:
            continue
        made = _parse(best["made_at"])
        for src in SOURCES:
            v = best.get(f"{src}_s")
            if v is None:
                continue
            pred = made + timedelta(seconds=float(v))
            out.append({"horizon_min": h, "source": src, "made_at": made.isoformat(), "predicted_at": pred.isoformat(),
                        "error_s": round((pred - actual).total_seconds(), 1)})
    return out


def _acc_stats(sig: list) -> dict:
    bias = _med(sorted(sig))
    return {"n": len(sig), "rel": _med(sorted(abs(x) for x in sig)), "bias": bias,
            "rel_db": _med(sorted(abs(x - bias) for x in sig))}


def route_accuracy(records: Iterable[dict], *, now: Optional[datetime] = None, days: int = 28, limit: int = 400) -> dict:
    """Measured accuracy of every source on ONE route, at three levels (each
    later shrunk toward its parent by eta_predict):
      {"route": {src: stats}, "stop": {stop_id: {src: stats}}, "stop_tod": {"stop|tod": {src: stats}}}
    stats = {"n", "rel", "bias", "rel_db"} over the newest `limit` counted
    records per level and source of the last `days` days, where the signed
    relative error is (predicted - actual) / max(time to arrival, 60 s)."""
    now = now or datetime.now(timezone.utc)
    cut = now - timedelta(days=days)
    rows = sorted((r for r in records if _parse(r["actual_at"]) >= cut), key=lambda r: _parse(r["actual_at"]), reverse=True)
    lv: dict = {"route": {}, "stop": {}, "stop_tod": {}}
    for r in rows:
        ahead = max(60.0, (_parse(r["actual_at"]) - _parse(r["made_at"])).total_seconds())
        x = float(r["error_s"]) / ahead
        src = r["source"]
        tod = r.get("tod")
        for level, key in (("route", None), ("stop", r.get("stop_id")), ("stop_tod", f"{r.get('stop_id')}|{tod}" if tod else None)):
            if level != "route" and not key:
                continue
            bucket = lv[level] if level == "route" else lv[level].setdefault(key, {})
            lst = bucket.setdefault(src, [])
            if len(lst) < limit:
                lst.append(x)
    return {"route": {s: _acc_stats(v) for s, v in lv["route"].items()},
            "stop": {k: {s: _acc_stats(v) for s, v in d.items()} for k, d in lv["stop"].items()},
            "stop_tod": {k: {s: _acc_stats(v) for s, v in d.items()} for k, d in lv["stop_tod"].items()}}


def _med(xs: list) -> float:
    n = len(xs)
    return 0.0 if not n else (xs[n // 2] if n % 2 else 0.5 * (xs[n // 2 - 1] + xs[n // 2]))


def summarize(records: Iterable[dict]) -> dict:
    """{"n", "within_2min_pct", "mae_s", "bias_s"} of a set of records."""
    errs = [float(r["error_s"]) for r in records]
    n = len(errs)
    if not n:
        return {"n": 0, "within_2min_pct": None, "mae_s": None, "bias_s": None}
    return {"n": n, "within_2min_pct": round(100.0 * sum(1 for e in errs if abs(e) <= WITHIN_S) / n, 1),
            "mae_s": round(sum(abs(e) for e in errs) / n, 1), "bias_s": round(sum(errs) / n, 1)}


def week_start(t) -> str:
    """ISO date of the Saturday that starts the week (Egypt's working week
    runs Sunday-Thursday; Friday + Saturday weekend -> weeks start Saturday)."""
    d = _parse(t).date()
    return (d - timedelta(days=(d.weekday() - 5) % 7)).isoformat()


def group(records: Iterable[dict], *keys) -> dict:
    out: dict = {}
    for r in records:
        k = tuple(week_start(r["actual_at"]) if key == "week" else r.get(key) for key in keys)
        out.setdefault(k if len(k) > 1 else k[0], []).append(r)
    return {k: summarize(v) for k, v in out.items()}


def org_line(records: list, *, now: Optional[datetime] = None, min_n: int = 30, horizon: int = 10) -> dict:
    """The one line org admins see: % of arrivals predicted within +/- 2 min,
    10 minutes ahead, last 28 days, with a trend vs the 28 days before. Hidden
    ("collecting") until there are min_n arrivals."""
    now = now or datetime.now(timezone.utc)
    cur = [r for r in records if r["source"] == "blended" and r["horizon_min"] == horizon
           and now - timedelta(days=28) <= _parse(r["actual_at"]) <= now]
    prev = [r for r in records if r["source"] == "blended" and r["horizon_min"] == horizon
            and now - timedelta(days=56) <= _parse(r["actual_at"]) < now - timedelta(days=28)]
    s = summarize(cur)
    if s["n"] < min_n:
        return {"status": "collecting", "n": s["n"], "needed": min_n}
    p = summarize(prev)
    trend = "flat"
    if p["n"] >= min_n and p["within_2min_pct"] is not None:
        diff = s["within_2min_pct"] - p["within_2min_pct"]
        trend = "up" if diff >= 2.0 else ("down" if diff <= -2.0 else "flat")
    return {"status": "ready", "pct": round(s["within_2min_pct"]), "n": s["n"], "trend": trend,
            "previous_pct": None if p["n"] < min_n else round(p["within_2min_pct"])}
