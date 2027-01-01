"use client";

// Settings: how the plan judges a day, what WhatsApp sends, where the buses'
// positions come from, days off, shifts, and who may sign in.

import { usePathname, useRouter, useSearchParams } from "next/navigation";
import { useMemo, useState } from "react";
import { Chip, Confirm, Dialog, Dot, Field, Ic, Menu, PageHeader, SearchBox, Section, Segmented, SettingRow, Sk, Switch, Tabs, num } from "@/components/ui";
import { useT } from "@/lib/i18n";
import { fmtDateTime } from "@/lib/time";
import { useToast } from "@/lib/toast";
import { act, clock, dayName, fold, phoneShow, toInput, fromInput, today, type Settings } from "@/lib/transport";
import { WaBubble } from "@/components/transport/plan-publish";
import { PrefDialog, PrefRow } from "@/components/transport/person";
import { ItrackPanel, type Itrack } from "@/components/transport/itrack";
import { SitesTab } from "@/components/transport/sites";
import { useGet, useTransport } from "@/components/transport/store";

type SetOut = { settings: Settings; whatsapp: { active: boolean; reason: string | null; preview: Record<string, string> | null; templates: Record<string, string> } };
type Tab = "sites" | "plan" | "whatsapp" | "tracking" | "days" | "notes" | "team";

export default function SettingsPage() {
  const { tx } = useT();
  const { me, refs } = useTransport();
  const params = useSearchParams(), router = useRouter(), path = usePathname();
  const sites = refs.sites.length > 0;
  const tab = (params.get("tab") as Tab) || (sites ? "sites" : "plan");
  return (
    <>
      <PageHeader title={tx("Settings", "الإعدادات")} />
      <Tabs<Tab> className="mb-7" value={tab} onChange={(t) => router.replace(`${path}?tab=${t}`, { scroll: false })} tabs={[...(sites || tab === "sites" ? [{ value: "sites" as Tab, label: tx("Sites and zones", "المواقع والمناطق") }] : []), { value: "plan" as Tab, label: tx("Plan rules", "قواعد الخطة") }, { value: "whatsapp" as Tab, label: tx("WhatsApp", "واتساب") }, { value: "tracking" as Tab, label: tx("Tracking", "التتبع") }, { value: "days" as Tab, label: tx("Days off and shifts", "العطلات والورديات") }, { value: "notes" as Tab, label: tx("Notes and preferences", "الملاحظات والتفضيلات") }, ...(me.can_admin ? [{ value: "team" as Tab, label: tx("Office users", "مستخدمو المكتب") }] : [])]} />
      <div className="max-w-[880px]">{tab === "sites" ? <Sites /> : tab === "plan" ? <Rules /> : tab === "whatsapp" ? <WhatsApp /> : tab === "tracking" ? <Tracking /> : tab === "days" ? <Days /> : tab === "notes" ? <Notes /> : <Team />}</div>
    </>
  );
}

function useSettings() {
  const { reload } = useTransport();
  const toast = useToast();
  const { tx } = useT();
  const g = useGet<SetOut>("/settings");
  const save = async (patch: Partial<Settings>) => { try { await act("/settings", patch, "PUT"); await Promise.all([g.reload(), reload()]); toast.success(tx("Saved", "تم الحفظ")); } catch (e) { toast.error((e as Error).message); await g.reload(); } };
  return { ...g, save };
}

function Num({ value, onSave, unit, min, max, disabled, label }: { value: number; onSave: (n: number) => void; unit: string; min: number; max: number; disabled: boolean; label: string }) {
  const [v, setV] = useState<string | null>(null);
  const done = () => { if (v === null) return; const n = Number(v); setV(null); if (v !== "" && n >= min && n <= max && n !== value) onSave(n); };
  return <span className="inline-flex items-center gap-2"><input type="number" className="field field-sm !w-[78px] text-center tnum" aria-label={label} min={min} max={max} disabled={disabled} value={v ?? value} onChange={(e) => setV(e.target.value)} onBlur={done} onKeyDown={(e) => e.key === "Enter" && (e.target as HTMLInputElement).blur()} /><span className="text-[13px] text-muted">{unit}</span></span>;
}

function Sites() {
  const { data, save } = useSettings();
  return <SitesTab settings={data?.settings} save={save} Num={Num} />;
}

