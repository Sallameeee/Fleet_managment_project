"use client";

// "Is everything covered, and what needs me?" One sentence, the list of things
// to do with the fix beside each one, the buses moving, and the day's lines.

import Link from "next/link";
import { useCallback, useMemo, useState } from "react";
import { Bus as Plate, Dot, Empty, ErrorNote, FilterSelect, Ic, Menu, PageHeader, SearchBox, Sk, SkRows, StopLine, cx, num, telHref } from "@/components/ui";
import { useT } from "@/lib/i18n";
import { fmtTime } from "@/lib/time";
import { useToast } from "@/lib/toast";
import { act, clock, dayName, fold, match, type Attention, type LiveState, type Row, type Tally } from "@/lib/transport";
import { CoverSheet, useRoad } from "@/components/transport/cover";
import { BusCard, attentionText, stateText, useBuses, useLiveDay, type LiveDay } from "@/components/transport/live";
import FleetMap, { type Fit } from "@/components/transport/map";
import { PersonDrawer } from "@/components/transport/person";
import { DriverMessage } from "@/components/transport/plan-tools";
import { useTransport } from "@/components/transport/store";
import { DirMark, LineName, linesN, tripsN, untilText } from "@/components/transport/words";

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

  return (
    <>
      <PageHeader title={tx("Today", "اليوم")} meta={live ? <>{dayName(live.day, lang)}<span className="mx-2 text-line-strong">|</span><span className="tnum">{fmtTime(live.now, lang)}</span></> : <Sk w={180} />}
        actions={<Link className="btn btn-line" href={`/transport/plan?day=${live?.day ?? ""}`}>{tx("Today's plan", "خطة اليوم")}</Link>} />
      {day.error && <ErrorNote onRetry={() => void day.refresh()}>{day.error}</ErrorNote>}

      {nothing ? <Empty title={tx("No lines run today", "لا توجد خطوط اليوم")} action={<Link className="btn btn-primary" href="/transport/plan">{tx("Tomorrow's plan", "خطة الغد")}</Link>}>{tx("When a plan is published, the day appears here by itself.", "عند نشر خطة، يظهر اليوم هنا تلقائيًا.")}</Empty> : <>
        {s ? <Lead s={s} published={!!live?.published_at} /> : <div className="mb-6 space-y-3"><Sk w={420} h={22} /><Sk w="100%" h={8} /></div>}

        <div className="grid gap-x-7 gap-y-6 xl:grid-cols-[minmax(0,1fr)_minmax(0,1.2fr)]">
          <section aria-label={tx("Needs action", "يحتاج إلى إجراء")} className="min-w-0">
            {!live ? <div className="space-y-5 pt-2">{[1, 2, 3, 4].map((i) => <div key={i} className="space-y-2"><Sk w="55%" h={14} /><Sk w="80%" /></div>)}</div>
              : <Actions list={live.attention} day={day} fixed={fixed} onCover={openCover} onPick={(id) => setPick(id)} onMessage={setMsg} />}
          </section>
          <section aria-label={tx("Live map", "الخريطة المباشرة")} className="relative h-[430px] min-w-0 overflow-hidden rounded-[8px] border border-line xl:h-[520px]">
            <FleetMap buses={buses} fit={bounds.fit} onPick={(id) => setPick(id)} lines={road && picked ? [{ id: "r", coords: road.coords, tone: "main", width: 4 }] : []}
              stops={road && picked ? road.stops.map((x, i) => ({ id: x.id, lat: x.lat, lng: x.lng, label: x.name, tone: i < (ps?.done_n ?? 0) ? "done" : "main" })) : []} />
            {picked && ps && <div className="absolute bottom-3 start-3 z-10 max-w-[calc(100%-24px)]"><BusCard r={picked} s={ps} minute={live!.minute} onClose={() => setPick(null)} onCover={() => openCover(picked, tx("Replace the driver", "استبدال السائق"))} /></div>}
            <Link href="/transport/map" className="map-card absolute start-3 top-3 z-10 flex items-center gap-1.5 px-2.5 py-1.5 text-[12.5px] text-body hover:text-fg"><Ic n="map" size={15} />{tx("Full map", "الخريطة كاملة")}</Link>
          </section>
        </div>

        <Board day={day} onCover={openCover} onPick={(id) => { setPick(id); window.scrollTo({ top: 120, behavior: "smooth" }); }} onMessage={setMsg} onWho={(k, id) => setWho([k, id])} />
      </>}

      {cover && <CoverSheet row={cover.row} why={cover.why} onClose={() => setCover(null)} onDone={() => { const id = cover.row.id; setFixed((x) => [...x, id]); setTimeout(() => setFixed((x) => x.filter((y) => y !== id)), 9000); void day.refresh(); }} />}
      {msg && live && <DriverMessage day={live.day} did={msg} kind="reminder" plan={day.plan} onClose={() => { setMsg(null); void day.refresh(); }} />}
      {who && <PersonDrawer kind={who[0]} id={who[1]} onClose={() => setWho(null)} onMessage={who[0] === "driver" ? () => { setMsg(who[1]); setWho(null); } : undefined} />}
    </>
  );
}

