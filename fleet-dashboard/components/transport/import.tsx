"use client";

// Drivers, buses or lines from an Excel file: template, preview with every
// problem said on its row, fix it here, save. Uploading again never doubles.

import { agree, driversN, hoursText } from "./words";
import { useMemo, useRef, useState } from "react";
import { Chip, Dialog, Ic, Segmented, cx, num, type Tone } from "@/components/ui";
import { useT } from "@/lib/i18n";
import { act, clock, dayName, download, type Driver } from "@/lib/transport";
import { useTransport } from "./store";

type Kind = "drivers" | "buses" | "lines";
type Msg = { field: string; ar: string; en: string };
type R = { row: number; values: Record<string, unknown>; status: "new" | "update" | "same" | "error"; changes: { field: string; from: unknown; to: unknown }[]; errors: Msg[]; warnings: Msg[]; data?: Record<string, unknown> };
const COLS: Record<Kind, [string, string, string][]> = {
  drivers: [["name", "Name", "الاسم"], ["phone", "Mobile", "الموبايل"], ["licence_type", "Licence", "الرخصة"], ["licence_expiry", "Expires", "انتهاؤها"], ["usual_bus", "Bus", "الحافلة"], ["home_name", "Lives in", "السكن"]],
  buses: [["no", "Number", "الرقم"], ["plate", "Plate", "اللوحة"], ["seats", "Seats", "المقاعد"], ["model", "Model", "الطراز"], ["licence_expiry", "Licence expires", "انتهاء الرخصة"]],
  lines: [["code", "Code", "الكود"], ["client", "Client", "العميل"], ["name", "Line", "الخط"], ["in_time", "To work", "الذهاب"], ["out_time", "Return", "العودة"], ["days", "Days", "الأيام"], ["expected", "People", "الموظفون"], ["driver", "Driver", "السائق"], ["bus", "Bus", "الحافلة"]],
};
const EXTRA: [string, string, string][] = [["work_start_min", "Starts", "بداية العمل"], ["work_start_max", "Starts at the latest", "أقصى بداية"], ["work_end_min", "Ends", "نهاية العمل"], ["work_end_max", "Ends at the latest", "أقصى نهاية"], ["hours_guess", "Hours confirmed", "تأكيد الساعات"], ["private_car", "Private car", "سيارة ملاكي"]];
/** What a company writes about a driver in a message. */
const SAID: [string, string, string][] = [["name", "Name", "الاسم"], ["usual_bus", "Bus", "الباص"], ["home_name", "Area", "المنطقة"], ["hours", "Hours", "الساعات"], ["phone", "Mobile", "الموبايل"]];
const TITLE: Record<Kind, [string, string]> = { drivers: ["Drivers from Excel", "إضافة سائقين من Excel"], buses: ["Buses from Excel", "إضافة حافلات من Excel"], lines: ["Lines from Excel", "إضافة خطوط من Excel"] };

