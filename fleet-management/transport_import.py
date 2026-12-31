"""TRANSPORT MODULE — Excel in: drivers, buses, lines (an optional tool).

template(kind)          a ready .xlsx (right-to-left, examples, instructions)
read(kind, bytes)       the sheet's rows as plain values (columns found by name,
                        Arabic or English, in any order)
judge(kind, rows, refs) each row: new / update / same / error, what changes, and
                        clear errors per field. Running the same file twice
                        creates nothing twice: a driver is known by phone (by name
                        too in a company that works from sheets), a bus
                        by its number (then plate), a line by its code (then
                        client + name).
save(kind, rows, refs)  judges again and writes only the good rows.
"""

from __future__ import annotations

import io
import re
from datetime import date, datetime, timedelta
from typing import Optional

import transport_core as tc
import transport_lines as tl
import transport_people as people
import transport_people_text as people_text
from database import supabase

MAX_ROWS = 1500

# field: (Arabic header, English header, other accepted headers, example values, required)
COLS: dict = {
    "drivers": {
        "name": ("اسم السائق", "Driver name", ["الاسم", "السائق", "name"], ["أحمد محمود السيد", "إبراهيم عبد الحميد", "محمد مصطفى كامل"], True),
        "phone": ("رقم الموبايل", "Mobile", ["الموبايل", "التليفون", "الهاتف", "رقم الهاتف", "رقم التليفون", "phone"], ["01001234567", "٠١١١٢٣٤٥٦٧٨", "+20 122 345 6789"], True),
        "licence_type": ("نوع الرخصة", "Licence type", ["الرخصة", "درجة الرخصة"], ["أولى", "ثانية", "أولى"], False),
        "licence_expiry": ("انتهاء الرخصة", "Licence expiry", ["تاريخ انتهاء الرخصة", "صلاحية الرخصة"], ["31/12/2027", "2027-05-20", "15/8/2028"], False),
        "employment": ("نوع التعاقد", "Employment", ["التعاقد", "موظف او مقاول"], ["موظف", "مقاول", "موظف"], False),
        "contractor": ("اسم المقاول", "Subcontractor", ["المقاول"], ["", "شركة الفجر", ""], False),
        "usual_bus": ("الحافلة المعتادة", "Usual bus", ["رقم الحافلة", "الحافلة", "الباص المعتاد", "رقم الباص", "الباص"], ["12", "107", ""], False),
        "home_name": ("منطقة السكن", "Home area", ["السكن", "المنطقة", "العنوان"], ["مدينة نصر", "حلوان", "شبرا الخيمة"], False),
        "notes": ("ملاحظات", "Notes", ["ملاحظة"], ["", "", "يفضل الوردية الصباحية"], False),
    },
    "buses": {
        "no": ("رقم الحافلة", "Bus number", ["رقم الباص", "الحافلة", "الباص", "الرقم", "رقم المركبة", "bus"], ["12", "107", "٢١٥"], True),
        "plate": ("رقم اللوحة", "Plate", ["اللوحة", "اللوحات", "plate number"], ["س ص ط ١٢٣٤", "ع ب ج 567", ""], False),
        "seats": ("عدد المقاعد", "Seats", ["المقاعد", "السعة", "capacity"], ["49", "26", "14"], True),
        "model": ("الموديل", "Model", ["النوع", "الماركة"], ["مرسيدس 500", "تويوتا كوستر", "هايس"], False),
        "ownership": ("الملكية", "Ownership", ["مملوك او مقاول"], ["مملوك", "مقاول", "مملوك"], False),
        "contractor": ("اسم المقاول", "Subcontractor", ["المقاول"], ["", "شركة الفجر", ""], False),
        "licence_expiry": ("انتهاء الترخيص", "Licence expiry", ["انتهاء الرخصة", "تاريخ انتهاء الترخيص"], ["30/6/2027", "2027-01-15", ""], False),
    },
    "lines": {
        "code": ("كود الخط", "Line code", ["الكود", "رقم الخط", "code"], ["L-001", "L-002", ""], False),
        "client": ("العميل", "Client", ["الشركة", "اسم العميل", "شركة العميل"], ["شركة النيل للبرمجيات", "مصانع الدلتا", "مصانع الدلتا"], True),
        "name": ("اسم الخط", "Line name", ["الخط", "name"], ["القرية الذكية من مدينة نصر", "العاشر من شبرا", "العاشر من عين شمس"], True),
        "in_time": ("انطلاق الذهاب", "To work at", ["وقت الذهاب", "ميعاد الذهاب", "الذهاب"], ["6:30", "٦:٠٠ ص", "5:45"], False),
        "out_time": ("انطلاق العودة", "Back home at", ["وقت العودة", "ميعاد العودة", "العودة"], ["17:00", "٤:٠٠ م", ""], False),
        "duration": ("مدة الرحلة بالدقائق", "Minutes", ["المدة", "مدة الرحلة"], ["75", "90", "80"], False),
        "days": ("أيام التشغيل", "Days", ["الايام", "ايام العمل"], ["الأحد-الخميس", "كل يوم عدا الجمعة", "السبت، الأحد، الاثنين"], False),
        "expected": ("عدد الركاب المتوقع", "Expected passengers", ["الركاب", "عدد الركاب", "عدد الموظفين"], ["38", "22", ""], False),
        "min_seats": ("المقاعد المطلوبة", "Seats needed", ["حجم الحافلة", "حجم الباص", "المقاعد"], ["49", "26", "26"], False),
        "price": ("سعر الرحلة", "Price per trip", ["السعر"], ["950", "700", ""], False),
        "driver": ("السائق المعتاد", "Usual driver", ["السائق", "السائق الاساسي"], ["أحمد محمود السيد", "01112345678", ""], False),
        "bus": ("الحافلة المعتادة", "Usual bus", ["الحافلة", "رقم الحافلة", "الباص المعتاد", "الباص", "رقم الباص", "الباص الاساسي"], ["12", "107", ""], False),
    },
}
STOP_COLS = {
    "code": ("كود الخط", "Line code", ["الكود"], ["L-001", "L-001", "L-001"]),
    "order": ("الترتيب", "Order", ["رقم المحطة"], ["1", "2", "3"]),
    "name": ("اسم المحطة", "Stop", ["المحطة"], ["ميدان الساعة", "أول عباس العقاد", "البوابة الرئيسية"]),
    "place": ("الموقع", "Place", ["رابط الخريطة", "الاحداثيات", "location"], ["30.0561, 31.3456", "https://www.google.com/maps/@30.0626,31.3370,17z", "30.0711, 31.0219"]),
    "at": ("دقائق بعد الانطلاق", "Minutes after start", ["الدقيقة"], ["0", "8", "75"]),
}
TITLES = {"drivers": ("السائقون", "drivers"), "buses": ("الحافلات", "buses"), "lines": ("الخطوط", "lines")}
NOTES = {
    "drivers": ["اكتب كل سائق في صف. اسم السائق ورقم الموبايل مطلوبان، والباقي اختياري.",
                "رقم الموبايل يُقبل بأي شكل: بأرقام عربية أو إنجليزية، بمسافات أو بدونها، ومع كود مصر أو بدونه.",
                "نوع الرخصة: أولى، ثانية، ثالثة. نوع التعاقد: موظف أو مقاول.",
                "إذا أعدت رفع الملف لن يتكرر أي سائق: السائق الموجود بنفس رقم الموبايل تُحدَّث بياناته فقط."],
    "buses": ["اكتب كل حافلة في صف. رقم الحافلة وعدد المقاعد مطلوبان.", "إذا أعدت رفع الملف لن تتكرر أي حافلة: الحافلة الموجودة بنفس الرقم تُحدَّث بياناتها فقط."],
    "lines": ["اكتب كل خط في صف. العميل واسم الخط ووقت واحد على الأقل (الذهاب أو العودة) مطلوبة.",
              "أيام التشغيل: اكتب الأيام، أو «كل يوم»، أو «الأحد-الخميس»، أو «كل يوم عدا الجمعة».",
              "المحطات اختيارية، في ورقة «المحطات» بنفس كود الخط. الموقع: إحداثيات أو رابط خرائط جوجل الكامل.",
              "العودة تستخدم نفس المحطات بالترتيب العكسي. الخط بدون محطات يعمل في الخطة، لكنه لا يظهر على الخريطة حتى تضيفها.",
              "إذا كان عدد الركاب غير معروف اتركه فارغًا، ولا تكتب رقمًا تقريبيًا."],
}


