"use client";

// A work site's daily sheet: choose the file, read one sentence, answer the few
// rows that need a person, save. The file is read by the server and thrown
// away; what comes back is numbers of people. A name shows only beside a row that
// waits for an answer, and is erased with it.

import { useCallback, useEffect, useMemo, useRef, useState } from "react";
import Link from "next/link";
import { Dialog, Field, Ic, Sk, cx, num } from "@/components/ui";
import { useT } from "@/lib/i18n";
import { useToast } from "@/lib/toast";
import { act, api, clock, dayName, shortName, workday, type Dir, type Refs } from "@/lib/transport";
import { useTransport } from "./store";
import { after, agree, dirWord, fleet, peopleN, rowsN, tripsN } from "./words";

type Tx = (en: string, ar: string) => string;
export type Ask = {
  id: string; kind: "spell" | "zone" | "start" | "end" | "early" | "changed" | "gone" | "note"; rows: number[]; text?: string | null; block?: number | null; start?: number | null; end?: number | null; point?: string | null; suggest?: string[]; now?: string | null; ways?: Record<Dir, { text: string | null; suggest: string[] }>; hours?: number[];
  dir?: Dir; shift?: number; zones?: string[]; n?: number; was?: number; driver_id?: string | null; told?: boolean;
};
export type Answers = Record<string, string | number>;
/** Row number to the employee in it: only for the rows that wait for an answer. */
type Names = Record<string, string>;
type Moved = { dir: Dir; off: number; shift: number; zones: string[]; n: number; kind: "car" | "bus"; was?: number };
export type SheetCounts = { people: number; in_trips?: number; twice?: number; none: number; idle: number; skipped: number; trips: number; arrivals: number; departures: number; next_day: number; cars: number; no_place: number; ask_rows: number };
/** Row numbers of the people who are in no trip, by reason. */
type Missing = Partial<Record<"asked" | "twice" | "idle" | "none" | "skipped", number[]>>;
type Look = { site_id: string; date: string; file: string; counts: SheetCounts; missing?: Missing; again?: [number, number][]; sheet?: string; others?: { title: string; people: number }[]; questions: Ask[]; names?: Names; same: boolean; other_site: string | null; prev: { version: number; file: string; at: string; by: string | null } | null; diff: { added: Moved[]; changed: Moved[]; removed: Moved[] } | null; changes: number };
export type Import = { id: string; site_id: string; sheet_date: string; version: number; file_name: string; counts: SheetCounts; open: Ask[]; names?: Names | null; days: string[]; created_at: string; created_by_name: string | null };

const sep = (l: string) => (l === "ar" ? "، " : ", ");
/** An hour of the working day; past midnight it says so. */
export const hourText = (m: number | null | undefined, tx: Tx, lang: string) => (m == null ? "–" : `${clock(m, lang)}${m >= 1440 ? tx(" (after midnight)", " (بعد منتصف الليل)") : ""}`);
const HOURS = Array.from({ length: 48 }, (_, i) => i * 30);

/* -------------------------------------------- everybody who is in the sheet --- */
const rowNos = (r: number[], tx: Tx, lang: string) => {
  const no = (x: number) => num(x, lang).replace(/[,٬]/g, ""), rest = r.length - 12;
  return `${tx(r.length > 1 ? "rows " : "row ", agree(r.length, "الصف ", "الصفان ", "الصفوف ", "الصفوف "))}${r.slice(0, 12).map(no).join(sep(lang))}${rest > 0 ? tx(` and ${num(rest, "en")} more`, ` و${num(rest, lang)} غيرها`) : ""}`;
};

