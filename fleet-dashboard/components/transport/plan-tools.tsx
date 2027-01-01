"use client";

// The tools around the plan: copy another day or a template, one extra trip,
// a message to one driver, who changed what, and (out of the main way) paste a
// list or ask for a filled-in proposal. Each one shows what it would do first.

import { useEffect, useMemo, useState } from "react";
import { Bus as Plate, Chip, Dialog, Drawer, Empty, Field, Ic, Segmented, Sk, cx, num, telHref } from "@/components/ui";
import { useT } from "@/lib/i18n";
import { fmtDateTime, fmtTime } from "@/lib/time";
import { useToast } from "@/lib/toast";
import { act, addDays, api, clock, dayName, dow, fromInput, phoneShow, shortName, type Change, type Dir, type Refs, type Row } from "@/lib/transport";
import { DiffList, WaBubble, type WaDriver } from "./plan-publish";
import { useGet, useTransport, type Plan } from "./store";
import { LineName, Told, dirWord, driversN, fleet, linesN, tripsN, whyText } from "./words";

const Foot = ({ note, children }: { note?: React.ReactNode; children: React.ReactNode }) => (
  <div className="flex flex-wrap items-center justify-between gap-3"><p className="text-[13px] text-muted">{note}</p><div className="flex gap-2">{children}</div></div>
);
const sep = (l: string) => (l === "ar" ? "، " : ", ");

