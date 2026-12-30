"use client";

// The owner's five seconds, then one client's month, then the drivers' month.
// The same counting rule everywhere; the file and the printed page are the
// same numbers as the screen.

import Link from "next/link";
import { usePathname, useRouter, useSearchParams } from "next/navigation";
import { useMemo, useState } from "react";
import { Bus as Plate, Dot, Drawer, Empty, ErrorNote, Ic, PageHeader, SearchBox, Section, Sk, SkRows, Stat, StatRow, Tabs, cx, num, plural } from "@/components/ui";
import { useT } from "@/lib/i18n";
import { useToast } from "@/lib/toast";
import { addDays, clock, dayName, download, fold, match, today, type Dir } from "@/lib/transport";
import { RatingBlock, Score, type Board, type Rated } from "@/components/transport/rating";
import { useGet, useTransport } from "@/components/transport/store";
import { PACE_TONE, paceOfTrip, paceText } from "@/components/transport/pace";
import { DirMark, after, minutes, tripsN } from "@/components/transport/words";

type C = { planned: number; done: number; on_time: number; late: number; covered: number; merged: number; missed: number; cancelled: number; km: number; amount?: number; priced?: number; on_time_pct: number | null; covered_pct: number | null };
type Over = { from: string; to: string; total: C; before: C; days: (C & { date: string })[]; clients: (C & { client_id: string | null; name?: string | null })[]; lines: (C & { line_id: string | null; name?: string | null })[]; trouble: { id: string; date: string; line_id: string | null; name?: string | null; kind: "missed" | "late"; min?: number; driver_id?: string }[]; best: { driver_id: string; score: number; stars: number }[]; watch: { driver_id: string; score: number; stars: number; counts?: Record<string, number> }[] };
type ClientRep = { client_id: string; name: string; from: string; to: string; total: C; lines: (C & { line_id: string | null; code: string | null; name: string | null; price?: number | null })[]; days: (C & { date: string })[]; notes: { id: string; date: string; line_id: string | null; name?: string | null; direction: Dir; depart_min: number; kind: string; min?: number | null; note?: string | null }[] };
type DRow = { driver_id: string; name: string; phone: string | null; employment: string | null; contractor: string | null; trips: number; late: number; missed: number; absent: number; helped: number; extra_stops: number; days: number; km: number; hours: number; score: number | null; stars: number | null; rating: string; lines: { line_id: string | null; name?: string | null; n: number }[] };
type DriverRep = { sum: DRow | null; rating: Rated | null; rows: { id: string; date: string; line_id: string | null; name?: string | null; direction: Dir; depart_min: number; vehicle_id: string; status: string; outcome: string | null; delay_s: number | null; km: number | null; dur_s: number | null; cover: string | null; speeding: number | null }[] };
type View = "owner" | "client" | "drivers";

const month = (d: string) => d.slice(0, 7);
const lastOf = (m: string) => { const [y, n] = m.split("-").map(Number); return new Date(Date.UTC(y, n, 0)).toISOString().slice(0, 10); };
const pct = (v: number | null | undefined, lang: string) => (v == null ? "–" : `${num(v, lang, v % 1 && v > 99 ? 1 : v >= 99.95 ? 0 : 1)}${lang === "ar" ? "٪" : "%"}`);

