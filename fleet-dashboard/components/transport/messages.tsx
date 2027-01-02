"use client";

// What the dispatcher sends from his own WhatsApp: the list for the company's group, and one message for each driver. The texts are made
// on the server. Nothing is sent from here, and nothing leaves before the day is confirmed: until then the texts are only read. After it
// each one is copied, or opened in WhatsApp with the text ready. Opening does not prove that it was sent, so the person marks it himself.
// A trip that changes afterwards takes its text back: it waits for a new confirmation, and whoever holds the old text is pointed out.

import { useState } from "react";
import { Drawer, ErrorNote, Ic, Sk, cx, num } from "@/components/ui";
import { useT } from "@/lib/i18n";
import { fmtDateTime } from "@/lib/time";
import { useToast } from "@/lib/toast";
import { act, addDays, clock, dayName } from "@/lib/transport";
import { useTransport } from "./store";
import { after, driversN, fleet, outsideN, tripsN } from "./words";

const sep = (l: string) => (l === "ar" ? "، " : ", ");

type Note = { text: string; mark: string; trips: number; state: "wait" | "changed" | "ready" | "sent"; again: boolean; copied_at: string | null; opened_at: string | null; sent_at: string | null; wa: string | null };
export type GroupText = Note & { key: string; site: string; sheet: string; dawn: boolean; bare: number; later: number; outside: number; unnamed: number; unnamed_trips: number };
export type DriverText = Note & { driver: string; name: string; bus: string | null; from: number | null; hired?: boolean; for?: string | null; phone: boolean };
export type Texts = { day: string; groups: GroupText[]; no_dawn: string[]; drivers: DriverText[]; confirmed_at: string | null; confirmed_by: string | null; open: number; assigned: boolean };
type Any = GroupText | DriverText;
/** The texts of a day as useGet holds them: read, and put back changed after a step. */
export type Held = { data: Texts | null; error: string | null; loading: boolean; reload: () => Promise<void>; put: (d: Texts) => void };

const keyOf = (x: Any) => ("driver" in x ? x.driver : x.key);
/** What a list is called: the day's own, or the early departures of the sheet before it. */
const listName = (g: GroupText, site: string | undefined, tx: (e: string, a: string) => string) => (g.dawn ? tx(`Departures, ${site ?? ""}`, `انصرافات ${site ?? ""}`) : tx("The group list", "قائمة الجروب"));
/** He may hold an old text, or his confirmed trips changed: he has to hear it again. */
export const stale = (x: Note) => x.state === "changed" || x.again;
/** The line above a plan whose messages are old: some wait for a new confirmation, or only to be sent again. */
export const staleText = (d: DriverText[], tx: (e: string, a: string) => string, lang: string) => {
  const open = d.filter((x) => x.state === "changed").length, n = d.length;
  return open ? tx(`The trips of ${driversN(open, "en")} changed after they were confirmed. Confirm the day, then send the messages again.`, `تغيّرت رحلات ${after(driversN(open, lang))} بعد تأكيدها. أكّد اليوم، ثم أعد إرسال الرسائل.`)
    : tx(`${driversN(n, "en")} may hold an older message. Send the new one.`, `قد تكون مع ${after(driversN(n, lang))} رسالة أقدم من التوزيع المؤكَّد. أرسل الرسالة الجديدة.`);
};

/** Copies on a phone too, where the page may not be allowed to use the clipboard directly. */
async function toClipboard(text: string): Promise<boolean> {
  try { await navigator.clipboard.writeText(text); return true; } catch { /* the older way */ }
  const box = document.createElement("textarea");
  box.value = text;
  box.style.cssText = "position:fixed;inset:0 auto auto 0;opacity:0";
  (document.querySelector("[role=dialog]") ?? document.body).appendChild(box);
  box.select();
  const ok = document.execCommand("copy");
  box.remove();
  return ok;
}

