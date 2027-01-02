"use client";

// An old list of the company, pasted exactly as it was sent on WhatsApp. The
// system says how much of it was understood and asks only about the rest. What
// is kept teaches it each driver's areas; no trip changes and nobody is told.

import { useEffect, useMemo, useRef, useState } from "react";
import { Dialog, Field, Ic, cx, num } from "@/components/ui";
import { useT } from "@/lib/i18n";
import { useToast } from "@/lib/toast";
import { act, addDays, api, clock, dayName, workday, type Dir } from "@/lib/transport";
import { useGet, useTransport } from "./store";
import { agree, driversN } from "./words";

type Line = { n: number; text: string; at: [Dir, number] | null; zones: string[]; driver: string | null; said: string; ask?: string[]; ask_place?: string; ask_line?: boolean };
type Read = { lines: Line[]; understood: number; ours: number; asks: Line[]; others: { said: string; n: number; text: string }[]; hours: [Dir, number][]; no_hour: string[]; other_date: string[]; skipped: number; replaces: number; instead?: { said: string; of: string }[] };
type FixIn = { kind: "driver" | "place" | "line"; said: string; driver?: string | null; zones?: string[]; skip?: boolean };
export type LearnedDay = { day: string; site_id: string; site: string; lines: number; ours: number; drivers: number; arrivals: number; departures: number };

const sep = (l: string) => (l === "ar" ? "، " : ", ");
const linesOf = (n: number, lang: string) => (lang === "ar" ? (n === 1 ? "سطر واحد" : n === 2 ? "سطرين" : `${num(n, lang)} ${agree(n, "", "", "أسطر", "سطرًا")}`) : `${num(n, "en")} ${n === 1 ? "line" : "lines"}`);
/** The same, as the subject of a sentence. */
const linesAre = (n: number, lang: string) => (lang === "ar" && n === 2 ? "سطران" : linesOf(n, lang));
const keyOf = (x: Line): FixIn => (x.ask_place ? { kind: "place", said: x.ask_place } : x.ask_line ? { kind: "line", said: x.text } : { kind: "driver", said: x.said });
const NOBODY = "-";