export default function ReportsPage() {
  const { tx, lang } = useT();
  const { refs, me } = useTransport();
  const toast = useToast();
  const params = useSearchParams(), router = useRouter(), path = usePathname();
  const set = (x: Record<string, string | null>) => { const p = new URLSearchParams(params.toString()); for (const [k, v] of Object.entries(x)) if (v) p.set(k, v); else p.delete(k); router.replace(`${path}?${p}`, { scroll: false }); };
  const client = params.get("client") ?? "", view: View = (params.get("view") as View) ?? (client ? "client" : "owner");
  const now = today(), m = params.get("m") ?? month(now);
  const back = view === "owner" && !params.get("m");        // the owner opens on the last thirty days, a client on this month
  const from = back ? addDays(now, -29) : `${m}-01`, to = back ? now : lastOf(m) > now ? now : lastOf(m);
  const months = useMemo(() => { const out: string[] = []; const d = new Date(`${month(now)}-15T12:00:00Z`); for (let i = 0; i < 12; i++) { out.push(d.toISOString().slice(0, 7)); d.setUTCMonth(d.getUTCMonth() - 1); } return out; }, [now]);
  const [busy, setBusy] = useState(false);
  const file = async () => { setBusy(true); try { await download(view === "client" ? `/reports/client/${client || refs.clients[0]?.id}/file?start=${from}&end=${to}&lang=${lang}` : `/reports/drivers/file?start=${from}&end=${to}&lang=${lang}`, "report.xlsx"); } catch (e) { toast.error((e as Error).message); } setBusy(false); };
  const span = `${dayName(from, lang, { day: "numeric", month: "long" })} – ${dayName(to, lang, { day: "numeric", month: "long", year: "numeric" })}`;
  const cid = client || refs.clients[0]?.id || "";
  return (
    <>
      <PageHeader title={tx("Reports", "التقارير")} meta={span} actions={<>
        <select className="field field-sm !w-auto" value={back ? "" : m} onChange={(e) => set({ m: e.target.value || null })} aria-label={tx("Period", "الفترة")}>{view === "owner" && <option value="">{tx("Last 30 days", "آخر ٣٠ يومًا")}</option>}{months.map((x) => <option key={x} value={x}>{dayName(`${x}-15`, lang, { month: "long", year: "numeric" })}</option>)}</select>
        {view !== "owner" && (view === "client" ? refs.clients : refs.raw.drivers).length > 0 && <><button className="btn btn-line" disabled={busy} onClick={() => void file()}><Ic n="download" size={15} />{tx("Excel", "Excel")}</button><button className="btn btn-line" onClick={() => window.print()}><Ic n="print" size={15} />{tx("Print", "طباعة")}</button></>}</>} />
      <Tabs<View> className="mb-6 print:hidden" value={view} onChange={(v) => set({ view: v, client: v === "client" ? cid : null })} tabs={[{ value: "owner", label: tx("At a glance", "نظرة عامة") }, { value: "client", label: tx("Client report", "تقرير العميل") }, { value: "drivers", label: tx("Drivers", "السائقون") }]} />
      {view === "owner" ? <Owner from={from} to={to} money={me.can_admin} /> : view === "client" ? <ClientView key={cid} id={cid} from={from} to={to} span={span} onClient={(c) => set({ client: c, view: "client" })} /> : <Drivers from={from} to={to} span={span} />}
    </>
  );
}