/* --------------------------------------------- like another day, or saved --- */
type Like = { changes: Change[]; off: { id: string; driver_id?: string; vehicle_id?: string }[]; same: number; missing: number };
export function CopyDialog({ plan, onClose, start }: { plan: Plan; onClose: () => void; start?: "templates" | "days" }) {
  const { tx, lang } = useT();
  const toast = useToast();
  const { refs } = useTransport();
  const days = useGet<{ days: { plan_date: string; published_at: string }[] }>("/plan-days");
  const tpls = useGet<{ templates: { id: string; name: string; note: string | null; n: number }[] }>("/templates");
  const [tab, setTab] = useState<"days" | "templates">(start ?? "days");
  const [pick, setPick] = useState<{ id: string; label: string; tpl: boolean } | null>(null);
  const [res, setRes] = useState<Like | null>(null);
  const [busy, setBusy] = useState(false);
  const [error, setError] = useState<string | null>(null);
  const [name, setName] = useState("");
  useEffect(() => {
    setRes(null);
    setError(null);
    if (!pick) return;
    let on = true;
    api<Like>(`/plan/${plan.day}/like`, { method: "POST", body: pick.tpl ? { template_id: pick.id } : { from_date: pick.id } }).then((r) => on && setRes(r)).catch((e) => on && setError(e.message));
    return () => { on = false; };
  }, [pick, plan.day]);
  const list = (days.data?.days ?? []).filter((d) => d.plan_date !== plan.day);
  const near = [
    { d: addDays(plan.day, -1), label: tx("The day before", "اليوم السابق") },
    { d: addDays(plan.day, -7), label: tx("Same day last week", "اليوم نفسه الأسبوع الماضي") },
  ].filter((x) => list.some((l) => l.plan_date === x.d));
  const items = (res?.changes ?? []).map((c) => { const r = plan.byId.get(c.id!)!; return { r: { ...r, ...c.set } as Row, was: r as Partial<Row> }; }).filter((x) => x.r.id);
  const option = (id: string, label: React.ReactNode, sub: React.ReactNode, tpl: boolean, text: string, extra?: React.ReactNode) => (
    <div key={id} className={cx("group flex items-center rounded-[6px]", pick?.id === id ? "bg-hover" : "hover:bg-hover")}>
      <button type="button" className="min-w-0 flex-1 px-3 py-2 text-start" onClick={() => setPick({ id, label: text, tpl })}><span className="block truncate text-fg">{label}</span><span className="block truncate text-[13px] text-muted">{sub}</span></button>{extra}
    </div>
  );
  return (
    <Dialog open onClose={onClose} size="xl" title={tx("Copy into this day", "النسخ إلى هذا اليوم")} footer={
      <Foot note={res && tx(`${res.same} trips already match${res.off.length ? `, ${res.off.length} left empty because someone is off` : ""}.`, `${num(res.same, lang)} رحلة مطابقة أصلًا${res.off.length ? `، و${num(res.off.length, lang)} تُترك فارغة لأن السائق أو الحافلة غير متاح` : ""}.`)}>
        <button className="btn btn-quiet" onClick={onClose}>{tx("Close", "إغلاق")}</button>
        <button className="btn btn-primary" disabled={!res?.changes.length || busy} onClick={async () => { setBusy(true); const ok = await plan.change(res!.changes, { source: pick!.tpl ? "template" : "copy", note: pick!.label, say: tx("Copied. Undo brings back what was here.", "تم النسخ. يمكنك التراجع لإعادة ما كان هنا.") }); setBusy(false); if (ok) onClose(); }}>{res ? tx(`Apply ${res.changes.length} changes`, `طبّق ${num(res.changes.length, lang)} تغييرًا`) : tx("Apply", "طبّق")}</button>
      </Foot>}>
      <div className="grid gap-5 md:grid-cols-[280px_minmax(0,1fr)]">
        <div>
          <Segmented value={tab} onChange={setTab} options={[{ value: "days", label: tx("Another day", "يوم آخر") }, { value: "templates", label: tx("Saved plans", "خطط محفوظة") }]} />
          <div className="mt-2 max-h-[46vh] space-y-0.5 overflow-y-auto">
            {tab === "days" ? (days.data ? <>{near.map((x) => option(x.d, x.label, dayName(x.d, lang), false, x.label))}{near.length > 0 && <div className="!my-2 border-t border-line" />}{list.map((d) => option(d.plan_date, dayName(d.plan_date, lang), tx("Published ", "نُشرت ") + fmtDateTime(d.published_at, lang), false, dayName(d.plan_date, lang)))}{!list.length && <p className="p-3 text-[13px] text-muted">{tx("No published day yet.", "لا يوجد يوم منشور بعد.")}</p>}</> : <div className="space-y-3 p-3"><Sk /><Sk w="70%" /><Sk w="80%" /></div>)
              : <>
                {(tpls.data?.templates ?? []).map((t) => option(t.id, t.name, t.note ?? tx(`${t.n} trips`, `${num(t.n, lang)} رحلة`), true, t.name, <button className="btn btn-icon btn-sm me-1 opacity-0 group-hover:opacity-100" aria-label={tx("Delete", "حذف")} onClick={async () => { await act(`/templates/${t.id}`, undefined, "DELETE"); void tpls.reload(); }}><Ic n="trash" size={14} /></button>))}
                {tpls.data && !tpls.data.templates.length && <p className="px-3 py-3 text-[13px] text-muted">{tx("Save a plan you use again: Fridays, Ramadan, exam days.", "احفظ خطة تتكرر عندك: الجمعة، رمضان، أيام الامتحانات.")}</p>}
                <form className="flex gap-2 border-t border-line p-3" onSubmit={async (e) => { e.preventDefault(); if (!name.trim()) return; try { await act("/templates", { name, from_date: plan.day }); setName(""); toast.success(tx("Saved", "تم الحفظ")); void tpls.reload(); } catch (x) { toast.error((x as Error).message); } }}>
                  <input className="field field-sm" value={name} onChange={(e) => setName(e.target.value)} placeholder={tx("Save this day as…", "احفظ هذا اليوم باسم…")} /><button className="btn btn-line btn-sm" disabled={!name.trim()}>{tx("Save", "حفظ")}</button>
                </form>
              </>}
          </div>
        </div>
        <div className="min-h-[260px] border-line md:border-s md:ps-5">
          {error ? <p className="note note-bad">{error}</p> : !pick ? <p className="py-10 text-muted">{tx("Choose a day or a saved plan to see what it would change here.", "اختر يومًا أو خطة محفوظة لترى ما ستغيّره هنا.")}</p> : !res ? <div className="space-y-4 py-4">{[1, 2, 3, 4].map((i) => <Sk key={i} w={`${90 - i * 8}%`} />)}</div>
            : items.length ? <DiffList items={items} refs={refs} sent={false} /> : <p className="py-10 text-muted">{tx("This day already looks like it.", "هذا اليوم مطابق له بالفعل.")}</p>}
        </div>
      </div>
    </Dialog>
  );
}