function Rules() {
  const { tx } = useT();
  const { me, refs } = useTransport();
  const { data, save } = useSettings();
  const s = data?.settings, off = !me.can_admin, m = tx("minutes", "دقيقة"), sheets = refs.sites.length > 0;
  const [phone, setPhone] = useState<string | null>(null);
  if (!s) return <Loading />;
  return (
    <div>
      {off && <p className="note mb-4">{tx("Only the owner or a manager can change these.", "يغيّرها صاحب الشركة أو المدير فقط.")}</p>}
      {sheets && s.dispatch && <Sharing s={s} off={off} save={save} />}
      <Section title={tx("The plan and its confirmation", "الخطة وتأكيدها")} className={sheets ? "mt-11" : ""}>
        <SettingRow title={tx("Prepare tomorrow's plan from", "تجهيز خطة الغد ابتداءً من")} hint={tx("From this hour tomorrow's plan is ready, started from your last plan for the same kind of day.", "من هذه الساعة تكون خطة الغد جاهزة، مبنية على آخر خطة لك ليوم مماثل.")}><input type="time" step={3600} className="field field-sm !w-[130px] tnum" disabled={off} value={toInput(s.prepare_hour * 60)} onChange={(e) => { const x = fromInput(e.target.value); if (x !== null) void save({ prepare_hour: Math.floor(x / 60) }); }} aria-label={tx("Hour", "الساعة")} /></SettingRow>
        <SettingRow title={tx("Drivers must confirm", "تأكيد السائق مطلوب")} hint={tx("When off, a sent plan counts as accepted.", "عند الإيقاف، تُعد الخطة المرسلة مقبولة.")}><Switch checked={s.confirm_required} disabled={off} label={tx("Drivers must confirm", "تأكيد السائق مطلوب")} onChange={(v) => void save({ confirm_required: v })} /></SettingRow>
        <SettingRow title={tx("An unconfirmed driver needs you", "السائق الذي لم يؤكد يظهر لك")} hint={tx("How long before departure they rise to the top of Today.", "قبل موعد التحرك بهذه المدة يصعد إلى أعلى صفحة اليوم.")}><Num label={tx("Minutes", "دقائق")} value={s.unconfirmed_min} min={10} max={600} unit={tx("minutes before", "دقيقة قبل التحرك")} disabled={off} onSave={(n) => void save({ unconfirmed_min: n })} /></SettingRow>
      </Section>
      <Section title={tx("The driver's day", "يوم السائق")} className="mt-11">
        <SettingRow title={tx("Longest working day", "أطول يوم عمل للسائق")} hint={tx("From the first departure to the last arrival. Longer than this shows a warning, and the driver is not suggested first.", "من أول تحرك إلى آخر وصول. الأطول من ذلك يظهر له تنبيه، ولا يُقترح أولًا.")}><Num label={tx("Hours", "ساعات")} value={s.day_hours} min={0} max={24} unit={tx("hours", "ساعة")} disabled={off} onSave={(n) => void save({ day_hours: n })} /></SettingRow>
        <SettingRow title={tx("Rest between two days", "راحة السائق بين يومين")} hint={tx("From the end of the last trip to the start of the next day.", "من نهاية آخر رحلة إلى بداية اليوم التالي.")}><Num label={tx("Hours", "ساعات")} value={s.rest_hours} min={0} max={14} unit={tx("hours", "ساعات")} disabled={off} onSave={(n) => void save({ rest_hours: n })} /></SettingRow>
        {!sheets && <SettingRow title={tx("Time a driver needs between two trips", "الوقت اللازم للسائق بين رحلتين")} hint={tx("On top of the drive between them. Less than this shows a warning.", "بالإضافة إلى وقت الانتقال بينهما. أقل من ذلك يظهر تنبيه.")}><Num label={tx("Minutes", "دقائق")} value={s.turnaround_min} min={0} max={90} unit={m} disabled={off} onSave={(n) => void save({ turnaround_min: n })} /></SettingRow>}
      </Section>
      <Section title={tx("On the road", "أثناء الرحلة")} className="mt-11">
        <SettingRow title={tx("A trip is late after", "تُعد الرحلة متأخرة بعد")} hint={tx("Measured at the last stop.", "تُقاس عند آخر محطة.")}><Num label={tx("Minutes", "دقائق")} value={s.late_min} min={1} max={60} unit={m} disabled={off} onSave={(n) => void save({ late_min: n })} /></SettingRow>
        <SettingRow title={tx("Office phone", "هاتف المكتب")} hint={tx("The number the driver's app calls.", "الرقم الذي يتصل به السائق من التطبيق.")}><input className="field field-sm !w-[170px] tnum" dir="ltr" inputMode="tel" disabled={off} value={phone ?? phoneShow(s.office_phone)} onChange={(e) => setPhone(e.target.value)} onBlur={() => { if (phone !== null && phone.replace(/\s/g, "") !== (s.office_phone ?? "")) void save({ office_phone: phone.trim() || null }); setPhone(null); }} aria-label={tx("Office phone", "هاتف المكتب")} /></SettingRow>
      </Section>
    </div>
  );
}

