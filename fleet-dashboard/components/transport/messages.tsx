"use client";

// What the dispatcher pastes on his own WhatsApp: the list for the company's group, and one message for each driver. The texts are made
// on the server. Nothing is sent from here; what was copied is remembered, so a driver whose trips changed afterwards is pointed out.

import { useState } from "react";
import { Drawer, ErrorNote, Ic, Sk, cx, num } from "@/components/ui";
import { useT } from "@/lib/i18n";
import { fmtDateTime } from "@/lib/time";
import { useToast } from "@/lib/toast";
import { act, addDays, clock, dayName } from "@/lib/transport";
import { useTransport } from "./store";
import { fleet, outsideN, tripsN } from "./words";

const sep = (l: string) => (l === "ar" ? "، " : ", ");

type Copy = { text: string; mark: string; trips: number; state: "new" | "copied" | "changed"; copied_at: string | null };
export type GroupText = Copy & { site: string; bare: number; bare_later: number; outside: number; unnamed: number; unnamed_trips: number };
export type DriverText = Copy & { driver: string; name: string; bus: string | null; from: number | null; hired?: boolean };
export type Texts = { day: string; groups: GroupText[]; drivers: DriverText[] };
/** The texts of a day as useGet holds them: read, and put back changed after a copy. */
export type Held = { data: Texts | null; error: string | null; loading: boolean; reload: () => Promise<void>; put: (d: Texts) => void };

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

/** quiet: the row itself says that it was copied. */
export function useCopy(day: string, held: Held, quiet = false) {
  const { tx } = useT();
  const toast = useToast();
  const { me } = useTransport();
  return async (x: GroupText | DriverText) => {
    const driver = "driver" in x;
    if (!await toClipboard(x.text)) { toast.error(tx("This browser does not allow copying. Open the text and select it.", "المتصفح لا يسمح بالنسخ. افتح النص وحدده بنفسك.")); return; }
    if (me.can_edit) {
      try { await act(`/dispatch/${day}/messages/copied`, { what: driver ? "driver" : "group", key: driver ? x.driver : x.site, mark: x.mark }); }
      catch (e) { toast.error((e as Error).message); void held.reload(); return; }
      const now = new Date().toISOString(), seen = <T extends Copy>(y: T): T => ({ ...y, state: "copied", copied_at: now });
      if (held.data) held.put({ ...held.data, groups: held.data.groups.map((g) => (g === x ? seen(g) : g)), drivers: held.data.drivers.map((d) => (d === x ? seen(d) : d)) });
    }
    if (!quiet) toast.success(driver ? tx(`Copied ${x.name}'s message`, `نُسخت رسالة ${x.name}`) : tx("The list was copied", "نُسخت القائمة"));
  };
}

function State({ x }: { x: Copy }) {
  const { tx, lang } = useT();
  if (x.state === "changed") return <span className="text-warn">{"driver" in x ? tx("The message has changed", "رسالته اتغيرت") : tx("Changed since it was copied", "اتغيرت بعد نسخها")}</span>;
  if (x.state === "copied") return <span className="inline-flex items-center gap-1 text-muted"><Ic n="check" size={13} className="text-accent" />{tx("copied", "نُسخت")} <span className="tnum">{fmtDateTime(x.copied_at, lang)}</span></span>;
  return null;
}