// WhatsApp's own page refuses a very long address: such a text is copied, and WhatsApp opens for it to be pasted
const LONG = 6000;
export function waLink(x: Note): { href: string; paste: boolean } | null {
  if (!x.wa) return null;
  const t = encodeURIComponent(x.text);
  if (t.length <= LONG) return { href: `${x.wa}?text=${t}`, paste: false };
  const phone = x.wa.replace(/\D/g, "");
  return typeof navigator !== "undefined" && /Android|iPhone|iPad/i.test(navigator.userAgent) ? { href: `whatsapp://send?${phone ? `phone=${phone}&` : ""}text=${t}`, paste: false } : { href: phone ? `https://web.whatsapp.com/send?phone=${phone}` : "https://web.whatsapp.com/", paste: true };
}

/** The steps of a text: each is written on the server, which refuses a text that is not confirmed or has just changed. */
function useSteps(day: string, held: Held) {
  const { tx } = useT();
  const toast = useToast();
  const { me } = useTransport();
  const note = async (x: Any, did: "copied" | "opened" | "sent" | "not_sent") => {
    if (!me.can_edit) return true;
    try { await act(`/dispatch/${day}/messages/did`, { did, what: "driver" in x ? "driver" : "group", key: keyOf(x), mark: x.mark }); }
    catch (e) { toast.error((e as Error).message); void held.reload(); return false; }
    const now = new Date().toISOString();
    const seen = <T extends Any>(y: T): T => (keyOf(y) !== keyOf(x) ? y : did === "sent" ? { ...y, state: "sent", again: false, sent_at: now } : did === "not_sent" ? { ...y, state: "ready", sent_at: null } : { ...y, [did === "copied" ? "copied_at" : "opened_at"]: now });
    if (held.data) held.put({ ...held.data, groups: held.data.groups.map(seen), drivers: held.data.drivers.map(seen) });
    return true;
  };
  return {
    note,
    copy: async (x: Any) => {
      if (!await toClipboard(x.text)) { toast.error(tx("This browser does not allow copying. Open the text and select it.", "المتصفح لا يسمح بالنسخ. افتح النص وحدده بنفسك.")); return; }
      if (await note(x, "copied")) toast.success("driver" in x ? tx(`Copied ${x.name}'s message`, `نُسخت رسالة ${x.name}`) : tx("The list was copied", "نُسخت القائمة"));
    },
    opened: async (x: Any, paste: boolean) => {
      if (paste && await toClipboard(x.text)) toast.success("driver" in x ? tx("The message was copied. Paste it in the chat.", "نُسخت الرسالة. الصقها في المحادثة.") : tx("The list was copied. Open the group and paste it.", "نُسخت القائمة. افتح الجروب والصقها."));
      await note(x, "opened");
    },
  };
}

function State({ x }: { x: Any }) {
  const { tx, lang } = useT(), him = "driver" in x;
  if (x.state === "sent") return <span className="inline-flex items-center gap-1 text-muted"><Ic n="check" size={13} className="text-accent" />{tx("Marked as sent", "عُلّمت مُرسلة")} <span className="tnum">{fmtDateTime(x.sent_at, lang)}</span></span>;
  if (x.state === "changed") return <span className="text-warn">{x.again ? tx("Changed, and an older text may be out: confirm, then send it again", "تغيّرت، وقد تكون أُرسلت من قبل: أكّد ثم أرسلها من جديد") : tx("Changed after the confirmation: confirm again", "تغيّرت بعد التأكيد: أكّد من جديد")}</span>;
  if (x.state === "ready" && x.again) return <span className="text-warn">{him ? tx("He may hold an older message: send this one", "قد تكون معه رسالة أقدم: أرسل له هذه") : tx("An older list went out: send this one", "قد تكون أُرسلت قائمة أقدم: أرسل هذه")}</span>;
  if (x.state === "ready" && (x.opened_at || x.copied_at)) return <span className="text-muted">{x.opened_at ? tx("Opened in WhatsApp", "فُتحت في واتساب") : tx("Copied", "نُسخت")} <span className="tnum">{fmtDateTime(x.opened_at ?? x.copied_at, lang)}</span>{sep(lang)}{tx("not marked as sent", "ولم تُعلَّم مُرسلة")}</span>;
  return null;
}

