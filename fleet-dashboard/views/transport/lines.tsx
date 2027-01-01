"use client";

// Each line: when it goes, who usually drives it and in which bus. Its stops,
// people and price are inside it.

import { useSearchParams } from "next/navigation";
import { useEffect, useMemo, useState } from "react";
import { Bus as Plate, Dialog, Empty, Field, Ic, Menu, PageHeader, SearchBox, cx, num } from "@/components/ui";
import { useT } from "@/lib/i18n";
import { useToast } from "@/lib/toast";
import { DAY_ORDER, act, clock, fold, match, weekday, type Line, type Refs } from "@/lib/transport";
import { Filters, Pick } from "@/components/transport/filters";
import { ImportDialog } from "@/components/transport/import";
import { LineEditor } from "@/components/transport/line-editor";
import { PersonDrawer, PrefDialog, PrefRow } from "@/components/transport/person";
import { SiteLines } from "@/components/transport/site-lines";
import { useTransport } from "@/components/transport/store";
import { DirMark, LineName, linesN } from "@/components/transport/words";

export function daysText(d: number[], lang: string): string {
  if (d.length === 7) return lang === "ar" ? "كل يوم" : "Every day";
  if (!d.length) return lang === "ar" ? "بلا أيام" : "No days";
  const o = DAY_ORDER.filter((x) => d.includes(x)), i = o.map((x) => DAY_ORDER.indexOf(x));
  const run = i.every((x, j) => !j || x === i[j - 1] + 1);
  if (o.length === 6) return lang === "ar" ? `كل يوم عدا ${weekday(DAY_ORDER.find((x) => !d.includes(x))!, lang)}` : `Every day except ${weekday(DAY_ORDER.find((x) => !d.includes(x))!, lang)}`;
  if (run && o.length > 2) return lang === "ar" ? `${weekday(o[0], lang)} – ${weekday(o[o.length - 1], lang)}` : `${weekday(o[0], lang)} – ${weekday(o[o.length - 1], lang)}`;
  return o.map((x) => weekday(x, lang, "short")).join(lang === "ar" ? "، " : ", ");
}
type F = "all" | "nodriver" | "nobus" | "nostops" | "nocount" | "off";