/* ----------------------------------------------------------- an extra trip --- */
export function ExtraDialog({ plan, onClose }: { plan: Plan; onClose: () => void }) {
  const { tx, lang } = useT();
  const { refs } = useTransport();
  const [line, setLine] = useState("");
  const [dir, setDir] = useState<Dir>("in");
  const [time, setTime] = useState("08:00");
  const [name, setName] = useState("");
  const [did, setDid] = useState("");
  const [vid, setVid] = useState("");
  const [n, setN] = useState("");
  const L = refs.line.get(line), runs = refs.runsOf.get(line) ?? [];
  useEffect(() => { if (L) { setDid(""); setVid(""); setN(L.expected ? String(L.expected) : ""); } }, [L]);
  const save = async () => {
    const m = fromInput(time);
    if (!L || m === null) return;
    const ok = await plan.change([{ new: { line_id: line, direction: dir, depart_min: m, name: name.trim() || null, driver_id: did || null, vehicle_id: vid || null, expected: n ? Number(n) : null } }], { source: "extra", say: tx("The trip was added", "أُضيفت الرحلة") });
    if (ok) onClose();
  };
  return (
    <Dialog open onClose={onClose} title={tx("Extra trip on this day", "رحلة إضافية في هذا اليوم")} footer={<Foot><button className="btn btn-quiet" onClick={onClose}>{tx("Cancel", "إلغاء")}</button><button className="btn btn-primary" disabled={!L} onClick={save}>{tx("Add the trip", "أضف الرحلة")}</button></Foot>}>
      <div className="grid gap-4 sm:grid-cols-2">
        <Field label={tx("On the road of", "على مسار خط")} className="sm:col-span-2">
          <select className="field" value={line} onChange={(e) => setLine(e.target.value)}><option value="">{tx("Choose a line", "اختر الخط")}</option>{refs.lines.map((l) => <option key={l.id} value={l.id}>{l.name}{sep(lang)}{refs.client.get(l.client_id ?? "")?.name}</option>)}</select>
        </Field>
        <div><span className="lbl">{tx("Direction", "الاتجاه")}</span><Segmented value={dir} onChange={setDir} options={(["in", "out"] as Dir[]).filter((d) => !runs.length || runs.some((r) => r.direction === d)).map((d) => ({ value: d, label: dirWord(d, tx) }))} /></div>
        <Field label={tx("Departure", "موعد التحرك")}><input type="time" className="field" value={time} onChange={(e) => setTime(e.target.value)} /></Field>
        <Field label={tx("Name", "اسم الرحلة")} hint={tx("Leave it empty to use the line's name.", "اتركه فارغًا لاستخدام اسم الخط.")} className="sm:col-span-2"><input className="field" value={name} onChange={(e) => setName(e.target.value)} maxLength={80} placeholder={tx("For example: training day", "مثال: يوم تدريب")} /></Field>
        <Field label={tx("Driver", "السائق")}><select className="field" value={did} onChange={(e) => { setDid(e.target.value); const u = refs.own(e.target.value); if (u && !vid) setVid(u); }}><option value="">{tx("Later, from the plan", "لاحقًا من الخطة")}</option>{refs.drivers.filter((d) => !refs.driverOff(d.id, plan.day)).map((d) => <option key={d.id} value={d.id}>{d.name}</option>)}</select></Field>
        <Field label={tx("Bus", "الحافلة")}><select className="field" value={vid} onChange={(e) => setVid(e.target.value)}><option value="">{tx("Later, from the plan", "لاحقًا من الخطة")}</option>{refs.buses.filter((b) => !refs.busOff(b.id, plan.day)).map((b) => <option key={b.id} value={b.id}>{b.no}{b.seats ? tx(` (${b.seats} seats)`, ` (${num(b.seats, lang)} مقعدًا)`) : ""}</option>)}</select></Field>
        <Field label={tx("People expected", "عدد الموظفين المتوقع")}><input className="field" inputMode="numeric" value={n} onChange={(e) => setN(e.target.value.replace(/\D/g, ""))} /></Field>
      </div>
    </Dialog>
  );
}