# ── the template ────────────────────────────────────────────────────────────
def template(kind: str, sample: Optional[dict] = None) -> bytes:
    """An .xlsx to fill. `sample` = {rows: [...], stops: [...]} fills it with real rows (the demo file)."""
    from openpyxl import Workbook
    from openpyxl.styles import Alignment, Border, Font, PatternFill, Side
    from openpyxl.utils import get_column_letter
    from openpyxl.worksheet.datavalidation import DataValidation
    wb = Workbook()

    def sheet(ws, title, cols, rows):
        ws.title = title
        ws.sheet_view.rightToLeft = True
        ws.freeze_panes = "A2"
        for j, (k, c) in enumerate(cols.items(), 1):
            req = len(c) > 4 and c[4]
            h = ws.cell(1, j, c[0] + (" *" if req else ""))
            h.font = Font(bold=True, color="FFFFFF", size=12)
            h.fill = PatternFill("solid", fgColor="2E8B5B" if req or len(c) == 4 else "5B6B62")
            h.alignment = Alignment(horizontal="center", vertical="center")
            h.border = Border(left=Side(style="thin", color="FFFFFF"))
            ws.column_dimensions[get_column_letter(j)].width = max(15, len(c[0]) + 6, 34 if k in ("name", "place", "client") else 0)
            for i, r in enumerate(rows, 2):
                x = ws.cell(i, j, r.get(k, ""))
                x.number_format = "@"
                x.alignment = Alignment(horizontal="right")
                if not sample:
                    x.font = Font(color="8A8F8C", italic=True)
        ws.row_dimensions[1].height = 26
    ex = [{k: c[3][i] for k, c in COLS[kind].items()} for i in range(3)]
    sheet(wb.active, TITLES[kind][0], COLS[kind], (sample or {}).get("rows") or ex)
    opts = {"drivers": {"licence_type": "أولى,ثانية,ثالثة", "employment": "موظف,مقاول"}, "buses": {"ownership": "مملوك,مقاول"}}.get(kind, {})
    for j, k in enumerate(COLS[kind], 1):
        if k in opts:
            dv = DataValidation(type="list", formula1=f'"{opts[k]}"', allow_blank=True)
            wb.active.add_data_validation(dv)
            dv.add(f"{get_column_letter(j)}2:{get_column_letter(j)}1500")
    if kind == "lines":
        sheet(wb.create_sheet(), "المحطات", STOP_COLS, (sample or {}).get("stops") or [{k: c[3][i] for k, c in STOP_COLS.items()} for i in range(3)])
    ws = wb.create_sheet("طريقة الاستخدام")
    ws.sheet_view.rightToLeft = True
    ws.column_dimensions["A"].width = 110
    tips = NOTES[kind] + ([] if sample else ["الصفوف الرمادية أمثلة: امسحها قبل الرفع."])
    for i, n in enumerate(tips, 1):
        c = ws.cell(i, 1, f"{i}. {n}")
        c.alignment = Alignment(wrap_text=True, horizontal="right", vertical="top")
        c.font = Font(size=12)
    buf = io.BytesIO()
    wb.save(buf)
    return buf.getvalue()


