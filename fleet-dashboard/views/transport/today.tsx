"use client";

// "Is everything covered, and what needs me?" One sentence, what to do with the
// fix beside it, and the buses moving. The full table of the day's trips is one
// tab away; a company that has just begun sees what to set up instead.

import Link from "next/link";
import { usePathname, useRouter, useSearchParams } from "next/navigation";
import { useCallback, useMemo, useState } from "react";
import { Bus as Plate, Dot, Empty, ErrorNote, Ic, Menu, PageHeader, SearchBox, Sk, SkRows, StopLine, Tabs, cx, num, telHref } from "@/components/ui";
import { useT } from "@/lib/i18n";
import { fmtTime } from "@/lib/time";
import { useToast } from "@/lib/toast";
import { act, clock, dayName, fold, match, today, type Attention, type LiveState, type Row, type Tally } from "@/lib/transport";
import { CoverSheet, useRoad } from "@/components/transport/cover";
import { BusCard, attentionText, stateText, useBuses, useLiveDay, type LiveDay } from "@/components/transport/live";
import { Filters, Pick } from "@/components/transport/filters";
import FleetMap, { type Fit } from "@/components/transport/map";
import { PersonDrawer } from "@/components/transport/person";
import { DriverMessage } from "@/components/transport/plan-tools";
import { SetupGuide, SetupLine, useSetup } from "@/components/transport/setup";
import { NamesOn, useTransport } from "@/components/transport/store";
import { agree, DirMark, fleet, LineName, linesN, tripsN, untilText } from "@/components/transport/words";

type State = "all" | "need" | "running" | "late" | "upcoming" | "done" | "missed";
const STATES: State[] = ["need", "running", "late", "upcoming", "done", "missed"];
const inState = (r: Row, s: LiveState | undefined, f: State): boolean => {
  if (!s) return f === "all";
  switch (f) {
    case "need": return !!s.red;
    case "running": return s.s === "running";
    case "late": return s.s === "running" ? !!s.late : s.s === "done_late";
    case "upcoming": return s.s === "upcoming";
    case "done": return s.s === "done" || s.s === "done_late";
    case "missed": return s.s === "missed";
    default: return true;
  }
};

export default function TodayPage() {
  return <NamesOn day={today()}><Today /></NamesOn>;
}