/** How many rows had a person, how many of them are in trips, and every row that is not, with its reason. */
function Everybody({ c, missing = {}, again = [], others = [], sheet }: { c: SheetCounts; missing?: Missing; again?: [number, number][]; others?: Look["others"]; sheet?: string }) {
  const { tx, lang } = useT();
  const went = c.in_trips ?? c.people, out = c.people - went;
  const why: [keyof Missing, string][] = [
    ["asked", tx("Waiting for your answer", "تنتظر إجابتك")], ["idle", tx("No hours are written", "بلا مواعيد مكتوبة")], ["none", tx("Marked as needing no transport", "مكتوب أنهم لا يحتاجون نقلًا")],
    ["twice", tx("The same row written twice, counted once", "صف مكرر بالبيانات نفسها، حُسب مرة واحدة")], ["skipped", tx("You skipped them", "تجاهلتها بنفسك")]];
  return (
    <section className="mt-5">
      <p className="text-fg">{out ? tx(`${rowsN(c.people, "en")} with an employee, ${num(went, "en")} of them in trips and ${num(out, "en")} not.`, `في الشيت ${rowsN(c.people, lang)} بها موظفون، منها ${num(went, lang)} في الرحلات و${num(out, lang)} خارجها:`)
        : tx(`${rowsN(c.people, "en")} with an employee, and all of them are in trips.`, `في الشيت ${rowsN(c.people, lang)} بها موظفون، وكلهم في الرحلات.`)}</p>
      {out > 0 && <ul className="mt-1.5 space-y-1 text-[14px]">{why.filter(([k]) => missing[k]?.length).map(([k, t]) => <li key={k} className="flex flex-wrap gap-x-2"><span className="text-body">{t}</span><span className="tnum text-muted">{rowNos(missing[k]!, tx, lang)}</span></li>)}</ul>}
      {again.length > 0 && <p className="note note-warn mt-3"><Ic n="warn" size={17} className="mt-px" /><span>{tx("The same employee is in two rows that are not alike. Both are counted: ", "موظف مكتوب في صفين ببيانات مختلفة، وحُسب الصفان: ")}<span className="tnum">{again.slice(0, 6).map((p) => rowNos(p, tx, lang)).join(tx("; ", "؛ "))}{again.length > 6 ? tx(` and ${num(again.length - 6, "en")} more`, ` و${num(again.length - 6, lang)} غيرهم`) : ""}</span></span></p>}
      {others.length > 0 && <p className="note note-warn mt-3"><Ic n="warn" size={17} className="mt-px" /><span>{tx(`Only the page “${sheet}” was read. The file also has ${others.map((o) => `“${o.title}” (${peopleN(o.people, "en")})`).join(", ")}. If they are for the same day, move them into “${sheet}” and upload the file again.`, `قُرئت صفحة «${sheet}» فقط. في الملف أيضًا ${others.map((o) => `«${o.title}» (${peopleN(o.people, lang)})`).join("، ")}. لو كانت لليوم نفسه، انقلها إلى صفحة «${sheet}» وارفع الملف مرة أخرى.`)}</span></p>}
    </section>
  );
}

/* ------------------------------------------------------- one row to decide --- */
function askText(q: Ask, refs: Refs, tx: Tx, lang: string): { title: string; sub?: string } {
  const at = q.block != null ? tx(`shift at ${clock(q.block, "en")}`, `وردية ${clock(q.block, lang)}`) : "";
  const pt = q.point && /[^\s?؟]/.test(q.point) ? tx(`pickup point: ${q.point}`, `نقطة الركوب: ${q.point}`) : "";
  const more = [at, pt].filter(Boolean).join(sep(lang)) || undefined;
  const trip = () => `${dirWord(q.dir!, tx)} ${clock(q.shift, lang)}${sep(lang)}${refs.zoneNames(q.zones)}`;
  const who = q.driver_id ? shortName(refs.driver.get(q.driver_id)?.name) : "";
  switch (q.kind) {
    case "spell": return { title: tx(`Which zone is “${q.text}”?`, `«${q.text}» أي منطقة؟`), sub: tx("You are asked once. It is remembered.", "السؤال مرة واحدة، وتُحفظ الإجابة.") };
    case "zone": return { title: tx("The zone is not written. Which one?", "المنطقة غير مكتوبة. أي منطقة؟"), sub: more };
    case "start": return { title: tx("When does this person start?", "متى يبدأ هذا الموظف؟"), sub: more };
    case "end": return { title: tx("When does this person finish?", "متى ينصرف هذا الموظف؟"), sub: more };
    case "early": return { title: tx(`An arrival at ${clock(q.start, "en")}. Is the hour right?`, `حضور الساعة ${clock(q.start, lang)}. هل الموعد صحيح؟`), sub: tx("It is driven the night before.", "تُنقل في ليلة اليوم السابق.") };
    case "note": {
      const a = q.ways?.in.text, b = q.ways?.out.text, now = q.now ? refs.zone.get(q.now)?.name : "";
      return { title: `«${q.text}»`, sub: a || b
        ? tx(`We understood: ${[a && `arrives from ${a}`, b && `goes home to ${b}`].filter(Boolean).join(", ")}`, `فهمنا: ${[a && `الحضور من ${a}`, b && `الانصراف إلى ${b}`].filter(Boolean).join("، و")}`)
        : tx(`This looks like an instruction, not a place.${now ? ` The zone now: ${now}` : ""}`, `هذه تبدو تعليمات وليست مكانًا.${now ? ` المنطقة الآن: ${now}` : ""}`) };
    }
    case "changed": return { title: tx(`${num(q.n, "en")} people now, it was ${num(q.was, "en")}. You divided this trip.`, `العدد أصبح ${num(q.n, lang)} بدلًا من ${num(q.was, lang)}، وأنت قسّمت هذه الرحلة.`), sub: trip() };
    default: return { title: who ? tx(`Not in the new sheet, and ${who} is on it.`, `لم تعد في الشيت، وعليها ${who}.`) : tx("Not in the new sheet, and you worked on it.", "لم تعد في الشيت، وأنت عدّلت عليها."), sub: `${trip()}${q.told ? `${sep(lang)}${tx("the driver was told", "أُبلغ السائق بها")}` : ""}` };
  }
}

