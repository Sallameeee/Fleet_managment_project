"use client";

import Link from "next/link";
import { useMemo, useState } from "react";
import { Chip, Confirm, Dialog, Empty, Field, Ic, Menu, PageHeader, SearchBox, Switch, num, telHref } from "@/components/ui";
import { useT } from "@/lib/i18n";
import { useToast } from "@/lib/toast";
import { act, fold, match, phoneShow, type Client } from "@/lib/transport";
import { PrefDialog, PrefRow } from "@/components/transport/person";
import { useTransport } from "@/components/transport/store";
import { linesN, tripsN } from "@/components/transport/words";

export default function ClientsPage() {
  const { tx, lang } = useT();
  const { refs, me, reload } = useTransport();
  const toast = useToast();
  const [q, setQ] = useState("");
  const [edit, setEdit] = useState<Client | "new" | null>(null);
  const [note, setNote] = useState<string | null>(null);
  const [gone, setGone] = useState<Client | null>(null);
  const rows = useMemo(() => refs.clients.filter((c) => !fold(q) || match(fold(`${c.name} ${c.contact_name ?? ""} ${c.contact_phone ?? ""}`), fold(q)) > 0).map((c) => { const ls = refs.lines.filter((l) => l.client_id === c.id); return { c, lines: ls.length, trips: ls.reduce((a, l) => a + (refs.runsOf.get(l.id)?.length ?? 0), 0), people: ls.reduce((a, l) => a + (l.expected ?? 0), 0), unknown: ls.some((l) => l.expected == null) }; }).sort((a, b) => b.lines - a.lines), [refs, q]);
  const archive = async () => { try { await act(`/clients/${gone!.id}`, { archived: true }, "PATCH"); await reload(); toast.success(tx("Removed", "أُزيل العميل")); } catch (e) { toast.error((e as Error).message); } setGone(null); };
  return (
    <>
      <PageHeader title={tx("Lines and clients", "الخطوط والعملاء")} meta={<>{linesN(refs.lines.length, lang)}{lang === "ar" ? "، " : ", "}{num(refs.clients.length, lang)} {tx("clients", "عملاء")}</>} actions={me.can_edit && <button className="btn btn-primary" onClick={() => setEdit("new")}><Ic n="plus" size={16} />{tx("New client", "عميل جديد")}</button>} />
      {!refs.clients.length ? <Empty title={tx("No clients yet", "لا يوجد عملاء بعد")} action={me.can_edit && <button className="btn btn-primary" onClick={() => setEdit("new")}>{tx("Add a client", "أضف عميلًا")}</button>}>{tx("A client is a company whose employees you carry.", "العميل هو الشركة التي تنقل موظفيها.")}</Empty> : <>
        <SearchBox value={q} onChange={setQ} placeholder={tx("Search clients", "ابحث في العملاء")} className="mb-2 w-full sm:w-[290px]" />
        <div className="tbl-wrap"><table className="tbl">
          <thead><tr><th>{tx("Client", "العميل")}</th><th className="num">{tx("Lines", "الخطوط")}</th><th className="num">{tx("Employees", "الموظفون")}</th><th>{tx("Contact", "المسؤول")}</th><th>{tx("Sharing a bus", "مشاركة الحافلة")}</th><th /></tr></thead>
          <tbody>{rows.map(({ c, lines, trips, people, unknown }) => (
            <tr key={c.id} className={me.can_edit ? "cursor-pointer" : ""} onClick={() => me.can_edit && setEdit(c)}>
              <td className="min-w-[200px]"><span className="block font-medium text-fg">{c.name}</span>{refs.raw.prefs.filter((p) => p.client_id === c.id && !p.line_id).slice(0, 1).map((p) => <span key={p.id} className="block max-w-[320px] truncate text-[12.5px] text-info">{p.driver_id ? `${refs.driver.get(p.driver_id)?.name}: ` : ""}{p.note ?? { prefer: tx("preferred", "مفضَّل"), avoid: tx("avoid", "يُفضَّل تجنبه"), never: tx("not allowed", "ممنوع"), note: "" }[p.kind]}</span>)}</td>
              <td className="num"><Link href={`/transport/lines?client=${c.id}`} className="link tnum" onClick={(e) => e.stopPropagation()}>{num(lines, lang)}</Link><span className="block text-[12.5px] text-muted">{tripsN(trips, lang)}</span></td>
              <td className="num tnum">{people ? <>{num(people, lang)}{unknown && <span className="text-faint" title={tx("Some lines have no count", "بعض الخطوط بلا عدد")}>+</span>}</> : "–"}</td>
              <td>{c.contact_name || c.contact_phone ? <><bdi className="block">{c.contact_name}</bdi>{telHref(c.contact_phone) && <a className="link text-[12.5px] tnum" dir="ltr" href={telHref(c.contact_phone)!} onClick={(e) => e.stopPropagation()}>{phoneShow(c.contact_phone)}</a>}</> : <span className="text-faint">–</span>}</td>
              <td>{c.allow_mixing ? <Chip tone="info">{tx("Allowed", "مسموح")}</Chip> : <span className="text-muted">{tx("Own employees only", "موظفوه فقط")}</span>}</td>
              <td className="!pe-0 text-end" onClick={(e) => e.stopPropagation()}><span className="row-act"><Menu label={tx("Actions", "إجراءات")} width={210} items={[me.can_edit && { label: tx("Edit", "تعديل"), icon: "edit", onClick: () => setEdit(c) }, me.can_edit && { label: tx("Notes and preferences", "الملاحظات والتفضيلات"), icon: "star", onClick: () => setNote(c.id) }, { label: tx("Monthly report", "التقرير الشهري"), icon: "report", href: `/transport/reports?client=${c.id}` }, me.can_edit && "line", me.can_edit && { label: tx("Remove", "إزالة"), icon: "trash", danger: true, onClick: () => setGone(c) }]} /></span></td>
            </tr>
          ))}</tbody>
        </table></div>
        {!rows.length && <p className="py-8 text-muted">{tx("No client matches.", "لا يوجد عميل مطابق.")}</p>}
      </>}
      {edit && <ClientForm c={edit === "new" ? undefined : edit} onClose={() => setEdit(null)} />}
      {note && <ClientNotes id={note} onClose={() => setNote(null)} />}
      <Confirm open={!!gone} onClose={() => setGone(null)} onConfirm={() => void archive()} title={tx(`Remove ${gone?.name}?`, `إزالة ${gone?.name}؟`)} action={tx("Remove", "إزالة")}><p className="text-body">{tx("Its past trips and reports stay. Its running lines must be stopped or moved to another client first.", "تبقى رحلاته وتقاريره السابقة. يجب إيقاف خطوطه العاملة أو نقلها إلى عميل آخر أولًا.")}</p></Confirm>
    </>
  );
}

