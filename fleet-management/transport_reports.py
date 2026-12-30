"""TRANSPORT MODULE — what the owner and the clients read.

  overview   the owner's five-second answer: was everything covered, what went
             wrong, who is reliable
  client     one client's month: planned, done, late, covered, missed, per line
  driver     one driver's month: trips and pay basis

One counting rule everywhere (`count`): a trip taken by another line still
counts as done for its client, and says so. Files come from the same numbers.
"""

from __future__ import annotations

import io
from collections import defaultdict
from datetime import date, timedelta
from typing import Optional

import transport_core as tc
import transport_rating as rating
from database import supabase

COLS = "id, plan_date, line_id, client_id, direction, depart_min, duration_min, driver_id, vehicle_id, status, outcome, facts, cover, cancel_reason, price, name, started_at, ended_at, trip_id, confirmed_at, sent_at, base, expected, site_id, zone_ids"


def _key(r: dict) -> str:
    """What a report counts together: the line, or for a work site's trip its zones."""
    return r["line_id"] or "n:" + (r.get("name") or "")


def _line(refs: tc.Refs, k: str) -> dict:
    x = refs.lines.get(k) or {}
    return {"line_id": None, "name": k[2:] or None} if k.startswith("n:") else {"line_id": k, "name": x.get("name")}


def _client(refs: tc.Refs, k: str) -> dict:
    return {"client_id": None, "name": (refs.sites.get(k[2:]) or {}).get("name")} if k.startswith("s:") else {"client_id": k, "name": (refs.clients.get(k) or {}).get("name")}


def rows_of(org_id: str, a: date, b: date, *, client: Optional[str] = None, driver: Optional[str] = None) -> list:
    def q():
        x = supabase.table("tr_trips").select(COLS).eq("org_id", org_id).gte("plan_date", a.isoformat()).lte("plan_date", b.isoformat()).not_.is_("pub", "null")
        if client:
            x = x.eq("client_id", client)
        if driver:
            x = x.eq("driver_id", driver)
        return x.order("plan_date").order("depart_min").order("id")
    return tc.all_rows(q)


def empty() -> dict:
    return {"planned": 0, "done": 0, "on_time": 0, "late": 0, "covered": 0, "merged": 0, "missed": 0, "cancelled": 0, "km": 0.0, "amount": 0.0, "priced": 0}


def count(c: dict, r: dict) -> None:
    if r["status"] == "cancelled":
        c["cancelled"] += 1
        return
    if not r.get("outcome"):
        return                                               # today's trips still to come are not in a report
    c["planned"] += 1
    f = r.get("facts") or {}
    if r["outcome"] == "missed":
        c["missed"] += 1
        return
    c["done"] += 1
    c["late" if r["outcome"] == "late" else "on_time"] += 1
    k = (r.get("cover") or {}).get("kind")
    if k in ("driver", "swap"):
        c["covered"] += 1
    elif r["status"] == "merged":
        c["covered"] += 1
        c["merged"] += 1
    if r["status"] != "merged":
        c["km"] += float(f.get("km") or 0)
    if r.get("price") is not None:
        c["amount"] += float(r["price"])
        c["priced"] += 1


def _done(c: dict) -> dict:
    c["km"] = round(c["km"])
    c["amount"] = round(c["amount"], 2)
    c["on_time_pct"] = round(100 * c["on_time"] / c["done"], 1) if c["done"] else None
    c["covered_pct"] = round(100 * c["done"] / c["planned"], 1) if c["planned"] else None
    return c