/** One place to arrive from and another to go home to: a zone for each way, already on what the system understood. */
function NoteAsk({ q, site, onAnswer }: { q: Ask; site: string; onAnswer: (v: string) => void }) {
  const { tx } = useT();
  const { refs } = useTransport();
  const [z, setZ] = useState<Record<Dir, string>>({ in: q.ways?.in.suggest[0] ?? q.now ?? "", out: q.ways?.out.suggest[0] ?? q.now ?? "" });
  return (
    <span className="flex flex-1 flex-wrap items-end gap-x-2 gap-y-2.5">
      {(["in", "out"] as const).map((d) => <label key={d} className="block"><span className="mb-1 block text-[13px] text-muted">{d === "in" ? tx("Arrives from", "الحضور من") : tx("Goes home to", "الانصراف إلى")}</span>
        <select className="field field-sm !w-[170px]" value={z[d]} onChange={(e) => setZ({ ...z, [d]: e.target.value })}>{!z[d] && <option value="">{tx("Choose the zone", "اختر المنطقة")}</option>}{refs.zonesOf(site).map((x) => <option key={x.id} value={x.id}>{x.name}</option>)}</select></label>)}
      <button type="button" className="btn btn-line btn-sm" disabled={!z.in || !z.out} onClick={() => onAnswer(`${z.in}|${z.out}`)}>{tx("Use this", "اعتمد هذا")}</button>
      <button type="button" className="btn btn-quiet btn-sm" onClick={() => onAnswer("skip")}>{tx("Leave the row as it is", "اترك الصف كما هو")}</button>
    </span>
  );
}