/* ------------------------------------------------------------- the owner --- */
function Owner({ from, to, money }: { from: string; to: string; money: boolean }) {
  const { tx, lang } = useT();
  const { refs } = useTransport();
  const { data: d, error, reload } = useGet<Over>(`/reports/overview?start=${from}&end=${to}`);
  if (error && !d) return <ErrorNote onRetry={() => void reload()}>{error}</ErrorNote>;
  if (!d) return <div className="space-y-8"><Sk w={520} h={26} /><Sk w="100%" h={150} /><div className="grid gap-8 lg:grid-cols-2"><Sk w="100%" h={220} /><Sk w="100%" h={220} /></div></div>;
  const t = d.total, b = d.before;
  if (!t.planned) return <Empty className="tr-none" title={tx("No finished trips in this period", "لا توجد رحلات منتهية في هذه الفترة")} action={<Link className={refs.lines.length ? "btn btn-line" : "btn btn-primary"} href={refs.lines.length ? "/transport/plan" : "/transport/today"}>{refs.lines.length ? tx("Open tomorrow's plan", "افتح خطة الغد") : tx("See what is left to set up", "اعرض خطوات التجهيز")}</Link>}>{tx("The report fills by itself as trips finish.", "يمتلئ التقرير تلقائيًا كلما انتهت الرحلات.")}</Empty>;
  const diff = (a: number | null, z: number | null) => (a == null || z == null || !b.planned ? null : Math.round((a - z) * 10) / 10);
  const dd = diff(t.on_time_pct, b.on_time_pct);
  return (
    <>
      <p className="t-lead">{t.missed === 0 ? tx(`Every one of ${tripsN(t.planned, "en")} was covered.`, `تمت تغطية كل الرحلات، وعددها ${num(t.planned, lang)}.`) : tx(`${num(t.done, "en")} of ${tripsN(t.planned, "en")} were covered, ${num(t.missed, "en")} did not run.`, `تمت ${num(t.done, lang)} من ${after(tripsN(t.planned, lang))}، ولم تتم ${tripsN(t.missed, lang)}.`)}</p>
      {(t.covered > 0 || t.merged > 0) && <p className="mt-1.5 text-muted">{t.covered ? tx(`${tripsN(t.covered, "en")} ran with a replacement driver. `, `${tripsN(t.covered, lang)} تمت بسائق بديل. `) : ""}{t.merged ? tx(`${tripsN(t.merged, "en")} ${t.merged === 1 ? "was" : "were"} carried by a nearby line.`, `${tripsN(t.merged, lang)} نقلها خط قريب.`) : ""}</p>}
      <div className="mt-7"><StatRow cols={3}>
        <Stat label={tx("Covered", "نسبة التغطية")} value={pct(t.covered_pct, lang)} tone={(t.covered_pct ?? 100) < 99 ? "warn" : undefined} delta={tx(`${num(t.done, "en")} of ${num(t.planned, "en")} trips`, `${num(t.done, lang)} من ${num(t.planned, lang)} رحلة`)} />
        <Stat label={tx("Arrived on time", "وصلت في الموعد")} value={pct(t.on_time_pct, lang)} delta={dd == null ? undefined : dd === 0 ? tx("same as the period before", "مثل الفترة السابقة") : tx(`${Math.abs(dd)} points ${dd > 0 ? "better" : "worse"} than before`, `${dd > 0 ? "أفضل" : "أقل"} بمقدار ${num(Math.abs(dd), lang, 1)} نقطة`)} />
        {money && t.amount ? <Stat label={tx("Trip value", "قيمة الرحلات")} value={num(Math.round(t.amount), lang)} unit={currency(refs.raw.settings.currency, lang)} delta={(t.priced ?? 0) < t.done ? tx(`${num(t.done - (t.priced ?? 0), "en")} trips have no price`, `${tripsN(t.done - (t.priced ?? 0), lang)} بلا سعر`) : undefined} />
          : <Stat label={tx("Late", "تأخرت")} value={num(t.late, lang)} delta={t.late ? tx(`1 of every ${Math.max(1, Math.round(t.done / t.late))}`, `رحلة من كل ${num(Math.max(1, Math.round(t.done / t.late)), lang)}`) : undefined} />}
      </StatRow></div>

      <Section title={tx("Day by day", "يومًا بيوم")} className="mt-12"><Days days={d.days} /></Section>

      <div className="mt-12">
        <More open title={tx("What went wrong", "ما الذي لم يسر كما ينبغي")}>{d.trouble.length ? <ul>{d.trouble.slice(0, 6).map((x) => (
          <li key={x.id}><Link href={`/transport/trips/${x.id}`} className="tr-item hover:bg-hover"><span className="w-[110px] shrink-0 text-muted">{dayName(x.date, lang, { weekday: "short", day: "numeric", month: "short" })}</span><span className="min-w-0 flex-1 truncate text-fg">{x.name ?? refs.line.get(x.line_id ?? "")?.name}</span><span className={cx("shrink-0", x.kind === "missed" ? "text-bad" : "text-warn")}>{x.kind === "missed" ? tx("Did not run", "لم تتم") : tx(`${minutes(x.min ?? 0, "en")} late`, `متأخرة ${minutes(x.min ?? 0, lang)}`)}</span></Link></li>))}</ul> : <p className="text-muted">{tx("Nothing worth mentioning.", "لا شيء يستحق الذكر.")}</p>}</More>
        <More title={tx("Lines that need a look", "خطوط تحتاج إلى مراجعة")} n={d.lines.length}>{d.lines.length ? <ul>{d.lines.slice(0, 10).map((x) => (
          <li key={x.line_id ?? x.name}><Link href={`/transport/trips?${x.line_id ? `line=${x.line_id}` : `q=${encodeURIComponent(x.name ?? "")}`}&state=late&span=30`} className="tr-item hover:bg-hover"><span className="min-w-0 flex-1 truncate text-fg">{x.name ?? refs.line.get(x.line_id ?? "")?.name}</span><span className="shrink-0 text-muted">{tx(`late ${x.late} of ${x.done}`, `تأخرت ${num(x.late, lang)} من ${num(x.done, lang)}`)}</span><span className="w-[60px] shrink-0 text-end font-medium tnum text-fg">{pct(x.on_time_pct, lang)}</span></Link></li>))}</ul> : <p className="text-muted">{tx("Every line was on time.", "كل الخطوط في الموعد.")}</p>}</More>
        <More title={tx("Drivers to talk to, and the most reliable", "سائقون يحتاجون إلى متابعة، والأكثر التزامًا")}><div className="grid gap-x-12 gap-y-8 lg:grid-cols-2">
          <div><h3 className="mb-2 text-[14px] text-muted">{tx("To talk to", "يحتاجون إلى متابعة")}</h3>{d.watch.length ? <People list={d.watch} why /> : <p className="border-t border-line py-4 text-muted">{tx("Nobody stands out.", "لا أحد يستدعي المتابعة.")}</p>}</div>
          <div><h3 className="mb-2 text-[14px] text-muted">{tx("Most reliable", "الأكثر التزامًا")}</h3>{d.best.length ? <People list={d.best} /> : <p className="border-t border-line py-4 text-muted">{tx("Ratings appear after a few weeks of tracked trips.", "يظهر التقييم بعد أسابيع قليلة من الرحلات المتتبَّعة.")}</p>}</div>
        </div></More>
        <More title={tx("By client", "حسب العميل")} n={d.clients.length}><div className="tbl-wrap"><table className="tbl">
          <thead><tr><th>{tx("Client", "العميل")}</th><th className="num">{tx("Trips", "الرحلات")}</th><th className="num">{tx("On time", "في الموعد")}</th><th className="num">{tx("Late", "متأخرة")}</th><th className="num">{tx("Replaced", "ببديل")}</th><th className="num">{tx("Did not run", "لم تتم")}</th>{money && <th className="num">{tx("Value", "القيمة")}</th>}</tr></thead>
          <tbody>{d.clients.map((c) => <tr key={c.client_id ?? `s-${c.name}`}><td>{c.client_id ? <Link className="font-medium text-fg hover:underline" href={`/transport/reports?view=client&client=${c.client_id}`}>{refs.client.get(c.client_id)?.name ?? c.name}</Link> : <span className="font-medium text-fg">{c.name ?? tx("No client", "بلا عميل")}</span>}</td><td className="num tnum">{num(c.done, lang)}<span className="text-faint"> / {num(c.planned, lang)}</span></td><td className="num tnum">{pct(c.on_time_pct, lang)}</td><td className="num tnum">{num(c.late, lang)}</td><td className="num tnum">{num(c.covered, lang)}</td><td className={cx("num tnum", c.missed > 0 && "text-bad")}>{num(c.missed, lang)}</td>{money && <td className="num tnum">{c.amount ? num(Math.round(c.amount), lang) : "–"}</td>}</tr>)}</tbody>
        </table></div></More>
      </div>
    </>
  );
}
/** A list kept closed until its question is asked. */
const More = ({ title, n, open, children }: { title: string; n?: number; open?: boolean; children: React.ReactNode }) => { const { lang } = useT(); return <details className="tr-more" open={open}><summary><span className="t-sec">{title}</span>{!!n && <span className="text-[13.5px] text-muted tnum">{num(n, lang)}</span>}<Ic n="chevron" size={16} className="chev" /></summary><div className="in">{children}</div></details>; };
const currency = (c: string, lang: string) => (c === "EGP" ? (lang === "ar" ? "جنيه" : "EGP") : c);

