"use client";

// Which tracking device is on which bus. The office either confirms a match the
// system found (same plate, or the bus number in the tracking account) or
// chooses the device itself. Nothing is linked without a person saying yes.

import { useState } from "react";
import { Bus as Plate, Dot, Ic, SearchBox, Section, cx, num } from "@/components/ui";
import { useT } from "@/lib/i18n";
import { fmtDateTime } from "@/lib/time";
import { useToast } from "@/lib/toast";
import { act, fold, type GpsBus } from "@/lib/transport";
import { gpsSay } from "./live";
import { useGet, useTransport } from "./store";
import { busesN } from "./words";

type Seen = Pick<GpsBus, "state" | "at" | "kmh">;
type Car = { id: string; device: string | null; seen: Seen | null; refused: boolean; suggest: { device: string; why: "plate" | "number" } | null };
type Device = { device: string; name: string | null; plate: string | null; vehicle_id: string | null };
export type Itrack = { on: boolean; problem: string | null; code: number | null; ok_at: string | null; accounts?: { n: number; problem: string | null; code: number | null; devices: number }[]; list: boolean; vehicles: Car[]; devices: Device[] };
type Tx = (en: string, ar: string) => string;

/** Why no positions arrive, in words the office can act on. */
function trouble(p: string, tx: Tx): [string, string] {
  switch (p) {
    case "starting": case "waiting": return [tx("Connecting to the tracking account…", "جارٍ الاتصال بحساب التتبع…"), tx("This takes about a minute.", "يستغرق ذلك دقيقة تقريبًا.")];
    case "missing": return [tx("The tracking account is not connected yet.", "حساب التتبع لم يُوصَّل بعد."), tx("The system's team adds it once. You can already say which device is on which bus.", "يضيفه فريق النظام مرة واحدة. ويمكنك من الآن تحديد جهاز كل حافلة.")];
    case "password": return [tx("The tracking account refused the name or the password.", "رفض حساب التتبع الاسم أو كلمة المرور."), tx("Ask the system's team to correct them.", "اطلب من فريق النظام تصحيحهما.")];
    case "permission": return [tx("The tracking account does not allow other systems to read it.", "حساب التتبع لا يسمح لأنظمة أخرى بالقراءة منه."), tx("Ask the tracking company to allow it (they call it Open API).", "اطلب من شركة التتبع السماح بذلك (يسمونه Open API).")];
    case "shared": return [tx("Another system is using the same tracking account.", "نظام آخر يستخدم حساب التتبع نفسه."), tx("Each one signs the other out. Ask the tracking company for a separate account.", "كل منهما يُخرج الآخر. اطلب من شركة التتبع حسابًا مستقلًا.")];
    case "busy": return [tx("The tracking company asked us to slow down.", "طلبت شركة التتبع إبطاء الطلبات."), tx("Positions continue by themselves in a few minutes.", "ستعود المواقع تلقائيًا بعد دقائق.")];
    case "network": return [tx("The tracking company is not answering now.", "شركة التتبع لا تستجيب الآن."), tx("We keep trying. The map shows how old each position is.", "نواصل المحاولة، والخريطة توضح وقت كل موقع.")];
    case "off": case "no_company": return [tx("Tracking by the bus devices is turned off.", "التتبع عبر أجهزة الحافلات متوقف."), tx("Ask the system's team to turn it on.", "اطلب من فريق النظام تشغيله.")];
    default: return [tx("Positions are not arriving now.", "المواقع لا تصل الآن."), tx("We try again by ourselves. If it stays like this, tell the system's team.", "نعيد المحاولة تلقائيًا. إذا استمر ذلك فأخبر فريق النظام.")];
  }
}

const nameOf = (d: Device | undefined, ref: string) => d?.plate || d?.name || ref;

function useLink(reload: () => Promise<void>) {
  const { tx } = useT();
  const toast = useToast();
  const [busy, setBusy] = useState(false);
  const run = async (fn: () => Promise<unknown>, ok: string) => { setBusy(true); try { await fn(); toast.success(ok); await reload(); return true; } catch (e) { toast.error((e as Error).message); await reload(); return false; } finally { setBusy(false); } };
  return {
    busy,
    link: (links: { vehicle_id: string; device: string }[]) => run(() => act("/itrack/link", { links }), links.length > 1 ? tx("All linked", "تم ربطها كلها") : tx("Linked", "تم الربط")),
    unlink: (id: string) => run(() => act(`/itrack/link/${id}`, undefined, "DELETE"), tx("Device removed from the bus", "أُزيل الجهاز من الحافلة")),
  };
}