/* --------------------------------------------- one driver: message, remind --- */
export function DriverMessage({ day, did, onClose, kind, plan }: { day: string; did: string; onClose: () => void; kind?: "publish" | "reminder" | "change"; plan?: Plan }) {
  const { tx, lang } = useT();
  const toast = useToast();
  const { refs, me } = useTransport();
  const [k, setK] = useState<"publish" | "reminder" | "change">(kind ?? "publish");
  const { data, reload } = useGet<WaDriver>(`/plan/${day}/whatsapp/${did}?kind=${k}`);
  const d = refs.driver.get(did);
  const mine = plan?.rows.filter((r) => r.driver_id === did && r.status === "planned") ?? [];
  const tel = telHref(d?.phone);
  const word: Record<string, [string, string]> = { sent: ["Sent", "أُرسلت"], delivered: ["Delivered", "وصلت"], read: ["Read", "قُرئت"], failed: ["Failed", "لم تُرسل"], inactive: ["Not sent: WhatsApp is not connected", "لم تُرسل: واتساب غير مربوط"], opened: ["Opened on the office's WhatsApp", "فُتحت على واتساب المكتب"], copied: ["Copied by the office", "نسخها المكتب"], marked_sent: ["Marked as sent by the office", "علّمها المكتب مُرسلة"], unmarked: ["The sent mark was removed", "أُزيلت علامة الإرسال"] };
  return (
    <Dialog open onClose={onClose} title={<bdi>{d?.name}</bdi>} footer={
      <Foot note={data?.link.held ? tx("Confirm the day on the plan page first, then send his message.", "أكّد توزيع اليوم من صفحة الخطة أولًا، ثم أرسل رسالته.") : data && !data.channel.active ? tx("Opens your own WhatsApp with this text ready. We record that it was opened, not that it was sent.", "يفتح واتساب عندك والنص جاهز. نسجّل أنه فُتح، لا أنه أُرسل.") : undefined}>
        {tel && <a className="btn btn-line" href={tel}><Ic n="phone" size={15} />{tx("Call", "اتصال")}</a>}
        {me.can_edit && data?.link.url && <a className="btn btn-primary" target="_blank" rel="noreferrer" href={data.link.url} onClick={() => { void act(`/plan/${day}/whatsapp/${did}/opened?kind=${k}`).then(reload); }}>{tx("Open in WhatsApp", "افتح في واتساب")}</a>}
      </Foot>}>
      <div className="mb-3 flex flex-wrap items-center gap-x-4 gap-y-2 text-[13px] text-muted">
        <bdi className="tnum" dir="ltr">{phoneShow(d?.phone)}</bdi>
        {mine[0] && <Told r={mine.find((r) => !r.confirmed_at) ?? mine[0]} />}
        {me.can_edit && mine.some((r) => r.pub && !r.confirmed_at) && <>
          <button className="link" onClick={async () => { try { const r = await act(`/plan/${day}/remind`, { driver_ids: [did] }); const p = r.push as { devices: number }; toast.success(p.devices ? tx("Reminder sent to the phone", "وصل التذكير إلى هاتفه") : tx("It will show when the driver opens the app. The phone does not receive notifications yet.", "سيظهر عند فتح التطبيق. هاتفه لا يستقبل الإشعارات بعد.")); void reload(); } catch (e) { toast.error((e as Error).message); } }}>{tx("Remind in the app", "ذكّره في التطبيق")}</button>
          <button className="link" onClick={async () => { for (const r of mine.filter((x) => x.pub && !x.confirmed_at)) await act(`/plan/${day}/rows/${r.id}/confirm-by-phone`); void plan?.reload(); toast.success(tx("Recorded as confirmed by phone", "سُجّل كتأكيد عبر الهاتف")); onClose(); }}>{tx("Confirmed by phone", "أكّد هاتفيًا")}</button>
        </>}
      </div>
      <Segmented value={k} onChange={setK} options={[{ value: "publish", label: tx("Schedule", "الجدول") }, { value: "change", label: tx("Change", "تعديل") }, { value: "reminder", label: tx("Reminder", "تذكير") }]} />
      <div className="mt-3">{data ? <WaBubble text={data.link.text} /> : <div className="space-y-2 py-6"><Sk w="70%" /><Sk w="55%" /></div>}</div>
      {!!data?.log.length && <ul className="mt-4 divide-y divide-line text-[13px]">{data.log.map((m, i) => <li key={i} className="flex justify-between gap-4 py-1.5"><span>{tx(...(word[m.status] ?? [m.status, m.status]))}</span><span className="text-muted tnum">{fmtDateTime(m.created_at, lang)}</span></li>)}</ul>}
    </Dialog>
  );
}