function People({ list, why }: { list: { driver_id: string; score: number; stars: number; counts?: Record<string, number> }[]; why?: boolean }) {
  const { tx, lang } = useT();
  const { refs } = useTransport();
  const say = (c?: Record<string, number>) => { if (!c) return ""; const p = [c.no_show ? tx(`did not come ${c.no_show}`, `غاب ${num(c.no_show, lang)}`) : "", c.late_start ? tx(`left late ${c.late_start}`, `تحرك متأخرًا ${num(c.late_start, lang)}`) : "", c.unconfirmed ? tx(`did not confirm ${c.unconfirmed}`, `لم يؤكد ${num(c.unconfirmed, lang)}`) : "", c.speeding ? tx(`speeding ${c.speeding}`, `تجاوز السرعة ${num(c.speeding, lang)}`) : ""].filter(Boolean); return p.slice(0, 3).join(lang === "ar" ? "، " : ", "); };
  return <ul>{list.map((x) => <li key={x.driver_id} className="border-t border-line last:border-b"><Link href={`/transport/drivers?driver=${x.driver_id}`} className="flex min-h-[50px] items-center gap-3 py-2 hover:bg-hover"><span className="min-w-0 flex-1"><bdi className="block truncate text-fg">{refs.driver.get(x.driver_id)?.name}</bdi>{why && <span className="block truncate text-[13px] text-muted">{say(x.counts)}</span>}</span><Score x={x} /></Link></li>)}</ul>;
}