function ClientNotes({ id, onClose }: { id: string; onClose: () => void }) {
  const { tx } = useT();
  const { refs } = useTransport();
  const mine = refs.raw.prefs.filter((p) => p.client_id === id);
  const [add, setAdd] = useState(!mine.length);
  if (add) return <PrefDialog client={id} onClose={onClose} />;
  return <Dialog open onClose={onClose} title={refs.client.get(id)?.name} footer={<div className="flex justify-end"><button className="btn btn-line" onClick={() => setAdd(true)}><Ic n="plus" size={15} />{tx("Add another", "إضافة أخرى")}</button></div>}><ul className="divide-y divide-line">{mine.map((p) => <PrefRow key={p.id} p={p} who />)}</ul></Dialog>;
}

function ClientForm({ c, onClose }: { c?: Client; onClose: () => void }) {
  const { tx } = useT();
  const { reload } = useTransport();
  const [v, setV] = useState({ name: c?.name ?? "", contact_name: c?.contact_name ?? "", contact_phone: phoneShow(c?.contact_phone).replace(/ /g, ""), notes: c?.notes ?? "" });
  const [mix, setMix] = useState(!!c?.allow_mixing);
  const [err, setErr] = useState<string | null>(null);
  const [busy, setBusy] = useState(false);
  const set = (k: keyof typeof v) => (e: { target: { value: string } }) => setV((x) => ({ ...x, [k]: e.target.value }));
  const save = async () => { setBusy(true); try { const b = { ...v, contact_name: v.contact_name || null, contact_phone: v.contact_phone || null, notes: v.notes || null, allow_mixing: mix }; await (c ? act(`/clients/${c.id}`, b, "PATCH") : act("/clients", b)); await reload(); onClose(); } catch (e) { setErr((e as Error).message); setBusy(false); } };
  return (
    <Dialog open onClose={onClose} title={c ? tx("Client", "بيانات العميل") : tx("New client", "عميل جديد")} footer={<div className="flex justify-end gap-2"><button className="btn btn-quiet" onClick={onClose}>{tx("Cancel", "إلغاء")}</button><button className="btn btn-primary" disabled={busy || v.name.trim().length < 2} onClick={() => void save()}>{tx("Save", "حفظ")}</button></div>}>
      {err && <p className="note note-bad mb-3">{err}</p>}
      <form className="grid gap-4 sm:grid-cols-2" onSubmit={(e) => { e.preventDefault(); void save(); }}>
        <Field label={tx("Name", "اسم العميل")} className="sm:col-span-2"><input className="field" autoFocus value={v.name} onChange={set("name")} maxLength={120} /></Field>
        <Field label={tx("Contact person", "المسؤول لدى العميل")}><input className="field" value={v.contact_name} onChange={set("contact_name")} /></Field>
        <Field label={tx("Phone", "رقم الهاتف")}><input className="field tnum" dir="ltr" inputMode="tel" value={v.contact_phone} onChange={set("contact_phone")} /></Field>
        <Field label={tx("Notes", "ملاحظات")} className="sm:col-span-2"><textarea className="field min-h-[60px]" value={v.notes} onChange={set("notes")} /></Field>
        <div className="flex items-start gap-3 sm:col-span-2"><Switch checked={mix} onChange={setMix} label={tx("May share a bus", "يُسمح بمشاركة الحافلة")} /><span><span className="block font-medium text-fg">{tx("May share a bus with another client's employees", "يُسمح بمشاركة الحافلة مع موظفي عميل آخر")}</span><span className="block text-[13px] text-muted">{tx("Used only when a line is uncovered and a nearby bus could take its stops. Both clients must allow it.", "يُستخدم فقط عندما يصبح خط بلا تغطية وتستطيع حافلة قريبة أن تتولى محطاته. يجب أن يسمح العميلان بذلك.")}</span></span></div>
        <button type="submit" hidden />
      </form>
    </Dialog>
  );
}