/* ------------------------------------------------------- who changed what --- */
type Chg = { id: number; plan_id: string; batch_id: string; actor_name: string | null; source: string; note: string | null; before: Partial<Row> | null; after: Partial<Row> | null; at: string; reverted_by: string | null };
export function HistoryDrawer({ day, rowIds, title, onClose, plan }: { day: string; rowIds?: string[]; title?: string; onClose: () => void; plan: Plan }) {
  const { tx, lang } = useT();
  const { refs, me } = useTransport();
  const { data, error, reload } = useGet<{ changes: Chg[] }>(`/plan/${day}/history${rowIds?.length === 1 ? `?row=${rowIds[0]}` : ""}`);
  const batches = useMemo(() => {
    const ids = rowIds ? new Set(rowIds) : null;
    const m = new Map<string, Chg[]>();
    for (const c of data?.changes ?? []) if ((!ids || ids.has(c.plan_id)) && c.source !== "driver" && c.source !== "system") m.set(c.batch_id, [...(m.get(c.batch_id) ?? []), c]);
    return [...m];
  }, [data, rowIds]);
  const src: Record<string, [string, string]> = { publish: ["Published", "نشر الخطة"], prepare: ["The plan was prepared", "جُهّزت الخطة"], swap: ["Swap", "تبديل"], clear: ["Cleared", "إفراغ"], copy: ["Copied from another day", "نسخ من يوم آخر"], template: ["From a saved plan", "من خطة محفوظة"], paste: ["From a pasted list", "من قائمة ملصقة"], auto: ["Filled automatically", "ملء تلقائي"], revert: ["Undo", "تراجع"], extra: ["Extra trip", "رحلة إضافية"], cover: ["Covering the line", "تغطية الخط"], bulk: ["Several lines at once", "عدة خطوط معًا"], sheet: ["Uploaded a sheet", "رفع شيت"], sheet_undo: ["Took a sheet out", "إلغاء شيت"], split: ["Divided a trip", "تقسيم رحلة"], join: ["Joined two trips", "دمج رحلتين"], zones: ["A zone was renamed", "تغيير اسم منطقة"] };
  const say = (c: Chg) => {
    const a = c.after ?? {}, b = c.before ?? {}, r = plan.byId.get(c.plan_id);
    const out: string[] = [];
    if ("driver_id" in a) out.push(`${shortName(refs.driver.get(b.driver_id ?? "")?.name) || tx("nobody", "بلا سائق")} ← ${shortName(refs.driver.get(a.driver_id ?? "")?.name) || tx("nobody", "بلا سائق")}`);
    if ("vehicle_id" in a) out.push(`${tx("bus", fleet(refs).bus)} ${refs.bus.get(b.vehicle_id ?? "")?.no ?? "–"} ← ${refs.bus.get(a.vehicle_id ?? "")?.no ?? "–"}`);
    if ("depart_min" in a) out.push(`${clock(b.depart_min, lang)} ← ${clock(a.depart_min, lang)}`);
    if ("status" in a) out.push(a.status === "cancelled" ? tx("cancelled", "إلغاء") : tx("running again", "إعادة تشغيل"));
    return { name: refs.nameOf(r), dir: r?.direction, text: (lang === "ar" ? out : out.map((x) => x.split(" ← ").join(" → "))).join(sep(lang)) };
  };
  return (
    <Drawer open onClose={onClose} title={title ?? tx("Changes to this plan", "التغييرات على هذه الخطة")}>
      {error ? <p className="note note-bad">{error}</p> : !data ? <div className="space-y-4">{[1, 2, 3, 4, 5].map((i) => <Sk key={i} w={`${95 - i * 6}%`} />)}</div> : !batches.length ? <Empty title={tx("No changes yet", "لا توجد تغييرات بعد")} /> : (
        <ol className="divide-y divide-line">
          {batches.map(([id, cs]) => {
            const s = src[cs[0].source], shown = cs.map((c) => ({ c, ...say(c) })).filter((x) => x.text);
            const undone = cs.every((c) => c.reverted_by);
            return (
              <li key={id} className={cx("py-3", undone && "opacity-55")}>
                <div className="flex items-baseline justify-between gap-3 text-[13px]"><span className="text-fg"><bdi className="font-medium">{cs[0].actor_name ?? tx("The system", "النظام")}</bdi>{s ? <span className="text-muted">{sep(lang)}{tx(...s)}{cs[0].note && cs[0].note !== "answer" && cs[0].source !== "publish" ? `: ${cs[0].note}` : ""}</span> : null}</span><span className="shrink-0 text-muted tnum">{fmtDateTime(cs[0].at, lang)}</span></div>
                {cs[0].source === "sheet" || cs[0].source === "sheet_undo" ? <p className="text-[13px] text-muted">{tripsN(cs.length, lang)}</p> : cs[0].source === "publish" ? <p className="text-[13px] text-muted">{driversN(new Set(cs.map((c) => plan.byId.get(c.plan_id)?.driver_id)).size, lang)}</p> : (
                  <ul className="mt-1 space-y-0.5 text-[13px]">{shown.slice(0, 5).map((x) => <li key={x.c.id} className="truncate"><span className="text-body">{x.name}</span><span className="text-muted">{sep(lang)}{x.text}</span></li>)}{shown.length > 5 && <li className="text-muted">{tx(`and ${shown.length - 5} more`, `و${num(shown.length - 5, lang)} غيرها`)}</li>}</ul>
                )}
                {me.can_edit && !undone && !["publish", "prepare", "sheet", "sheet_undo", "zones"].includes(cs[0].source) && <button className="link mt-1 text-[13px]" onClick={async () => { try { await act(`/plan/${day}/revert`, { batch: id }); await plan.reload(); void reload(); } catch { void reload(); } }}>{tx("Undo this", "تراجع عن هذا")}</button>}
              </li>
            );
          })}
        </ol>
      )}
    </Drawer>
  );
}