/** What can be done with one confirmed text. Without a number there is only the copy. */
export function Send({ x, day, held, small, onConfirm }: { x: Any; day: string; held: Held; small?: boolean; onConfirm?: () => void }) {
  const { tx } = useT();
  const { me } = useTransport();
  const step = useSteps(day, held), name = "driver" in x ? x.name : tx("the group", "الجروب"), link = waLink(x), b = cx("btn", small && "btn-sm shrink-0");
  if (x.state === "wait" || x.state === "changed") return onConfirm ? <button type="button" className="btn btn-line" onClick={onConfirm}>{tx("Confirm the day to send his message", "أكّد اليوم لإرسال رسالته")}</button> : null;
  return (
    <span className="flex flex-wrap items-center gap-2">
      {link && <a className={cx(b, x.state === "sent" ? "btn-quiet" : small ? "btn-line" : "btn-primary")} href={link.href} target="_blank" rel="noreferrer" aria-label={tx(`Open WhatsApp with the message for ${name}`, `افتح واتساب برسالة ${name}`)} onClick={() => void step.opened(x, link.paste)}>{small ? tx("WhatsApp", "واتساب") : tx("Open in WhatsApp", "افتح في واتساب")}</a>}
      {small && link ? <button type="button" className="btn btn-icon btn-sm shrink-0" title={tx("Copy", "نسخ")} aria-label={tx(`Copy the message for ${name}`, `انسخ رسالة ${name}`)} onClick={() => void step.copy(x)}><Ic n="copy" size={14} /></button>
        : <button type="button" className={cx(b, link || x.state === "sent" ? "btn-line" : small ? "btn-line" : "btn-primary")} aria-label={tx(`Copy the message for ${name}`, `انسخ رسالة ${name}`)} onClick={() => void step.copy(x)}><Ic n="copy" size={14} />{tx("Copy", "انسخ")}</button>}
      {me.can_edit && (small ? <button type="button" aria-pressed={x.state === "sent"} className={cx("btn btn-icon btn-sm shrink-0", x.state === "sent" && "!text-accent")} title={x.state === "sent" ? tx("Marked as sent. Press to take it back.", "عُلّمت مُرسلة. انقر للتراجع.") : tx("Mark as sent", "علّمها مُرسلة")} aria-label={tx(`The message for ${name} was sent`, `أُرسلت رسالة ${name}`)} onClick={() => void step.note(x, x.state === "sent" ? "not_sent" : "sent")}><Ic n="check" size={16} /></button>
        : <label className="flex cursor-pointer items-center gap-2 text-[14px] text-fg"><input type="checkbox" checked={x.state === "sent"} onChange={(e) => void step.note(x, e.target.checked ? "sent" : "not_sent")} />{tx("I sent it", "أرسلتها")}</label>)}
    </span>
  );
}