function Today() {
  const { tx, lang } = useT();
  const day = useLiveDay();
  const { live, rows, byId } = day;
  const [pick, setPick] = useState<string | null>(null);
  const [cover, setCover] = useState<{ row: Row; why: string } | null>(null);
  const [msg, setMsg] = useState<string | null>(null);
  const [who, setWho] = useState<["driver" | "vehicle", string] | null>(null);
  const [fixed, setFixed] = useState<string[]>([]);
  const all = useCallback(() => true, []);
  const buses = useBuses(day, pick, all, false);
  const picked = pick ? byId.get(pick) : null, ps = pick && live ? live.states[pick] : undefined;
  const road = useRoad(ps?.s === "running" ? pick : null);
  const [bounds] = useState<{ fit: Fit | null }>({ fit: null });
  if (!bounds.fit && buses.length > 3) {                 // frame the busy area once, ignoring a far-away stray
    const xs = buses.map((b) => b.lng).sort((a, b) => a - b), ys = buses.map((b) => b.lat).sort((a, b) => a - b), q = (v: number[], p: number) => v[Math.floor((v.length - 1) * p)];
    bounds.fit = { key: "all", pts: [[q(xs, 0.02), q(ys, 0.02)], [q(xs, 0.98), q(ys, 0.98)]], pad: 46 };
  }
  const openCover = (r: Row, why: string) => setCover({ row: r, why });
  const s = live?.sum;
  const nothing = live && !rows.length;
  const setup = useSetup();
  const params = useSearchParams(), router = useRouter(), path = usePathname();
  const view = params.get("view") === "trips" ? "trips" : "now";
  // nothing has ever run here: the page is the guide, not a row of zeros
  const { refs } = useTransport();
  const begin = (nothing || (!live && !refs.lines.length && !refs.sites.length)) && setup &&setup.steps.some((x) => x.key === "plan" && !x.done);

  return (
    <>
      <PageHeader title={tx("Today", "اليوم")} meta={live ? <>{dayName(live.day, lang)}{lang === "ar" ? "، " : ", "}<span className="tnum">{fmtTime(live.now, lang)}</span></> : <Sk w={180} />}
        actions={!live || nothing ? undefined : <Link className="btn btn-line" href={`/transport/plan?day=${live.day}`}>{tx("Today's plan", "خطة اليوم")}</Link>} />
      {day.error && <ErrorNote onRetry={() => void day.refresh()}>{day.error}</ErrorNote>}

      {begin && setup ? <SetupGuide s={setup} />
        : nothing ? <><Empty className="tr-none" title={tx("No trips today", "لا توجد رحلات اليوم")} action={<Link className="btn btn-primary" href="/transport/plan">{tx("Open tomorrow's plan", "افتح خطة الغد")}</Link>}>{tx("Once a plan is published, its day appears here by itself.", "عند نشر خطة، يظهر يومها هنا تلقائيًا.")}</Empty>{setup && <div className="mt-6"><SetupLine s={setup} /></div>}</> : <>
        <Tabs className="mb-7" value={view} onChange={(v) => router.replace(v === "trips" ? `${path}?view=trips` : path, { scroll: false })} tabs={[{ value: "now", label: tx("Now", "الآن") }, { value: "trips", label: tx("All of today's trips", "كل رحلات اليوم"), n: rows.length || undefined }]} />
        {view === "trips" ? <Board day={day} onCover={openCover} onMessage={setMsg} onWho={(k, id) => setWho([k, id])} /> : <>
          {setup && <SetupLine s={setup} />}
          {s ? <Lead s={s} /> : <div className="mb-8 space-y-4"><Sk w={420} h={24} /><Sk w={300} h={14} /></div>}
          <div className="grid gap-x-9 gap-y-7 xl:grid-cols-[minmax(0,1fr)_minmax(0,1.1fr)]">
            <section aria-label={tx("Needs action", "يحتاج إلى إجراء")} className="min-w-0">
              {!live ? <div className="space-y-5 pt-2">{[1, 2, 3, 4].map((i) => <div key={i} className="space-y-2"><Sk w="55%" h={14} /><Sk w="80%" /></div>)}</div>
                : <Actions list={live.attention} day={day} fixed={fixed} onCover={openCover} onPick={(id) => setPick(id)} onMessage={setMsg} />}
            </section>
            <section aria-label={tx("Live map", "الخريطة المباشرة")} className="relative h-[380px] min-w-0 overflow-hidden rounded-[8px] border border-line xl:h-[clamp(420px,calc(100dvh-300px),640px)]">
              <FleetMap buses={buses} fit={bounds.fit} onPick={(id) => setPick(id)} lines={road && picked ? [{ id: "r", coords: road.coords, tone: "main", width: 4 }] : []}
                stops={road && picked ? road.stops.map((x, i) => ({ id: x.id, lat: x.lat, lng: x.lng, label: x.name, tone: i < (ps?.done_n ?? 0) ? "done" : "main" })) : []} />
              {picked && ps && <div className="absolute bottom-3 start-3 z-10 max-w-[calc(100%-24px)]"><BusCard r={picked} s={ps} minute={live!.minute} onClose={() => setPick(null)} onCover={() => openCover(picked, tx("Replace the driver", "استبدال السائق"))} /></div>}
              {live && !buses.length && <p className="map-card absolute inset-x-3 bottom-3 z-10 px-3.5 py-2.5 text-[13.5px] text-body">{s?.running ? tx("The buses on the road have not sent a position yet.", fleet(refs).waiting) : tx("No bus is on the road now. Each one appears here when its trip starts.", fleet(refs).quiet)}</p>}
              <Link href="/transport/map" className="map-card absolute start-3 top-3 z-10 px-3 py-1.5 text-[13px] text-body hover:text-fg">{tx("Full map", "الخريطة كاملة")}</Link>
            </section>
          </div>
        </>}
      </>}

      {cover && <CoverSheet row={cover.row} why={cover.why} onClose={() => setCover(null)} onDone={() => { const id = cover.row.id; setFixed((x) => [...x, id]); setTimeout(() => setFixed((x) => x.filter((y) => y !== id)), 9000); void day.refresh(); }} />}
      {msg && live && <DriverMessage day={live.day} did={msg} kind="reminder" plan={day.plan} onClose={() => { setMsg(null); void day.refresh(); }} />}
      {who && <PersonDrawer kind={who[0]} id={who[1]} onClose={() => setWho(null)} onMessage={who[0] === "driver" ? () => { setMsg(who[1]); setWho(null); } : undefined} />}
    </>
  );
}