# ── reading ─────────────────────────────────────────────────────────────────
def _head(cell) -> str:
    return tc.norm(str(cell or "").replace("*", ""))


def _find(ws, cols: dict) -> Optional[tuple]:
    """(header row, {column index: field}) — the first of the top 10 rows that looks like headers."""
    want = {tc.norm(n): k for k, c in cols.items() for n in (c[0], c[1], *c[2])}
    for i, row in enumerate(ws.iter_rows(min_row=1, max_row=10, values_only=True), 1):
        got: dict = {}
        for j, v in enumerate(row):
            k = want.get(_head(v))
            if k and k not in got.values():
                got[j] = k
        if len(got) >= 2:
            return i, got
    return None


def read(kind: str, blob: bytes) -> dict:
    from openpyxl import load_workbook
    if kind not in COLS:
        raise tc.bad("نوع غير معروف.", "Unknown kind.")
    if len(blob) > 6_000_000:
        raise tc.bad("الملف كبير جدًا.", "The file is too large.")
    try:
        wb = load_workbook(io.BytesIO(blob), read_only=True, data_only=True)
    except Exception:
        raise tc.bad("تعذر فتح الملف. احفظه بصيغة Excel ‏(xlsx) وحاول مرة أخرى.", "The file could not be opened. Save it as Excel (.xlsx) and try again.")

    def table(cols: dict, skip: set) -> tuple:
        for ws in wb.worksheets:
            if ws.title in skip:
                continue
            h = _find(ws, cols)
            if h:
                rows = []
                for i, row in enumerate(ws.iter_rows(min_row=h[0] + 1, values_only=True), h[0] + 1):
                    v = {k: _cell(row[j]) for j, k in h[1].items() if j < len(row) and _cell(row[j]) not in (None, "")}
                    if v:
                        rows.append({"row": i, "values": v})
                    if len(rows) > MAX_ROWS:
                        raise tc.bad(f"الملف فيه أكثر من {tc.ar_digits(MAX_ROWS)} صف.", f"More than {MAX_ROWS} rows.")
                return ws.title, rows, set(h[1].values())
        return None, [], set()
    # the stops sheet also has "كود الخط": look for it first so it is never read as the lines sheet
    stops_title, stops = None, []
    if kind == "lines":
        for ws in wb.worksheets:
            h = _find(ws, STOP_COLS)
            if h and "place" in h[1].values():
                stops_title = ws.title
                stops = [{"row": i, "values": v} for i, row in enumerate(ws.iter_rows(min_row=h[0] + 1, values_only=True), h[0] + 1)
                         if (v := {k: _cell(row[j]) for j, k in h[1].items() if j < len(row) and _cell(row[j]) not in (None, "")})]
    title, rows, found = table(COLS[kind], {stops_title} if stops_title else set())
    if title is None:
        need = "، ".join(c[0] for c in COLS[kind].values() if c[4])
        raise tc.bad(f"لم أجد الأعمدة المطلوبة. الصف الأول يجب أن يحتوي على: {need}.", "The needed columns were not found. Use the template.")
    miss = [c for k, c in COLS[kind].items() if c[4] and k not in found]
    if miss:
        raise tc.bad("عمود ناقص: " + "، ".join(c[0] for c in miss) + ".", "Missing column: " + ", ".join(c[1] for c in miss) + ".")
    if stops:
        by: dict = {}
        for s in stops:
            by.setdefault(tc.norm(s["values"].get("code")), []).append(s)
        for r in rows:
            r["values"]["stops"] = [s["values"] for s in by.get(tc.norm(r["values"].get("code")), [])] if r["values"].get("code") else []
    return {"kind": kind, "rows": rows}