/** One bar a day: on time, late, not run. */
function Days({ days }: { days: (C & { date: string })[] }) {
  const { tx, lang } = useT();
  const [at, setAt] = useState<number | null>(null);
  const top = Math.max(1, ...days.map((d) => d.planned)), H = 118;
  const cur = at === null ? null : days[at];
  return (
    <div className="border-t border-line pt-4">
      <div className="flex items-end gap-[3px]" style={{ height: H }} onMouseLeave={() => setAt(null)}>
        {days.map((d, i) => { const h = (n: number) => `${(n / top) * H}px`; return (
          <button key={d.date} type="button" onMouseEnter={() => setAt(i)} onFocus={() => setAt(i)} aria-label={`${dayName(d.date, lang)}: ${d.on_time}, ${d.late}, ${d.missed}`} className={cx("flex h-full min-w-0 max-w-[48px] flex-1 flex-col justify-end gap-px rounded-t-[2px]", at !== null && at !== i && "opacity-45")}>
            {d.missed > 0 && <span className="w-full bg-bad-solid" style={{ height: `max(3px, ${h(d.missed)})` }} />}{d.late > 0 && <span className="w-full bg-warn-solid" style={{ height: h(d.late) }} />}<span className="w-full bg-accent-solid/80" style={{ height: h(d.on_time) }} />
          </button>); })}
      </div>
      <div className="mt-2 flex flex-wrap items-center gap-x-5 gap-y-1 text-[13px] text-muted">
        {cur ? <><span className="font-medium text-fg">{dayName(cur.date, lang)}</span><span>{tx(`${cur.on_time} on time`, `${num(cur.on_time, lang)} في الموعد`)}</span><span className={cur.late ? "text-warn" : ""}>{tx(`${cur.late} late`, `${num(cur.late, lang)} متأخرة`)}</span>{cur.missed > 0 && <span className="text-bad">{tx(`${cur.missed} did not run`, `${num(cur.missed, lang)} لم تتم`)}</span>}</>
          : <><Key c="bg-accent-solid/80" t={tx("On time", "في الموعد")} /><Key c="bg-warn-solid" t={tx("Late", "متأخرة")} /><Key c="bg-bad-solid" t={tx("Did not run", "لم تتم")} /><span className="ms-auto tnum">{dayName(days[0].date, lang, { day: "numeric", month: "short" })} – {dayName(days[days.length - 1].date, lang, { day: "numeric", month: "short" })}</span></>}
      </div>
    </div>
  );
}
const Key = ({ c, t }: { c: string; t: string }) => <span className="inline-flex items-center gap-1.5"><span className={cx("h-[9px] w-[9px] rounded-[2px]", c)} />{t}</span>;