/** How the system hands the sheets' trips out to the drivers. */
function Sharing({ s, off, save }: { s: Settings; off: boolean; save: (p: Partial<Settings>) => Promise<void> }) {
  const { tx } = useT();
  const { refs } = useTransport();
  const d = s.dispatch!, on = refs.shared.map((x) => x.id), m = tx("minutes", "دقيقة");
  const flip = (id: string) => { const next = on.includes(id) ? on.filter((x) => x !== id) : [...on, id]; if (next.length) void save({ dispatch: { ...d, sites: next.length === refs.sites.length ? [] : next } }); };
  return (
    <Section title={tx("Handing the trips out to drivers", "توزيع الرحلات على السائقين")}>
      {refs.sites.length > 1 && <SettingRow title={tx("Sites the system hands out", "المواقع التي يوزعها النظام")} hint={tx("The trips of the others are left as they are.", "رحلات المواقع الأخرى تبقى كما هي.")}>
        <span className="flex flex-wrap gap-x-5 gap-y-2">{refs.sites.map((x) => <label key={x.id} className="flex min-h-[32px] cursor-pointer items-center gap-2 text-[14px] text-body"><input type="checkbox" checked={on.includes(x.id)} disabled={off || (on.length === 1 && on[0] === x.id)} onChange={() => flip(x.id)} />{x.name}</label>)}</span></SettingRow>}
      <SettingRow title={tx("Time between two trips", "الوقت بين رحلتين")} hint={tx("On top of the drive between them. Fewer minutes cover more trips, but a small delay reaches the next one.", "بالإضافة إلى وقت الطريق بينهما. كلما قل زادت الرحلات المغطاة، لكن أي تأخير بسيط يصل إلى الرحلة التالية.")}><Num label={tx("Minutes", "دقائق")} value={s.turnaround_min} min={0} max={90} unit={m} disabled={off} onSave={(n) => void save({ turnaround_min: n })} /></SettingRow>
      <SettingRow title={tx("Spare minutes for the road", "دقائق احتياطية للطريق")} hint={tx("Added to it when the system hands trips out, for traffic. The same trade.", "تُضاف إليه عند التوزيع تحسبًا للزحام. كلما زادت قلت الرحلات المغطاة.")}><Num label={tx("Minutes", "دقائق")} value={d.margin_min} min={0} max={60} unit={m} disabled={off} onSave={(n) => void save({ dispatch: { ...d, margin_min: n } })} /></SettingRow>
      <SettingRow title={tx("People in a driver's private car", "عدد الركاب مع سائق الملاكي")} hint={tx("The most he takes. The system still prefers trips of one or two for him.", "أكبر عدد يأخذه. ويظل النظام يفضّل له رحلات موظف أو موظفين.")}><Num label={tx("People", "ركاب")} value={d.car_riders ?? 2} unit={tx("people", "ركاب")} min={1} max={14} disabled={off} onSave={(n) => void save({ dispatch: { ...d, car_riders: n } })} /></SettingRow>
      <SettingRow title={tx("The 😡 mark in the group list", "علامة 😡 في قائمة الجروب")} hint={tx("For a trip whose driver went the same way at most this long before, in the crowded hours. 0 = never.", "لرحلة سبقتها رحلة لنفس السائق في نفس الاتجاه خلال هذه المدة، في وقت الزحام. صفر = لا تُكتب.")}><Num label={tx("Minutes", "دقائق")} value={d.hard_gap_min ?? 60} min={0} max={120} unit={m} disabled={off} onSave={(n) => void save({ dispatch: { ...d, hard_gap_min: n } })} /></SettingRow>
    </Section>
  );
}
const Loading = () => <div className="space-y-6">{[1, 2, 3, 4].map((i) => <div key={i} className="flex justify-between"><Sk w={260} /><Sk w={90} h={28} /></div>)}</div>;

/* ------------------------------------------------------------- whatsapp --- */
function WhatsApp() {
  const { tx, lang } = useT();
  const { me } = useTransport();
  const { data, save } = useSettings();
  const [k, setK] = useState("driver_day_plan");
  const { data: log } = useGet<{ messages: { id: string; driver_id: string; kind: string; status: string; reason: string | null; channel: string; created_at: string }[] }>("/messages?limit=60");
  const { refs } = useTransport();
  if (!data) return <Loading />;
  const s = data.settings.whatsapp, w = data.whatsapp, off = !me.can_admin;
  const name: Record<string, string> = { driver_day_plan: tx("Tomorrow's plan", "جدول الغد"), driver_change: tx("A change", "تغيير"), driver_cancel: tx("A cancellation", "إلغاء"), driver_reminder: tx("A reminder", "تذكير") };
  const st: Record<string, [string, "good" | "info" | "warn" | "bad" | "none"]> = { sent: [tx("Sent", "أُرسلت"), "info"], delivered: [tx("Delivered", "وصلت"), "good"], read: [tx("Read", "قُرئت"), "good"], failed: [tx("Failed", "فشلت"), "bad"], not_sent: [tx("Not sent", "لم تُرسل"), "none"], opened: [tx("Opened in WhatsApp by the office", "فُتحت في واتساب من المكتب"), "none"], simulated: [tx("Not sent", "لم تُرسل"), "none"],
    copied: [tx("Copied by the office", "نسخها المكتب"), "none"], marked_sent: [tx("Marked as sent by the office", "علّمها المكتب مُرسلة"), "info"], unmarked: [tx("The sent mark was removed", "أُزيلت علامة الإرسال"), "none"] };
  const wa = (log?.messages ?? []).filter((m) => m.channel !== "app" && m.channel !== "confirm").slice(0, 30);
  return (
    <div>
      <div className={`note mb-6 ${w.active ? "note-good" : "note-warn"}`}><Dot tone={w.active ? "good" : "warn"} /><div><p className="font-medium">{w.active ? tx("Connected. Messages go from the company's own number.", "متصل. تُرسل الرسائل من رقم الشركة.") : tx("Not connected yet: no message is sent automatically.", "غير متصل بعد: لا تُرسل أي رسالة تلقائيًا.")}</p>{!w.active && <p className="mt-0.5 text-[13.5px]">{tx("Automatic sending starts once the company's number is approved on Meta's WhatsApp Business. Until then the Message button opens WhatsApp on your phone with the text ready, and the driver app is the main channel.", "يبدأ الإرسال التلقائي بعد اعتماد رقم الشركة في WhatsApp Business من Meta. وحتى ذلك الحين يفتح زر «رسالة» واتساب على هاتفك بالنص جاهزًا، ويبقى تطبيق السائق هو القناة الأساسية.")}</p>}</div></div>
      <SettingRow title={tx("Send each driver their plan when you publish", "إرسال الجدول لكل سائق عند النشر")} hint={tx("Beside the notification in the driver app.", "إلى جانب الإشعار في تطبيق السائق.")}><Switch checked={s.on_publish} disabled={off} label={tx("On publish", "عند النشر")} onChange={(v) => void save({ whatsapp: { ...s, on_publish: v } })} /></SettingRow>
      <SettingRow title={tx("Send to", "الإرسال إلى")} hint={tx("With the second choice, the message goes only to a driver who has not confirmed in the app after a while.", "في الاختيار الثاني تصل الرسالة فقط لمن لم يؤكد في التطبيق بعد مدة.")}><Segmented value={s.only_unconfirmed ? "un" : "all"} onChange={(v) => !off && void save({ whatsapp: { ...s, only_unconfirmed: v === "un" } })} options={[{ value: "all", label: tx("Every driver", "كل السائقين") }, { value: "un", label: tx("Only who has not confirmed", "من لم يؤكد فقط") }]} /></SettingRow>
      {s.only_unconfirmed && <SettingRow title={tx("Wait for an answer", "مدة انتظار التأكيد")}><Num label={tx("Minutes", "دقائق")} value={s.remind_min} min={15} max={600} unit={tx("minutes", "دقيقة")} disabled={off} onSave={(n) => void save({ whatsapp: { ...s, remind_min: n } })} /></SettingRow>}
      <div className="mt-10"><details className="tr-more"><summary><span className="t-sec">{tx("The exact message", "نص الرسالة كما تصل")}</span><Ic n="chevron" size={16} className="chev" /></summary><div className="in">
        <div className="mb-4"><Segmented value={k} onChange={setK} options={Object.keys(w.templates).map((x) => ({ value: x, label: name[x] ?? x }))} /></div>
        {w.preview ? <WaBubble text={w.preview[k]} /> : <p className="text-muted">{tx("Add a line and a driver to see the message.", "أضف خطًا وسائقًا لترى الرسالة.")}</p>}
      </div></details>
      <details className="tr-more"><summary><span className="t-sec">{tx("Message log", "سجل الرسائل")}</span><span className="text-[13.5px] text-muted tnum">{wa.length ? num(wa.length, lang) : ""}</span><Ic n="chevron" size={16} className="chev" /></summary><div className="in">{!log ? <Sk w="60%" /> : wa.length ? <ul>{wa.map((m) => <li key={m.id} className="flex items-baseline gap-4 border-t border-line py-2 text-[13.5px]"><span className="w-[130px] shrink-0 text-muted tnum">{fmtDateTime(m.created_at, lang)}</span><bdi className="min-w-0 flex-1 truncate text-fg">{refs.driver.get(m.driver_id)?.name ?? (m.kind === "group" ? tx("The group list", "قائمة الجروب") : m.kind === "hired" ? tx("An outside driver", "سائق من الخارج") : "")}</bdi><span className="flex items-center gap-2"><Dot tone={(st[m.status] ?? st.not_sent)[1]} hollow={m.status === "not_sent"} />{(st[m.status] ?? st.not_sent)[0]}</span></li>)}</ul> : <p className="border-t border-line py-4 text-muted">{tx("No WhatsApp message yet.", "لا توجد رسائل واتساب بعد.")}</p>}</div></details></div>
    </div>
  );
}