export default function LinesPage() {
  const { tx, lang } = useT();
  const { refs, me, reload } = useTransport();
  const toast = useToast();
  const params = useSearchParams();
  const [q, setQ] = useState("");
  const [client, setClient] = useState(params.get("client") ?? "");
  const [f, setF] = useState<F>("all");
  const [sel, setSel] = useState<Set<string>>(new Set());
  const [edit, setEdit] = useState<string | null>(params.get("line") ?? (params.get("new") ? "new" : null));
  const [pop, setPop] = useState<null | "import" | "bulk" | "archive">(null);
  const [note, setNote] = useState<string | null>(null);
  const [who, setWho] = useState<["driver" | "vehicle", string] | null>(null);
  const [n, setN] = useState(120);
  useEffect(() => { const l = params.get("line"); if (l) setEdit(l); }, [params]);
  const has = (l: Line, x: F) => { const rs = refs.runsOf.get(l.id) ?? []; return x === "all" ? l.active : x === "off" ? !l.active : l.active && (x === "nodriver" ? !l.default_driver_id : x === "nobus" ? !l.default_vehicle_id : x === "nostops" ? !rs.some((r) => r.stops_n > 1) : l.expected == null); };
  const base = useMemo(() => { const s = fold(q); return refs.raw.lines.filter((l) => (!client || l.client_id === client) && (!s || match(fold(`${l.name} ${l.code} ${refs.client.get(l.client_id ?? "")?.name ?? ""} ${refs.driver.get(l.default_driver_id ?? "")?.name ?? ""} ${refs.bus.get(l.default_vehicle_id ?? "")?.no ?? ""}`), s) > 0)); }, [refs, client, q]);
  const list = useMemo(() => base.filter((l) => has(l, f)).sort((a, b) => a.code.localeCompare(b.code, "en", { numeric: true })), [base, f]); // eslint-disable-line react-hooks/exhaustive-deps
  const tabs: [F, string][] = [["all", tx("Running", "تعمل")], ["nodriver", tx("No usual driver", "بلا سائق معتاد")], ["nobus", tx("No usual bus", "بلا حافلة معتادة")], ["nostops", tx("No stops", "بلا محطات")], ["nocount", tx("People unknown", "عدد الموظفين غير معروف")], ["off", tx("Stopped", "متوقفة")]];
  const bulk = async (set: object, ok: string) => { try { await act("/lines/bulk", { ids: [...sel], set }); await reload(); toast.success(ok); setSel(new Set()); setPop(null); } catch (e) { toast.error((e as Error).message); } };
  const one = (id: string, on: boolean) => setSel((s) => { const x = new Set(s); if (on) x.add(id); else x.delete(id); return x; });
  return (
    <>
      <PageHeader title={tx("Lines and clients", "الخطوط والعملاء")} meta={refs.lines.length ? linesN(refs.lines.length, lang) : undefined}
        actions={me.can_edit && <><Menu label={tx("More", "المزيد")} button={<><span>{tx("More", "المزيد")}</span><Ic n="chevron" size={14} /></>} items={[{ label: tx("Add from Excel", "إضافة من Excel"), icon: "upload", onClick: () => setPop("import") }, { label: tx("Add a note or preference", "إضافة ملاحظة أو تفضيل"), icon: "star", onClick: () => setNote("") }]} />{refs.raw.lines.length > 0 && <button className="btn btn-primary" onClick={() => setEdit("new")}><Ic n="plus" size={16} />{tx("New line", "خط جديد")}</button>}</>} />
      {refs.sites.length > 0 && <SiteLines />}
      {!refs.raw.lines.length ? !refs.sites.length && <Empty className="tr-none" title={tx("No lines yet", "لا توجد خطوط بعد")} action={me.can_edit && <button className="btn btn-primary" onClick={() => setEdit("new")}>{tx("Add the first line", "أضف أول خط")}</button>}>{tx("A line has a client, days, a time and stops. The daily plan is made from them.", "لكل خط عميل وأيام وموعد ومحطات، ومنها تُبنى الخطة اليومية.")}</Empty> : <>
        <div className="tr-bar">
          <SearchBox value={q} onChange={setQ} placeholder={tx("Line, code, client or driver", "خط أو كود أو عميل أو سائق")} className="w-full sm:w-[300px]" />
          <Filters n={Number(f !== "all") + Number(!!client)} onClear={() => { setF("all"); setClient(""); }}>
            <Pick label={tx("Show", "اعرض")} value={f === "all" ? "" : f} onChange={(v) => setF((v || "all") as F)} all={tx("Running lines", "الخطوط العاملة")} options={tabs.filter(([k]) => k !== "all" && (k === f || base.some((l) => has(l, k)))).map(([k, l]) => ({ id: k, label: `${l} (${num(base.filter((x) => has(x, k)).length, lang)})` }))} />
            <Pick label={tx("Client", "العميل")} value={client} onChange={setClient} all={tx("All clients", "كل العملاء")} options={refs.clients.map((c) => ({ id: c.id, label: c.name }))} />
          </Filters>
          {client && <p className="text-[13.5px] text-muted"><bdi className="text-body">{refs.client.get(client)?.name}</bdi> <button className="link ms-2" onClick={() => setClient("")}>{tx("Clear", "مسح")}</button></p>}
        </div>
        <div className="tbl-wrap"><table className="tbl">
          <thead><tr>{me.can_edit && <th className="w-[34px]"><input type="checkbox" aria-label={tx("All", "الكل")} checked={!!list.length && list.every((l) => sel.has(l.id))} onChange={(e) => setSel(e.target.checked ? new Set(list.map((l) => l.id)) : new Set())} /></th>}<th>{tx("Line", "الخط")}</th><th>{tx("Departures", "مواعيد التحرك")}</th><th>{tx("Days", "الأيام")}</th><th>{tx("Usual driver", "السائق المعتاد")}</th><th>{tx("Bus", "الحافلة")}</th><th /></tr></thead>
          <tbody>{list.slice(0, n).map((l) => {
            const rs = [...(refs.runsOf.get(l.id) ?? [])].sort((a, b) => a.depart_min - b.depart_min), d = refs.driver.get(l.default_driver_id ?? ""), b = refs.bus.get(l.default_vehicle_id ?? ""), prefs = refs.raw.prefs.filter((p) => p.line_id === l.id).length, stops = rs.find((r) => r.stops_n > 1)?.stops_n;
            return (
              <tr key={l.id} className="cursor-pointer" onClick={() => setEdit(l.id)}>
                {me.can_edit && <td onClick={(e) => e.stopPropagation()}><input type="checkbox" aria-label={l.name} checked={sel.has(l.id)} onChange={(e) => one(l.id, e.target.checked)} /></td>}
                <td className="min-w-[210px]"><LineName name={l.name} client={refs.client.get(l.client_id ?? "")?.name ?? tx("No client", "بلا عميل")} code={l.code} /></td>
                <td className="whitespace-nowrap">{rs.length ? <span className="flex items-center gap-4 tnum">{rs.slice(0, 2).map((r) => <span key={r.id} className="inline-flex items-center gap-1.5"><DirMark d={r.direction} />{clock(r.depart_min, lang)}</span>)}{rs.length > 2 && <span className="text-[13px] text-muted">{tx(`+${rs.length - 2}`, `و${num(rs.length - 2, lang)} غيرها`)}</span>}</span> : <span className="text-warn">{tx("No time", "بلا موعد")}</span>}{!stops && <span className="block text-[13px] text-warn">{tx("No stops", "بلا محطات")}</span>}</td>
                <td className="whitespace-nowrap">{daysText(l.days, lang)}</td>
                <td className="min-w-[150px]" onClick={(e) => e.stopPropagation()}>{d ? <button className="tr-cell -mx-1.5 px-1.5" onClick={() => setWho(["driver", d.id])}><bdi className="truncate">{d.name}</bdi></button> : <span className="text-warn">{tx("None", "لا يوجد")}</span>}</td>
                <td onClick={(e) => e.stopPropagation()}>{b ? <button onClick={() => setWho(["vehicle", b.id])}><Plate n={b.no} /></button> : <span className="text-warn">–</span>}</td>
                <td className="!pe-0 text-end" onClick={(e) => e.stopPropagation()}><span className="inline-flex items-center gap-1.5">{prefs > 0 && <span title={tx("Has notes or preferences", "عليه ملاحظات أو تفضيلات")} className="text-info"><Ic n="star" size={14} /></span>}{me.can_edit && <span className="row-act"><Menu label={tx("Actions", "إجراءات")} width={210} items={[{ label: tx("Edit", "تعديل"), icon: "edit", onClick: () => setEdit(l.id) }, { label: tx("Note or preference", "ملاحظة أو تفضيل"), icon: "star", onClick: () => setNote(l.id) }, { label: tx("Its trips", "رحلاته"), icon: "trips", href: `/transport/trips?line=${l.id}` }, "line", { label: l.active ? tx("Stop the line", "إيقاف الخط") : tx("Run it again", "إعادة تشغيله"), icon: "mute", onClick: async () => { try { await act(`/lines/${l.id}`, { active: !l.active }, "PATCH"); await reload(); toast.success(l.active ? tx("Stopped", "أُوقف الخط") : tx("Running again", "عاد الخط إلى العمل")); } catch (e) { toast.error((e as Error).message); } } }]} /></span>}</span></td>
              </tr>
            );
          })}</tbody>
        </table></div>
        {!list.length && <p className="py-8 text-muted">{tx("No line matches.", "لا يوجد خط مطابق.")}</p>}
        {list.length > n && <button className="btn btn-line mt-4" onClick={() => setN(n + 200)}>{tx(`Show ${list.length - n} more`, `اعرض ${num(list.length - n, lang)} غيرها`)}</button>}
      </>}
      {sel.size > 0 && <div className="tr-bulk"><span className="font-medium tnum">{linesN(sel.size, lang)}</span><button className="btn btn-line btn-sm" onClick={() => setPop("bulk")}>{tx("Edit together", "تعديل معًا")}</button><button className="btn btn-line btn-sm" onClick={() => void bulk({ active: f === "off" }, f === "off" ? tx("Running again", "عادت إلى العمل") : tx("Stopped", "أُوقفت"))}>{f === "off" ? tx("Run again", "إعادة تشغيل") : tx("Stop them", "إيقافها")}</button><button className="btn btn-icon btn-sm" onClick={() => setSel(new Set())} aria-label={tx("Clear", "إلغاء التحديد")}><Ic n="close" size={16} /></button></div>}
      {pop === "bulk" && <BulkDialog refs={refs} count={sel.size} onClose={() => setPop(null)} onSave={(s) => void bulk(s, tx("Saved", "تم الحفظ"))} admin={me.can_admin} />}
      {pop === "import" && <ImportDialog kind="lines" onClose={() => setPop(null)} />}
      {edit && <LineEditor id={edit === "new" ? undefined : edit} client={client || undefined} onClose={() => setEdit(null)} />}
      {note !== null && <Notes line={note || undefined} onClose={() => setNote(null)} />}
      {who && <PersonDrawer kind={who[0]} id={who[1]} onClose={() => setWho(null)} />}
    </>
  );
}