/** One sentence and the day as one bar. */
function Lead({ s, published }: { s: Tally; published: boolean }) {
  const { tx, lang } = useT();
  const seg: [string, number, string, string][] = [
    ["bg-accent-solid", s.done, tx("arrived", "وصلت"), "text-accent"], ["bg-[rgb(var(--accent-solid)/.45)]", Math.max(0, s.running - 0), tx("on the road", "في الطريق"), "text-body"], ["bg-bad-solid", s.missed, tx("did not run", "لم تتم"), "text-bad"], ["bg-hover", s.upcoming, tx("to come", "لم يحن موعدها"), "text-muted"],
  ];
  const total = Math.max(1, s.done + s.running + s.missed + s.upcoming);
  return (
    <div className="mb-7">
      <p className="t-lead">
        {tx(`${linesN(s.covered, "en")} covered`, `${linesN(s.covered, lang)} ${s.covered === 1 ? "مغطى" : s.covered === 2 ? "مغطيان" : "مغطاة"}`)}{s.uncovered ? <>{lang === "ar" ? "، " : ", "}<span className="text-bad">{lang === "ar" ? `و${linesN(s.uncovered, lang)} ${s.uncovered === 1 ? "يحتاجك" : s.uncovered === 2 ? "يحتاجانك" : "تحتاجك"}` : `${num(s.uncovered, "en")} need${s.uncovered === 1 ? "s" : ""} you`}</span></> : tx(". Nothing is open.", "، ولا شيء معلّق.")}
      </p>
      <div className="mt-3.5 flex h-[9px] w-full gap-[2px] overflow-hidden rounded-full" role="img" aria-label={seg.map((x) => `${x[1]} ${x[2]}`).join(", ")}>
        {seg.map((x, i) => x[1] > 0 && <span key={i} className={cx("h-full transition-[width] duration-700", x[0])} style={{ width: `${(x[1] / total) * 100}%` }} />)}
      </div>
      <p className="mt-2.5 flex flex-wrap gap-x-5 gap-y-1 text-[13.5px]">
        {seg.map((x, i) => (x[1] > 0 || i < 2) && <span key={i} className="inline-flex items-center gap-1.5"><span className={cx("h-[9px] w-[9px] rounded-[2px]", x[0])} /><span className="font-medium tnum text-fg">{num(x[1], lang)}</span><span className="text-muted">{x[2]}</span></span>)}
        {s.late > 0 && <span className="inline-flex items-center gap-1.5"><Dot tone="warn" /><span className="font-medium tnum text-warn">{num(s.late, lang)}</span><span className="text-muted">{tx("late", "متأخرة")}</span></span>}
        {published && s.to_confirm > 0 && <span className="inline-flex items-center gap-1.5 text-muted"><Ic n="check" size={14} />{tx(`${num(s.confirmed, "en")} of ${num(s.to_confirm + s.confirmed, "en")} trips confirmed`, `أُكدت ${num(s.confirmed, lang)} من ${num(s.to_confirm + s.confirmed, lang)} رحلة`)}</span>}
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
  const twin = (a: Attention) => list.find((b) => { const x = day.byId.get(a.id), y = day.byId.get(b.id); return b !== a && b.red && x && y && x.line_id === y.line_id && x.driver_id === y.driver_id && !!x.driver_id && b.in_min < a.in_min; });
  const red = list.filter((a) => a.red && !twin(a)), later = (a: Attention) => list.find((b) => b.red && twin(b) === a), soft = list.filter((a) => !a.red);
  const shown = more ? soft : soft.slice(0, Math.max(3, 7 - red.length));
  const item = (a: Attention) => {
    const r = day.byId.get(a.id);
    if (!r) return null;
    const more = a.red ? later(a) : undefined, also = more && day.byId.get(more.id);
    const d = refs.driver.get(r.driver_id ?? ""), tel = telHref(d?.phone), text = attentionText(a, r, refs, day.byId, tx, lang);
    return (
      <li key={a.id + a.kind} className={cx("tr-todo", a.red && "is-red")}>
        <span className="min-w-0 flex-1">
          <span className="flex items-baseline gap-2"><span className="truncate text-[14.5px] font-medium text-fg">{r.name ?? refs.line.get(r.line_id ?? "")?.name}</span><span className="shrink-0 text-[13px] text-muted tnum">{clock(r.depart_min, lang)}{["late", "lost", "not_moving", "breakdown", "not_started"].includes(a.kind) ? "" : `${lang === "ar" ? "، " : ", "}${untilText(a.in_min, tx, lang)}`}</span></span>
          <span className={cx("mt-0.5 block text-[13.5px]", a.red ? "text-bad" : "text-warn")}>{text}{also ? <span className="text-muted">{lang === "ar" ? "، " : ", "}{tx(`and the ${also.direction === "out" ? "return" : "morning trip"} at ${clock(also.depart_min, "en")}`, `ومعها ${also.direction === "out" ? "العودة" : "الذهاب"} ${clock(also.depart_min, lang)}`)}</span> : null}</span>
        </span>
        <span className="flex shrink-0 items-center gap-1.5">
          {tel && ["not_started", "unconfirmed", "not_moving", "lost", "will_miss", "problem", "breakdown", "late"].includes(a.kind) && <a className="btn btn-icon" href={tel} aria-label={tx("Call", "اتصال")} title={d?.name}><Ic n="phone" size={16} /></a>}
          {a.kind === "unconfirmed" && me.can_edit && <button className="btn btn-line btn-sm" onClick={() => onMessage(r.driver_id!)}>{tx("Remind", "ذكّره")}</button>}
          {a.kind === "unpublished" && <Link className="btn btn-line btn-sm" href={`/transport/plan?day=${day.live?.day}`}>{tx("Publish", "انشر")}</Link>}
          {["late", "lost", "not_moving"].includes(a.kind) && <button className="btn btn-line btn-sm" onClick={() => onPick(a.id)}>{tx("On the map", "على الخريطة")}</button>}
          {a.kind === "problem" && me.can_edit && <button className="btn btn-quiet btn-sm" onClick={async () => { try { await act(`/plan/${day.live?.day}/rows/${a.id}/problem-done`); void day.refresh(); } catch (e) { toast.error((e as Error).message); } }}>{tx("It is solved", "حُلّت")}</button>}
          {a.red && me.can_edit && <button className="btn btn-primary btn-sm" onClick={() => onCover(r, text)}>{tx("Cover it", "غطِّ الخط")}</button>}
        </span>
      </li>
    );
  };
  return (
    <>
      {fixed.map((id) => { const r = day.byId.get(id); return r && !list.some((a) => a.id === id && a.red) ? <div key={id} className="tr-fixed"><Ic n="check" size={17} /><span className="min-w-0 flex-1 truncate"><span className="font-medium">{r.name ?? refs.line.get(r.line_id ?? "")?.name}</span> {tx("is covered", "تمت تغطيته")}{r.driver_id && r.status === "planned" ? `: ${refs.driver.get(r.driver_id)?.name}` : ""}</span></div> : null; })}
      {!list.length ? (
        <div className="border-y border-line py-8"><p className="flex items-center gap-2 text-[15px] font-medium text-fg"><Ic n="check" size={18} className="text-accent" />{tx("Nothing needs you now", "لا شيء يحتاجك الآن")}</p><p className="mt-1 text-muted">{tx("A line that loses its driver, starts late or runs late appears here at once.", "أي خط يفقد سائقه أو يتأخر سيظهر هنا فورًا.")}</p></div>
      ) : <>
        {red.length > 0 && <ul>{red.map(item)}</ul>}
        {soft.length > 0 && <>
          <h2 className={cx("t-sec", red.length ? "mb-1 mt-6" : "mb-1")}>{tx("Keep an eye on", "للمتابعة")} <span className="ms-1 font-normal text-muted tnum">{num(soft.length, lang)}</span></h2>
          <ul>{shown.map(item)}</ul>
          {soft.length > shown.length && <button className="link mt-2 text-[13px]" onClick={() => setMore(true)}>{tx(`Show ${soft.length - shown.length} more`, `اعرض ${num(soft.length - shown.length, lang)} غيرها`)}</button>}
        </>}
      </>}
    </>
  );
}

/** Every line of the day, with what it is doing now. */
function Board({ day, onCover, onPick, onMessage, onWho }: { day: LiveDay; onCover: (r: Row, why: string) => void; onPick: (id: string) => void; onMessage: (d: string) => void; onWho: (k: "driver" | "vehicle", id: string) => void }) {
  const { tx, lang } = useT();
  const { refs, me } = useTransport();
  const { live, rows } = day;
  const [f, setF] = useState<State>("all");
  const [q, setQ] = useState("");
  const [client, setClient] = useState("");
  const [n, setN] = useState(40);
  const st = useMemo(() => live?.states ?? {}, [live]);
  const label: Record<State, string> = { all: tx("All", "الكل"), need: tx("Uncovered", "بلا تغطية"), running: tx("On the road", "في الطريق"), late: tx("Late", "متأخرة"), upcoming: tx("Not started", "لم تبدأ"), done: tx("Arrived", "وصلت"), missed: tx("Did not run", "لم تتم") };
  const base = useMemo(() => { const s = fold(q); return rows.filter((r) => (!client || r.client_id === client) && (!s || match(fold(`${r.name ?? refs.line.get(r.line_id ?? "")?.name} ${refs.driver.get(r.driver_id ?? "")?.name ?? ""} ${refs.bus.get(r.vehicle_id ?? "")?.no ?? ""} ${refs.client.get(r.client_id ?? "")?.name ?? ""}`), s) > 0)); }, [rows, client, q, refs]);
  const count = useMemo(() => Object.fromEntries((["all", ...STATES] as State[]).map((k) => [k, base.filter((r) => inState(r, st[r.id], k)).length])), [base, st]);
  // what is happening now first, then what comes, then what is over
  const list = useMemo(() => {
    const rank = (r: Row) => { const s = st[r.id]; return !s ? 5 : s.red ? 0 : s.s === "running" ? 1 : s.s === "upcoming" ? 2 : 3; };
    return base.filter((r) => inState(r, st[r.id], f)).sort((a, b) => rank(a) - rank(b) || (rank(a) === 3 ? b.depart_min - a.depart_min : a.depart_min - b.depart_min));
  }, [base, st, f]);
  return (
    <section className="mt-10">
      <div className="tabs mb-3" role="tablist">{(["all", ...STATES] as State[]).filter((k) => k === "all" || count[k]).map((k) => <button key={k} role="tab" aria-selected={f === k} onClick={() => { setF(k); setN(40); }}>{label[k]}<span className="n">{num(count[k], lang)}</span></button>)}</div>
      <div className="mb-2 flex flex-wrap gap-2"><SearchBox value={q} onChange={setQ} placeholder={tx("Line, driver, bus or client", "خط أو سائق أو حافلة أو عميل")} className="w-full sm:w-[280px]" /><FilterSelect value={client} onChange={(v) => setClient(v ?? "")} all={tx("All clients", "كل العملاء")} options={refs.clients.map((c) => ({ id: c.id, label: c.name }))} /></div>
      <div className="tbl-wrap"><table className="tbl">
        <thead><tr><th>{tx("Departure", "التحرك")}</th><th>{tx("Line", "الخط")}</th><th>{tx("Driver", "السائق")}</th><th>{tx("Bus", "الحافلة")}</th><th>{tx("Progress", "التقدم")}</th><th>{tx("Now", "الآن")}</th><th /></tr></thead>
        <tbody>
          {!live || day.loading ? <SkRows rows={9} cols={[70, 190, 150, 44, 120, 120, 20]} /> : list.slice(0, n).map((r) => {
            const s = st[r.id], say = stateText(r, s, refs, live.minute, tx, lang), run = s?.s === "running";
            return (
              <tr key={r.id} className={cx(s?.red && "row-bad")}>
                <td className="whitespace-nowrap"><span className="flex items-center gap-1.5 font-medium tnum text-fg"><DirMark d={r.direction} />{clock(r.depart_min, lang)}</span></td>
                <td className="min-w-[190px]"><Link href={`/transport/trips/${r.id}`} className="block hover:underline"><LineName name={r.name ?? refs.line.get(r.line_id ?? "")?.name} client={refs.client.get(r.client_id ?? "")?.name} /></Link></td>
                <td className="min-w-[150px]">{r.driver_id ? <button className="tr-cell -mx-1.5 px-1.5" onClick={() => onWho("driver", r.driver_id!)}><bdi className="truncate text-fg">{refs.driver.get(r.driver_id)?.name}</bdi></button> : <span className="text-bad">{tx("No driver", "بلا سائق")}</span>}</td>
                <td>{r.vehicle_id ? <button onClick={() => onWho("vehicle", r.vehicle_id!)}><Plate n={refs.bus.get(r.vehicle_id)?.no} /></button> : "–"}</td>
                <td className="min-w-[130px]">{s?.stops_n ? <StopLine total={s.stops_n} done={s.done_n ?? 0} live={run} width={118} /> : <span className="text-faint">–</span>}{run && s?.next && <span className="block max-w-[170px] truncate text-[12.5px] text-muted">{s.next.name}{s.next.eta ? `${lang === "ar" ? "، " : ", "}${fmtTime(s.next.eta, lang)}` : ""}</span>}</td>
                <td className="whitespace-nowrap"><span className="flex items-center gap-2"><Dot tone={say.tone} live={run && !s?.lost} hollow={say.tone === "none"} /><span className={cx(say.tone === "bad" ? "text-bad" : say.tone === "warn" ? "text-warn" : "text-fg")}>{say.text}</span></span>{say.sub && <span className="ms-[15px] block text-[12.5px] text-muted">{say.sub}</span>}</td>
                <td className="!pe-0 text-end"><span className="row-act"><Menu label={tx("Actions", "إجراءات")} width={220} items={[
                  { label: tx("Trip details", "تفاصيل الرحلة"), icon: "trips", href: `/transport/trips/${r.id}` },
                  run && { label: tx("Show on the map", "على الخريطة"), icon: "locate", onClick: () => onPick(r.id) },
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