function AskRow({ q, names, site, value, onAnswer }: { q: Ask; names?: Names | null; site: string; value: string | number | undefined; onAnswer: (v: string | number | null) => void }) {
  const { tx, lang } = useT();
  const { refs } = useTransport();
  const t = askText(q, refs, tx, lang);
  const zones = refs.zonesOf(site), first = (q.suggest ?? []).filter((z) => refs.zone.has(z)).slice(0, 3);
  const isZone = q.kind === "spell" || q.kind === "zone", isHour = q.kind === "start" || q.kind === "end" || q.kind === "early";
  const skip = q.kind === "note" ? tx("The row stays as it is", "بقي الصف كما هو") : q.kind === "start" ? tx("No arrival", "بلا حضور") : q.kind === "end" ? tx("No departure", "بلا انصراف") : tx("Skip", "تجاهل");
  const done = value === undefined ? "" : value === "skip" ? skip : value === "ok" ? tx("The hour is right", "الموعد صحيح") : value === "take" ? (q.kind === "gone" ? tx("Remove it", "احذفها") : tx("Use the sheet", "اعتمد الشيت")) : value === "keep" ? tx("Keep mine", "أبقِ ما عندي") : typeof value === "number" ? clock(value, lang) : value.includes("|") ? value.split("|").map((x, i) => `${i ? tx("home to", "الانصراف إلى") : tx("from", "الحضور من")} ${refs.zone.get(x)?.name ?? ""}`).join(sep(lang)) : refs.zone.get(value)?.name ?? "";
  const B = ({ v, children }: { v: string | number; children: React.ReactNode }) => <button type="button" className="btn btn-line btn-sm" onClick={() => onAnswer(v)}>{children}</button>;
  return (
    <li className="flex flex-wrap items-center gap-x-5 gap-y-2.5 border-t border-line py-3.5 last:border-b">
      <span className="w-full min-w-0 sm:w-[40%]">
        <span className={cx("block text-[14px]", done ? "text-muted" : "font-medium text-fg")}>{t.title}</span>
        <span className="block text-[13px] text-muted">{q.rows.length ? <span className="tnum">{tx(q.rows.length > 1 ? "Rows " : "Row ", q.rows.length > 1 ? "الصفوف " : "الصف ")}{q.rows.slice(0, 4).map((r, i) => <span key={r}>{i > 0 && sep(lang)}{num(r, lang).replace(/[,٬]/g, "")}{!done && names?.[r] && <> (<bdi className="text-body">{names[r]}</bdi>)</>}</span>)}{q.rows.length > 4 ? tx(` and ${num(q.rows.length - 4, "en")} more`, ` و${num(q.rows.length - 4, lang)} غيرها`) : ""}</span> : null}{q.rows.length && t.sub ? sep(lang) : ""}{t.sub}</span>
      </span>
      {done ? <span className="flex flex-1 items-center gap-3 text-[14px]"><Ic n="check" size={16} className="text-accent" /><span className="text-fg">{done}</span><button type="button" className="link text-[13px]" onClick={() => onAnswer(null)}>{tx("Change", "تغيير")}</button></span> : (
        <span className="flex flex-1 flex-wrap items-center gap-1.5">
          {q.kind === "note" && <NoteAsk q={q} site={site} onAnswer={onAnswer} />}
          {isZone && <>
            {first.map((z) => <B key={z} v={z}>{refs.zone.get(z)!.name}</B>)}
            <select className="field field-sm !w-[150px]" value="" aria-label={tx("Another zone", "منطقة أخرى")} onChange={(e) => e.target.value && onAnswer(e.target.value)}><option value="">{first.length ? tx("Another zone", "منطقة أخرى") : tx("Choose the zone", "اختر المنطقة")}</option>{zones.map((z) => <option key={z.id} value={z.id}>{z.name}</option>)}</select>
          </>}
          {isHour && <>
            {q.kind === "early" && <B v="ok">{tx("Yes, it is right", "نعم، صحيح")}</B>}
            {(q.hours ?? []).map((h) => <B key={h} v={h}>{clock(h, lang)}</B>)}
            <select className="field field-sm !w-[132px]" value="" aria-label={tx("Another hour", "ساعة أخرى")} onChange={(e) => e.target.value !== "" && onAnswer(Number(e.target.value))}><option value="">{tx("Another hour", "ساعة أخرى")}</option>{HOURS.map((h) => <option key={h} value={h}>{clock(h, lang)}</option>)}</select>
          </>}
          {(isZone || isHour) && <button type="button" className="btn btn-quiet btn-sm" onClick={() => onAnswer("skip")}>{skip}</button>}
          {q.kind === "changed" && <><B v="take">{tx("Use the sheet, one trip", "اعتمد الشيت، رحلة واحدة")}</B><B v="keep">{tx("Keep it divided", "أبقها مقسومة")}</B></>}
          {q.kind === "gone" && <><B v="take">{q.told ? tx("Cancel it", "ألغها") : tx("Remove it", "احذفها")}</B><B v="keep">{tx("Keep it", "أبقها")}</B></>}
        </span>
      )}
    </li>
  );
}

function AskList({ asks, names, site, answers, onAnswer }: { asks: Ask[]; names?: Names | null; site: string; answers: Answers; onAnswer: (id: string, v: string | number | null) => void }) {
  return <ul>{asks.map((q) => <AskRow key={q.id} q={q} names={names} site={site} value={answers[q.id]} onAnswer={(v) => onAnswer(q.id, v)} />)}</ul>;
}