def overview(org_id: str, a: date, b: date, money: bool) -> dict:
    refs = tc.refs(org_id)
    rows = rows_of(org_id, a, b)
    span = (b - a).days + 1
    before = rows_of(org_id, a - timedelta(days=span), a - timedelta(days=1))
    tot, prev = empty(), empty()
    days: dict = defaultdict(empty)
    clients: dict = defaultdict(empty)
    lines: dict = defaultdict(empty)
    trouble: list = []
    for r in rows:
        for c in (tot, days[r["plan_date"]], clients[r["client_id"] or "s:" + (r.get("site_id") or "")], lines[_key(r)]):
            count(c, r)
        f = r.get("facts") or {}
        if r.get("outcome") == "missed":
            trouble.append({"id": r["id"], "date": r["plan_date"], "line_id": r["line_id"], "name": refs.row_name(r), "kind": "missed", "weight": 1000})
        elif r.get("outcome") == "late":
            trouble.append({"id": r["id"], "date": r["plan_date"], "line_id": r["line_id"], "name": refs.row_name(r), "kind": "late", "min": round((f.get("delay_s") or 0) / 60), "driver_id": r["driver_id"], "weight": (f.get("delay_s") or 0) / 60})
    for r in before:
        count(prev, r)
    late_by_line = sorted(((k, v) for k, v in lines.items() if v["late"] + v["missed"] > 0), key=lambda kv: -(kv[1]["late"] + 3 * kv[1]["missed"]))[:8]
    trouble.sort(key=lambda x: (-x["weight"], x["date"]))
    rt = rating.board(org_id)
    rated = [x for x in rt if x["score"] is not None and x["driver_id"] in refs.drivers]
    out = {"from": a.isoformat(), "to": b.isoformat(), "total": _done(tot), "before": _done(prev), "days": [{"date": k, **_done(v)} for k, v in sorted(days.items())],
           "clients": sorted(({**_client(refs, k), **_done(v)} for k, v in clients.items()), key=lambda c: -c["planned"]), "lines": [{**_line(refs, k), **_done(v)} for k, v in late_by_line],
           "trouble": trouble[:12], "best": [{"driver_id": x["driver_id"], "score": x["score"], "stars": x["stars"]} for x in rated[:5]],
           "watch": [{"driver_id": x["driver_id"], "score": x["score"], "stars": x["stars"], "counts": x["detail"].get("counts")} for x in rated[::-1][:5] if x["score"] < 84]}
    if not money:
        _hide(out)
    return out


def _hide(o) -> None:
    if isinstance(o, dict):
        o.pop("amount", None)
        o.pop("priced", None)
        for v in o.values():
            _hide(v)
    elif isinstance(o, list):
        for v in o:
            _hide(v)


def client_report(org_id: str, cid: str, a: date, b: date, money: bool) -> dict:
    refs = tc.refs(org_id)
    tc.need(cid in refs.clients, 404, "Unknown client.")
    rows = rows_of(org_id, a, b, client=cid)
    tot = empty()
    lines: dict = defaultdict(empty)
    days: dict = defaultdict(empty)
    notes: list = []
    for r in rows:
        for c in (tot, lines[_key(r)], days[r["plan_date"]]):
            count(c, r)
        f, k = r.get("facts") or {}, (r.get("cover") or {})
        if r["status"] == "merged":
            notes.append({"id": r["id"], "date": r["plan_date"], "line_id": r["line_id"], "name": refs.row_name(r), "direction": r["direction"], "depart_min": r["depart_min"], "kind": "merged", "min": round((f.get("delay_s") or 0) / 60)})
        elif r["status"] == "cancelled":
            notes.append({"id": r["id"], "date": r["plan_date"], "line_id": r["line_id"], "name": refs.row_name(r), "direction": r["direction"], "depart_min": r["depart_min"], "kind": "cancelled", "note": r.get("cancel_reason")})
        elif r.get("outcome") in ("late", "missed"):
            notes.append({"id": r["id"], "date": r["plan_date"], "line_id": r["line_id"], "name": refs.row_name(r), "direction": r["direction"], "depart_min": r["depart_min"], "kind": r["outcome"], "min": round((f.get("delay_s") or 0) / 60) if r["outcome"] == "late" else None})
        elif k.get("kind") in ("driver", "swap"):
            notes.append({"id": r["id"], "date": r["plan_date"], "line_id": r["line_id"], "name": refs.row_name(r), "direction": r["direction"], "depart_min": r["depart_min"], "kind": "covered"})
    out = {"client_id": cid, "name": refs.clients[cid]["name"], "from": a.isoformat(), "to": b.isoformat(), "total": _done(tot),
           "lines": sorted(({**_line(refs, k), "code": (refs.lines.get(k) or {}).get("code"), "price": (refs.lines.get(k) or {}).get("price"), **_done(v)} for k, v in lines.items()), key=lambda x: x["code"] or ""),
           "days": [{"date": k, **_done(v)} for k, v in sorted(days.items())], "notes": notes[-400:]}
    if not money:
        for x in out["lines"]:
            x.pop("price", None)
        _hide(out)
    return out