/** One sentence, then the day in three figures at most: arrived, on the road, and what is left (or what did not run). */
function Lead({ s }: { s: Tally }) {
  const { tx, lang } = useT();
  const { refs } = useTransport();
  const site = refs.sites.length > 0, open = s.open ?? 0, count = site ? tripsN : linesN;   // a work site has trips, not lines
  const seg: [string, number, string][] = [["bg-accent-solid", s.done, tx("arrived", "وصلت")], ["bg-[rgb(var(--accent-solid)/.42)]", s.running, tx("on the road", "في الطريق")], s.missed ? ["bg-bad-solid", s.missed, tx("did not run", "لم تتم")] : ["bg-line-strong", s.upcoming, tx("to come", "لم يحن موعدها")]];
  const total = Math.max(1, s.done + s.running + s.missed + s.upcoming);
  // a day made from a sheet that nobody has been given yet: nothing arrived, runs or is due, so one sentence says it all
  if (open && !s.covered && !s.uncovered && !s.done && !s.running && !s.missed) return (
    <p className="t-lead mb-8">{tx(`${tripsN(open, "en")}, `, `${tripsN(open, lang)}، `)}<span className="text-muted">{tx("not given to drivers yet.", "لم تُوزّع على السائقين بعد.")}</span></p>
  );
  return (
    <div className="mb-8">
      <p className="t-lead">
        {tx(`${count(s.covered, "en")} covered`, `${count(s.covered, lang)} ${site ? agree(s.covered, "مغطاة", "مغطاتان", "مغطاة", "مغطاة") : agree(s.covered, "مغطى", "مغطيان", "مغطاة", "مغطى")}`)}{s.uncovered ? <>{lang === "ar" ? "، " : ", "}<span className="text-bad">{lang === "ar" ? `و${count(s.uncovered, lang)} ${site ? agree(s.uncovered, "تحتاجك", "تحتاجانك", "تحتاجك", "تحتاجك") : agree(s.uncovered, "يحتاجك", "يحتاجانك", "تحتاجك", "يحتاجك")}` : `${num(s.uncovered, "en")} need${s.uncovered === 1 ? "s" : ""} you`}</span></> : open ? tx(`, ${tripsN(open, "en")} still being planned.`, `، و${tripsN(open, lang)} لم تُوزّع بعد.`) : tx(". Nothing is open.", "، ولا شيء معلّق.")}
      </p>
      <div className="mt-4 flex h-[5px] w-full gap-[2px] overflow-hidden rounded-full bg-hover" aria-hidden>
        {seg.map((x, i) => (i < 2 || s.missed > 0) && x[1] > 0 && <span key={i} className={cx("h-full transition-[width] duration-700", x[0])} style={{ width: `${(x[1] / total) * 100}%` }} />)}
      </div>
      <p className="mt-3 flex flex-wrap gap-x-7 gap-y-1 text-[14px]">
        {seg.map((x, i) => <span key={i} className="inline-flex items-center gap-2"><span className={cx("h-2 w-2 rounded-full", x[0])} /><span className={cx("font-medium tnum", i === 2 && s.missed ? "text-bad" : "text-fg")}>{num(x[1], lang)}</span><span className="text-muted">{x[2]}</span></span>)}
      </p>
    </div>
  );
}