/* -------------------------------------------------- answering after saving --- */
/** Answers are kept apart for each sheet and sent sheet by sheet. */
export function AnswerDialog({ list, onClose, onDone }: { list: Import[]; onClose: () => void; onDone: () => void }) {
  const { tx, lang } = useT();
  const { refs, reload } = useTransport();
  const toast = useToast();
  const [ans, setAns] = useState<Record<string, Answers>>({});
  const [busy, setBusy] = useState(false);
  const [error, setError] = useState<string | null>(null);
  const n = Object.values(ans).reduce((x, a) => x + Object.keys(a).length, 0);
  const save = async () => {
    setBusy(true); setError(null);
    try {
      let left = 0;
      for (const imp of list) {
        const a = ans[imp.id] ?? {};
        if (!Object.keys(a).length) { left += imp.open.length; continue; }
        left += ((await act(`/sheets/${imp.id}/answer`, { answers: a })).open as Ask[]).length;
        if (imp.open.some((q) => q.kind === "spell" && q.id in a)) void reload();
      }
      toast.success(left ? tx("Saved. A few are still open.", "حُفظت. بقيت صفوف أخرى.") : tx("Saved. Nothing is left to answer.", "حُفظت. لم يبقَ شيء."));
      onDone(); onClose();
    } catch (e) { setError((e as Error).message); setBusy(false); }
  };
  return (
    <Dialog open onClose={onClose} size="lg" title={tx("Rows that need you", "صفوف تحتاج قرارك")} footer={<div className="flex items-center justify-between gap-3"><span className="text-[13px] text-muted">{n ? tx(`${n} answered`, `أجبت عن ${num(n, lang)}`) : ""}</span><button className="btn btn-primary" disabled={!n || busy} onClick={() => void save()}>{busy ? tx("Saving…", "جارٍ الحفظ…") : tx("Save the answers", "احفظ الإجابات")}</button></div>}>
      {error && <p className="note note-bad mb-3">{error}</p>}
      <div className="space-y-7">{list.map((imp) => <section key={imp.id}>
        <h3 className="t-sec mb-2">{refs.site.get(imp.site_id)?.name}<span className="font-normal text-muted">{sep(lang)}{dayName(imp.sheet_date, lang, { weekday: "long", day: "numeric", month: "long" })}</span></h3>
        <AskList asks={imp.open} names={imp.names} site={imp.site_id} answers={ans[imp.id] ?? {}} onAnswer={(id, v) => setAns((all) => { const x = { ...(all[imp.id] ?? {}) }; if (v === null) delete x[id]; else x[id] = v; return { ...all, [imp.id]: x }; })} />
      </section>)}</div>
    </Dialog>
  );
}