def _cell(v):
    if isinstance(v, (datetime, date)):
        return v.isoformat()[:10] if not isinstance(v, datetime) or (v.hour == 0 and v.minute == 0) else v.strftime("%H:%M")
    if hasattr(v, "hour"):
        return f"{v.hour:02d}:{v.minute:02d}"
    if isinstance(v, float) and v.is_integer():
        return str(int(v))
    return tc.clean(v) if v is not None else None


def parse_date(v) -> Optional[str]:
    t = tc.en_digits(tc.clean(v))
    m = re.fullmatch(r"(\d{4})[-/.](\d{1,2})[-/.](\d{1,2})", t)
    p = (int(m[1]), int(m[2]), int(m[3])) if m else None
    if not p:
        m = re.fullmatch(r"(\d{1,2})[-/.](\d{1,2})[-/.](\d{2,4})", t)
        if m:
            y = int(m[3]) + (2000 if int(m[3]) < 100 else 0)
            p = (y, int(m[2]), int(m[1])) if int(m[2]) <= 12 else (y, int(m[1]), int(m[2]))
    if not p and re.fullmatch(r"\d{5}", t):                # an Excel serial day
        return (date(1899, 12, 30) + timedelta(days=int(t))).isoformat()
    try:
        return date(*p).isoformat() if p else None
    except ValueError:
        return None


DAY_WORDS = {"احد": 0, "اثنين": 1, "اتنين": 1, "ثلاثاء": 2, "ثلاثا": 2, "تلات": 2, "اربعاء": 3, "اربعا": 3, "اربع": 3, "خميس": 4, "جمعه": 5, "سبت": 6,
             "sun": 0, "sunday": 0, "mon": 1, "monday": 1, "tue": 2, "tuesday": 2, "wed": 3, "wednesday": 3, "thu": 4, "thursday": 4, "fri": 5,
             "friday": 5, "sat": 6, "saturday": 6}


def parse_days(v) -> Optional[list]:
    t = tc.norm(str(v).replace("-", " الي "))
    ws = [w[2:] if w.startswith("ال") and w != "الي" else w for w in t.split()]
    if not ws:
        return None
    if re.search(r"\b(كل|يوميا|جميع|all|daily)\b", t):
        full = set(range(7))
        if re.search(r"\b(عدا|ماعدا|ما عدا|الا|except|غير)\b", t):
            cut = re.split(r"\b(?:عدا|ماعدا|ما عدا|الا|except|غير)\b", t)[-1]
            full -= {DAY_WORDS[w2] for w in cut.split() if (w2 := w[2:] if w.startswith("ال") else w) in DAY_WORDS}
        return sorted(full)
    out: list = []
    span = False
    for w in ws:
        w = w[1:] if w.startswith("و") and w[1:].removeprefix("ال") in DAY_WORDS else w
        w = w.removeprefix("ال") if w.removeprefix("ال") in DAY_WORDS else w
        if w in ("الي", "لي", "ل", "to", "حتي", "till"):
            span = bool(out)
        elif w in DAY_WORDS:
            d = DAY_WORDS[w]
            if span:
                x = out[-1]
                while x != d:
                    x = (x + 1) % 7
                    out.append(x)
                span = False
            else:
                out.append(d)
        elif w not in ("و", "من", "يوم", "ايام"):
            return None
    return sorted(set(out)) or None