def drivers_report(org_id: str, a: date, b: date) -> list:
    """Every driver's month: what they are paid for, and how it went."""
    refs = tc.refs(org_id)
    per: dict = {}
    for r in rows_of(org_id, a, b):
        c = r.get("cover") or {}
        gone = c.get("from_driver_id") if c.get("kind") in ("driver", "swap", "merged") else None
        if gone:
            per.setdefault(gone, _dr())["absent"] += 1
        did = r.get("driver_id")
        if not did or r["status"] != "planned" or not r.get("outcome"):
            continue
        p = per.setdefault(did, _dr())
        if r["outcome"] == "missed":
            p["missed"] += 1
            continue
        p["trips"] += 1
        p["days"].add(r["plan_date"])
        p["late"] += r["outcome"] == "late"
        p["helped"] += c.get("kind") in ("driver", "swap")
        p["extra_stops"] += c.get("kind") == "helper"
        f = r.get("facts") or {}
        p["km"] += float(f.get("km") or 0)
        p["hours"] += float(f.get("dur_s") or 0) / 3600
        p["lines"][_key(r)] = p["lines"].get(_key(r), 0) + 1
    rt = {x["driver_id"]: x for x in rating.board(org_id)}
    out = []
    for did, p in per.items():
        d = refs.drivers.get(did) or {}
        x = rt.get(did) or {}
        out.append({"driver_id": did, "name": d.get("name"), "phone": d.get("phone"), "employment": d.get("employment"), "contractor": d.get("contractor"), **{k: p[k] for k in ("trips", "late", "missed", "absent", "helped", "extra_stops")},
                    "days": len(p["days"]), "km": round(p["km"]), "hours": round(p["hours"], 1), "score": x.get("score"), "stars": x.get("stars"), "rating": x.get("status") or "not_enough",
                    "lines": [{**_line(refs, k), "n": n} for k, n in sorted(p["lines"].items(), key=lambda kv: -kv[1])[:3]]})
    return sorted(out, key=lambda x: -x["trips"])


def _dr() -> dict:
    return {"trips": 0, "days": set(), "late": 0, "missed": 0, "absent": 0, "helped": 0, "extra_stops": 0, "km": 0.0, "hours": 0.0, "lines": {}}


def driver_report(org_id: str, did: str, a: date, b: date) -> dict:
    refs = tc.refs(org_id)
    tc.need(did in refs.drivers, 404, "Unknown driver.")
    rows = []
    for r in rows_of(org_id, a, b, driver=did):
        f = r.get("facts") or {}
        rows.append({"id": r["id"], "date": r["plan_date"], "line_id": r["line_id"], "name": refs.row_name(r), "direction": r["direction"], "depart_min": r["depart_min"], "vehicle_id": r["vehicle_id"], "status": r["status"], "outcome": r["outcome"],
                     "delay_s": f.get("delay_s"), "km": f.get("km"), "dur_s": f.get("dur_s"), "cover": (r.get("cover") or {}).get("kind"), "speeding": f.get("speeding")})
    s = next((x for x in drivers_report(org_id, a, b) if x["driver_id"] == did), None)
    return {"driver_id": did, "from": a.isoformat(), "to": b.isoformat(), "sum": s, "rows": rows, "rating": next((x for x in rating.board(org_id) if x["driver_id"] == did), None)}


# ── files ───────────────────────────────────────────────────────────────────
def _book(title: str, lang: str):
    from openpyxl import Workbook
    wb = Workbook()
    ws = wb.active
    ws.title = title[:30]
    ws.sheet_view.rightToLeft = lang == "ar"
    return wb, ws


def _head(ws, r: int, cells: list, widths: Optional[list] = None) -> None:
    from openpyxl.styles import Alignment, Font, PatternFill
    from openpyxl.utils import get_column_letter
    for i, t in enumerate(cells):
        c = ws.cell(r, i + 1, t)
        c.font = Font(bold=True, color="FFFFFF")
        c.fill = PatternFill("solid", fgColor="1F6B47")
        c.alignment = Alignment(vertical="center", wrap_text=True)
        if widths:
            ws.column_dimensions[get_column_letter(i + 1)].width = widths[i]
    ws.row_dimensions[r].height = 26


def _bytes(wb) -> bytes:
    b = io.BytesIO()
    wb.save(b)
    return b.getvalue()


def _title(ws, lines: list) -> int:
    from openpyxl.styles import Font
    for i, t in enumerate(lines):
        ws.cell(i + 1, 1, t).font = Font(bold=i == 0, size=14 if i == 0 else 11)
    return len(lines) + 2


KIND = {"merged": ("نقلتها حافلة خط قريب", "Carried by a nearby line"), "late": ("وصلت متأخرة", "Arrived late"), "missed": ("لم تتم", "Not done"), "covered": ("سائق بديل", "Replacement driver"), "cancelled": ("ملغاة", "Cancelled")}
WAY = {"in": ("ذهاب", "To work"), "out": ("عودة", "Return")}