/* ------------------------------------------------------------- one client --- */
function ClientView({ id, from, to, span, onClient }: { id: string; from: string; to: string; span: string; onClient: (id: string) => void }) {
  const { tx, lang } = useT();
  const { refs, me } = useTransport();
  const { data: d, error, reload } = useGet<ClientRep>(id ? `/reports/client/${id}?start=${from}&end=${to}` : null);
  const money = me.can_admin, cur = currency(refs.raw.settings.currency, lang);
  const [all, setAll] = useState(false);
  const word: Record<string, [string, string]> = { merged: ["Carried by a nearby line", "نقلها خط قريب"], cancelled: ["Cancelled", "ملغاة"], late: ["Arrived late", "وصلت متأخرة"], missed: ["Did not run", "لم تتم"], covered: ["Replacement driver", "سائق بديل"] };
  if (!refs.clients.length) return <Empty className="tr-none" title={tx("No clients yet", "لا يوجد عملاء بعد")} action={me.can_edit && <Link className="btn btn-primary" href="/transport/clients">{tx("Add a client", "أضف عميلًا")}</Link>}>{tx("Each client gets a monthly report of their trips, ready to print or send.", "يحصل كل عميل على تقرير شهري برحلاته، جاهز للطباعة أو الإرسال.")}</Empty>;
  return (
    <>
      <div className="mb-6 print:hidden"><select className="field !w-auto min-w-[260px]" value={id} onChange={(e) => onClient(e.target.value)} aria-label={tx("Client", "العميل")}>{refs.clients.map((c) => <option key={c.id} value={c.id}>{c.name}</option>)}</select></div>
      {error && !d ? <ErrorNote onRetry={() => void reload()}>{error}</ErrorNote> : !d ? <div className="space-y-6"><Sk w={420} h={24} /><Sk w="100%" h={90} /><Sk w="100%" h={260} /></div> : <>
        <div className="hidden print:block"><p className="text-[13px] text-muted">{refs.raw.org.name}</p><h1 className="t-page">{tx(`Report for ${d.name}`, `تقرير ${d.name}`)}</h1><p className="mb-4 text-[13px] text-muted">{span}</p></div>
        {!d.total.planned ? <Empty className="tr-none" title={tx("No finished trips for this client in this period", "لا توجد رحلات منتهية لهذا العميل في هذه الفترة")} /> : <>
          <StatRow cols={3}>
            <Stat label={tx("Done", "تمت")} value={num(d.total.done, lang)} delta={tx(`of ${num(d.total.planned, "en")} planned`, `من ${num(d.total.planned, lang)} مخططة`)} tone={d.total.missed ? "warn" : undefined} />
            <Stat label={tx("On time", "في الموعد")} value={pct(d.total.on_time_pct, lang)} delta={tx(`${d.total.late} late`, `${num(d.total.late, lang)} متأخرة`)} />
            {money && d.total.amount ? <Stat label={tx("Amount", "الإجمالي")} value={num(Math.round(d.total.amount), lang)} unit={cur} /> : <Stat label={tx("Ran with a replacement", "تمت ببديل")} value={num(d.total.covered + d.total.merged, lang)} />}
          </StatRow>
          <Section title={tx("Lines", "الخطوط")} className="mt-11"><div className="tbl-wrap"><table className="tbl">
            <thead><tr><th>{tx("Line", "الخط")}</th><th className="num">{tx("Planned", "المخطط")}</th><th className="num">{tx("Done", "تمت")}</th><th className="num">{tx("On time", "في الموعد")}</th><th className="num">{tx("Late", "متأخرة")}</th><th className="num">{tx("Replaced", "ببديل")}</th><th className="num">{tx("Did not run", "لم تتم")}</th>{money && <><th className="num">{tx("Per trip", "سعر الرحلة")}</th><th className="num">{tx("Amount", "الإجمالي")}</th></>}</tr></thead>
            <tbody>{d.lines.map((l) => <tr key={l.line_id ?? l.name}><td><span className="font-medium text-fg">{l.name}</span> <bdi className="text-[13px] text-faint">{l.code}</bdi></td><td className="num tnum">{num(l.planned, lang)}</td><td className="num tnum">{num(l.done, lang)}</td><td className="num tnum">{pct(l.on_time_pct, lang)}</td><td className="num tnum">{num(l.late, lang)}</td><td className="num tnum">{num(l.covered, lang)}</td><td className={cx("num tnum", l.missed > 0 && "text-bad")}>{num(l.missed, lang)}</td>{money && <><td className="num tnum">{l.price != null ? num(l.price, lang) : "–"}</td><td className="num tnum">{l.amount ? num(Math.round(l.amount), lang) : "–"}</td></>}</tr>)}</tbody>
            <tfoot><tr className="font-medium text-fg"><td>{tx("Total", "الإجمالي")}</td><td className="num tnum">{num(d.total.planned, lang)}</td><td className="num tnum">{num(d.total.done, lang)}</td><td className="num tnum">{pct(d.total.on_time_pct, lang)}</td><td className="num tnum">{num(d.total.late, lang)}</td><td className="num tnum">{num(d.total.covered, lang)}</td><td className="num tnum">{num(d.total.missed, lang)}</td>{money && <><td /><td className="num tnum">{d.total.amount ? num(Math.round(d.total.amount), lang) : "–"}</td></>}</tr></tfoot>
          </table></div></Section>
          <Section title={tx("Trips with a note", "رحلات عليها ملاحظة")} count={d.notes.length} className="mt-11">{d.notes.length ? <><ul>{(all ? d.notes : d.notes.slice(-6)).slice().reverse().map((n) => <li key={n.id} className="border-t border-line last:border-b"><Link href={`/transport/trips/${n.id}`} className="grid grid-cols-[110px_84px_minmax(0,1fr)_auto] items-baseline gap-x-4 py-3 text-[14px] hover:bg-hover"><span className="text-muted">{dayName(n.date, lang, { weekday: "short", day: "numeric", month: "short" })}</span><span className="flex items-center gap-1.5 tnum"><DirMark d={n.direction} />{clock(n.depart_min, lang)}</span><span className="truncate text-fg">{n.name ?? refs.line.get(n.line_id ?? "")?.name}</span><span className={n.kind === "missed" ? "text-bad" : n.kind === "late" ? "text-warn" : "text-muted"}>{tx(...word[n.kind])}{n.kind === "late" && n.min ? ` ${minutes(n.min, lang)}` : ""}{n.note ? `: ${n.note}` : ""}</span></Link></li>)}</ul>{!all && d.notes.length > 6 && <button className="link mt-3 text-[13px] print:hidden" onClick={() => setAll(true)}>{tx(`Show all ${d.notes.length}`, `اعرض الكل ${num(d.notes.length, lang)}`)}</button>}</> : <p className="border-t border-line py-4 text-muted">{tx("Every trip ran on time with its own driver.", "تمت كل الرحلات في موعدها وبسائقيها.")}</p>}</Section>
        </>}
      </>}
    </>
  );
}