/* ------------------------------------------------------------- tracking --- */
type Dev = { feeds: { id: string; name: string; provider: string; key_prefix: string; active: boolean; last_used_at: string | null; receiving: boolean; revoked_at: string | null }[]; devices: { id: string; device_ref: string; label: string | null; vehicle_id: string | null; last_seen_at: string | null }[]; adapters: { key: string; name: string }[]; simulated: boolean; from_devices: number; from_phones: number };
function Tracking() {
  const { tx, lang } = useT();
  const { refs, me } = useTransport();
  const toast = useToast();
  const { data: d, reload } = useGet<Dev>("/devices", 20000);
  const it = useGet<Itrack>("/itrack", 15000);
  const { data: set, save } = useSettings();
  const [pop, setPop] = useState<null | "feed" | "paste">(null);
  const [key, setKey] = useState<string | null>(null);
  const [name, setName] = useState(""), [prov, setProv] = useState("generic"), [text, setText] = useState(""), [bad, setBad] = useState<{ line: number; text: string }[]>([]);
  const [drop, setDrop] = useState<string | null>(null);
  const [q, setQ] = useState("");
  if (!d) return <Loading />;
  const feeds = d.feeds.filter((f) => f.active), on = feeds.some((f) => f.receiving), url = `${process.env.NEXT_PUBLIC_API_URL ?? ""}/transport/ingest`;
  const devs = d.devices.filter((x) => !fold(q) || fold(`${x.device_ref} ${x.label ?? ""} ${refs.bus.get(x.vehicle_id ?? "")?.no ?? ""}`).includes(fold(q)));
  const make = async () => { try { const r = await act("/devices/feeds", { name, provider: prov }); setKey(r.key as string); setPop(null); await reload(); } catch (e) { toast.error((e as Error).message); } };
  const link = async (ref: string, vid: string) => { try { await act("/devices/link", { device: ref, vehicle_id: vid || null }); await reload(); toast.success(tx("Saved", "تم الحفظ")); } catch (e) { toast.error((e as Error).message); } };
  return (
    <div>
      {it.data?.on && <ItrackPanel d={it.data} reload={it.reload} />}
      {(!it.data?.on || feeds.length > 0) && <div className={`note mb-6 ${on ? "note-good" : ""}`}><Dot tone={on ? "good" : "none"} hollow={!on} /><div><p className="font-medium text-fg">{on ? tx("Receiving positions from the bus devices.", "نستقبل مواقع الحافلات من أجهزتها.") : tx("No device provider is connected.", "لا يوجد مزود أجهزة متصل.")}</p><p className="mt-0.5 text-[13.5px] text-body">{on ? tx(`${d.from_devices} buses by device, ${d.from_phones} by the driver's phone.`, `${num(d.from_devices, lang)} حافلة عبر أجهزتها، و${num(d.from_phones, lang)} عبر هاتف السائق.`) : tx("Buses are followed through the driver's phone during the trip. Planning, publishing and confirming never depend on tracking.", "تُتابع الحافلات عبر هاتف السائق أثناء الرحلة. التخطيط والنشر والتأكيد لا تعتمد على التتبع أبدًا.")}</p></div></div>}
      {me.can_admin && set && <SettingRow title={tx("Use the driver's phone when a device is silent for", "التحول إلى هاتف السائق إذا انقطع الجهاز لمدة")} hint={tx("The device comes first; the phone fills in. A trip is never counted twice.", "الجهاز أولًا، والهاتف بديل عنه. ولا تُحسب الرحلة مرتين.")}><Num label={tx("Minutes", "دقائق")} value={set.settings.device_silent_min} min={1} max={30} unit={tx("minutes", "دقائق")} disabled={false} onSave={(n) => void save({ device_silent_min: n })} /></SettingRow>}
      <Section title={tx("Connections", "الاتصالات")} className="mt-8" action={me.can_admin ? <button className={`btn btn-sm ${feeds.length ? "btn-line" : "btn-primary"}`} onClick={() => { setName(""); setPop("feed"); }}><Ic n="plus" size={14} />{tx("New connection", "اتصال جديد")}</button> : null}>
        {feeds.length ? <ul>{feeds.map((f) => <li key={f.id} className="flex items-center gap-4 border-t border-line py-3 last:border-b"><span className="min-w-0 flex-1"><span className="block font-medium text-fg">{f.name}</span><span className="block text-[13px] text-muted"><bdi className="font-mono">{f.key_prefix}…</bdi></span></span><Chip tone={f.receiving ? "good" : "none"}>{f.receiving ? tx("Receiving", "يستقبل") : f.last_used_at ? tx(`Silent since ${fmtDateTime(f.last_used_at, "en")}`, `صامت منذ ${fmtDateTime(f.last_used_at, lang)}`) : tx("Waiting for the first position", "بانتظار أول موقع")}</Chip>{me.can_admin && <Menu label={tx("Actions", "إجراءات")} items={[{ label: tx("Revoke the key", "إلغاء المفتاح"), icon: "trash", danger: true, onClick: () => setDrop(f.id) }]} />}</li>)}</ul>
          : <div className="border-y border-line py-5"><p className="text-body">{tx("When the devices' company is known, create a connection here and give them the address and the key. They send the positions, and every bus appears by itself.", "عند معرفة شركة الأجهزة، أنشئ اتصالًا هنا وسلّمهم العنوان والمفتاح. يرسلون المواقع فتظهر كل حافلة تلقائيًا.")}</p><p className="mt-2 text-[13px] text-muted">{tx("Address: ", "العنوان: ")}<bdi dir="ltr" className="select-all font-mono text-[13px] text-body">{url}</bdi></p></div>}
      </Section>
      <Section title={tx("Devices and buses", "الأجهزة والحافلات")} count={d.devices.length || undefined} className="mt-9" action={me.can_edit ? <button className="btn btn-line btn-sm" onClick={() => { setBad([]); setText(""); setPop("paste"); }}>{tx("Paste a list", "لصق قائمة")}</button> : null}>
        {!d.devices.length ? <p className="border-t border-line py-4 text-muted">{tx("New devices appear here with their first position; then choose the bus of each one. You can also paste the provider's list: device number, then bus number.", "تظهر الأجهزة الجديدة هنا مع أول موقع ترسله، ثم تختار حافلة كل جهاز. ويمكنك لصق قائمة المزود: رقم الجهاز ثم رقم الحافلة.")}</p> : <>
          <SearchBox value={q} onChange={setQ} placeholder={tx("Device or bus", "جهاز أو حافلة")} className="mb-1 w-full sm:w-[260px]" />
          <ul>{devs.slice(0, 200).map((x) => <li key={x.id} className="flex items-center gap-4 border-t border-line py-2 text-[13.5px]"><bdi className="min-w-0 flex-1 truncate font-mono text-[13px] text-fg">{x.device_ref}</bdi><span className="hidden text-muted sm:block">{x.last_seen_at ? fmtDateTime(x.last_seen_at, lang) : tx("Never", "لم يرسل بعد")}</span><select className="tr-pick" disabled={!me.can_edit} value={x.vehicle_id ?? ""} onChange={(e) => void link(x.device_ref, e.target.value)} aria-label={tx("Bus", "الحافلة")}><option value="">{tx("No bus", "بلا حافلة")}</option>{refs.buses.map((b) => <option key={b.id} value={b.id}>{b.no}</option>)}</select></li>)}</ul></>}
      </Section>
      <Dialog open={pop === "feed"} onClose={() => setPop(null)} title={tx("New connection", "اتصال جديد")} footer={<div className="flex justify-end gap-2"><button className="btn btn-quiet" onClick={() => setPop(null)}>{tx("Cancel", "إلغاء")}</button><button className="btn btn-primary" onClick={() => void make()}>{tx("Create the key", "إنشاء المفتاح")}</button></div>}><div className="grid gap-4"><Field label={tx("Name", "الاسم")}><input className="field" autoFocus value={name} onChange={(e) => setName(e.target.value)} placeholder={tx("The devices' company", "شركة الأجهزة")} /></Field><Field label={tx("Format", "الصيغة")}><select className="field" value={prov} onChange={(e) => setProv(e.target.value)}>{d.adapters.map((a) => <option key={a.key} value={a.key}>{a.key === "generic" ? tx("General (documented format)", "عامة (الصيغة الموثقة)") : a.name}</option>)}</select></Field></div></Dialog>
      <Dialog open={!!key} onClose={() => setKey(null)} title={tx("Copy the key now", "انسخ المفتاح الآن")} footer={<div className="flex justify-end"><button className="btn btn-primary" onClick={() => setKey(null)}>{tx("I copied it", "نسخته")}</button></div>}><p className="mb-3 text-body">{tx("It is shown once. Give it to the devices' company with the address.", "يظهر مرة واحدة فقط. سلّمه لشركة الأجهزة مع العنوان.")}</p><Copy label={tx("Address", "العنوان")} v={url} /><Copy label={tx("Key", "المفتاح")} v={key ?? ""} /><pre dir="ltr" className="mt-4 overflow-x-auto rounded-[6px] bg-sunken p-3 text-start text-[13px] text-body">{`POST ${url}\nAuthorization: Bearer <key>\n\n{"positions": [{"device": "860000000000001", "at": "2026-12-26T05:41:07Z",\n  "lat": 30.0444, "lng": 31.2357, "speed_kmh": 42.5, "heading": 180}]}`}</pre></Dialog>
      <Dialog open={pop === "paste"} onClose={() => setPop(null)} title={tx("Paste devices and buses", "لصق الأجهزة والحافلات")} footer={<div className="flex justify-end gap-2"><button className="btn btn-quiet" onClick={() => setPop(null)}>{tx("Close", "إغلاق")}</button><button className="btn btn-primary" disabled={!text.trim()} onClick={async () => { try { const r = await act("/devices/link", { text }); await reload(); setBad(r.not_understood as typeof bad); toast.success(tx(`${r.linked} linked`, `رُبط ${num(Number(r.linked), lang)}`)); if (!(r.not_understood as unknown[]).length) setPop(null); } catch (e) { toast.error((e as Error).message); } }}>{tx("Link them", "ربط")}</button></div>}><p className="mb-2 text-[13.5px] text-muted">{tx("One in each row: the device number, then the bus number or plate.", "في كل سطر: رقم الجهاز، ثم رقم الحافلة أو لوحتها.")}</p><textarea className="field min-h-[180px] font-mono text-[13px]" dir="ltr" value={text} onChange={(e) => setText(e.target.value)} />{bad.length > 0 && <ul className="mt-3 text-[13px] text-bad">{bad.map((b) => <li key={b.line}>{tx(`Row ${b.line} was not understood: `, `السطر ${num(b.line, lang)} غير مفهوم: `)}<bdi>{b.text}</bdi></li>)}</ul>}</Dialog>
      <Confirm open={!!drop} onClose={() => setDrop(null)} title={tx("Revoke this key?", "إلغاء هذا المفتاح؟")} action={tx("Revoke", "إلغاء المفتاح")} onConfirm={async () => { try { await act(`/devices/feeds/${drop}`, undefined, "DELETE"); await reload(); } catch (e) { toast.error((e as Error).message); } setDrop(null); }}>{tx("Positions sent with it are refused from now on.", "سنرفض أي مواقع تُرسل به من الآن.")}</Confirm>
    </div>
  );
}
function Copy({ label, v }: { label: string; v: string }) {
  const { tx } = useT();
  const [ok, setOk] = useState(false);
  return <Field label={label} className="mb-3"><span className="flex gap-2"><input className="field font-mono text-[13px]" dir="ltr" readOnly value={v} onFocus={(e) => e.target.select()} /><button type="button" className="btn btn-line shrink-0" onClick={() => void navigator.clipboard.writeText(v).then(() => { setOk(true); setTimeout(() => setOk(false), 1500); })}><Ic n={ok ? "check" : "copy"} size={15} />{ok ? tx("Copied", "نُسخ") : tx("Copy", "نسخ")}</button></span></Field>;
}