/** The text as it will look, whichever language the page is in: it is Arabic. WhatsApp's own stars become bold. */
function Bubble({ text }: { text: string }) {
  return <div dir="rtl" lang="ar" className="tr-said">{text.split("\n").map((l, i) => { const b = /^\*(.+)\*$/.exec(l); return <p key={i}>{b ? <b>{b[1]}</b> : l || "\u00a0"}</p>; })}</div>;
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
  const { refs, me } = useTransport();
  const [at, setAt] = useState<string | null>(start);
  const copy = useCopy(day, held, me.can_edit), d = held.data;
  const one = d ? d.drivers.find((x) => x.driver === at) ?? d.groups.find((x) => x.site === at) ?? null : null;
  // the sheet's early departures are in the next plan day: they get their drivers with it
  const cut = refs.raw.settings.sheet?.cutoff_min ?? 180, next = dayName(addDays(day, 1), lang, { weekday: "long" });
  const later = (g: GroupText) => g.bare_later > 0 && tx(`, ${g.bare_later === g.bare ? "all" : num(g.bare_later, "en")} of them after ${clock(cut, "en")}, shared out with ${next}'s plan`, `، ${g.bare_later === g.bare ? "كلها" : `منها ${num(g.bare_later, lang)}`} بعد ${clock(cut, lang)} وتُوزَّع مع خطة ${next}`);
  const cars = (g: GroupText) => tx(`${num(g.unnamed, "en")} outside vehicle${g.unnamed === 1 ? "" : "s"} without a name yet (${tripsN(g.unnamed_trips, "en")})`, `${outsideN(g.unnamed, lang)} بلا اسم حتى الآن (${tripsN(g.unnamed_trips, lang)})`);
  const bare = (g: GroupText) => (g.bare + g.unnamed > 0 ? <>{g.unnamed > 0 && <span className="block">{cars(g)}</span>}{g.bare > 0 && <span className="block">{tx(`${tripsN(g.bare, "en")} without a driver`, `${tripsN(g.bare, lang)} بلا سائق`)}{later(g)}</span>}</> : tx("Every trip has a name", "لكل رحلة اسم"));
  const changed = d?.drivers.filter((x) => x.state === "changed") ?? [], rest = d?.drivers.filter((x) => x.state !== "changed") ?? [], done = rest.filter((x) => x.state === "copied").length;
  const line = (x: DriverText) => (
    <li key={x.driver} className="tr-item !gap-3">
      <button type="button" className="min-w-0 flex-1 text-start" onClick={() => setAt(x.driver)}>
        <span className="block truncate text-[14.5px] text-fg hover:underline"><bdi>{x.name}</bdi></span>
        <span className="block truncate text-[13px] text-muted">{x.state === "new" ? <>{tripsN(x.trips, lang)}{x.hired && <>{sep(lang)}{tx("from outside", "من الخارج")}</>}{x.bus && <>{sep(lang)}{tx("bus", fleet(refs).bus)} <bdi className="tnum">{x.bus}</bdi></>}</> : <State x={x} />}</span>
      </button>
      <button type="button" className={cx("btn btn-sm shrink-0", x.state === "copied" ? "btn-quiet" : "btn-line")} aria-label={tx(`Copy ${x.name}'s message`, `انسخ رسالة ${x.name}`)} onClick={() => void copy(x)}><Ic n="copy" size={14} />{x.state === "copied" ? tx("Again", "مرة أخرى") : tx("Copy", "انسخ")}</button>
    </li>);

  if (one) {
    const driver = "driver" in one, back = () => (start ? onClose() : setAt(null));
    return (
      <Drawer open onClose={onClose} width={500} title={<>{!start && <button type="button" className="btn btn-icon btn-sm -ms-1.5 me-1.5 align-middle" aria-label={tx("Back to the messages", "رجوع إلى الرسائل")} onClick={back}><Ic n="back" size={16} flip /></button>}<bdi>{driver ? one.name : tx("The group list", "قائمة الجروب")}</bdi>
        {one.state !== "new" && <span className="block text-[13.5px] font-normal"><State x={one} /></span>}</>}
        footer={<div className="flex flex-wrap items-center gap-x-4 gap-y-2">{!driver && <><Legend /><span className="w-full text-[13.5px] text-muted">{bare(one)}</span></>}<button className="btn btn-primary" onClick={() => void copy(one)}><Ic n="copy" size={15} />{driver ? tx("Copy the message", "انسخ الرسالة") : tx("Copy the list", "انسخ القائمة")}</button></div>}>
        <Bubble text={one.text} />
      </Drawer>);
  }
  return (
    <Drawer open onClose={onClose} width={500} title={<>{tx("Messages", "الرسائل")}<span className="block text-[13.5px] font-normal text-muted">{dayName(day, lang)}{sep(lang)}{tx("you copy them, nothing is sent", "تنسخها أنت، ولا يُرسل شيء")}</span></>}>
      {held.error && !d ? <ErrorNote onRetry={() => void held.reload()}>{held.error}</ErrorNote> : !d ? <div className="space-y-4">{[1, 2, 3, 4].map((i) => <Sk key={i} w={`${90 - i * 6}%`} h={36} />)}</div> : <>
        {d.groups.map((g) => (
          <section key={g.site} className="mb-8">
            <h3 className="t-sec">{tx("The group list", "قائمة الجروب")}{d.groups.length > 1 && <span className="text-muted">{sep(lang)}{refs.site.get(g.site)?.name}</span>}</h3>
            <p className="mb-2 mt-1 text-[14px] text-muted">{bare(g)}</p>
            <Legend />
            <div className="mt-3 flex flex-wrap items-center gap-x-3 gap-y-2"><button className={cx("btn", g.state === "copied" ? "btn-line" : "btn-primary")} onClick={() => void copy(g)}><Ic n="copy" size={15} />{tx("Copy the list", "انسخ القائمة")}</button><button className="btn btn-quiet" onClick={() => setAt(g.site)}>{tx("Read it", "اقرأها")}</button><span className="text-[13px]"><State x={g} /></span></div>
          </section>))}
        {changed.length > 0 && <section className="mb-8"><h3 className="t-sec mb-1.5">{tx("Tell them again", "بلّغهم من جديد")}<span className="ms-2 font-normal tnum text-muted">{num(changed.length, lang)}</span></h3><ul>{changed.map(line)}</ul></section>}
        <section>
          <h3 className="t-sec mb-1.5">{tx("The drivers", "السائقون")}{done > 0 && <span className="ms-2 text-[13.5px] font-normal tnum text-muted">{tx(`${num(done, "en")} of ${num(rest.length, "en")} copied`, `نُسخ ${num(done, lang)} من ${num(rest.length, lang)}`)}</span>}</h3>
          {d.drivers.length ? <ul>{rest.map(line)}</ul> : <p className="text-[14px] text-muted">{tx("No driver has a trip on this day yet.", "لا توجد رحلات لأي سائق في هذا اليوم بعد.")}</p>}
        </section>
      </>}
    </Drawer>
  );
}