# ── judging ─────────────────────────────────────────────────────────────────
def _int(v) -> Optional[int]:
    t = tc.en_digits(tc.clean(v))
    return int(float(t)) if re.fullmatch(r"\d+(\.0+)?", t) else None


def _bus_by(refs: tc.Refs, v) -> Optional[dict]:
    k = tc.norm(v).replace(" ", "")
    return next((b for b in refs.vehicles.values() if b["status"] != "removed" and (tc.norm(b["no"]).replace(" ", "") == k or b.get("plate_norm") == k)), None)


def _driver_by(refs: tc.Refs, v) -> Optional[dict]:
    p = tc.norm_phone(v)
    hit = people.phone_owner(refs, p) if p and len(p) >= 8 else None
    if hit:
        return hit
    k = tc.norm(v)
    same = [d for d in refs.drivers.values() if d["status"] != "removed" and tc.norm(d["name"]) == k]
    return same[0] if len(same) == 1 else None


LIC = {"اولي": "first", "درجه اولي": "first", "اولى": "first", "1": "first", "first": "first", "ثانيه": "second", "درجه ثانيه": "second", "تانيه": "second", "2": "second",
       "second": "second", "ثالثه": "third", "درجه ثالثه": "third", "تالته": "third", "3": "third", "third": "third", "خاصه": "private", "private": "private"}