/** One bus: its device and state, or the way to give it one. */
function Tracker({ c, d, reload }: { c: Car; d: Itrack; reload: () => Promise<void> }) {
  const { tx, lang } = useT();
  const { me } = useTransport();
  const { busy, link, unlink } = useLink(reload);
  const [open, setOpen] = useState(false), [typed, setTyped] = useState("");
  const dev = (ref: string) => d.devices.find((x) => x.device === ref);
  const free = d.devices.filter((x) => !x.vehicle_id);
  const save = async (ref: string) => { if (ref.trim() && (await link([{ vehicle_id: c.id, device: ref }]))) { setOpen(false); setTyped(""); } };
  if (c.device && !open) {
    const say = c.seen ? gpsSay(c.seen, tx, lang) : null;
    return (
      <span className="flex min-w-0 flex-1 flex-wrap items-center gap-x-4 gap-y-0.5">
        <span className="min-w-0 flex-1"><bdi className="block truncate text-fg">{nameOf(dev(c.device), c.device)}</bdi>
          <span className="flex items-center gap-2 text-[13px] text-muted">{c.refused ? <span className="text-warn">{tx("The tracking account no longer has this device", "هذا الجهاز لم يعد في حساب التتبع")}</span> : say ? <><Dot tone={say.tone} hollow={say.tone === "none"} />{say.text}{say.sub ? `${lang === "ar" ? "، " : ", "}${say.sub}` : ""}</> : tx("Waiting for its first position", "بانتظار أول موقع")}</span></span>
        {me.can_edit && <span className="flex gap-1"><button type="button" className="btn btn-quiet btn-sm" disabled={busy} onClick={() => setOpen(true)}>{tx("Change", "تغيير")}</button><button type="button" className="btn btn-icon btn-sm" disabled={busy} aria-label={tx("Remove the device", "إزالة الجهاز")} onClick={() => void unlink(c.id)}><Ic n="trash" size={15} /></button></span>}
      </span>
    );
  }
  if (!me.can_edit) return <span className="min-w-0 flex-1 text-muted">{tx("No device", "بلا جهاز")}</span>;
  if (c.suggest && !open) {
    const x = dev(c.suggest.device);
    return (
      <span className="flex min-w-0 flex-1 flex-wrap items-center gap-x-4 gap-y-1">
        <span className="min-w-0 flex-1"><bdi className="block truncate text-fg">{nameOf(x, c.suggest.device)}</bdi><span className="block text-[13px] text-muted">{c.suggest.why === "plate" ? tx("Same plate. Is this it?", "اللوحة نفسها. هل هذا جهازها؟") : tx("Has the same number. Is this it?", "يحمل الرقم نفسه. هل هذا جهازها؟")}</span></span>
        <span className="flex gap-1"><button type="button" className="btn btn-line btn-sm" disabled={busy} onClick={() => void save(c.suggest!.device)}>{tx("Yes, link it", "نعم، اربطه")}</button><button type="button" className="btn btn-quiet btn-sm" disabled={busy} onClick={() => setOpen(true)}>{tx("Another", "جهاز آخر")}</button></span>
      </span>
    );
  }
  return (
    <form className="flex min-w-0 flex-1 flex-wrap items-center gap-2" onSubmit={(e) => { e.preventDefault(); void save(typed); }}>
      {free.length > 0 && <select className="field field-sm min-w-0 flex-1" disabled={busy} value="" aria-label={tx("Device", "الجهاز")} onChange={(e) => void save(e.target.value)}><option value="">{tx("Choose its device", "اختر جهازها")}</option>{free.map((x) => <option key={x.device} value={x.device}>{[x.plate, x.name !== x.plate ? x.name : null, `…${x.device.slice(-5)}`].filter(Boolean).join(" · ")}</option>)}</select>}
      {!free.length && <><input className="field field-sm tnum min-w-0 flex-1" dir="ltr" inputMode="numeric" value={typed} onChange={(e) => setTyped(e.target.value)} placeholder={tx("Device number, 15 digits", "رقم الجهاز، ١٥ رقمًا")} aria-label={tx("Device number", "رقم الجهاز")} /><button className="btn btn-line btn-sm" disabled={busy || !typed.trim()}>{tx("Link", "ربط")}</button></>}
      {open && <button type="button" className="btn btn-quiet btn-sm" onClick={() => setOpen(false)}>{tx("Cancel", "إلغاء")}</button>}
    </form>
  );
}