function Actions({ list, day, fixed, onCover, onPick, onMessage }: { list: Attention[]; day: LiveDay; fixed: string[]; onCover: (r: Row, why: string) => void; onPick: (id: string) => void; onMessage: (did: string) => void }) {
  const { tx, lang } = useT();
  const { refs, me } = useTransport();
  const toast = useToast();
  const [more, setMore] = useState(false);
  // the same driver's later trip on the same line is part of the same problem: said once, on the first
  const twin = (a: Attention) => list.find((b) => { const x = day.byId.get(a.id), y = day.byId.get(b.id); return b !== a && b.red && x && y && !!x.line_id && x.line_id === y.line_id && x.driver_id === y.driver_id && !!x.driver_id && b.in_min < a.in_min; });
  const red = list.filter((a) => a.red && !twin(a)), later = (a: Attention) => list.find((b) => b.red && twin(b) === a), soft = list.filter((a) => !a.red);
  const shown = more ? soft : soft.slice(0, 4);
  const first = red[0]?.id;                                  // one main action on the page: the most urgent line
  const item = (a: Attention) => {
    const r = day.byId.get(a.id);
    if (!r) return null;
    const more = a.red ? later(a) : undefined, also = more && day.byId.get(more.id);
    const d = refs.driver.get(r.driver_id ?? ""), tel = telHref(d?.phone), text = attentionText(a, r, refs, day.byId, tx, lang);
    return (
      <li key={a.id + a.kind} className={cx("tr-todo", a.red && "is-red")}>
        <span className="min-w-0 flex-1">
          <span className="flex items-baseline gap-2"><bdi className="truncate text-[15px] font-medium text-fg">{refs.nameOf(r)}</bdi><span className="shrink-0 text-[13px] text-muted tnum">{clock(r.depart_min, lang)}{["late", "lost", "not_moving", "breakdown", "not_started"].includes(a.kind) ? "" : `${lang === "ar" ? "، " : ", "}${untilText(a.in_min, tx, lang)}`}</span></span>
          <span className={cx("mt-1 block text-[13.5px]", a.red ? "text-bad" : a.kind === "lost" ? "text-muted" : "text-warn")}>{text}{also ? <span className="text-muted">{lang === "ar" ? "، " : ", "}{tx(`and the ${also.direction === "out" ? "return" : "morning trip"} at ${clock(also.depart_min, "en")}`, `ومعها ${also.direction === "out" ? "العودة" : "الذهاب"} ${clock(also.depart_min, lang)}`)}</span> : null}</span>
        </span>
        <span className="flex shrink-0 items-center gap-1.5">
          {tel && ["not_started", "unconfirmed", "not_moving", "lost", "will_miss", "problem", "breakdown", "late"].includes(a.kind) && <a className="btn btn-icon" href={tel} aria-label={tx("Call", "اتصال")} title={d?.name}><Ic n="phone" size={16} /></a>}
          {a.kind === "unconfirmed" && me.can_edit && <button className="btn btn-quiet btn-sm" onClick={() => onMessage(r.driver_id!)}>{tx("Remind", "ذكّره")}</button>}
          {a.kind === "unpublished" && <Link className="btn btn-quiet btn-sm" href={`/transport/plan?day=${day.live?.day}`}>{tx("Publish", "انشر")}</Link>}
          {["late", "lost", "not_moving"].includes(a.kind) && <button className="btn btn-quiet btn-sm" onClick={() => onPick(a.id)}>{tx("On the map", "على الخريطة")}</button>}
          {a.kind === "problem" && me.can_edit && <button className="btn btn-quiet btn-sm" onClick={async () => { try { await act(`/plan/${day.live?.day}/rows/${a.id}/problem-done`); void day.refresh(); } catch (e) { toast.error((e as Error).message); } }}>{tx("It is solved", "حُلّت")}</button>}
          {a.red && me.can_edit && <button className={cx("btn btn-sm", a.id === first ? "btn-primary" : "btn-line")} onClick={() => onCover(r, text)}>{tx("Cover it", "غطِّ الخط")}</button>}
        </span>
      </li>
    );
  };
  return (
    <>
      {fixed.map((id) => { const r = day.byId.get(id); return r && !list.some((a) => a.id === id && a.red) ? <div key={id} className="tr-fixed"><Ic n="check" size={17} /><span className="min-w-0 flex-1 truncate"><span className="font-medium">{refs.nameOf(r)}</span> {tx("is covered", "تمت تغطيته")}{r.driver_id && r.status === "planned" ? `: ${refs.driver.get(r.driver_id)?.name}` : ""}</span></div> : null; })}
      {!list.length ? (
        <div className="border-y border-line py-8"><p className="flex items-center gap-2 text-[15px] font-medium text-fg"><Ic n="check" size={18} className="text-accent" />{tx("Nothing needs you now", "لا شيء يحتاجك الآن")}</p><p className="mt-1 text-muted">{tx("A line that loses its driver, starts late or runs late appears here at once.", refs.sites.length ? "أي رحلة تفقد سائقها أو تتأخر ستظهر هنا فورًا." : "أي خط يفقد سائقه أو يتأخر سيظهر هنا فورًا.")}</p></div>
      ) : <>
        {red.length > 0 && <ul>{red.map(item)}</ul>}
        {soft.length > 0 && <>
          <h2 className={cx("t-sec", red.length ? "mb-2 mt-9" : "mb-2")}>{tx("Keep an eye on", "للمتابعة")} <span className="ms-1 font-normal text-muted tnum">{num(soft.length, lang)}</span></h2>
          <ul>{shown.map(item)}</ul>
          {soft.length > 4 && <button className="link mt-3.5 text-[13.5px]" onClick={() => setMore(!more)}>{more ? tx("Show less", "اعرض أقل") : tx(`Show all ${soft.length}`, `اعرض الكل (${num(soft.length, lang)})`)}</button>}
        </>}
      </>}
    </>
  );
}