def judge(kind: str, rows: list, refs: tc.Refs, *, see_price: bool = True) -> list:
    out = []
    book = tl.stops_many([r.get("route_id") for r in refs.runs.values() if r["active"]]) if kind == "lines" and any((r.get("values") or r).get("stops") for r in rows) else {}
    seen: dict = {}
    sheets = kind == "drivers" and bool(refs.sites)      # their drivers get a message copied to them, so a mobile can wait
    at = people_text.places(refs) if sheets else {}
    for r in rows:
        v = {k: x for k, x in (r.get("values") or {}).items()}
        err: list = []
        warn: list = []

        def bad(f, ar, en):
            err.append({"field": f, "ar": ar, "en": en})
        data: dict = {}
        old: Optional[dict] = None
        key = None
        if kind == "drivers":
            data["name"] = tc.clean(v.get("name"))
            if len(data["name"]) < 2:
                bad("name", "اكتب اسم السائق.", "The driver's name is missing.")
            p = tc.norm_phone(v.get("phone"))
            if not p:
                if not sheets:
                    bad("phone", "رقم الموبايل ناقص.", "The mobile number is missing.")
            elif not tc.phone_ok(p):
                bad("phone", f"رقم الموبايل «{v.get('phone')}» غير صحيح: يجب أن يكون ١١ رقمًا ويبدأ بـ ٠١.", f"“{v.get('phone')}” is not a valid mobile number.")
            data["phone"] = key = p
            old = people.phone_owner(refs, p)
            if sheets and not old and data["name"]:
                k = tc.norm(data["name"])
                same = [d for d in refs.drivers.values() if d["status"] != "removed" and (not p or not d.get("phone_norm")) and k in {tc.norm(d["name"]), *map(tc.norm, d.get("name_aliases") or [])}]
                old = same[0] if len(same) == 1 else None
                key = p or f"name:{old['id'] if old else k}"
                if old:
                    data["name"] = old["name"]           # known by another spelling: the one the company chose stays
            if v.get("hours"):
                got = people_text.read_hours(v["hours"])
                if got:
                    data.update(zip(("work_start_min", "work_start_max", "work_end_min", "work_end_max"), got))
                    if (old or {}).get("hours_guess"):
                        data["hours_guess"] = False
                else:
                    warn.append({"field": "hours", "ar": f"الساعات «{v['hours']}» غير مفهومة. اكتبها هكذا: 8 ص إلى 8 م.", "en": f"The hours “{v['hours']}” are not understood. Write them like 8 am to 8 pm."})
            if sheets and "work_start_min" not in data and (old or {}).get("work_start_min") is None:
                warn.append({"field": "hours", "ar": "بلا ساعات عمل. سيُحفظ، ولن تُوزّع عليه رحلات حتى تكتبها.", "en": "No working hours. Saved, but gets no trips until they are written."})
            if v.get("private_car"):
                data["private_car"] = True
            if v.get("home_name") and at.get(tc.norm(v["home_name"])) and (not old or old.get("home_lat") is None or tc.norm(old.get("home_name")) != tc.norm(v["home_name"])):
                data["home_lat"], data["home_lng"] = at[tc.norm(v["home_name"])]
                data["home_approx"] = True
            if v.get("licence_type"):
                data["licence_type"] = LIC.get(tc.norm(v["licence_type"]))
                if not data["licence_type"]:
                    bad("licence_type", f"نوع الرخصة «{v['licence_type']}» غير معروف. اكتب: أولى أو ثانية أو ثالثة.", "Licence type must be first, second or third.")
            if v.get("employment"):
                e = tc.norm(v["employment"])
                data["employment"] = "subcontractor" if ("مقاول" in e or "sub" in e or "contract" in e) else "employee"
            for f in ("contractor", "home_name", "notes"):
                if v.get(f):
                    data[f] = tc.clean(v[f])
            if v.get("usual_bus"):
                b = _bus_by(refs, v["usual_bus"])
                if b:
                    data["usual_vehicle_id"] = b["id"]
                elif sheets:
                    data["bus_new"] = tc.en_digits(tc.clean(v["usual_bus"]))
                    warn.append({"field": "usual_bus", "ar": f"الباص {data['bus_new']} غير مسجل، وسيُضاف معه.", "en": f"Bus {data['bus_new']} is new and will be added."})
                else:
                    warn.append({"field": "usual_bus", "ar": f"الحافلة «{v['usual_bus']}» غير موجودة، سيُحفظ السائق بدونها.", "en": f"Bus “{v['usual_bus']}” does not exist; saved without it."})
        elif kind == "buses":
            data["no"] = tc.en_digits(tc.clean(v.get("no")))
            key = tc.norm(data["no"])
            if not data["no"]:
                bad("no", "رقم الحافلة ناقص.", "The bus number is missing.")
            seats = _int(v.get("seats")) if v.get("seats") else None
            if seats is None or not 1 <= seats <= 120:
                bad("seats", f"عدد المقاعد «{v.get('seats') or ''}» غير صحيح." if v.get("seats") else "عدد المقاعد ناقص.", "The number of seats is missing or not valid.")
            data["seats"] = seats
            old = _bus_by(refs, data["no"]) if data["no"] else None
            for f in ("plate", "model", "contractor"):
                if v.get(f):
                    data[f] = tc.clean(v[f])
            if data.get("plate"):
                o = next((b for b in refs.vehicles.values() if b.get("plate_norm") == tc.norm_plate(data["plate"]) and b["status"] != "removed"), None)
                if o and (not old or o["id"] != old["id"]):
                    bad("plate", f"اللوحة «{data['plate']}» مسجلة للحافلة {o['no']}.", f"Plate {data['plate']} belongs to bus {o['no']}.")
            if v.get("ownership"):
                data["ownership"] = "subcontractor" if "مقاول" in tc.norm(v["ownership"]) or "sub" in tc.norm(v["ownership"]) else "owned"
        else:
            data["name"], data["client"] = tc.clean(v.get("name")), tc.clean(v.get("client"))
            data["code"] = tc.clean(v.get("code") or "").upper()
            if not data["name"]:
                bad("name", "اسم الخط ناقص.", "The line name is missing.")
            if not data["client"]:
                bad("client", "اسم العميل ناقص.", "The client is missing.")
            key = tc.norm(data["code"]) or f"{tc.norm(data['client'])}|{tc.norm(data['name'])}"
            old = next((x for x in refs.lines.values() if not x.get("archived_at") and data["code"] and tc.norm(x["code"]) == tc.norm(data["code"])), None) or \
                next((x for x in refs.lines.values() if not x.get("archived_at") and tc.norm(x["name"]) == tc.norm(data["name"])
                      and tc.norm((refs.clients.get(x.get("client_id")) or {}).get("name")) == tc.norm(data["client"])), None)
            for f, ar in (("in_time", "انطلاق الذهاب"), ("out_time", "انطلاق العودة")):
                if v.get(f):
                    data[f] = tc.parse_time(v[f])
                    if data[f] is None:
                        bad(f, f"وقت «{ar}» غير مفهوم: «{v[f]}». اكتبه هكذا: 6:30.", f"“{v[f]}” is not a time. Write it like 6:30.")
            if data.get("in_time") is None and data.get("out_time") is None and not old and not any(e["field"] in ("in_time", "out_time") for e in err):
                bad("in_time", "اكتب وقت الذهاب أو وقت العودة.", "Give the time to work or the time back home.")
            for f, ar, lo, hi in (("duration", "مدة الرحلة", 5, 480), ("expected", "عدد الركاب", 0, 120), ("min_seats", "المقاعد المطلوبة", 1, 120)):
                if v.get(f) not in (None, ""):
                    n = _int(v[f])
                    if n is None or not lo <= n <= hi:
                        bad(f, f"{ar} غير صحيح: «{v[f]}».", f"“{v[f]}” is not a valid number.")
                    data[f] = n
            if v.get("price") and not see_price:
                warn.append({"field": "price", "ar": "السعر لن يُحفظ: يضيفه المالك أو المدير فقط.", "en": "The price is left out: only the owner or a manager can set it."})
            elif v.get("price"):
                try:
                    data["price"] = float(tc.en_digits(v["price"]).replace(",", "").replace("٫", "."))
                except ValueError:
                    bad("price", f"السعر غير صحيح: «{v['price']}».", "The price is not a number.")
            if v.get("days"):
                data["days"] = parse_days(v["days"])
                if data["days"] is None:
                    bad("days", f"أيام التشغيل غير مفهومة: «{v['days']}». مثال: الأحد-الخميس.", "The days are not understood. Example: Sunday-Thursday.")
            for f, fn, k2, ar in (("driver", _driver_by, "default_driver_id", "السائق"), ("bus", _bus_by, "default_vehicle_id", "الحافلة")):
                if v.get(f):
                    hit = fn(refs, v[f])
                    if hit:
                        data[k2] = hit["id"]
                    else:
                        warn.append({"field": f, "ar": f"{ar} «{v[f]}» غير {'موجودة' if f == 'bus' else 'موجود'}، سيُحفظ الخط {'بدونها' if f == 'bus' else 'بدونه'}.", "en": f"“{v[f]}” was not found; the line is saved without it."})
            stops = []
            for i, s in enumerate(sorted(v.get("stops") or [], key=lambda s: _int(s.get("order")) or 999), 1):
                pl = tl.parse_place(s.get("place"))
                if not pl:
                    bad("stops", f"موقع المحطة {tc.ar_digits(i)} «{s.get('name') or ''}» غير مفهوم. اكتب إحداثيات أو رابط خرائط جوجل الكامل.",
                        f"The place of stop {i} is not understood. Use coordinates or a full Google Maps link.")
                    continue
                stops.append({"name": tc.clean(s.get("name")) or f"محطة {i}", "lat": pl[0], "lng": pl[1], "at_min": _int(s.get("at")) if s.get("at") not in (None, "") else None})
            if stops:
                data["stops"] = stops
        if v.get("licence_expiry"):
            data["licence_expiry"] = parse_date(v["licence_expiry"])
            if not data["licence_expiry"]:
                bad("licence_expiry", f"التاريخ «{v['licence_expiry']}» غير مفهوم. اكتبه هكذا: 31/12/2027.", "The date is not understood. Write it like 31/12/2027.")
        if key and key in seen:
            bad("name", f"هذا الصف مكرر، وهو نفسه الصف {tc.ar_digits(seen[key])}.", f"This row repeats row {seen[key]}.")
        elif key:
            seen[key] = r["row"]
        change = _changes(kind, data, old, refs) if old else []
        if old and data.get("stops") and _moved(data["stops"], old, refs, book):
            change.append({"field": "stops", "from": None, "to": len(data["stops"])})
        out.append({"row": r["row"], "values": r.get("values"), "status": "error" if err else "new" if not old else "update" if change else "same",
                    "changes": change, "errors": err, "warnings": warn, "id": old["id"] if old else None, "data": data})
    return out