/* ----------------------------------------------- secondary: paste a list --- */
type Hit = { id: string | null; conf: "sure" | "likely" | "unsure" | "unknown"; text: string; alts: { id: string; name: string }[] } | null;
type Item = { n: number; text: string; time: number | null; direction: Dir | null; bus: Hit; line: Hit; driver: Hit; state?: string; skip?: boolean };
export function PasteDialog({ plan, onClose }: { plan: Plan; onClose: () => void }) {
  const { tx, lang } = useT();
  const { refs } = useTransport();
  const [text, setText] = useState("");
  const [items, setItems] = useState<Item[] | null>(null);
  const [busy, setBusy] = useState(false);
  const [error, setError] = useState<string | null>(null);
  const read = async () => {
    setBusy(true); setError(null);
    try { setItems((await api<{ items: Item[] }>(`/plan/${plan.day}/paste`, { method: "POST", body: { text } })).items); } catch (e) { setError((e as Error).message); } finally { setBusy(false); }
  };
  const ok = (it: Item) => !it.skip && !!it.line?.id && it.line.conf !== "unsure" && (!it.driver || (!!it.driver.id && it.driver.conf !== "unsure")) && (!it.bus || !!it.bus.id) && !!(it.driver || it.bus || it.time !== null);
  const changes = useMemo(() => {
    const out = new Map<string, Partial<Row>>();
    for (const it of items ?? []) if (ok(it)) for (const r of plan.rows) {
      if (r.line_id !== it.line!.id || r.status !== "planned" || (it.direction && r.direction !== it.direction)) continue;
      const s: Partial<Row> = { ...(out.get(r.id) ?? {}) };
      if (it.driver?.id && r.driver_id !== it.driver.id) s.driver_id = it.driver.id;
      if (it.bus?.id && r.vehicle_id !== it.bus.id) s.vehicle_id = it.bus.id;
      if (it.time !== null && r.direction === (it.direction ?? "in") && r.depart_min !== it.time) s.depart_min = it.time;
      if (Object.keys(s).length) out.set(r.id, s);
    }
    return [...out].map(([id, set]) => ({ id, set }));
  }, [items, plan.rows]);
  const sel = (it: Item, k: "line" | "driver", pool: { id: string; name: string }[]) => {
    const h = it[k];
    if (!h) return <span className="text-faint">–</span>;
    const sure = h.id && h.conf === "sure";
    return (
      <select className={cx("field field-sm", !h.id ? "!border-bad-line" : !sure && "!border-warn-line !bg-warn-soft")} value={h.id ?? ""} onChange={(e) => setItems((xs) => xs!.map((x) => (x === it ? { ...x, [k]: { ...h, id: e.target.value || null, conf: "sure" } } : x)))}>
        <option value="">{h.text ? tx(`“${h.text}” not found`, `«${h.text}» غير معروف`) : tx("Choose", "اختر")}</option>
        {!!h.alts?.length && <optgroup label={tx("Closest", "الأقرب")}>{h.alts.map((a) => <option key={"a" + a.id} value={a.id}>{(k === "line" ? refs.line : refs.driver).get(a.id)?.name}</option>)}</optgroup>}
        <optgroup label={tx("All", "الكل")}>{pool.map((p) => <option key={p.id} value={p.id}>{p.name}</option>)}</optgroup>
      </select>
    );
  };
  const bad = (items ?? []).filter((i) => !i.skip && !ok(i)).length;
  return (
    <Dialog open onClose={onClose} size="xl" title={tx("Paste a list", "لصق قائمة")} footer={
      <Foot note={items ? (bad ? tx(`${bad} rows need your eye. They are left out until you settle them.`, `${num(bad, lang)} صفوف تحتاج مراجعتك، ولن تُطبق حتى تحسمها.`) : tx("Everything was understood.", "كل الصفوف مفهومة.")) : tx("Any order: driver, bus, line, time. One line each.", "بأي ترتيب: السائق، الحافلة، الخط، الموعد. كل تكليف في سطر.")}>
        {items && <button className="btn btn-quiet" onClick={() => setItems(null)}>{tx("Back to the text", "العودة إلى النص")}</button>}
        {items ? <button className="btn btn-primary" disabled={!changes.length || busy} onClick={async () => { setBusy(true); const r = await plan.change(changes, { source: "paste", say: tx("Applied. Undo brings back what was here.", "تم التطبيق. يمكنك التراجع.") }); setBusy(false); if (r) onClose(); }}>{tx(`Apply ${changes.length} changes`, `طبّق ${num(changes.length, lang)} تغييرًا`)}</button>
          : <button className="btn btn-primary" disabled={!text.trim() || busy} onClick={read}>{busy ? tx("Reading…", "جارٍ القراءة…") : tx("Read the list", "اقرأ القائمة")}</button>}
      </Foot>}>
      {error && <p className="note note-bad mb-3">{error}</p>}
      {!items ? <textarea autoFocus className="field min-h-[300px] text-[14px]" dir="auto" value={text} onChange={(e) => setText(e.target.value)} placeholder={"أحمد محمود على خط القرية الذكية، باص 12، 6:30\nمحمود سعيد، بدر – المرج، باص 45"} /> : (
        <div className="tbl-wrap"><table className="tbl"><thead><tr><th>{tx("As written", "كما كُتب")}</th><th>{tx("Line", "الخط")}</th><th>{tx("Driver", "السائق")}</th><th>{tx("Bus", "الحافلة")}</th><th>{tx("Time", "الموعد")}</th><th /></tr></thead>
          <tbody>{items.map((it) => (
            <tr key={it.n} className={cx(it.skip && "opacity-45")}>
              <td className="max-w-[230px] text-[13px]"><bdi>{it.text}</bdi></td>
              <td className="min-w-[210px]">{sel(it, "line", refs.lines)}</td><td className="min-w-[190px]">{sel(it, "driver", refs.drivers)}</td>
              <td>{it.bus ? it.bus.id ? <Plate n={refs.bus.get(it.bus.id)?.no} /> : <span className="text-bad">{tx(`“${it.bus.text}”?`, `«${it.bus.text}»؟`)}</span> : <span className="text-faint">–</span>}</td>
              <td className="whitespace-nowrap tnum">{it.time !== null ? clock(it.time, lang) : "–"}{it.direction ? <span className="text-muted"> {dirWord(it.direction, tx)}</span> : null}</td>
              <td className="text-end"><button className="link-quiet text-[13px]" onClick={() => setItems((xs) => xs!.map((x) => (x === it ? { ...x, skip: !x.skip } : x)))}>{it.skip ? tx("Use it", "استخدمه") : tx("Skip", "تجاهل")}</button></td>
            </tr>))}</tbody></table></div>
      )}
    </Dialog>
  );
}