/** The day's own step: nothing leaves before it. */
function Gate({ d, day, held }: { d: Texts; day: string; held: Held }) {
  const { tx, lang } = useT();
  const { me } = useTransport();
  const toast = useToast();
  const [busy, setBusy] = useState(false);
  const bare = d.groups.reduce((n, g) => n + g.bare, 0), all = [...d.groups, ...d.drivers];
  const send = async (undo: boolean) => {
    setBusy(true);
    try { held.put(await act(`/dispatch/${day}/messages/confirm`, undo ? { undo } : { marks: Object.fromEntries(all.map((x) => [keyOf(x), x.mark])) }) as unknown as Texts); toast.success(undo ? tx("The confirmation was taken back", "أُلغي التأكيد") : tx("Confirmed. The messages are ready.", "تم التأكيد، والرسائل جاهزة.")); }
    catch (e) { toast.error((e as Error).message); void held.reload(); }
    setBusy(false);
  };
  if (!d.assigned && !all.some(stale)) return <p className="note mb-6">{tx("No trip has a driver yet, so there is nothing to confirm.", "لا توجد رحلة لها سائق بعد، فلا يوجد ما يُؤكَّد.")}</p>;
  if (!d.open) return <p className="mb-6 flex flex-wrap items-center gap-x-2 text-[13.5px] text-muted"><Ic n="check" size={14} className="text-accent" /><span>{tx("Confirmed", "تم التأكيد")} <span className="tnum">{fmtDateTime(d.confirmed_at, lang)}</span>{d.confirmed_by && <>{sep(lang)}<bdi>{d.confirmed_by}</bdi></>}</span>{me.can_edit && <button type="button" className="link" disabled={busy} onClick={() => void send(true)}>{tx("Take it back", "ألغِ التأكيد")}</button>}</p>;
  return (
    <div className={cx("note mb-6 !block", d.confirmed_at && "note-warn")}>
      <p className="font-medium">{d.confirmed_at ? tx("The assignment changed after it was confirmed", "تغيّر التوزيع بعد تأكيده") : tx("The assignment is not confirmed yet", "التوزيع غير مؤكَّد بعد")}</p>
      <p className="mt-0.5 text-[13.5px]">{d.confirmed_at ? tx("Read what changed below, confirm it, then send it again.", "راجع ما تغيّر في الأسفل وأكّده، ثم أرسله من جديد.") : tx("Read the messages, then confirm. Until then they cannot be copied or opened in WhatsApp.", "راجع الرسائل ثم أكّد. وقبل التأكيد لا يمكن نسخها ولا فتحها في واتساب.")}{bare > 0 && <> {tx(`${tripsN(bare, "en")} still without a driver.`, `ما زالت ${tripsN(bare, lang)} بلا سائق.`)}</>}</p>
      {me.can_edit && <button type="button" className="btn btn-primary mt-3" disabled={busy || !d.assigned && !all.some(stale)} onClick={() => void send(false)}>{busy ? tx("Confirming…", "جارٍ التأكيد…") : d.confirmed_at ? tx("Confirm the changes", "أكّد التغييرات") : tx("Confirm the assignment", "أكّد التوزيع")}</button>}
    </div>
  );
}

/** The text as it will look, whichever language the page is in: it is Arabic. WhatsApp's own stars become bold. Before it is confirmed it
 *  is only read. */
function Bubble({ text, draft }: { text: string; draft?: boolean }) {
  return <div dir="rtl" lang="ar" className={cx("tr-said", draft && "select-none")}>{text.split("\n").map((l, i) => { const b = /^\*(.+)\*$/.exec(l); return <p key={i}>{b ? <b>{b[1]}</b> : l || "\u00a0"}</p>; })}</div>;
}

/** What the marks after a name mean. It stands beside the list and is never copied with it. */
function Legend() {
  const { tx } = useT();
  const { refs } = useTransport();
  const rows: [string, string][] = [["🚗", tx("a private car on a bus-size trip", `ملاكي أخذ رحلة ${fleet(refs).bus}`)], ["✌️", tx("a far area, counts as two trips", "منطقة بعيدة، بمشوارين")], ["😡", tx("right after another trip, in the crowded hours", "بعد رحلة أخرى مباشرة، في وقت الزحام")]];
  return <p className="flex w-full flex-wrap gap-x-4 gap-y-0.5 text-[13px] text-muted">{rows.map(([e, t]) => <span key={e} className="whitespace-nowrap">{e} {t}</span>)}</p>;
}