def _moved(new: list, line: dict, refs: tc.Refs, book: dict) -> bool:
    """The stops in the file are not the line's stops today (another name, place, order or minute)."""
    run = next((r for w in ("in", "out") for r in refs.runs_of.get(line["id"], []) if r["active"] and r["direction"] == w and r.get("route_id")), None)
    if not run:
        return True
    now = book.get(run["route_id"]) or []
    if run["direction"] == "out":
        total = max((s.get("at_min") or 0) for s in now) if now else 0
        now = [{**s, "at_min": total - (s.get("at_min") or 0)} for s in reversed(now)]
    return len(now) != len(new) or any(
        tc.norm(a["name"]) != tc.norm(b["name"]) or abs((a.get("lat") or 0) - b["lat"]) > 1e-4 or abs((a.get("lng") or 0) - b["lng"]) > 1e-4
        or (b.get("at_min") is not None and abs((a.get("at_min") or 0) - b["at_min"]) > 1) for a, b in zip(now, new))


def _changes(kind: str, data: dict, old: dict, refs: tc.Refs) -> list:
    out = []
    for f, new in data.items():
        if new in (None, "") or f in ("stops", "home_lat", "home_lng", "home_approx"):
            continue
        cur = old.get({"phone": "phone_norm"}.get(f, f))
        if kind == "lines" and f == "client":
            cur = (refs.clients.get(old.get("client_id")) or {}).get("name")
        if kind == "lines" and f in ("in_time", "out_time", "duration"):
            run = next((r for r in refs.runs_of.get(old["id"], []) if r["active"] and (f == "duration" or r["direction"] == f.split("_")[0])), None)
            cur = (run or {}).get("duration_min" if f == "duration" else "depart_min")
        same = tc.norm(cur) == tc.norm(new) if isinstance(new, str) and isinstance(cur, (str, type(None))) else (float(cur) == float(new) if isinstance(new, (int, float)) and cur is not None and not isinstance(cur, list) else cur == new)
        if not same:
            out.append({"field": f, "from": cur, "to": new})
    return out