/** Settings → Tracking. */
export function ItrackPanel({ d, reload }: { d: Itrack; reload: () => Promise<void> }) {
  const { tx, lang } = useT();
  const { refs, me } = useTransport();
  const { busy, link } = useLink(reload);
  const [q, setQ] = useState("");
  const linked = d.vehicles.filter((c) => c.device).length, found = d.vehicles.filter((c) => c.suggest);
  const bad = d.problem ? trouble(d.problem, tx) : null, down = (d.accounts ?? []).filter((a) => a.problem), calm = d.problem === "starting" || d.problem === "waiting" || d.problem === "missing";
  const list = d.vehicles.filter((c) => !fold(q) || fold(`${refs.bus.get(c.id)?.no ?? ""} ${refs.bus.get(c.id)?.plate ?? ""} ${c.device ?? ""}`).includes(fold(q)));
  return (
    <div className="mb-10">
      <div className={cx("note mb-6", !bad ? "note-good" : !calm && "note-warn")}><Dot tone={!bad ? "good" : calm ? "none" : "warn"} hollow={!!bad && calm} /><div>
        <p className="font-medium text-fg">{bad ? bad[0] : tx("Connected to the company's tracking account.", "متصل بحساب التتبع الخاص بالشركة.")}</p>
        <p className="mt-0.5 text-[13.5px] text-body">{bad ? bad[1] : linked ? tx(`${busesN(linked, "en")} of ${num(d.vehicles.length, "en")} on the live map.`, `${busesN(linked, lang)} من ${num(d.vehicles.length, lang)} على الخريطة المباشرة.`) : tx("Link each bus to its device below and it appears on the live map.", "اربط كل حافلة بجهازها بالأسفل فتظهر على الخريطة المباشرة.")}</p>
        {bad && (d.code != null || d.ok_at) && <p className="mt-0.5 text-[13px] text-muted">{d.ok_at ? tx(`Last answer ${fmtDateTime(d.ok_at, "en")}. `, `آخر رد ${fmtDateTime(d.ok_at, lang)}. `) : ""}{d.code != null ? tx(`Number for the system's team: ${d.code}`, `رقم يفيد فريق النظام: ${num(d.code, lang).replace(/[٬,]/g, "")}`) : ""}</p>}
      </div></div>
      {!bad && down.map((a) => { const [head, more] = trouble(a.problem!, tx); return (
        <div key={a.n} className="note note-warn -mt-3 mb-6"><Dot tone="warn" /><div><p className="font-medium text-fg">{tx(`Account ${a.n}: ${head}`, `الحساب ${num(a.n, lang)}: ${head}`)}</p><p className="mt-0.5 text-[13.5px] text-body">{more}{a.code != null ? ` (${a.code})` : ""}</p></div></div>
      ); })}
      <Section title={tx("Buses and their devices", "الحافلات وأجهزتها")} action={me.can_edit && found.length > 1 ? <button className="btn btn-primary btn-sm" disabled={busy} onClick={() => void link(found.map((c) => ({ vehicle_id: c.id, device: c.suggest!.device })))}>{tx(`I checked them, link the ${found.length}`, `راجعتها، اربط الـ${num(found.length, lang)}`)}</button> : null}>
        {found.length > 0 && <p className="mb-2 text-[13.5px] text-body">{tx("We found a likely device for some buses. Check each one, then confirm.", "وجدنا جهازًا محتملًا لبعض الحافلات. راجع كل واحد ثم أكّد.")}</p>}
        {d.vehicles.length > 12 && <SearchBox value={q} onChange={setQ} placeholder={tx("Bus or device", "حافلة أو جهاز")} className="mb-2 w-full sm:w-[260px]" />}
        {d.vehicles.length ? <ul>{list.map((c) => <li key={c.id} className="flex min-h-[52px] items-center gap-4 border-t border-line py-2 text-[14px] last:border-b"><span className="w-[64px] shrink-0"><Plate n={refs.bus.get(c.id)?.no} /></span><Tracker c={c} d={d} reload={reload} /></li>)}</ul>
          : <p className="border-t border-line py-4 text-muted">{tx("Add the company's buses first.", "أضف حافلات الشركة أولًا.")}</p>}
      </Section>
    </div>
  );
}

/** The same, inside a bus's own panel. Nothing shows for a company without a tracking account. */
export function TrackerFact({ id }: { id: string }) {
  const { tx } = useT();
  const { data, reload } = useGet<Itrack>("/itrack", 20000);
  const c = data?.on ? data.vehicles.find((x) => x.id === id) : undefined;
  if (!c || !data) return null;
  return <div className="col-span-2 min-w-0"><dt className="text-[13px] text-muted">{tx("Tracking device", "جهاز التتبع")}</dt><dd className="mt-1 flex">{<Tracker c={c} d={data} reload={reload} />}</dd></div>;
}