/* ------------------------------------------------------ days off, shifts --- */
function Days() {
  const { tx, lang } = useT();
  const { refs, me, reload } = useTransport();
  const toast = useToast();
  const [h, setH] = useState({ day: "", to: "", name: "", client_id: "" });
  const [s, setS] = useState({ name: "", a: "", b: "" });
  const go = async (fn: () => Promise<unknown>, ok: string) => { try { await fn(); await reload(); toast.success(ok); return true; } catch (e) { toast.error((e as Error).message); return false; } };
  const list = [...refs.raw.holidays].filter((x) => x.day >= today()).sort((a, b) => a.day.localeCompare(b.day));
  return (
    <div>
      <Section title={tx("Days off", "أيام العطلات")} hint={tx("On these days the lines do not enter the plan. Choose a client for a day only they are closed.", "لا تدخل الخطوط في خطة هذه الأيام. اختر عميلًا إذا كانت العطلة تخصه وحده.")}>
        {me.can_edit && <form className="grid items-end gap-3 border-t border-line py-4 sm:grid-cols-[150px_150px_minmax(0,1fr)_minmax(0,1fr)_auto]" onSubmit={async (e) => { e.preventDefault(); if (await go(() => act("/holidays", { day: h.day, to: h.to || null, name: h.name, client_id: h.client_id || null }), tx("Added", "أُضيفت"))) setH({ day: "", to: "", name: "", client_id: "" }); }}>
          <Field label={tx("From", "من")}><input type="date" className="field field-sm" value={h.day} onChange={(e) => setH({ ...h, day: e.target.value })} /></Field><Field label={tx("To (optional)", "إلى (اختياري)")}><input type="date" className="field field-sm" min={h.day} value={h.to} onChange={(e) => setH({ ...h, to: e.target.value })} /></Field><Field label={tx("Name", "الاسم")}><input className="field field-sm" value={h.name} onChange={(e) => setH({ ...h, name: e.target.value })} placeholder={tx("Feast", "عيد الفطر")} /></Field>
          <Field label={tx("For", "لمن")}><select className="field field-sm" value={h.client_id} onChange={(e) => setH({ ...h, client_id: e.target.value })}><option value="">{tx("All clients", "كل العملاء")}</option>{refs.clients.map((c) => <option key={c.id} value={c.id}>{c.name}</option>)}</select></Field><button className="btn btn-primary btn-sm mb-[3px]" disabled={!h.day || !h.name.trim()}>{tx("Add", "إضافة")}</button></form>}
        {list.length ? <ul>{list.map((x) => <li key={x.id} className="group flex items-center gap-4 border-t border-line py-2.5"><span className="w-[190px] shrink-0 text-fg">{dayName(x.day, lang)}</span><span className="min-w-0 flex-1 truncate">{x.name}{x.client_id && <span className="text-muted">{lang === "ar" ? "، " : ", "}{refs.client.get(x.client_id)?.name}</span>}</span>{me.can_edit && <button className="btn btn-icon btn-sm" aria-label={tx("Delete", "حذف")} onClick={() => void go(() => act(`/holidays/${x.id}`, undefined, "DELETE"), tx("Deleted", "تم الحذف"))}><Ic n="trash" size={15} /></button>}</li>)}</ul> : <p className="border-t border-line py-4 text-muted">{tx("No coming days off.", "لا توجد عطلات قادمة.")}</p>}
      </Section>
      <Section title={tx("Shifts", "الورديات")} hint={tx("Used to group lines and to choose them together in the plan.", "تُستخدم لتجميع الخطوط واختيارها معًا في الخطة.")} className="mt-10">
        <ul>{refs.raw.shifts.map((x) => <li key={x.id} className="flex items-center gap-4 border-t border-line py-2.5"><span className="min-w-0 flex-1 text-fg">{x.name}</span><span className="text-muted tnum">{x.start_min != null ? `${clock(x.start_min, lang)} – ${x.end_min != null ? clock(x.end_min, lang) : ""}` : ""}</span>{me.can_edit && <button className="btn btn-icon btn-sm" aria-label={tx("Delete", "حذف")} onClick={() => void go(() => act(`/shifts/${x.id}`, undefined, "DELETE"), tx("Deleted", "تم الحذف"))}><Ic n="trash" size={15} /></button>}</li>)}</ul>
        {me.can_edit && <form className="flex flex-wrap items-end gap-3 border-t border-line py-4" onSubmit={async (e) => { e.preventDefault(); if (await go(() => act("/shifts", { name: s.name, start_min: fromInput(s.a), end_min: fromInput(s.b) }), tx("Added", "أُضيفت"))) setS({ name: "", a: "", b: "" }); }}><Field label={tx("Name", "الاسم")}><input className="field field-sm" value={s.name} onChange={(e) => setS({ ...s, name: e.target.value })} /></Field><Field label={tx("Starts", "تبدأ")}><input type="time" className="field field-sm" value={s.a} onChange={(e) => setS({ ...s, a: e.target.value })} /></Field><Field label={tx("Ends", "تنتهي")}><input type="time" className="field field-sm" value={s.b} onChange={(e) => setS({ ...s, b: e.target.value })} /></Field><button className="btn btn-primary btn-sm mb-[3px]" disabled={!s.name.trim()}>{tx("Add", "إضافة")}</button></form>}
      </Section>
    </div>
  );
}