/* --------------------------------------------------------------- the upload --- */
export function UploadDialog({ onClose, onSaved }: { onClose: () => void; onSaved: (day: string) => void }) {
  const { tx, lang } = useT();
  const { refs, reload } = useTransport();
  const toast = useToast();
  const [token, setToken] = useState<string | null>(null);
  const [name, setName] = useState("");
  const [site, setSite] = useState("");
  const [day, setDay] = useState("");
  const [ans, setAns] = useState<Answers>({});
  const [asks, setAsks] = useState<Ask[]>([]);               // every question met, so an answer can be changed
  const [data, setData] = useState<Look | null>(null);
  const [busy, setBusy] = useState<null | "read" | "look" | "save">(null);
  const [error, setError] = useState<string | null>(null);
  const [over, setOver] = useState(false);
  const [made, setMade] = useState<{ trips: number; again: boolean; id?: string; look: Look } | null>(null);      // saved: what it made, and the next step
  const input = useRef<HTMLInputElement>(null);
  const turn = useRef(0);

  const take = async (f?: File | null) => {
    if (!f) return;
    setError(null); setBusy("read"); setName(f.name);
    try {
      const file = await new Promise<string>((ok, no) => { const r = new FileReader(); r.onload = () => ok(String(r.result).split(",")[1] ?? ""); r.onerror = () => no(new Error(tx("The file could not be read.", "تعذر قراءة الملف."))); r.readAsDataURL(f); });
      const got = await api<{ token: string; site_id: string | null; date: string | null }>("/sheets/read", { method: "POST", body: { file, file_name: f.name } });
      setAns({}); setAsks([]); setData(null);
      setSite(got.site_id ?? (refs.sites.length === 1 ? refs.sites[0].id : "")); setDay(got.date ?? ""); setToken(got.token);
    } catch (e) { setError((e as Error).message); }
    setBusy(null);
  };
  const back = useCallback((msg?: string) => { setToken(null); setData(null); setError(msg ?? null); }, []);

  useEffect(() => {
    if (!token || !site || !/^\d{4}-\d{2}-\d{2}$/.test(day)) { setData(null); return; }
    const me = ++turn.current;
    setBusy("look");
    const h = setTimeout(() => {
      api<Look>("/sheets/look", { method: "POST", body: { token, site_id: site, date: day, answers: ans } }).then((d) => {
        if (me !== turn.current) return;
        setData(d); setError(null); setBusy(null);
        setAsks((old) => { const had = new Set(d.questions.map((q) => q.id)); return [...old.filter((q) => had.has(q.id) || q.id in ans).map((q) => d.questions.find((x) => x.id === q.id) ?? q), ...d.questions.filter((q) => !old.some((o) => o.id === q.id))]; });
      }).catch((e) => { if (me !== turn.current) return; setBusy(null); if (e.status === 410) back(e.message); else setError(e.message); });
    }, Object.keys(ans).length ? 350 : 0);
    return () => clearTimeout(h);
  }, [token, site, day, ans, back]);
  const place = (s: string, d: string) => { setSite(s); setDay(d); setAns({}); setAsks([]); setData(null); };

  const save = async () => {
    if (!data) return;
    setBusy("save"); setError(null);
    try {
      const r = await api<{ same: boolean; id?: string; open: number }>("/sheets/save", { method: "POST", body: { token, site_id: site, date: day, answers: ans } });
      if (asks.some((q) => q.kind === "spell" && q.id in ans)) void reload();
      onSaved(day);
      // the trips are not shared out yet, and nothing else on the day's page says so as plainly
      if (refs.shared.some((x) => x.id === site) && day >= workday(refs)) { setMade({ trips: data.counts.trips, look: data, again: !!data.prev || r.same, id: r.id }); setBusy(null); return; }
      toast.success(r.same ? tx("This sheet is already in the plan. Nothing changed.", "هذا الشيت موجود بالفعل، ولم يتغير شيء.") : data.prev ? tx("The changes are in the plan.", "دخلت التعديلات في الخطة.") : tx(`${tripsN(data.counts.trips, "en")} are in the plan.`, `دخلت ${tripsN(data.counts.trips, lang)} في الخطة.`),
        r.id ? { label: tx("Undo", "تراجع"), run: () => { void act(`/sheets/${r.id}/undo`).then(() => { onSaved(day); toast.success(tx("The upload was taken out", "أُلغي الرفع")); }).catch((e) => toast.error(e.message)); } } : undefined);
      onClose();
    } catch (e) { setError((e as Error).message); setBusy(null); }
  };

  const c = data?.counts, d = data?.diff, moved = d ? d.added.length + d.changed.length + d.removed.length : 0;
  const left = asks.filter((q) => !(q.id in ans)).length;
  const nothing = !!data?.same && !Object.keys(ans).length;
  const s = refs.site.get(site);
  if (made) return (
    <Dialog open onClose={onClose} size="md" title={made.again ? tx("The changes are saved", "حُفظت التعديلات") : tx("The sheet is saved", "حُفظ الشيت")} footer={<div className="flex flex-wrap items-center justify-between gap-3">
      <button className="btn btn-quiet -ms-2" onClick={onClose}>{tx("See the trips first", "اعرض الرحلات أولًا")}</button>
      <Link className="btn btn-primary" href={`/transport/plan/drivers?day=${day}`}>{tx("Share out the drivers", "وزّع على السائقين")}</Link></div>}>
      <p className="t-lead">{tx(`${tripsN(made.trips, "en")} from ${peopleN(made.look.counts.in_trips ?? made.look.counts.people, "en")}.`, `${tripsN(made.trips, lang)} من ${after(peopleN(made.look.counts.in_trips ?? made.look.counts.people, lang))}.`)}</p>
      <p className="mt-1.5 text-muted">{tx("They have no drivers yet. Sharing them out is the next step.", "الرحلات بلا سائقين حتى الآن، والخطوة التالية هي توزيعها.")}</p>
      <Everybody c={made.look.counts} missing={made.look.missing} again={made.look.again} others={made.look.others} sheet={made.look.sheet} />
    </Dialog>
  );
  return (
    <Dialog open onClose={onClose} size={token ? "lg" : "md"} title={tx("Upload the sheet", "رفع الشيت")} footer={token ? (
      <div className="flex flex-wrap items-center justify-between gap-3">
        <button className="btn btn-quiet -ms-2" onClick={() => back()}>{tx("Another file", "ملف آخر")}</button>
        <span className="flex items-center gap-3">
          {!!data && !nothing && left > 0 && <span className="hidden max-w-[34ch] text-[13px] text-muted sm:block">{tx("You may save now and answer the rest later.", "يمكنك الحفظ الآن والإجابة عن الباقي لاحقًا.")}</span>}
          {nothing ? <button className="btn btn-primary" onClick={() => { onSaved(day); onClose(); }}>{tx("Show the day", "اعرض اليوم")}</button>
            : <button className="btn btn-primary" disabled={!data || !!busy} onClick={() => void save()}>{busy === "save" ? tx("Saving…", "جارٍ الحفظ…") : data?.prev ? tx("Save the changes", "احفظ التعديلات") : data ? tx(`Save ${tripsN(data.counts.trips, "en")}`, `احفظ ${tripsN(data.counts.trips, lang)}`) : tx("Save", "حفظ")}</button>}
        </span>
      </div>) : undefined}>
      {error && <p className="note note-bad mb-4" role="alert">{error}</p>}
      {!token ? <>
        <button type="button" className={cx("tr-drop", over && "is-over")} onClick={() => input.current?.click()} onDragOver={(e) => { e.preventDefault(); setOver(true); }} onDragLeave={() => setOver(false)} onDrop={(e) => { e.preventDefault(); setOver(false); void take(e.dataTransfer.files[0]); }} disabled={!!busy}>
          <Ic n="upload" size={22} className="text-muted" />
          <span className="mt-2 max-w-full truncate font-medium text-fg">{busy === "read" ? tx(`Reading ${name}…`, `جارٍ قراءة ${name}…`) : tx("Choose the Excel file, or drop it here", "اختر ملف Excel، أو اسحبه إلى هنا")}</span>
          <span className="mt-1 text-[13px] text-muted">{tx("Nothing is saved before you see it.", "لن يُحفظ شيء قبل أن تراجعه.")}</span>
        </button>
        <input ref={input} type="file" accept=".xlsx,.xlsm" hidden onChange={(e) => { void take(e.target.files?.[0]); e.target.value = ""; }} />
        <p className="mt-3.5 text-[13px] text-muted">{tx("Only the number of people at each point is kept, and no phones. A name shows beside a row that needs your answer, and is then erased.", "نحتفظ بعدد الموظفين عند كل نقطة فقط، دون أرقام هواتف. يظهر الاسم بجانب الصف الذي يحتاج إجابتك، ثم يُمسح.")}</p>
      </> : <>
        {!site || !day ? <p className="t-lead">{tx("Which site and day is this sheet for?", "هذا الشيت لأي موقع وأي يوم؟")}</p>
          : !c ? <div className="space-y-3 py-1"><Sk w="70%" h={20} /></div>
          : nothing ? <p className="t-lead">{tx("This sheet is already in the plan.", "هذا الشيت موجود بالفعل في الخطة.")}</p>
          : <p className={cx("t-lead transition-opacity", busy === "look" && "opacity-60")}>{peopleN(c.people, lang)}{sep(lang)}{tripsN(c.trips, lang)}{c.ask_rows ? <>{lang === "ar" ? "، و" : ", and "}<span className="text-warn">{tx(`${rowsN(c.ask_rows, "en")} ${c.ask_rows === 1 ? "needs" : "need"} you`, `${rowsN(c.ask_rows, lang)} ${agree(c.ask_rows, "يحتاج", "يحتاجان", "تحتاج", "يحتاج")} قرارك`)}</span></> : null}</p>}

        <div className="mt-4 grid gap-3 sm:grid-cols-2">
          <Field label={tx("Work site", "موقع العمل")}><select className="field" value={site} onChange={(e) => place(e.target.value, day)}><option value="" disabled>{tx("Choose the site", "اختر الموقع")}</option>{refs.sites.map((x) => <option key={x.id} value={x.id}>{x.name}</option>)}</select></Field>
          <Field label={tx("Day of the sheet", "يوم الشيت")}><input type="date" className="field" value={day} onChange={(e) => place(site, e.target.value)} /></Field>
        </div>
        <p className="mt-1.5 truncate text-[13px] text-muted">{day ? <>{dayName(day, lang)}{day < workday(refs) ? <span className="text-warn">{sep(lang)}{tx("this day has passed", "هذا اليوم مضى")}</span> : null}{sep(lang)}</> : null}<bdi>{data?.file ?? name}</bdi></p>

        {data?.other_site && <p className="note note-warn mt-4"><Ic n="warn" size={17} className="mt-px" /><span>{tx(`These zones look like ${data.other_site}, not ${s?.name}.`, `هذه المناطق تخص ${data.other_site}، لا ${s?.name}.`)} <button type="button" className="link" onClick={() => { const o = refs.sites.find((x) => x.name === data.other_site); if (o) place(o.id, day); }}>{tx("Change the site", "غيّر الموقع")}</button></span></p>}

        {data && !nothing && data.prev && <Changes d={d!} n={moved} />}

        {data && c && <Everybody c={c} missing={data.missing} again={data.again} others={data.others} sheet={data.sheet} />}

        {asks.length > 0 && !nothing && <section className="mt-6"><h3 className="t-sec mb-2">{tx("Needs your answer", "تحتاج إجابتك")}</h3><AskList asks={asks} names={data?.names} site={site} answers={ans} onAnswer={(id, v) => setAns((a) => { const x = { ...a }; if (v === null) delete x[id]; else x[id] = v; return x; })} /></section>}

        {c && !nothing && <details className="tr-more mt-6"><summary><span className="t-sec">{tx("How it was counted", "تفاصيل الأعداد")}</span><Ic n="chevron" size={16} className="chev" /></summary>
          <dl className="in grid gap-y-2 text-[14px]">
            {([[tx("Arrivals", "رحلات الحضور"), c.arrivals], [tx("Departures on this day", "رحلات الانصراف في اليوم نفسه"), c.departures], [tx("Departures the next morning, in the next day's plan", "رحلات الانصراف صباح اليوم التالي، وتظهر في خطته"), c.next_day], [tx("In a private car", `منها ${fleet(refs).byCar}`), c.cars]] as [string, number][]).filter(([, v], i) => i < 3 || v > 0).map(([k, v]) => <div key={k} className="flex justify-between gap-6"><dt className="text-muted">{k}</dt><dd className="tnum text-fg">{num(v, lang)}</dd></div>)}
          </dl></details>}
      </>}
    </Dialog>
  );
}