def client_file(org_id: str, cid: str, a: date, b: date, lang: str, money: bool) -> tuple:
    d = client_report(org_id, cid, a, b, money)
    t = lambda ar, en: ar if lang == "ar" else en
    refs = tc.refs(org_id)
    wb, ws = _book(t("الملخص", "Summary"), lang)
    r = _title(ws, [t(f"تقرير {d['name']}", f"Report: {d['name']}"), refs.org.get("name") or "", f"{a.isoformat()} → {b.isoformat()}"])
    heads = [t("الكود", "Code"), t("الخط", "Line"), t("المخطط", "Planned"), t("تم", "Done"), t("في الموعد", "On time"), t("متأخر", "Late"), t("بديل", "Covered"), t("لم يتم", "Missed"), t("ملغى", "Cancelled"), t("الالتزام %", "On time %")]
    w = [10, 40, 10, 10, 11, 10, 10, 10, 10, 12]
    if money:
        heads += [t("سعر الرحلة", "Price per trip"), t("الإجمالي", "Amount")]
        w += [13, 14]
    _head(ws, r, heads, w)
    for x in d["lines"]:
        r += 1
        vals = [x["code"], x["name"], x["planned"], x["done"], x["on_time"], x["late"], x["covered"], x["missed"], x["cancelled"], x["on_time_pct"]]
        if money:
            vals += [x.get("price"), x["amount"]]
        for i, v in enumerate(vals):
            ws.cell(r, i + 1, v)
    r += 1
    s = d["total"]
    vals = ["", t("الإجمالي", "Total"), s["planned"], s["done"], s["on_time"], s["late"], s["covered"], s["missed"], s["cancelled"], s["on_time_pct"]] + (["", s["amount"]] if money else [])
    from openpyxl.styles import Font
    for i, v in enumerate(vals):
        ws.cell(r, i + 1, v).font = Font(bold=True)
    ws2 = wb.create_sheet(t("ملاحظات", "Notes"))
    ws2.sheet_view.rightToLeft = lang == "ar"
    _head(ws2, 1, [t("التاريخ", "Date"), t("الموعد", "Time"), t("الخط", "Line"), t("الاتجاه", "Direction"), t("ما حدث", "What happened"), t("دقائق", "Minutes")], [13, 10, 40, 11, 30, 10])
    for i, n in enumerate(d["notes"]):
        for j, v in enumerate([n["date"], tc.hm(n["depart_min"]), n["name"], WAY[n["direction"]][lang != "ar"], KIND[n["kind"]][lang != "ar"], n.get("min")]):
            ws2.cell(i + 2, j + 1, v)
    return _bytes(wb), f"client-{(refs.clients[cid].get('code') or cid[:6])}-{a.isoformat()}.xlsx"


def drivers_file(org_id: str, a: date, b: date, lang: str) -> tuple:
    t = lambda ar, en: ar if lang == "ar" else en
    refs = tc.refs(org_id)
    wb, ws = _book(t("السائقون", "Drivers"), lang)
    r = _title(ws, [t("رحلات السائقين", "Driver trips"), refs.org.get("name") or "", f"{a.isoformat()} → {b.isoformat()}"])
    _head(ws, r, [t("السائق", "Driver"), t("الهاتف", "Phone"), t("التعاقد", "Employment"), t("أيام العمل", "Days"), t("الرحلات", "Trips"), t("متأخرة", "Late"), t("لم تتم", "Missed"), t("غياب", "Absent"), t("غطّى لغيره", "Covered for others"), t("كم", "Km"), t("ساعات", "Hours"), t("التقييم", "Rating")],
          [30, 16, 18, 11, 10, 10, 10, 10, 13, 10, 10, 12])
    for x in drivers_report(org_id, a, b):
        r += 1
        emp = t("موظف", "Employee") if x["employment"] != "subcontractor" else (x.get("contractor") or t("مقاول", "Subcontractor"))
        for i, v in enumerate([x["name"], x["phone"], emp, x["days"], x["trips"], x["late"], x["missed"], x["absent"], x["helped"], x["km"], x["hours"], x["score"] if x["score"] is not None else t("لا توجد بيانات كافية", "Not enough data")]):
            ws.cell(r, i + 1, v)
    return _bytes(wb), f"drivers-{a.isoformat()}.xlsx"