function Notes() {
  const { tx } = useT();
  const { refs, me } = useTransport();
  const [add, setAdd] = useState(false);
  const list = useMemo(() => [...refs.raw.prefs].sort((a, b) => ["never", "avoid", "prefer", "note"].indexOf(a.kind) - ["never", "avoid", "prefer", "note"].indexOf(b.kind)), [refs]);
  return (
    <Section title={tx("Notes and preferences", "الملاحظات والتفضيلات")} hint={tx("What you know and the system does not: who a client prefers, who must not go somewhere. They appear as warnings and in the suggestions.", "ما تعرفه أنت ولا يعرفه النظام: من يفضله العميل، ومن لا يصح أن يذهب إلى مكان ما. تظهر تنبيهًا في الخطة وضمن الاقتراحات.")} action={me.can_edit ? <button className="btn btn-line btn-sm" onClick={() => setAdd(true)}><Ic n="plus" size={14} />{tx("Add", "إضافة")}</button> : null}>
      {list.length ? <ul className="divide-y divide-line border-y border-line">{list.map((p) => <PrefRow key={p.id} p={p} who />)}</ul> : <p className="border-t border-line py-4 text-muted">{tx("Nothing saved yet.", "لا يوجد شيء محفوظ بعد.")}</p>}
      {add && <PrefDialog onClose={() => setAdd(false)} />}
    </Section>
  );
}