# ── writing ─────────────────────────────────────────────────────────────────
def save(kind: str, rows: list, refs: tc.Refs, who: dict, *, see_price: bool = True) -> dict:
    got = judge(kind, rows, refs, see_price=see_price)
    res = {"new": 0, "updated": 0, "same": sum(1 for g in got if g["status"] == "same"), "errors": [g for g in got if g["status"] == "error"]}
    new = [g for g in got if g["status"] == "new"]
    upd = [g for g in got if g["status"] == "update"]
    if kind == "drivers":
        fresh: dict = {}
        for g in new + upd:                              # a bus nobody had written before; two drivers may share it
            if no := g["data"].pop("bus_new", None):
                fresh[tc.norm(no)] = g["data"]["usual_vehicle_id"] = fresh.get(tc.norm(no)) or people.save_bus(tc.refs(refs.org_id), {"no": no})
        refs = tc.refs(refs.org_id) if fresh else refs
        made = people.add_drivers(refs, [g["data"] for g in new])
        res["new"] = sum(1 for m in made if m["ok"])
        res["errors"] += [{"row": None, "values": {"name": m.get("name")}, "errors": [{"field": "name", **(m["error"] if isinstance(m["error"], dict) else {"ar": str(m["error"]), "en": str(m["error"])})}]}
                          for m in made if not m["ok"]]
        for g in upd:
            people.edit_driver(tc.refs(refs.org_id), g["id"], {k: x for k, x in g["data"].items() if x not in (None, "")})
            res["updated"] += 1
    elif kind == "buses":
        for g in new + upd:
            people.save_bus(tc.refs(refs.org_id), {k: x for k, x in g["data"].items() if x not in (None, "")}, g["id"])
            res["updated" if g["id"] else "new"] += 1
    else:
        for g in new + upd:
            _save_line(refs.org_id, g, who, see_price)
            res["updated" if g["id"] else "new"] += 1
    tc.forget(refs.org_id)
    return res


def _save_line(org_id: str, g: dict, who: dict, see_price: bool) -> None:
    refs = tc.refs(org_id)
    d = g["data"]
    c = next((x for x in refs.clients.values() if tc.norm(x["name"]) == tc.norm(d["client"]) and not x.get("archived_at")), None)
    if not c:
        c = supabase.table("tr_clients").insert({"org_id": org_id, "name": d["client"], "created_by": who.get("id")}).execute().data[0]
        tc.forget(org_id)
        refs = tc.refs(org_id)
    body = {k: d[k] for k in ("name", "days", "expected", "min_seats", "price", "default_driver_id", "default_vehicle_id") if d.get(k) is not None}
    body.update(client_id=c["id"], code=d.get("code") or None)
    cur = {r["direction"]: r for r in refs.runs_of.get(g["id"], []) if r["active"]} if g["id"] else {}
    runs = []
    stops = d.get("stops")
    for way, f in (("in", "in_time"), ("out", "out_time")):
        old = cur.get(way)
        dep = d.get(f) if d.get(f) is not None else (old or {}).get("depart_min")
        if dep is None:
            continue
        run = {"id": (old or {}).get("id"), "direction": way, "depart_min": dep, "duration_min": d.get("duration") or (old or {}).get("duration_min") or 60,
               "expected": (old or {}).get("expected"), "default_driver_id": (old or {}).get("default_driver_id"), "default_vehicle_id": (old or {}).get("default_vehicle_id")}
        if stops:
            if way == "in":
                run["stops"] = [dict(s) for s in stops]
            else:
                total = max((s["at_min"] or 0) for s in stops)
                run["stops"] = [{**s, "at_min": (total - s["at_min"]) if all(x["at_min"] is not None for x in stops) else None} for s in reversed(stops)]
            if not d.get("duration"):
                run.pop("duration_min")
        elif not old:
            run["stops"] = []
        runs.append(run)
    tl.save_line(refs, {**body, "runs": runs}, who, g["id"], see_price=see_price)