/* -------------------------------------------- secondary: a filled proposal --- */
type Prop = { ids: string[]; line_id: string; driver_id: string; vehicle_id: string | null; why: { code: string }[]; fit: string };
export function FillDialog({ plan, ids, onClose }: { plan: Plan; ids?: string[]; onClose: () => void }) {
  const { tx, lang } = useT();
  const { refs } = useTransport();
  const [data, setData] = useState<{ proposals: Prop[]; changes: Change[]; left: string[] } | null>(null);
  const [out, setOut] = useState<Set<string>>(new Set());
  const [error, setError] = useState<string | null>(null);
  const [busy, setBusy] = useState(false);
  useEffect(() => { api<{ proposals: Prop[]; changes: Change[]; left: string[] }>(`/plan/${plan.day}/distribute`, { method: "POST", body: { ids: ids ?? null, what: "empty" } }).then(setData).catch((e) => setError(e.message)); }, [plan.day, ids]);
  const use = (data?.changes ?? []).filter((c) => !out.has(c.id!));
  return (
    <Dialog open onClose={onClose} size="lg" title={tx("A proposal for the empty lines", "اقتراح للخطوط الفارغة")} footer={<Foot note={tx("Nothing is applied until you approve it.", "لا يُطبق شيء قبل موافقتك.")}><button className="btn btn-quiet" onClick={onClose}>{tx("Close", "إغلاق")}</button><button className="btn btn-primary" disabled={!use.length || busy} onClick={async () => { setBusy(true); const r = await plan.change(use, { source: "auto", say: tx("Applied", "تم التطبيق") }); setBusy(false); if (r) onClose(); }}>{tx("Apply the chosen ones", "طبّق المختار")}</button></Foot>}>
      {error ? <p className="note note-bad">{error}</p> : !data ? <div className="space-y-4 py-4">{[1, 2, 3, 4].map((i) => <Sk key={i} />)}</div> : !data.proposals.length ? <p className="py-8 text-muted">{tx("There are no empty lines to fill, or nobody is free.", "لا توجد خطوط فارغة، أو لا يوجد من هو متاح.")}</p> : (
        <ul className="divide-y divide-line">{data.proposals.map((p) => {
          const on = !p.ids.every((i) => out.has(i));
          return (
            <li key={p.ids[0]} className="flex items-center gap-3 py-2.5">
              <input type="checkbox" checked={on} onChange={() => setOut((s) => { const n = new Set(s); for (const i of p.ids) if (on) n.add(i); else n.delete(i); return n; })} />
              <LineName className="w-[42%]" name={refs.line.get(p.line_id)?.name} client={clock(plan.byId.get(p.ids[0])?.depart_min, lang)} />
              <span className="min-w-0 flex-1"><span className="flex items-center gap-2"><bdi className="truncate font-medium text-fg">{refs.driver.get(p.driver_id)?.name}</bdi><Plate n={refs.bus.get(p.vehicle_id ?? "")?.no} /></span><span className="block truncate text-[13px] text-muted">{p.why.map((w) => whyText(w, tx, lang)).filter(Boolean).slice(0, 2).join(sep(lang))}</span></span>
            </li>);
        })}</ul>
      )}
    </Dialog>
  );
}