/* ----------------------------------------------------------------- team --- */
type Mate = { id: string; name: string; username: string | null; role: string; phone: string | null; is_active: boolean };
function Team() {
  const { tx } = useT();
  const { me } = useTransport();
  const toast = useToast();
  const { data, reload, error } = useGet<{ team: Mate[]; slug: string }>("/team");
  const [add, setAdd] = useState(false);
  const [v, setV] = useState({ name: "", username: "", role: "dispatcher" });
  const [pw, setPw] = useState<{ login: string; password: string } | null>(null);
  const [err, setErr] = useState<string | null>(null);
  if (error) return <p className="note note-bad">{error}</p>;
  if (!data) return <Loading />;
  const R: Record<string, [string, string]> = { owner: ["Owner", "صاحب الشركة"], manager: ["Manager", "مدير"], dispatcher: ["Dispatcher", "مسؤول التشغيل"], viewer: ["View only", "اطلاع فقط"] };
  const H: Record<string, [string, string]> = { manager: ["Everything, with prices and users", "كل شيء، ومعه الأسعار والمستخدمون"], dispatcher: ["Plans, publishes, covers lines and edits drivers and lines", "يخطط وينشر ويغطي الخطوط ويعدّل السائقين والخطوط"], viewer: ["Sees everything, changes nothing", "يرى كل شيء ولا يغيّر شيئًا"] };
  const run = async (fn: () => Promise<unknown>) => { try { await fn(); await reload(); } catch (e) { toast.error((e as Error).message); } };
  const save = async () => { setErr(null); try { const r = await act("/team", v); setPw({ login: r.login as string, password: r.password as string }); setAdd(false); setV({ name: "", username: "", role: "dispatcher" }); await reload(); } catch (e) { setErr((e as Error).message); } };
  return (
    <Section title={tx("Office users", "مستخدمو المكتب")} hint={tx("Drivers are not here: they sign in to the driver app with their mobile and a code.", "السائقون ليسوا هنا: يدخلون إلى تطبيق السائق برقم الموبايل ورمز.")} action={<button className="btn btn-primary btn-sm" onClick={() => setAdd(true)}><Ic n="plus" size={14} />{tx("New user", "مستخدم جديد")}</button>}>
      <ul>{data.team.map((u) => (
        <li key={u.id} className="flex items-center gap-4 border-t border-line py-3 last:border-b"><span className="min-w-0 flex-1"><bdi className="block truncate font-medium text-fg">{u.name}</bdi><bdi className="block truncate text-[13px] text-muted" dir="ltr">{u.username}@{data.slug}</bdi></span>{!u.is_active && <Chip tone="bad">{tx("Stopped", "موقوف")}</Chip>}<span className="text-body">{tx(...(R[u.role] ?? [u.role, u.role]))}</span>
          {u.role !== "owner" && u.id !== me.id ? <Menu label={tx("Actions", "إجراءات")} width={220} items={[...(["manager", "dispatcher", "viewer"] as const).filter((r) => r !== u.role && (r !== "manager" || me.role === "owner")).map((r) => ({ label: tx(`Make ${R[r][0].toLowerCase()}`, `اجعله: ${R[r][1]}`), icon: "person" as const, onClick: () => void run(() => act(`/team/${u.id}`, { role: r }, "PATCH")) })), "line", { label: tx("New password", "كلمة مرور جديدة"), icon: "key", onClick: async () => { try { const r = await act(`/team/${u.id}/password`); setPw({ login: `${u.username}@${data.slug}`, password: String(r.password ?? r.temporary_password ?? "") }); } catch (e) { toast.error((e as Error).message); } } }, { label: u.is_active ? tx("Stop the account", "إيقاف الحساب") : tx("Allow again", "السماح مجددًا"), icon: "close", danger: u.is_active, onClick: () => void run(() => act(`/team/${u.id}`, { is_active: !u.is_active }, "PATCH")) }]} /> : <span className="w-[34px]" />}</li>
      ))}</ul>
      <Dialog open={add} onClose={() => setAdd(false)} title={tx("New user", "مستخدم جديد")} footer={<div className="flex justify-end gap-2"><button className="btn btn-quiet" onClick={() => setAdd(false)}>{tx("Cancel", "إلغاء")}</button><button className="btn btn-primary" disabled={v.name.trim().length < 2 || v.username.trim().length < 2} onClick={() => void save()}>{tx("Create", "إنشاء")}</button></div>}>
        {err && <p className="note note-bad mb-3">{err}</p>}
        <div className="grid gap-4 sm:grid-cols-2"><Field label={tx("Name", "الاسم")}><input className="field" autoFocus value={v.name} onChange={(e) => setV({ ...v, name: e.target.value })} /></Field><Field label={tx("Username", "اسم المستخدم")} hint={<bdi dir="ltr">{(v.username || "name").toLowerCase()}@{data.slug}</bdi>}><input className="field" dir="ltr" value={v.username} onChange={(e) => setV({ ...v, username: e.target.value.replace(/[^A-Za-z0-9._-]/g, "") })} /></Field></div>
        <fieldset className="mt-4"><legend className="lbl mb-1.5">{tx("May do", "الصلاحية")}</legend>{(["dispatcher", "viewer", ...(me.role === "owner" ? ["manager"] : [])]).map((r) => <label key={r} className="flex cursor-pointer items-start gap-2.5 border-t border-line py-2.5"><input type="radio" name="role" className="mt-1" checked={v.role === r} onChange={() => setV({ ...v, role: r })} /><span><span className="block font-medium text-fg">{tx(...R[r])}</span><span className="block text-[13px] text-muted">{tx(...H[r])}</span></span></label>)}</fieldset>
      </Dialog>
      <Dialog open={!!pw} onClose={() => setPw(null)} title={tx("Copy these now", "انسخ البيانات الآن")} footer={<div className="flex justify-end"><button className="btn btn-primary" onClick={() => setPw(null)}>{tx("Done", "تم")}</button></div>}><p className="mb-3 text-body">{tx("The password is shown once.", "تظهر كلمة المرور مرة واحدة فقط.")}</p><Copy label={tx("Username", "اسم المستخدم")} v={pw?.login ?? ""} /><Copy label={tx("Password", "كلمة المرور")} v={pw?.password ?? ""} /></Dialog>
    </Section>
  );
}