/* --------------------------------------------------------------- drivers --- */
function Drivers({ from, to, span }: { from: string; to: string; span: string }) {
  const { tx, lang } = useT();
  const { refs } = useTransport();
  const { data: d, error, reload } = useGet<{ rows: DRow[] }>(`/reports/drivers?start=${from}&end=${to}`);
  const [q, setQ] = useState("");
  const [sort, setSort] = useState<"trips" | "late" | "score" | "helped">("trips");
  const [open, setOpen] = useState<string | null>(null);
  const rows = useMemo(() => (d?.rows ?? []).filter((r) => !fold(q) || match(fold(`${r.name} ${r.contractor ?? ""}`), fold(q)) > 0).sort((a, b) => (sort === "score" ? (b.score ?? -1) - (a.score ?? -1) : b[sort] - a[sort])), [d, q, sort]);
  if (error && !d) return <ErrorNote onRetry={() => void reload()}>{error}</ErrorNote>;
  if (!refs.raw.drivers.length) return <Empty className="tr-none" title={tx("No drivers yet", "لا يوجد سائقون بعد")} action={<Link className="btn btn-primary" href="/transport/drivers?new=1">{tx("Add a driver", "أضف سائقًا")}</Link>}>{tx("Each driver's trips, hours and rating are counted here every month.", "تُحسب هنا رحلات كل سائق وساعاته وتقييمه كل شهر.")}</Empty>;
  const H = ({ k, t, n = true }: { k: typeof sort; t: string; n?: boolean }) => <th className={n ? "num" : ""}><button onClick={() => setSort(k)} className={sort === k ? "text-fg" : ""}>{t}</button></th>;
  return (
    <>
      <div className="hidden print:block"><p className="text-[13px] text-muted">{refs.raw.org.name}</p><h1 className="t-page">{tx("Drivers' month", "كشف السائقين")}</h1><p className="mb-4 text-[13px] text-muted">{span}</p></div>
      <SearchBox value={q} onChange={setQ} placeholder={tx("Driver or contractor", "سائق أو مقاول")} className="mb-3.5 w-full sm:w-[300px] print:hidden" />
      <div className="tbl-wrap"><table className="tbl">
        <thead><tr><th>{tx("Driver", "السائق")}</th><H k="trips" t={tx("Trips", "الرحلات")} /><th className="num hidden print:table-cell">{tx("Days", "الأيام")}</th><th className="num">{tx("Hours", "الساعات")}</th><th className="num hidden print:table-cell">{tx("Distance", "المسافة")}</th><H k="late" t={tx("Late", "متأخرة")} /><th className="num">{tx("Absent", "غياب")}</th><H k="helped" t={tx("Covered for others", "غطى لغيره")} /><H k="score" t={tx("Rating", "التقييم")} /></tr></thead>
        <tbody>{!d ? <SkRows rows={10} cols={[170, 40, 40, 40, 40, 40, 40]} /> : rows.map((r) => (
          <tr key={r.driver_id} className="cursor-pointer" onClick={() => setOpen(r.driver_id)}>
            <td className="min-w-[190px]"><bdi className="block truncate font-medium text-fg">{r.name}</bdi>{r.employment === "subcontractor" && <span className="hidden text-[13px] text-muted print:block">{r.contractor || tx("Subcontractor", "متعاقد")}</span>}</td>
            <td className="num font-medium tnum text-fg">{num(r.trips, lang)}</td>
            <td className="num hidden tnum print:table-cell">{num(r.days, lang)}</td><td className="num tnum">{num(Math.round(r.hours), lang)}</td><td className="num hidden whitespace-nowrap tnum print:table-cell">{num(r.km, lang)} {tx("km", "كم")}</td><td className={cx("num tnum", r.late > 3 && "text-warn")}>{num(r.late, lang)}</td><td className={cx("num tnum", r.absent + r.missed > 0 && "text-bad")}>{num(r.absent + r.missed, lang)}</td><td className="num tnum">{num(r.helped, lang)}</td><td className="num"><Score x={r} /></td>
          </tr>))}</tbody>
      </table></div>
      {d && !rows.length && <p className="py-8 text-muted">{tx("No driver here.", "لا يوجد سائقون هنا.")}</p>}
      {open && <DriverMonth id={open} from={from} to={to} span={span} onClose={() => setOpen(null)} />}
    </>
  );
}