/* ------------------------------------------------------------ who has not --- */
export function Unconfirmed({ plan, onMessage }: { plan: Plan; onMessage: (did: string) => void }) {
  const { tx, lang } = useT();
  const { refs, me } = useTransport();
  const toast = useToast();
  const [busy, setBusy] = useState(false);
  const by = new Map<string, Row[]>();
  for (const r of plan.rows) if (r.status === "planned" && r.driver_id && r.pub && !r.confirmed_at && !r.started_at && r.sent_at) by.set(r.driver_id, [...(by.get(r.driver_id) ?? []), r]);
  const list = [...by].sort((a, b) => a[1][0].depart_min - b[1][0].depart_min);
  const all = new Set(plan.rows.filter((r) => r.status === "planned" && r.driver_id && r.pub).map((r) => r.driver_id)).size;
  if (!all) return null;
  if (!list.length) return <p className="mb-8 flex items-center gap-2 text-[14px] text-muted"><Ic n="check" size={16} className="text-accent" />{tx("Every driver has confirmed.", "كل السائقين أكدوا.")}</p>;
  return (
    <details className="tr-more mb-8">
      <summary>
        <span className="t-sec">{tx(`${driversN(list.length, "en")} have not confirmed yet`, `${driversN(list.length, lang)} لم يؤكدوا بعد`)}</span>
        <span className="text-[13.5px] text-muted">{tx(`${num(all - list.length, "en")} of ${num(all, "en")} confirmed`, `أكد ${num(all - list.length, lang)} من ${num(all, lang)}`)}</span>
        <Ic n="chevron" size={16} className="chev" />
      </summary>
      <div className="in">
        {me.can_edit && <button className="btn btn-line btn-sm mb-2" disabled={busy} onClick={async () => { setBusy(true); try { await act(`/plan/${plan.day}/remind`, { driver_ids: list.map((x) => x[0]) }); toast.success(tx("Reminder sent in the app", "أُرسل التذكير في التطبيق")); } catch (e) { toast.error((e as Error).message); } finally { setBusy(false); } }}><Ic n="bell" size={14} />{tx("Remind them all", "ذكّرهم جميعًا")}</button>}
        <ul className="grid gap-x-10 sm:grid-cols-2">{list.map(([did, rs]) => {
          const d = refs.driver.get(did), seen = rs.some((r) => r.seen_at);
          return (
            <li key={did} className="flex items-center gap-2.5 border-b border-line py-2.5">
              <span className="min-w-0 flex-1"><bdi className="block truncate text-fg">{d?.name}</bdi><span className="block truncate text-[13px] text-muted">{clock(rs[0].depart_min, lang)}{sep(lang)}{seen ? tx("they saw it", "شاهدها") : tx(`sent ${fmtTime(rs[0].sent_at, "en")}`, `أُرسلت ${fmtTime(rs[0].sent_at, lang)}`)}</span></span>
              {telHref(d?.phone) && <a className="btn btn-icon btn-sm" href={telHref(d?.phone)!} aria-label={tx("Call", "اتصال")}><Ic n="phone" size={15} /></a>}
              <button className="btn btn-icon btn-sm" onClick={() => onMessage(did)} aria-label={tx("Message", "رسالة")}><Ic n="mail" size={15} /></button>
            </li>);
        })}</ul>
      </div>
    </details>
  );
}
export { Chip, dow, linesN };
export type { Refs };