function Notes({ line, onClose }: { line?: string; onClose: () => void }) {
  const { tx } = useT();
  const { refs } = useTransport();
  const [add, setAdd] = useState(!line || !refs.raw.prefs.some((p) => p.line_id === line));
  if (add) return <PrefDialog line={line} onClose={onClose} />;
  return <Dialog open onClose={onClose} title={refs.line.get(line!)?.name} footer={<div className="flex justify-end"><button className="btn btn-line" onClick={() => setAdd(true)}><Ic n="plus" size={15} />{tx("Add another", "إضافة أخرى")}</button></div>}><ul className="divide-y divide-line">{refs.raw.prefs.filter((p) => p.line_id === line).map((p) => <PrefRow key={p.id} p={p} who />)}</ul></Dialog>;
}

function BulkDialog({ refs, count, onClose, onSave, admin }: { refs: Refs; count: number; onClose: () => void; onSave: (s: object) => void; admin: boolean }) {
  const { tx, lang } = useT();
  const [v, setV] = useState({ client_id: "", shift_id: "", expected: "", min_seats: "", price: "" });
  const [days, setDays] = useState<number[] | null>(null);
  const set = (k: keyof typeof v) => (e: { target: { value: string } }) => setV((x) => ({ ...x, [k]: e.target.value }));
  const out: Record<string, unknown> = Object.fromEntries(Object.entries(v).filter(([, x]) => x !== "").map(([k, x]) => [k, k.endsWith("_id") ? x : Number(x)]));
  if (days) out.days = days;
  return (
    <Dialog open onClose={onClose} title={tx(`Edit ${linesN(count, "en")} together`, `تعديل ${linesN(count, lang)} معًا`)} footer={<div className="flex justify-end gap-2"><button className="btn btn-quiet" onClick={onClose}>{tx("Cancel", "إلغاء")}</button><button className="btn btn-primary" disabled={!Object.keys(out).length} onClick={() => onSave(out)}>{tx("Save", "حفظ")}</button></div>}>
      <p className="mb-4 text-[13.5px] text-muted">{tx("Only what you fill in changes.", "يتغير ما تملؤه فقط.")}</p>
      <div className="grid gap-4 sm:grid-cols-2">
        <Field label={tx("Client", "العميل")}><select className="field" value={v.client_id} onChange={set("client_id")}><option value="">{tx("No change", "بلا تغيير")}</option>{refs.clients.map((c) => <option key={c.id} value={c.id}>{c.name}</option>)}</select></Field>
        <Field label={tx("Shift", "الوردية")}><select className="field" value={v.shift_id} onChange={set("shift_id")}><option value="">{tx("No change", "بلا تغيير")}</option>{refs.raw.shifts.map((s) => <option key={s.id} value={s.id}>{s.name}</option>)}</select></Field>
        <Field label={tx("People expected", "عدد الموظفين المتوقع")}><input className="field" type="number" min={0} max={120} value={v.expected} onChange={set("expected")} /></Field>
        <Field label={tx("Seats needed", "المقاعد المطلوبة")}><input className="field" type="number" min={1} max={120} value={v.min_seats} onChange={set("min_seats")} /></Field>
        {admin && <Field label={tx("Price per trip", "سعر الرحلة")}><input className="field" type="number" min={0} value={v.price} onChange={set("price")} /></Field>}
      </div>
      <p className="lbl mt-4">{tx("Runs on", "أيام التشغيل")}</p>
      <div className="mt-1.5 flex flex-wrap gap-1.5">{DAY_ORDER.map((d) => <button key={d} type="button" aria-pressed={!!days?.includes(d)} className={cx("tr-day", days?.includes(d) && "is-on")} onClick={() => setDays((x) => (!x ? [d] : x.includes(d) ? x.filter((y) => y !== d) : [...x, d]))}>{weekday(d, lang)}</button>)}</div>
    </Dialog>
  );
}