/** A sheet that was sent again: only what is different. */
function Changes({ d, n }: { d: NonNullable<Look["diff"]>; n: number }) {
  const { tx, lang } = useT();
  const { refs } = useTransport();
  const list = useMemo(() => [...d.added.map((m) => ({ m, k: "add" as const })), ...d.changed.map((m) => ({ m, k: "chg" as const })), ...d.removed.map((m) => ({ m, k: "del" as const }))], [d]);
  const bits = [d.added.length && tx(`${tripsN(d.added.length, "en")} added`, `أُضيفت ${tripsN(d.added.length, lang)}`), d.changed.length && tx(`${tripsN(d.changed.length, "en")} changed`, `تغيّرت ${tripsN(d.changed.length, lang)}`), d.removed.length && tx(`${tripsN(d.removed.length, "en")} removed`, `حُذفت ${tripsN(d.removed.length, lang)}`)].filter(Boolean).join(sep(lang));
  if (!n) return <p className="mt-4 text-muted">{tx("The trips are the same as the last upload.", "الرحلات هي نفسها كما في آخر رفع.")}</p>;
  return (
    <details className="tr-more mt-5" open={n <= 8}>
      <summary><span className="min-w-0"><span className="t-sec block">{tx("Compared with the last upload", "مقارنةً بآخر رفع")}</span><span className="block text-[13.5px] text-muted">{bits}</span></span><Ic n="chevron" size={16} className="chev" /></summary>
      <ul className="in">
        {list.slice(0, 60).map(({ m, k }, i) => (
          <li key={i} className="flex flex-wrap items-baseline gap-x-4 gap-y-0.5 py-1.5 text-[14px]">
            <span className="w-[62px] shrink-0 text-[13px] text-muted">{k === "add" ? tx("Added", "أُضيفت") : k === "del" ? tx("Removed", "حُذفت") : tx("Changed", "تغيّرت")}</span>
            <span className={cx("min-w-0 flex-1", k === "del" ? "text-muted line-through decoration-faint" : "text-fg")}>{refs.zoneNames(m.zones)}<span className="text-muted">{sep(lang)}{dirWord(m.dir, tx)} {clock(m.shift, lang)}</span></span>
            <span className="tnum text-body">{k === "chg" && m.was !== m.n ? tx(`${num(m.was, "en")} → ${num(m.n, "en")}`, `${num(m.was, lang)} ← ${num(m.n, lang)}`) : peopleN(m.n, lang)}</span>
          </li>))}
      </ul>
    </details>
  );
}