export function LearnDialog({ onClose }: { onClose: () => void }) {
  const { tx, lang } = useT();
  const { refs } = useTransport();
  const toast = useToast();
  const known = useGet<{ days: LearnedDay[] }>("/learned");
  const [day, setDay] = useState(addDays(workday(refs), -1));
  const [site, setSite] = useState(refs.shared.length === 1 ? refs.shared[0].id : refs.sites.length === 1 ? refs.sites[0].id : "");
  const [text, setText] = useState("");
  const [fixes, setFixes] = useState<Record<string, FixIn>>({});
  const [met, setMet] = useState<Record<string, { q: FixIn; line: Line; n: number }>>({});       // every question met, so an answer can be changed
  const [data, setData] = useState<Read | null>(null);
  const [busy, setBusy] = useState<null | "read" | "save">(null);
  const [error, setError] = useState<string | null>(null);
  const [going, setGoing] = useState("");                         // the day whose removal was pressed once
  const turn = useRef(0);
  const ready = !!text.trim() && !!site && /^\d{4}-\d{2}-\d{2}$/.test(day);
  const body = useMemo(() => ({ day, site, text, fixes: Object.values(fixes) }), [day, site, text, fixes]);

  useEffect(() => {
    if (!ready) { setData(null); setBusy(null); return; }
    const me = ++turn.current;
    setBusy("read");
    const h = setTimeout(() => {
      api<Read>("/learned/read", { method: "POST", body }).then((d) => {
        if (me !== turn.current) return;
        setData(d); setError(null); setBusy(null);
        setMet((old) => {
          const now: typeof old = {};
          for (const x of d.asks) { const q = keyOf(x), k = `${q.kind}:${q.said}`; now[k] = { q, line: x, n: (now[k]?.n ?? 0) + 1 }; }
          for (const [k, v] of Object.entries(old)) if (!(k in now) && k in fixes) now[k] = v;
          return now;
        });
      }).catch((e) => { if (me === turn.current) { setBusy(null); setError(e.message); } });
    }, 300);
    return () => clearTimeout(h);
  }, [body, ready, fixes]);

  const answer = (k: string, f: FixIn | null) => setFixes((all) => { const x = { ...all }; if (f) x[k] = f; else delete x[k]; return x; });
  const asks = Object.entries(met), left = asks.filter(([k]) => !(k in fixes)).length;
  const save = async () => {
    setBusy("save"); setError(null);
    try {
      const r = await api<{ saved: number; days: LearnedDay[] }>("/learned/save", { method: "POST", body });
      known.put({ days: r.days });
      toast.success(tx(`${dayName(day, "en")}: ${linesOf(r.saved, "en")} kept. Paste the next list.`, `${dayName(day, lang)}: حُفظ ${linesAre(r.saved, lang)}. يمكنك لصق القائمة التالية.`));
      setText(""); setFixes({}); setMet({}); setData(null);
    } catch (e) { setError((e as Error).message); }
    setBusy(null);
  };
  const drop = async (d: LearnedDay) => { try { const r = await act(`/learned/${d.day}/${d.site_id}`, undefined, "DELETE"); known.put({ days: r.days as LearnedDay[] }); } catch (e) { toast.error((e as Error).message); } };
  const drivers = refs.drivers, zones = site ? refs.zonesOf(site) : [];
  const who = (v: string | null | undefined, on: (v: string) => void, first?: string[]) => (
    <select className="field field-sm !w-[190px]" value={v === undefined ? "" : v === null ? NOBODY : v} aria-label={tx("The driver", "السائق")} onChange={(e) => e.target.value && on(e.target.value)}>
      <option value="">{tx("Who is this?", "من هو؟")}</option>
      <option value={NOBODY}>{tx("Not one of our drivers", "ليس من سائقينا")}</option>
      {[...drivers].sort((a, b) => Number(!!first?.includes(b.id)) - Number(!!first?.includes(a.id))).map((d) => <option key={d.id} value={d.id}>{d.name}</option>)}
    </select>);

  return (
    <Dialog open onClose={onClose} size="lg" title={tx("Learn from an old list", "تعلّم من قائمة قديمة")} footer={
      <div className="flex flex-wrap items-center justify-between gap-3">
        <span className="max-w-[44ch] text-[13px] text-muted">{data && left > 0 ? tx("You may save now. Lines without an answer are left out.", "يمكنك الحفظ الآن. الأسطر التي بلا إجابة لا تُحفظ.") : ""}</span>
        <button className="btn btn-primary" disabled={!data?.understood || !!busy} onClick={() => void save()}>{busy === "save" ? tx("Saving…", "جارٍ الحفظ…") : data ? tx(`Save ${linesOf(data.understood, "en")}`, `احفظ ${linesOf(data.understood, lang)}`) : tx("Save", "احفظ")}</button>
      </div>}>
      {error && <p className="note note-bad mb-4" role="alert">{error}</p>}
      <p className="max-w-[62ch] text-muted">{tx("The system learns each driver's areas from it. No trip changes, and nobody is told.", "يتعلم منها النظام مناطق كل سائق. لا تتغير أي رحلة، ولا يصل إشعار لأحد.")}</p>
      <div className="mt-4 grid gap-3 sm:grid-cols-2">
        <Field label={tx("Day of the list", "يوم القائمة")}><input type="date" className="field" value={day} max={workday(refs)} onChange={(e) => setDay(e.target.value)} /></Field>
        <Field label={tx("Work site", "موقع العمل")}><select className="field" value={site} onChange={(e) => { setSite(e.target.value); setFixes({}); setMet({}); }}><option value="" disabled>{tx("Choose the site", "اختر الموقع")}</option>{refs.sites.map((x) => <option key={x.id} value={x.id}>{x.name}</option>)}</select></Field>
      </div>
      <Field className="mt-3" label={tx("Paste the list as the company sent it: arrivals, departures or both", "الصق القائمة كما أرسلتها الشركة: الحضور أو الانصراف أو كلاهما")}>
        <textarea className="field min-h-[150px] text-[14px] leading-6" dir="rtl" value={text} onChange={(e) => { setText(e.target.value); setMet({}); }} placeholder={"حضور ٨ صباحًا\n…"} />
      </Field>

      {data && <div className={cx("mt-4 transition-opacity", busy === "read" && "opacity-60")} aria-live="polite">
        <p className="t-lead">{tx(`${num(data.understood, "en")} of ${linesOf(data.lines.length, "en")} understood`, `فهم النظام ${num(data.understood, lang)} من ${linesOf(data.lines.length, lang)}`)}{sep(lang)}{tx(`${num(data.ours, "en")} with our drivers`, `منها ${num(data.ours, lang)} مع سائقينا`)}</p>
        {data.other_date.length > 0 && <p className="note note-warn mt-3"><Ic n="warn" size={17} className="mt-px" /><span>{tx(`The list says ${dayName(data.other_date[0], "en")}.`, `مكتوب في القائمة ${dayName(data.other_date[0], lang)}.`)} <button type="button" className="link" onClick={() => setDay(data.other_date[0])}>{tx("Use that day", "اختر هذا اليوم")}</button></span></p>}
        {(data.instead ?? []).map((w) => <p key={w.said + w.of} className="mt-2 text-[13.5px] text-muted">{tx(`${w.said} worked in place of ${w.of}, so these trips are not counted as ${w.of}'s.`, `عمل ${w.said} مكان ${w.of}، فلا تُحسب هذه الرحلات على ${w.of}.`)}</p>)}
        {data.replaces > 0 && <p className="mt-2 text-[13.5px] text-muted">{tx("Some of these hours are known already. They are replaced, not counted twice.", "بعض هذه الساعات محفوظ من قبل. يُستبدل ولا يُحسب مرتين.")}</p>}
        {data.no_hour.length > 0 && <p className="mt-2 text-[13.5px] text-warn">{tx("No hour is written above: ", "لا توجد ساعة مكتوبة فوق: ")}<bdi>{data.no_hour.slice(0, 3).join(sep(lang))}</bdi></p>}
        {!data.lines.length && <p className="mt-2 text-[13.5px] text-warn">{tx("Each group needs its hour above it, such as “arrivals 8 am”.", "كل مجموعة تحتاج ساعتها فوقها، مثل «حضور ٨ صباحًا».")}</p>}
      </div>}

      {asks.length > 0 && <section className="mt-6">
        <h3 className="t-sec mb-2">{tx("Needs your answer", "تحتاج إجابتك")}</h3>
        <ul>{asks.map(([k, { q, line, n }]) => <Question key={k} q={q} line={line} n={n} fix={fixes[k]} zones={zones} who={who} onAnswer={(f) => answer(k, f)} />)}</ul>
      </section>}

      {!!data?.others.length && <details className="tr-more mt-6"><summary><span className="min-w-0"><span className="t-sec block">{tx("Names that are not our drivers", "أسماء ليست من سائقينا")}</span><span className="block text-[13.5px] text-muted">{tx("Their names are not kept. Change one only if it is wrong.", "لا تُحفظ أسماؤهم. غيّر الاسم إذا كان خطأً فقط.")}</span></span><Ic n="chevron" size={16} className="chev" /></summary>
        <ul className="in">{data.others.map((o) => <li key={o.said} className="flex flex-wrap items-center gap-x-4 gap-y-1.5 py-1.5 text-[14px]"><span className="w-[40%] min-w-0 truncate text-fg"><bdi>{o.said}</bdi><span className="text-muted">{sep(lang)}{linesAre(o.n, lang)}</span></span>{who(null, (v) => v !== NOBODY && answer(`driver:${o.said}`, { kind: "driver", said: o.said, driver: v }))}</li>)}</ul>
      </details>}

      {!!known.data?.days.length && <section className="mt-7 border-t border-line pt-4">
        <h3 className="t-sec mb-1.5">{tx("Learned so far", "ما تعلّمه حتى الآن")}</h3>
        <ul className="text-[14px]">{known.data.days.map((d) => <li key={d.day + d.site_id} className="flex flex-wrap items-baseline gap-x-4 gap-y-0.5 py-1.5">
          <span className="w-[210px] text-fg">{dayName(d.day, lang)}</span>
          <span className="flex-1 text-muted">{refs.sites.length > 1 && <>{d.site}{sep(lang)}</>}{tx(`${num(d.arrivals, "en")} arrivals, ${num(d.departures, "en")} departures`, `${num(d.arrivals, lang)} حضور، ${num(d.departures, lang)} انصراف`)}{sep(lang)}{driversN(d.drivers, lang)}</span>
          {going === d.day + d.site_id
            ? <span className="flex gap-3 text-[13px]"><button type="button" className="link !text-bad" onClick={() => { setGoing(""); void drop(d); }}>{tx("Yes, forget this day", "نعم، احذف هذا اليوم")}</button><button type="button" className="link" onClick={() => setGoing("")}>{tx("No", "لا")}</button></span>
            : <button type="button" className="link text-[13px]" onClick={() => setGoing(d.day + d.site_id)}>{tx("Forget it", "احذفها")}</button>}
        </li>)}</ul>
      </section>}
    </Dialog>
  );
}