/** Every trip of the day, with what it is doing now. */
function Board({ day, onCover, onMessage, onWho }: { day: LiveDay; onCover: (r: Row, why: string) => void; onMessage: (d: string) => void; onWho: (k: "driver" | "vehicle", id: string) => void }) {
  const { tx, lang } = useT();
  const { refs, me } = useTransport();
  const { live, rows } = day;
  const [f, setF] = useState<State>("all");
  const [q, setQ] = useState("");
  const [client, setClient] = useState("");
  const [site, setSite] = useState("");
  const [n, setN] = useState(40);
  const st = useMemo(() => live?.states ?? {}, [live]);
  const label: Record<State, string> = { all: tx("All", "الكل"), need: tx("Uncovered", "بلا تغطية"), running: tx("On the road", "في الطريق"), late: tx("Late", "متأخرة"), upcoming: tx("Not started", "لم تبدأ"), done: tx("Arrived", "وصلت"), missed: tx("Did not run", "لم تتم") };
  const base = useMemo(() => { const s = fold(q); return rows.filter((r) => (!client || r.client_id === client) && (!site || r.site_id === site) && (!s || match(fold(`${refs.nameOf(r)} ${refs.driver.get(r.driver_id ?? "")?.name ?? ""} ${refs.bus.get(r.vehicle_id ?? "")?.no ?? ""} ${refs.forOf(r)}`), s) > 0)); }, [rows, client, site, q, refs]);
  const count = useMemo(() => Object.fromEntries((["all", ...STATES] as State[]).map((k) => [k, base.filter((r) => inState(r, st[r.id], k)).length])), [base, st]);
  // what is happening now first, then what comes, then what is over
  const list = useMemo(() => {
    const rank = (r: Row) => { const s = st[r.id]; return !s ? 5 : s.red ? 0 : s.s === "running" ? 1 : s.s === "upcoming" ? 2 : 3; };
    return base.filter((r) => inState(r, st[r.id], f)).sort((a, b) => rank(a) - rank(b) || (rank(a) === 3 ? b.depart_min - a.depart_min : a.depart_min - b.depart_min));
  }, [base, st, f]);
  return (
    <section>
      <div className="tr-bar">
        <SearchBox value={q} onChange={setQ} placeholder={refs.sites.length ? tx("Zone, driver or bus", `منطقة أو سائق أو ${fleet(refs).bus}`) : tx("Line, driver, bus or client", "خط أو سائق أو حافلة أو عميل")} className="w-full sm:w-[300px]" />
        <Filters n={Number(f !== "all") + Number(!!client) + Number(!!site)} onClear={() => { setF("all"); setClient(""); setSite(""); }}>
          <Pick label={tx("State", "الحالة")} value={f === "all" ? "" : f} onChange={(v) => { setF((v || "all") as State); setN(40); }} all={tx("Every state", "كل الحالات")} options={STATES.filter((k) => k !== "all" && (count[k] || f === k)).map((k) => ({ id: k, label: `${label[k]} (${num(count[k], lang)})` }))} />
          <Pick label={tx("Client", "العميل")} value={client} onChange={setClient} all={tx("All clients", "كل العملاء")} options={refs.clients.map((c) => ({ id: c.id, label: c.name }))} />
          {refs.sites.length > 1 && <Pick label={tx("Work site", "موقع العمل")} value={site} onChange={setSite} all={tx("All sites", "كل المواقع")} options={refs.sites.map((s) => ({ id: s.id, label: s.name }))} />}
        </Filters>
        {live?.published_at && live.sum.to_confirm > 0 && <p className="ms-auto text-[13.5px] text-muted">{tx(`${num(live.sum.confirmed, "en")} of ${num(live.sum.to_confirm, "en")} coming trips confirmed`, `أُكدت ${num(live.sum.confirmed, lang)} من ${num(live.sum.to_confirm, lang)} رحلة قادمة`)}</p>}
      </div>
      <div className="tbl-wrap"><table className="tbl">
        <thead><tr><th>{tx("Departure", "التحرك")}</th><th>{refs.sites.length ? tx("Zone", "المنطقة") : tx("Line", "الخط")}</th><th>{tx("Driver", "السائق")}</th><th>{tx("Bus", fleet(refs).the)}</th><th>{tx("Stops", "المحطات")}</th><th>{tx("Now", "الآن")}</th><th /></tr></thead>
        <tbody>
          {!live || day.loading ? <SkRows rows={9} cols={[70, 190, 150, 44, 120, 120, 20]} /> : list.slice(0, n).map((r) => {
            const s = st[r.id], say = stateText(r, s, refs, live.minute, tx, lang), run = s?.s === "running";
            return (
              <tr key={r.id} className={cx(s?.red && "row-bad")}>
                <td className="whitespace-nowrap"><span className="flex items-center gap-1.5 font-medium tnum text-fg"><DirMark d={r.direction} />{clock(r.depart_min, lang)}</span></td>
                <td className="min-w-[190px]"><Link href={`/transport/trips/${r.id}`} className="block hover:underline"><LineName name={refs.nameOf(r)} client={refs.forOf(r)} /></Link></td>
                <td className="min-w-[150px]">{r.driver_id ? <button className="tr-cell -mx-1.5 px-1.5" onClick={() => onWho("driver", r.driver_id!)}><bdi className="truncate text-fg">{refs.driver.get(r.driver_id)?.name}</bdi></button> : <span className={s?.open ? "text-muted" : "text-bad"}>{tx("No driver", "بلا سائق")}</span>}</td>
                <td>{r.vehicle_id ? <button onClick={() => onWho("vehicle", r.vehicle_id!)}><Plate n={refs.bus.get(r.vehicle_id)?.no} /></button> : "–"}</td>
                <td className="min-w-[130px]">{s?.stops_n ? <span title={run && s.next ? `${s.next.name}${s.next.eta ? ` ${fmtTime(s.next.eta, lang)}` : ""}` : undefined}><StopLine total={s.stops_n} done={s.done_n ?? 0} live={run} width={118} /></span> : <span className="text-faint">–</span>}</td>
                <td className="whitespace-nowrap"><span className="flex items-center gap-2"><Dot tone={say.tone} live={run && !s?.lost} hollow={say.tone === "none"} /><span className={cx(say.tone === "bad" ? "text-bad" : say.tone === "warn" ? "text-warn" : "text-fg")}>{say.text}</span></span>{say.sub && <span className="sub ms-[15px]">{say.sub}</span>}</td>
                <td className="!pe-0 text-end"><span className="row-act"><Menu label={tx("Actions", "إجراءات")} width={220} items={[
                  { label: tx("Trip details", "تفاصيل الرحلة"), icon: "trips", href: `/transport/trips/${r.id}` },
                  run && { label: tx("Show on the map", "على الخريطة"), icon: "locate", href: `/transport/map?trip=${r.id}` },
                  !!r.driver_id && { label: tx("Message the driver", "رسالة إلى السائق"), icon: "mail", onClick: () => onMessage(r.driver_id!) },
                  me.can_edit && (s?.s === "upcoming" || run) && { label: s?.red ? tx("Cover the line", "تغطية الخط") : tx("Replace the driver", "استبدال السائق"), icon: "refresh", onClick: () => onCover(r, s?.red ? say.text : tx("Replace the driver", "استبدال السائق")) },
                ]} /></span></td>
              </tr>
            );
          })}
        </tbody>
      </table></div>
      {live && !list.length && <p className="py-8 text-muted">{tx("No trip here.", "لا توجد رحلات هنا.")}</p>}
      {list.length > n && <button className="btn btn-line mt-4" onClick={() => setN((x) => x + 80)}>{tx(`Show more (${tripsN(list.length - n, "en")})`, `اعرض المزيد (${tripsN(list.length - n, lang)})`)}</button>}
    </section>
  );
}