export function ImportDialog({ kind, onClose }: { kind: Kind; onClose: () => void }) {
  const { tx, lang } = useT();
  const { refs, reload } = useTransport();
  const said = kind === "drivers" && refs.sites.length > 0;          // drivers of a company that works from sheets come as a message
  const [text, setText] = useState("");
  const [typed, setTyped] = useState(false);
  const [rows, setRows] = useState<R[] | null>(null);
  const [name, setName] = useState("");
  const [err, setErr] = useState<string | null>(null);
  const [busy, setBusy] = useState<null | "read" | "check" | "save">(null);
  const [show, setShow] = useState<"all" | "error" | "change">("all");
  const [done, setDone] = useState<{ new: number; updated: number; same: number; errors: unknown[] } | null>(null);
  const [over, setOver] = useState(false);
  const [at, setAt] = useState(0);
  const input = useRef<HTMLInputElement>(null);
  const n = useMemo(() => ({ new: rows?.filter((r) => r.status === "new").length ?? 0, update: rows?.filter((r) => r.status === "update").length ?? 0, same: rows?.filter((r) => r.status === "same").length ?? 0, error: rows?.filter((r) => r.status === "error").length ?? 0 }), [rows]);
  const take = async (f?: File | null) => {
    if (!f) return;
    setErr(null); setBusy("read"); setName(f.name);
    try {
      const data = await new Promise<string>((ok, no) => { const r = new FileReader(); r.onload = () => ok(String(r.result)); r.onerror = () => no(new Error("read")); r.readAsDataURL(f); });
      const got = await act(`/import/${kind}/preview`, { data });
      setRows(got.rows as R[]);
      setShow((got.rows as R[]).some((r) => r.status === "error") ? "error" : "all");
    } catch (e) { setErr((e as Error).message === "read" ? tx("The file could not be read.", "تعذر قراءة الملف.") : (e as Error).message); }
    setBusy(null);
  };
  const readText = async () => {
    setErr(null); setBusy("read");
    try { setRows((await act("/import/drivers/text", { text })).rows as R[]); setTyped(true); setShow("all"); } catch (e) { setErr((e as Error).message); }
    setBusy(null);
  };
  const cols = typed ? SAID : COLS[kind], bare = typed ? (rows ?? []).filter((r) => (r.status === "new" || r.status === "update") && r.warnings.some((w) => w.field === "hours")).length : 0;
  const check = async (next: R[]) => {
    setRows(next); setBusy("check");
    try { setRows((await act(`/import/${kind}/check`, { rows: next.map((r) => ({ row: r.row, values: r.values })) })).rows as R[]); } catch (e) { setErr((e as Error).message); }
    setBusy(null);
  };
  // a few rows at a time: the count moves, and a lost connection keeps what was saved (the same file continues from there)
  const save = async () => {
    const all = rows!.filter((x) => x.status === "new" || x.status === "update"), size = kind === "lines" ? 5 : 20;
    const sum = { new: 0, updated: 0, same: n.same, errors: [] as unknown[] };
    setBusy("save"); setErr(null); setAt(0);
    try {
      for (let i = 0; i < all.length; i += size) {
        const r = (await act(`/import/${kind}/save`, { rows: all.slice(i, i + size).map((x) => ({ row: x.row, values: x.values })) })) as unknown as NonNullable<typeof done>;
        sum.new += r.new; sum.updated += r.updated; sum.same += r.same; sum.errors.push(...r.errors);
        setAt(Math.min(all.length, i + size));
      }
      await reload(); setDone(sum);
    } catch (e) {
      setErr(`${(e as Error).message} ${tx("What was saved stays saved. Press save again to continue.", "ما حُفظ محفوظ. اضغط حفظ مرة أخرى للمتابعة.")}`);
      await reload();
      try { setRows((await act(`/import/${kind}/check`, { rows: rows!.map((r) => ({ row: r.row, values: r.values })) })).rows as R[]); } catch { /* the message above already says it */ }
    }
    setBusy(null);
  };
  const S: Record<R["status"], [string, Tone]> = { new: [tx("New", "جديد"), "good"], update: [tx("Changes", "تعديل"), "info"], same: [tx("No change", "بلا تغيير"), "none"], error: [tx("Needs fixing", "يحتاج تصحيحًا"), "bad"] };
  const val = (f: string, x: unknown) => (x === null || x === undefined || x === "" ? "–" : f === "in_time" || f === "out_time" ? clock(Number(x), lang) : f === "licence_expiry" ? dayName(String(x), lang, { day: "numeric", month: "short", year: "numeric" }) : Array.isArray(x) ? num(x.length, lang) : /^work_(start|end)_/.test(f) ? clock(Number(x), lang) : f === "hours_guess" ? (x ? tx("not yet", "غير مؤكدة") : tx("confirmed", "مؤكدة")) : typeof x === "boolean" ? (x ? tx("yes", "نعم") : tx("no", "لا")) : f === "usual_vehicle_id" ? refs.bus.get(String(x))?.no ?? "–" : /_id$/.test(f) ? tx("another", "مختلف") : String(x));
  const label = (f: string) => { const c = [...cols, ...EXTRA].find((x) => x[0] === f || x[0] === f.replace("default_driver_id", "driver").replace("default_vehicle_id", "bus").replace("usual_vehicle_id", "usual_bus").replace("bus_new", "usual_bus")); return c ? tx(c[1], c[2]) : f; };
  const list = (rows ?? []).filter((r) => show === "all" || (show === "error" ? r.status === "error" : r.status === "new" || r.status === "update"));
  const good = n.new + n.update;
  return (
    <Dialog open onClose={onClose} size={rows && !done ? "xl" : "md"} title={said ? tx("Add several drivers", "إضافة عدة سائقين") : tx(...TITLE[kind])}
      footer={done ? <div className="flex justify-end"><button className="btn btn-primary" onClick={onClose} autoFocus>{tx("Done", "تم")}</button></div> : rows ? <div className="flex flex-wrap items-center justify-between gap-3"><button className="btn btn-quiet" onClick={() => { setRows(null); setErr(null); setTyped(false); }}>{typed ? tx("Back to the text", "العودة إلى النص") : tx("Another file", "ملف آخر")}</button><span className="flex items-center gap-3"><span className="text-[13px] text-muted">{n.error > 0 && tx(n.error === 1 ? "One row is left out until fixed" : `${n.error} rows are left out until fixed`, agree(n.error, "صف واحد لن يُحفظ قبل تصحيحه", "صفان لن يُحفظا قبل تصحيحهما", `${num(n.error, lang)} صفوف لن تُحفظ قبل تصحيحها`, `${num(n.error, lang)} صفًا لن تُحفظ قبل تصحيحها`))}</span><button className="btn btn-primary" disabled={!good || !!busy} onClick={() => void save()}>{busy === "save" ? (good > 20 || kind === "lines" ? <span className="tnum">{tx(`Saving, ${at} of ${good}`, `جارٍ الحفظ، ${num(at, lang)} من ${num(good, lang)}`)}</span> : tx("Saving…", "جارٍ الحفظ…")) : tx(`Save ${good}`, `حفظ ${num(good, lang)}`)}</button></span></div> : undefined}>
      {err && <p className="note note-bad mb-3">{err}</p>}
      {done ? <div className="py-3"><p className="flex items-center gap-2 text-[16px] font-medium text-fg"><Ic n="check" size={19} className="text-accent" />{tx("Saved", "تم الحفظ")}</p><p className="mt-1.5 text-body">{tx(`${done.new} added, ${done.updated} updated, ${done.same} unchanged.`, `أُضيف ${num(done.new, lang)}، وعُدّل ${num(done.updated, lang)}، وبقي ${num(done.same, lang)} كما هو.`)}</p>{done.errors.length > 0 && <p className="mt-1 text-warn">{tx(`${done.errors.length} were not saved.`, `لم يُحفظ ${num(done.errors.length, lang)}.`)}</p>}{bare > 0 && <p className="mt-1 text-warn">{tx(`${driversN(bare, "en")} without hours. They get no trips until you write them.`, `${driversN(bare, lang)} بلا ساعات عمل، ولن تُوزّع عليهم رحلات حتى تكتبها.`)}</p>}</div>
        : !rows ? <>
          {said && <>
            <label className="lbl" htmlFor="said">{tx("Paste their details as they were sent to you", "الصق بياناتهم كما وصلتك")}</label>
            <textarea id="said" className="field min-h-[170px]" value={text} onChange={(e) => setText(e.target.value)} placeholder={tx("Ahmed, bus 1234, Shubra, 8 to 8", "أحمد باص 1234 شبرا من 8 ل 8")} autoFocus />
            <div className="mt-2 flex flex-wrap items-start justify-between gap-3"><p className="min-w-0 flex-1 text-[13px] text-muted">{tx("Name, bus, area and hours, in any order. What is missing can be added later.", "الاسم والباص والمنطقة والساعات بأي ترتيب. وما ينقص يمكن إضافته لاحقًا.")}</p>
              <button className="btn btn-primary" disabled={!text.trim() || !!busy} onClick={() => void readText()}>{busy === "read" ? tx("Reading…", "جارٍ القراءة…") : tx("Review", "راجعهم")}</button></div>
            <p className="mb-2 mt-6 border-t border-line pt-4 text-[13.5px] text-muted">{tx("Or from an Excel file", "أو من ملف Excel")}</p>
          </>}
          <button type="button" className={cx("tr-drop", over && "is-over")} onClick={() => input.current?.click()} onDragOver={(e) => { e.preventDefault(); setOver(true); }} onDragLeave={() => setOver(false)} onDrop={(e) => { e.preventDefault(); setOver(false); void take(e.dataTransfer.files[0]); }} disabled={!!busy}>
            <Ic n="upload" size={22} className="text-muted" /><span className="mt-2 font-medium text-fg">{busy === "read" ? tx(`Reading ${name}…`, `جارٍ قراءة ${name}…`) : tx("Choose the Excel file, or drop it here", "اختر ملف Excel، أو اسحبه إلى هنا")}</span><span className="mt-1 text-[13px] text-muted">{tx("Nothing is saved before you see it.", "لن يُحفظ شيء قبل أن تراجعه.")}</span>
          </button>
          <input ref={input} type="file" accept=".xlsx,.xlsm" hidden onChange={(e) => { void take(e.target.files?.[0]); e.target.value = ""; }} />
          <p className="mt-4 text-[14px]">{tx("Start from the template: ", "ابدأ من النموذج: ")}<button className="link" onClick={() => void download(`/import/${kind}/template`, `${kind}.xlsx`).catch((e) => setErr(e.message))}>{tx("download it", "تنزيل النموذج")}</button></p>
          <p className="mt-1 text-[13px] text-muted">{tx("Arabic or English digits, extra spaces and any phone format are fine. Uploading the same file again only updates, it never repeats.", "تُقبل الأرقام العربية والإنجليزية والمسافات الزائدة وأي شكل لرقم الهاتف. إعادة رفع الملف نفسه تُحدّث البيانات ولا تكررها.")}</p>
        </> : <>
          <div className="mb-3 flex flex-wrap items-center gap-x-4 gap-y-2"><Segmented value={show} onChange={setShow} options={[{ value: "all", label: tx(`All ${rows.length}`, `الكل ${num(rows.length, lang)}`) }, { value: "change", label: tx(`To save ${good}`, `ستُحفظ ${num(good, lang)}`) }, { value: "error", label: tx(`To fix ${n.error}`, `للتصحيح ${num(n.error, lang)}`) }]} /><span className="text-[13px] text-muted">{tx(`${n.new} new, ${n.update} changed, ${n.same} the same`, `${num(n.new, lang)} جديد، ${num(n.update, lang)} تعديل، ${num(n.same, lang)} بلا تغيير`)}{busy === "check" ? tx(", checking…", "، جارٍ الفحص…") : ""}</span></div>
          <div className="tbl-wrap max-h-[54vh] overflow-auto"><table className="tbl tbl-tight">
            <thead><tr><th>{tx("Row", "الصف")}</th><th>{tx("State", "الحالة")}</th>{cols.map((c) => <th key={c[0]}>{tx(c[1], c[2])}</th>)}</tr></thead>
            <tbody>{list.slice(0, 400).map((r) => (
              <tr key={r.row} className={r.status === "error" ? "row-bad align-top" : "align-top"}>
                <td className="tnum text-faint">{num(r.row, lang)}</td>
                <td className="min-w-[150px] !whitespace-normal"><Chip tone={S[r.status][1]}>{S[r.status][0]}</Chip>{[...r.errors, ...r.warnings].map((e, i) => <span key={i} className={cx("mt-1 block text-[13px]", i < r.errors.length ? "text-bad" : "text-warn")}>{lang === "ar" ? e.ar : e.en}</span>)}{r.status === "update" && <span className="mt-1 block text-[13px] text-muted">{r.changes.filter((c) => !/_max$/.test(c.field) || r.changes.length === 1).map((c) => c.field === "stops" ? tx("new stops", "محطات جديدة") : `${label(c.field)}: ${val(c.field, c.from)} ← ${val(c.field, c.to)}`.replace("←", lang === "ar" ? "←" : "→")).join(lang === "ar" ? "، " : ", ")}</span>}</td>
                {cols.map(([f]) => { const bad = r.errors.some((e) => e.field === f), v = r.values[f]; return <td key={f}>{typed || bad || r.status === "error" ? <input aria-label={label(f)} className={cx("field field-sm", f === "hours" ? "min-w-[150px]" : "min-w-[90px]", bad && "!border-bad-solid")} defaultValue={v == null ? "" : String(v)} onBlur={(e) => { if (e.target.value !== (v == null ? "" : String(v))) void check(rows.map((x) => (x === r ? { ...x, values: { ...x.values, [f]: e.target.value } } : x))); }} onKeyDown={(e) => e.key === "Enter" && (e.target as HTMLInputElement).blur()} /> : <bdi>{v == null || v === "" ? <span className="text-faint">–</span> : String(v)}</bdi>}{typed && f === "hours" && r.data?.work_start_min != null && <span className="mt-1 block whitespace-nowrap text-[13px] text-muted">{hoursText(r.data as unknown as Driver, tx, lang)}</span>}</td>; })}
              </tr>
            ))}</tbody>
          </table></div>
          {!list.length && <p className="py-6 text-muted">{tx("Nothing here.", "لا يوجد شيء هنا.")}</p>}
        </>}
    </Dialog>
  );
}