function DriverMonth({ id, from, to, span, onClose }: { id: string; from: string; to: string; span: string; onClose: () => void }) {
  const { tx, lang } = useT();
  const { refs } = useTransport();
  const { data: d } = useGet<DriverRep>(`/reports/driver/${id}?start=${from}&end=${to}`);
  const { data: b } = useGet<Board>("/ratings");
  return (
    <Drawer open onClose={onClose} width={560} title={<><bdi className="block truncate">{refs.driver.get(id)?.name}</bdi><span className="mt-0.5 block text-[13px] font-normal text-muted">{span}</span></>}>
      {!d ? <div className="space-y-4"><Sk w="70%" h={22} /><Sk w="100%" h={120} /></div> : <>
        {d.sum && <><StatRow cols={3}><Stat label={tx("Trips", "الرحلات")} value={num(d.sum.trips, lang)} /><Stat label={tx("Hours", "الساعات")} value={num(Math.round(d.sum.hours), lang)} /><Stat label={tx("Late", "متأخرة")} value={num(d.sum.late, lang)} /></StatRow>
          <p className="mt-3 text-[13.5px] text-muted">{[tx(`${d.sum.days} working days`, plural(d.sum.days, lang, ["", ""], ["يوم عمل واحد", "يوما عمل", "أيام عمل", "يوم عمل"])), `${num(d.sum.km, lang)} ${tx("km", "كم")}`, d.sum.helped ? tx(`covered ${tripsN(d.sum.helped, "en")} for others`, `غطى ${tripsN(d.sum.helped, lang)} لغيره`) : "", d.sum.extra_stops ? tx(`${tripsN(d.sum.extra_stops, "en")} with added stops`, `${tripsN(d.sum.extra_stops, lang)} بمحطات مضافة`) : "", d.sum.employment === "subcontractor" ? d.sum.contractor || tx("Subcontractor", "متعاقد") : ""].filter(Boolean).join(lang === "ar" ? "، " : ", ")}</p></>}
        <h3 className="t-sec mb-1 mt-7">{tx("Rating, last four weeks", "التقييم، آخر أربعة أسابيع")}</h3>
        {b && <RatingBlock x={d.rating} min={b.min_trips} weights={b.weights} />}
        <h3 className="t-sec mb-1 mt-7">{tx("Their trips", "رحلاته")}</h3>
        <ul>{d.rows.filter((r) => r.outcome).slice().reverse().map((r) => <li key={r.id} className="border-t border-line"><Link href={`/transport/trips/${r.id}`} className="flex items-center gap-3 py-2 text-[13.5px] hover:bg-hover"><span className="w-[84px] shrink-0 text-muted">{dayName(r.date, lang, { weekday: "short", day: "numeric", month: "short" })}</span><span className="flex w-[80px] shrink-0 items-center gap-1.5 tnum"><DirMark d={r.direction} />{clock(r.depart_min, lang)}</span><span className="min-w-0 flex-1 truncate text-fg">{r.name ?? refs.line.get(r.line_id ?? "")?.name}</span><Plate n={refs.bus.get(r.vehicle_id)?.no} /><span className="flex w-[104px] shrink-0 items-center gap-1.5 text-[13px]"><Dot tone={r.outcome === "missed" ? "bad" : PACE_TONE[paceOfTrip(r.outcome)]} />{r.outcome === "missed" ? tx("Did not run", "لم تتم") : paceText(paceOfTrip(r.outcome), r.delay_s, tx, lang)}</span></Link></li>)}</ul>
      </>}
    </Drawer>
  );
}