function Question({ q, line, n, fix, zones, who, onAnswer }: { q: FixIn; line: Line; n: number; fix?: FixIn; zones: { id: string; name: string }[]; who: (v: string | null | undefined, on: (v: string) => void, first?: string[]) => React.ReactNode; onAnswer: (f: FixIn | null) => void }) {
  const { tx, lang } = useT();
  const { refs } = useTransport();
  const [zs, setZs] = useState<string[]>([]);
  const title = q.kind === "driver" ? tx(`Who is “${line.said}”?`, `من هو «${line.said}»؟`) : q.kind === "place" ? tx(`Which zone is “${q.said}”?`, `«${q.said}» أي منطقة؟`) : tx("What does this line say?", "ماذا يعني هذا السطر؟");
  const at = line.at ? `${line.at[0] === "in" ? tx("Arrivals", "حضور") : tx("Departures", "انصراف")} ${clock(line.at[1], lang)}` : "";
  const done = !fix ? "" : fix.skip ? tx("Left out", "تُترك") : fix.kind === "driver" ? (fix.driver ? refs.driver.get(fix.driver)?.name ?? "" : tx("Not one of our drivers", "ليس من سائقينا")) : [refs.zoneNames(fix.zones ?? []), fix.kind === "line" ? (fix.driver ? refs.driver.get(fix.driver)?.name : tx("not one of our drivers", "ليس من سائقينا")) : ""].filter(Boolean).join(sep(lang));
  return (
    <li className="flex flex-wrap items-center gap-x-5 gap-y-2.5 border-t border-line py-3.5 last:border-b">
      <span className="w-full min-w-0 sm:w-[40%]">
        <span className={cx("block text-[14px]", done ? "text-muted" : "font-medium text-fg")}>{title}</span>
        <span className="block text-[13px] text-muted"><bdi>{line.text}</bdi>{at && <>{sep(lang)}{at}</>}{n > 1 && <>{sep(lang)}{linesAre(n, lang)}</>}</span>
      </span>
      {done ? <span className="flex flex-1 items-center gap-3 text-[14px]"><Ic n="check" size={16} className="text-accent" /><span className="text-fg">{done}</span><button type="button" className="link text-[13px]" onClick={() => { setZs([]); onAnswer(null); }}>{tx("Change", "تغيير")}</button></span> : (
        <span className="flex flex-1 flex-wrap items-center gap-1.5">
          {q.kind === "driver" ? <>
            {(line.ask ?? []).slice(0, 3).map((d) => <button key={d} type="button" className="btn btn-line btn-sm" onClick={() => onAnswer({ ...q, driver: d })}>{refs.driver.get(d)?.name}</button>)}
            <button type="button" className="btn btn-line btn-sm" onClick={() => onAnswer({ ...q, driver: null })}>{tx("Not one of our drivers", "ليس من سائقينا")}</button>
          </> : <>
            {zs.map((z) => <button key={z} type="button" className="btn btn-line btn-sm" onClick={() => setZs(zs.filter((x) => x !== z))}>{refs.zone.get(z)?.name}<Ic n="close" size={13} /></button>)}
            <select className="field field-sm !w-[150px]" value="" aria-label={tx("The zone", "المنطقة")} onChange={(e) => e.target.value && setZs([...new Set([...zs, e.target.value])])}><option value="">{zs.length ? tx("And another", "ومنطقة أخرى") : tx("Choose the zone", "اختر المنطقة")}</option>{zones.map((z) => <option key={z.id} value={z.id}>{z.name}</option>)}</select>
            {zs.length > 0 && (q.kind === "place" ? <button type="button" className="btn btn-line btn-sm" onClick={() => onAnswer({ ...q, zones: zs })}>{tx("That is it", "تم")}</button> : who(undefined, (v) => onAnswer({ ...q, zones: zs, driver: v === NOBODY ? null : v })))}
            <button type="button" className="btn btn-quiet btn-sm" onClick={() => onAnswer({ ...q, skip: true })}>{tx("Skip", "تجاهل")}</button>
          </>}
        </span>)}
    </li>
  );
}