export function Messages({ day, held, onClose, start = null }: { day: string; held: Held; onClose: () => void; start?: string | null }) {
  const { tx, lang } = useT();
  const { refs } = useTransport();
  const [at, setAt] = useState<string | null>(start);
  const d = held.data;
  const one = d ? d.drivers.find((x) => x.driver === at) ?? d.groups.find((x) => x.key === at) ?? null : null;
  // the sheet's early departures are in the next plan day: they get their drivers with it
  const cut = refs.raw.settings.sheet?.cutoff_min ?? 180, next = dayName(addDays(day, 1), lang, { weekday: "long" });
  const later = (g: GroupText) => g.later > 0 && <span className="block">{tx(`${tripsN(g.later, "en")} after ${clock(cut, "en")} get their names with ${next}'s plan`, `${tripsN(g.later, lang)} بعد ${clock(cut, lang)} تأخذ أسماءها مع توزيع ${next}`)}</span>;
  const cars = (g: GroupText) => tx(`${num(g.unnamed, "en")} outside vehicle${g.unnamed === 1 ? "" : "s"} without a name yet (${tripsN(g.unnamed_trips, "en")})`, `${outsideN(g.unnamed, lang)} بلا اسم حتى الآن (${tripsN(g.unnamed_trips, lang)})`);
  const bare = (g: GroupText) => (g.bare + g.unnamed + g.later > 0 ? <>{g.unnamed > 0 && <span className="block">{cars(g)}</span>}{g.bare > 0 && <span className="block">{tx(`${tripsN(g.bare, "en")} without a driver`, `${tripsN(g.bare, lang)} بلا سائق`)}</span>}{later(g)}</> : tx("Every trip has a name", "لكل رحلة اسم"));
  const draft = (x: Any) => x.state === "wait" || x.state === "changed";
  const line = (x: DriverText) => (
    <li key={x.driver} className="tr-item !gap-3">
      <button type="button" className="min-w-0 flex-1 text-start" onClick={() => setAt(x.driver)}>
        <span className="block truncate text-[14.5px] text-fg hover:underline"><bdi>{x.name}</bdi>{x.for && <span className="text-muted"> {tx("for", "مكان")} <bdi>{x.for}</bdi></span>}</span>
        {x.state === "ready" || x.state === "sent" || x.state === "changed" ? <span className="block text-[13px]"><State x={x} /></span> : null}
        {(x.state === "wait" || x.state === "ready" && !x.again && !x.opened_at && !x.copied_at) && <span className="block truncate text-[13px] text-muted">{tripsN(x.trips, lang)}{x.hired && <>{sep(lang)}{tx("from outside", "من الخارج")}</>}{x.bus && <>{sep(lang)}{tx("bus", fleet(refs).bus)} <bdi className="tnum">{x.bus}</bdi></>}</span>}
        {!x.phone && x.state !== "sent" && <span className="block text-[13px] text-warn">{draft(x) ? tx("No phone number", "لا يوجد رقم هاتف") : tx("No phone number: copy the message", "لا يوجد رقم هاتف: انسخ الرسالة")}</span>}
      </button>
      {draft(x) ? <button type="button" className="btn btn-quiet btn-sm shrink-0" onClick={() => setAt(x.driver)}>{tx("Read", "اقرأ")}</button> : <Send x={x} day={day} held={held} small />}
    </li>);

  if (one) {
    const driver = "driver" in one, back = () => (start ? onClose() : setAt(null));
    return (
      <Drawer open onClose={onClose} width={500} title={<>{!start && <button type="button" className="btn btn-icon btn-sm -ms-1.5 me-1.5 align-middle" aria-label={tx("Back to the messages", "رجوع إلى الرسائل")} onClick={back}><Ic n="back" size={16} flip /></button>}<bdi>{driver ? one.name : listName(one, refs.site.get(one.site)?.name, tx)}</bdi>{driver && one.for && <span className="font-normal text-muted"> {tx("for", "مكان")} <bdi>{one.for}</bdi></span>}
        <span className="block text-[13.5px] font-normal"><State x={one} /></span></>}
        footer={<div className="flex flex-wrap items-center gap-x-4 gap-y-2">{!driver && <><Legend /><span className="w-full text-[13.5px] text-muted">{bare(one)}</span></>}{driver && !one.phone && <span className="w-full text-[13.5px] text-warn">{tx("No phone number is saved for this driver, so WhatsApp cannot open on his chat. Copy the message.", "لا يوجد رقم هاتف مسجل لهذا السائق، فلا يمكن فتح محادثته في واتساب. انسخ الرسالة.")}</span>}
          {draft(one) ? <span className="text-[13.5px] text-muted">{tx("Not confirmed yet: this text is only for reading.", "غير مؤكَّدة بعد: هذا النص للقراءة فقط.")} {!start && <button type="button" className="link" onClick={back}>{tx("Back to confirm", "رجوع للتأكيد")}</button>}</span> : <Send x={one} day={day} held={held} />}</div>}>
        <Bubble text={one.text} draft={draft(one)} />
      </Drawer>);
  }
  const again = d?.drivers.filter(stale) ?? [], rest = d?.drivers.filter((x) => !stale(x)) ?? [], to = rest.filter((x) => x.state !== "sent"), sent = rest.filter((x) => x.state === "sent");
  const Part = ({ title, xs }: { title: string; xs: DriverText[] }) => (xs.length ? <section className="mb-8"><h3 className="t-sec mb-1.5">{title}<span className="ms-2 font-normal tnum text-muted">{num(xs.length, lang)}</span></h3><ul>{xs.map(line)}</ul></section> : null);
  return (
    <Drawer open onClose={onClose} width={500} title={<>{tx("Confirm and send", "التأكيد والرسائل")}<span className="block text-[13.5px] font-normal text-muted">{dayName(day, lang)}{sep(lang)}{tx("you send them, the system sends nothing", "ترسلها أنت، والنظام لا يرسل شيئًا")}</span></>}>
      {held.error && !d ? <ErrorNote onRetry={() => void held.reload()}>{held.error}</ErrorNote> : !d ? <div className="space-y-4">{[1, 2, 3, 4].map((i) => <Sk key={i} w={`${90 - i * 6}%`} h={36} />)}</div> : <>
        <Gate d={d} day={day} held={held} />
        {d.groups.map((g) => (
          <section key={g.key} className="mb-8">
            <h3 className="t-sec">{listName(g, refs.site.get(g.site)?.name, tx)}{g.dawn ? <span className="font-normal text-muted">{sep(lang)}{tx(`the sheet of ${dayName(g.sheet, "en", { weekday: "long" })}`, `شيت ${dayName(g.sheet, lang, { weekday: "long" })}`)}</span> : new Set(d.groups.map((x) => x.site)).size > 1 && <span className="text-muted">{sep(lang)}{refs.site.get(g.site)?.name}</span>}</h3>
            <p className="mb-2 mt-1 text-[14px] text-muted">{bare(g)}</p>
            <Legend />
            <div className="mt-3 flex flex-wrap items-center gap-x-3 gap-y-2"><Send x={g} day={day} held={held} /><button className={cx("btn", draft(g) ? "btn-line" : "btn-quiet")} onClick={() => setAt(g.key)}>{tx("Read it", "اقرأها")}</button><span className="w-full text-[13px]"><State x={g} /></span></div>
          </section>))}
        {(d.no_dawn ?? []).map((i) => <p key={i} className="mb-8 max-w-[60ch] text-[14px] text-muted">{tx(`There is no second list for ${refs.site.get(i)?.name ?? ""}: the sheet of ${dayName(addDays(day, -1), "en")}, which holds this morning's early departures, is not in the system.`, `لا توجد قائمة انصرافات ${refs.site.get(i)?.name ?? ""}: شيت ${dayName(addDays(day, -1), lang)}، وفيه انصرافات فجر هذا اليوم، غير موجود في النظام.`)}</p>)}
        <Part title={tx("Tell them again", "أبلغهم من جديد")} xs={again} />
        <Part title={to.some((x) => x.state === "ready") ? tx("Ready to send", "جاهزة للإرسال") : tx("The drivers", "السائقون")} xs={to} />
        <Part title={tx("Sent", "أُرسلت")} xs={sent} />
        {!d.drivers.length && <p className="text-[14px] text-muted">{tx("No driver has a trip on this day yet.", "لا توجد رحلات لأي سائق في هذا اليوم بعد.")}</p>}
      </>}
    </Drawer>
  );
}
