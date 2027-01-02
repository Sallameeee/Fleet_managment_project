"use client";

// The day's trips shared out among the drivers, as a proposal. The person asks
// for it, reads it driver by driver, and says yes. Only then does the day
// change, and it can be taken back. No driver is told anything from here.

import { useCallback, useEffect, useMemo, useRef, useState } from "react";
import { useRouter, useSearchParams } from "next/navigation";
import { Confirm, Dialog, Empty, ErrorNote, Ic, Menu, PageHeader, Sk, Stat, StatRow, Tabs, cx, num } from "@/components/ui";
import { useT } from "@/lib/i18n";
import { fmtDateTime } from "@/lib/time";
import { useToast } from "@/lib/toast";
import { act, alive, api, ApiError, dayName, workday, type Row } from "@/lib/transport";
import { AtWork } from "@/components/transport/at-work";
import { Days, Idle, LeftOut, OpenTrips, brokenOf, hiredText, hoursN, noHours, peopleOf, said, sitesText, type Full, type Head, type Moved } from "@/components/transport/dispatch";
import { Free } from "@/components/transport/free";
import { ByHand, Side, type Answer, type Ask, type At, type Fix } from "@/components/transport/fix";
import { PlaceHomes, homeless } from "@/components/transport/homes";
import { Fold, Making, Rolling, sofar } from "@/components/transport/making";
import { Messages, Send, stale, staleText, type Texts } from "@/components/transport/messages";
import { HoursGap, PersonDrawer, type Gap } from "@/components/transport/person";
import { useStations } from "@/components/transport/stations";
import { NamesOn, useGet, usePlan, useTransport } from "@/components/transport/store";
import { after, driversN, fleet, tripsN } from "@/components/transport/words";

const working = (s?: string) => s === "queued" || s === "running";
const on = (h?: Head | null) => !!h?.applied_at && !h.undone_at;

/** The names are the day's own: whoever works in a driver's place is called by both. */
export default function DispatchPage() {
  const { refs } = useTransport(), want = useSearchParams().get("day") ?? "";
  return <NamesOn day={/^\d{4}-\d{2}-\d{2}$/.test(want) ? want : workday(refs, 1)}><Dispatch /></NamesOn>;
}

function Dispatch() {
  const { tx, lang } = useT();
  const { refs, me, reload } = useTransport();
  const toast = useToast();
  const router = useRouter(), params = useSearchParams();
  const day = /^\d{4}-\d{2}-\d{2}$/.test(params.get("day") ?? "") ? params.get("day")! : workday(refs, 1), want = params.get("id");
  const plan = usePlan(day);
  const list = useGet<{ plans: Head[]; late?: { n: number; of: number } | null; hours?: Gap[] }>(`/dispatch/${day}`);
  const all = useMemo(() => (list.data?.plans ?? []).filter((p) => p.kind === "day" && p.plan_date === day), [list.data, day]);
  const head = all.find((p) => p.id === want) ?? all.find((p) => p.status !== "cancelled") ?? null;
  const [hot, setHot] = useState(false);
  const one = useGet<Full>(head ? `/dispatch/plans/${head.id}` : null, hot ? 2500 : 0);
  // once a proposal is in the day, the day itself is shown: corrections, and what others change, are in it
  const inDay = all.filter(on).sort((a, b) => b.applied_at!.localeCompare(a.applied_at!))[0] ?? null, running = !!head && head.id === inDay?.id;
  const steps = running ? (list.data?.plans ?? []).filter((c) => c.kind === "change" && on(c) && c.applied_at! > head!.applied_at!).sort((a, b) => a.applied_at!.localeCompare(b.applied_at!)) : [];
  const now = useGet<Full>(running ? `/dispatch/${day}/live` : null);
  const texts = useGet<Texts>(running ? `/dispatch/${day}/messages` : null), old = new Set(running ? texts.data?.drivers.filter(stale).map((d) => d.driver) : []), stations = useStations(day, true);
  const stood = running && now.data?.applied?.id === head.id && now.data.plan_date === day ? now.data : null;
  const kept = one.data?.id === head?.id ? one.data : null, x = running && kept && stood ? { ...kept, plan: stood.plan, summary: stood.summary, outside: stood.outside, left_out: stood.left_out, minute: stood.minute } : running && !now.error && steps.length ? null : kept, making = working(x?.status ?? head?.status), busOf = useCallback((d: string) => refs.own(d), [refs]);
  const early = useMemo(() => sofar(making ? x?.progress : null, busOf), [making, x?.progress, busOf]), p = x?.status === "done" ? x.plan ?? null : null;
  const [tab, setTab] = useState<"days" | "open" | "free">("days");
  const [open, setOpen] = useState<null | "apply" | "undo" | "new" | "hours" | "real" | "homes" | "texts" | At | { person: string }>(null);
  const [busy, setBusy] = useState(false), [saving, setSaving] = useState(false);          // saving: who works that day is being written
  const tabs = useRef<HTMLDivElement>(null);
  const [keep, setKeep] = useState<"given" | "locked">("given");
  const [chosen, setChosen] = useState<string[] | null>(null);                 // the sites of the next proposal, when a person changed them
  const sites = (chosen ?? refs.shared.map((s) => s.id)).filter((i) => refs.site.has(i));
  const again = useCallback(() => { void list.reload(); void one.reload(); void now.reload(); }, [list, one, now]);

  const status = x?.status ?? head?.status;
  useEffect(() => setHot(working(status)), [status]);
  useEffect(() => { if (head && x && head.status !== x.status) void list.reload(); }, [head, x, list]);
  // the day moved under the proposal: ask again whether it still fits
  const rev = plan.meta?.revision, last = useRef<number | undefined>(undefined);
  useEffect(() => { if (last.current !== undefined && rev !== undefined && last.current !== rev) { void one.reload(); void now.reload(); void texts.reload(); void stations.reload(); } last.current = rev; }, [rev, one, now, texts, stations]);

  const rowOf = useCallback((id: string) => plan.byId.get(id), [plan.byId]);
  const live = plan.rows.filter((r) => alive(r) && r.site_id && sites.includes(r.site_id)), given = live.filter((r) => r.driver_id).length, bare = refs.drivers.filter((d) => noHours(refs, d.id)), nowhere = homeless(refs);
  const past = day < workday(refs) || x?.usable?.code === "over";
  const pick = (id: string | null) => router.replace(`/transport/plan/drivers?day=${day}${id ? `&id=${id}` : ""}`, { scroll: false });

  const run = async (fn: () => Promise<unknown>, ok?: string, undo?: () => void, stay = false) => {
    setBusy(true);
    const see = async () => { await Promise.all([now.reload(), plan.reload()]); void texts.reload(); await Promise.all([list.reload(), one.reload()]); };
    try { await fn(); if (running) await see(); if (!stay) setOpen(null); if (ok) toast.success(ok, undo && { label: tx("Undo", "تراجع"), run: undo }); return true; }
    catch (e) { toast.error((e as Error).message); if ((e as ApiError).status === 409) setOpen(null); return false; }
    finally { if (!running) { const seen = see(); if (!stay) await seen; } setBusy(false); }
  };
  const make = () => run(async () => { const r = await api<{ id: string }>(`/dispatch/${day}/plan`, { method: "POST", body: { keep, sites: sites.length === refs.sites.length ? [] : sites } }); setTab("days"); await list.reload(); pick(r.id); });
  const undo = () => run(() => act(`/dispatch/plans/${head!.id}/undo`), tx("The trips are as they were before", "عادت الرحلات كما كانت"));
  const apply = () => run(() => act(`/dispatch/plans/${head!.id}/apply`), tx("The drivers are on their trips", "أُضيف السائقون إلى الرحلات"), () => void undo());

  // corrections: in the proposal while it is one, in the day once it is applied
  const asks: Ask[][] = running ? steps.map((c) => c.ask ?? []).filter((a) => a.length) : (x?.steps ?? []).map((c) => c.ask);
  const path = running ? `/dispatch/${day}` : `/dispatch/plans/${head?.id}`;
  const back = () => run(async () => { if (running) await act(`/dispatch/plans/${steps[steps.length - 1].id}/undo`); else one.put(await api<Full>(`${path}/back`, { method: "POST" })); void reload(); }, tx("Taken back", "تم التراجع"), undefined, true);
  const undoLast = useRef(back); undoLast.current = back;
  const say = (changes: Ask[], ok: string) => run(async () => {
    const r = await api<Full>(`${path}/changes`, { method: "POST", body: { changes } });
    if (running) await act(`/dispatch/plans/${r.id}/apply`); else one.put(r);
    void reload();
  }, ok, () => void undoLast.current(), true);
  const fix: Fix = { path, can: me.can_edit && !past && (running ? !!stood : !on(x) && x?.usable?.ok !== false), busy, say, look: (changes) => api<Answer>(`${path}/changes`, { method: "POST", body: { changes, look: true } }) };

  const date = dayName(day, lang), short = dayName(day, lang, { weekday: "long" });
  const title = tx("Proposed drivers", "التوزيع المقترح");
  const meta = <>{date}{(p || making) && x && <span>{lang === "ar" ? "، " : ", "}{on(x) ? tx(`applied by \u2068${x.applied_by_name ?? ""}\u2069, ${fmtDateTime(x.applied_at, "en")}`, `طبّقه ${x.applied_by_name ?? ""}، ${fmtDateTime(x.applied_at, lang)}`) : x.undone_at ? tx(`taken back, ${fmtDateTime(x.undone_at, "en")}`, `تم التراجع عنه، ${fmtDateTime(x.undone_at, lang)}`) : tx(`asked for by \u2068${x.created_by_name ?? ""}\u2069, ${fmtDateTime(x.created_at, "en")}`, `طلبه ${x.created_by_name ?? ""}، ${fmtDateTime(x.created_at, lang)}`)}</span>}</>;

  const fits = x?.usable?.ok !== false;
  const filled = !p || !x || !me.can_edit ? null
    : x?.gone ? null : running ? <button className="btn btn-primary" onClick={() => setOpen("texts")}>{tx("Confirm and send", "التأكيد والرسائل")}</button> : on(x) ? null
      : fits ? <button className="btn btn-primary" disabled={busy || !x.changes?.length} onClick={() => setOpen("apply")}>{tx("Apply it", "طبّق التوزيع")}</button>
        : !past ? <button className="btn btn-primary" disabled={busy} onClick={() => setOpen("new")}>{tx("Make a new one", "جهّز توزيعًا جديدًا")}</button> : null;
  const more = p && me.can_edit && !past && (fits || on(x)) && <Menu label={tx("More", "المزيد")} width={230} button={<>{tx("More", "المزيد")}<Ic n="chevron" size={14} /></>} items={[
    running && { label: tx("Open the plan", "افتح الخطة"), icon: "schedule", onClick: () => router.push(`/transport/plan?day=${day}`) },
    { label: tx("Make a new proposal", "جهّز توزيعًا جديدًا"), icon: "refresh", onClick: () => setOpen("new") },
    on(x) && { label: tx("Take it back", "تراجع عن التطبيق"), icon: "undo", onClick: () => setOpen("undo") },
  ]} />;
  const s = x?.summary, waiting = (list.loading && !list.data) || (!!head && !x && !one.error) || plan.loading;   // nothing to say yes to until it is on the screen

  const late = list.data?.late, gaps = list.data?.hours ?? [];
  const choice = <>
    {late && late.n > 0 && <p className="note note-warn mt-4 items-center"><Ic n="clock" size={17} /><span>{late.n === late.of ? tx("This day is almost over: the time of every trip has passed, so a plan would be empty.", "هذا اليوم شبه منتهٍ: فات موعد كل رحلاته، لذلك سيكون التوزيع فارغًا.") : tx(`This day has begun. ${tripsN(late.n, "en")} of ${num(late.of, "en")} have passed and are left out.`, `بدأ هذا اليوم بالفعل. فات موعد ${tripsN(late.n, lang)} من ${num(late.of, lang)}، ولن تدخل التوزيع.`)}</span></p>}
    <AtWork day={day} can={me.can_edit} onSaving={setSaving} />
    {refs.sites.length > 1 && <fieldset className="mt-4 text-[14px]">
      <legend className="mb-2 text-muted">{tx("Sites", "المواقع")}</legend>
      <div className="flex flex-wrap gap-x-6 gap-y-2.5">{refs.sites.map((s) => { const at = sites.includes(s.id); return (
        <label key={s.id} className="flex cursor-pointer items-center gap-2.5 text-body"><input type="checkbox" checked={at} disabled={at && sites.length === 1} onChange={() => setChosen(at ? sites.filter((i) => i !== s.id) : [...sites, s.id])} />{s.name}</label>); })}</div>
    </fieldset>}
    {given > 0 && <fieldset className="mt-4 space-y-2.5 text-[14px]">
      <legend className="mb-2 text-muted">{tx(`Trips that already have a driver: ${num(given, "en")}`, `رحلات لها سائق بالفعل: ${num(given, lang)}`)}</legend>
      {([["given", tx("Leave them as they are", "اتركها كما هي")], ["locked", tx("Share them out again, except the locked ones", "أعد توزيعها، ما عدا المثبتة")]] as const).map(([v, l]) => (
        <label key={v} className="flex cursor-pointer items-center gap-2.5 text-body"><input type="radio" name="keep" checked={keep === v} onChange={() => setKeep(v)} />{l}</label>))}
    </fieldset>}
  </>;
  // while it is being made: what the engine has said last, and who works that day
  const g = making ? x?.progress : null, lastG = useRef(g), seenLive = useRef(false), [settling, setSettling] = useState(false);
  if (g) lastG.current = g;
  if (making) seenLive.current = true;
  useEffect(() => {                                           // the last step stays on the screen for a moment before the result takes its place
    if (making || !seenLive.current) return;
    if (status !== "done") { seenLive.current = false; return; }
    setSettling(true);
    const h = setTimeout(() => setSettling(false), 2600);
    return () => clearTimeout(h);
  }, [making, status]);
  const onDuty = useMemo(() => refs.drivers.filter((d) => d.status === "active" && d.work_start_min != null && d.work_end_min != null && !refs.driverOff(d.id, day)).sort((a, b) => (a.work_start_min! - b.work_start_min!) || a.name.localeCompare(b.name, "ar")).map((d) => d.id), [refs, day]);
  const busyNow = new Set(early.duties.map((d) => d.driver)).size;
  // what the person has to do something about, worst first
  const clash = (p?.warnings ?? []).filter((w) => w.code === "locks_conflict" && w.driver), left = x?.left_out?.length ?? 0;
  const broken = p ? brokenOf(p, refs, tx, lang).filter((b) => !clash.some((w) => w.driver === b.driver)) : [];
  const before = new Date(`${day}T12:00:00Z`); before.setUTCDate(before.getUTCDate() - 1);
  const dayOld = s?.known_day && s.known_day < before.toISOString().slice(0, 10) ? s.known_day : null;
  const spare = (p?.idle ?? []).filter((i) => i.code === "not_needed").map((i) => refs.driver.get(i.driver)?.name ?? "–");      // they could work, and the day does not need them
  const toDo = <ul className="mt-6">
    {s?.better && <Todo text={s.better.covered > s.covered ? tx(`An earlier proposal gives your drivers ${num(s.better.covered, "en")} trips, and this one ${num(s.covered, "en")}`, `توزيع سابق لهذا اليوم يغطي ${tripsN(s.better.covered, lang)}، وهذا يغطي ${num(s.covered, lang)}`) : tx(`An earlier proposal covers the same trips with fewer outside vehicles: ${num(s.better.vehicles, "en")}`, `توزيع سابق لهذا اليوم يغطي العدد نفسه بسيارات خارجية أقل: ${num(s.better.vehicles, lang)}`)} act={tx("See it", "اعرضه")} go={() => pick(s.better!.id)} />}
    {spare.length > 0 && <Todo text={tx(`${driversN(spare.length, "en")} without trips that day: ${spare.slice(0, 4).join(", ")}${spare.length > 4 ? ` and ${num(spare.length - 4, "en")} more` : ""}`, `${driversN(spare.length, lang)} بلا رحلات في هذا اليوم: ${spare.slice(0, 4).join("، ")}${spare.length > 4 ? ` و${num(spare.length - 4, lang)} غيرهم` : ""}`)} act={tx("See them", "راجعهم")} go={() => { const el = document.getElementById("idle") as HTMLDetailsElement | null; if (el) { el.open = true; el.scrollIntoView({ block: "start", behavior: "smooth" }); } }} />}
    {s?.cut && <Todo text={tx("The computer was slow and the search stopped early, so asking again may give another plan", "كان الجهاز بطيئًا فتوقف البحث قبل نهايته، لذلك قد يختلف التوزيع إذا طلبته مرة أخرى")} />}
    {dayOld && <Todo text={tx(`Nothing is known for ${dayName(before.toISOString().slice(0, 10), "en")}, so this follows the last known day, ${dayName(dayOld, "en")}`, `لا توجد بيانات عن ${dayName(before.toISOString().slice(0, 10), lang)}، لذلك اعتمد التوزيع على آخر يوم معروف: ${dayName(dayOld, lang)}`)} />}
    {clash.map((w) => <Todo key={w.driver} red text={tx(`Trips that were already with ${refs.driver.get(w.driver!)?.name ?? "a driver"} clash`, `رحلات كانت مع ${refs.driver.get(w.driver!)?.name ?? "سائق"} من قبل متعارضة`)} act={tx("See the day", "راجع يومه")} go={() => setOpen({ driver: w.driver! })} />)}
    {left > 0 && <Todo text={tx(`${tripsN(left, "en")} could not be shared out until ${left === 1 ? "it is" : "they are"} changed`, `${tripsN(left, lang)} لم تدخل التوزيع وتحتاج تعديلًا`)} act={tx("See them", "راجعها")} go={() => { setTab("open"); tabs.current?.scrollIntoView({ block: "start", behavior: "smooth" }); }} />}
    {bare.length > 0 && <Todo text={tx(`${driversN(bare.length, "en")} without written working hours, so no trips were added for them`, `${driversN(bare.length, lang)} بلا ساعات عمل مكتوبة، لذلك لا يضيف لهم التوزيع رحلات`)} act={me.can_edit ? tx("Write the hours", "اكتب الساعات") : undefined} go={() => setOpen("hours")} />}
    {gaps.length > 0 && <Todo text={tx(`The written hours of ${gaps.map((g) => refs.driver.get(g.driver)?.name).slice(0, 3).join(", ")} are far from the real ones`, `المواعيد المكتوبة بعيدة عن الفعلية: ${gaps.map((g) => refs.driver.get(g.driver)?.name).slice(0, 3).join("، ")}${gaps.length > 3 ? ` و${num(gaps.length - 3, lang)} غيرهم` : ""}`)} act={tx("See them", "راجعها")} go={() => setOpen("real")} />}
    {nowhere.length > 0 && <Todo text={tx(`${driversN(nowhere.length, "en")} with no overnight place, so their day cannot start near it`, `${driversN(nowhere.length, lang)} لم يُحدد ${fleet(refs).sleeps} لهم، لذلك لا يبدأ يومهم بالقرب منه`)} act={me.can_edit ? tx("Place them", "حدده") : undefined} go={() => setOpen("homes")} />}
    {!!s?.night_from_list && <Todo text={tx(`Where ${driversN(s.night_from_list, "en")} ended last night, and when, is taken from the company's list`, `أخذنا نهاية الليلة السابقة من قائمة الشركة (${driversN(s.night_from_list, lang)})`)} />}
    {!!s?.first_night && <Todo text={tx(`No plan for the night before, so ${driversN(s.first_night, "en")} on the night shift ${s.first_night === 1 ? "is" : "are"} taken to end the night at the site`, `لا توجد خطة لليلة السابقة، لذلك حسبنا أن ${driversN(s.first_night, lang)} من الوردية الليلية ${s.first_night === 1 ? "ينهي ليلته" : "ينهون ليلتهم"} عند الموقع`)} go={() => undefined} />}
  </ul>;

  return (
    <>
      <PageHeader back={{ href: `/transport/plan?day=${day}`, label: tx(`The plan for ${dayName(day, "en", { weekday: "long", day: "numeric", month: "short" })}`, `خطة ${date}`) }} title={title} meta={meta} actions={making && me.can_edit ? <><button className="btn btn-line" disabled>{tx("More", "المزيد")}<Ic n="chevron" size={14} /></button><button className="btn btn-primary" disabled>{tx("Apply it", "طبّق التوزيع")}</button></> : !waiting && (filled || more) && <>{more}{filled}</>} />
      {(list.error || plan.error || (one.error && !x)) && <ErrorNote onRetry={() => { again(); void plan.reload(); }}>{list.error || plan.error || one.error}</ErrorNote>}

      {waiting ? <div className="space-y-5 pt-1"><Sk w={320} h={22} />{[1, 2, 3, 4, 5].map((i) => <Sk key={i} w={`${94 - i * 4}%`} h={40} />)}</div>
        : !head ? !list.error && (
          <Empty className="tr-none" title={past ? tx("No proposal was made for this day", "لم يُجهَّز توزيع لهذا اليوم") : !live.length ? tx("This day has no trips yet", "لا توجد رحلات في هذا اليوم بعد") : given === live.length ? tx("Every trip has a driver", "لكل رحلة سائق") : tx(`${tripsN(live.length - given, "en")} without a driver`, `${tripsN(live.length - given, lang)} بلا سائق`)}
            action={live.length > 0 && me.can_edit && !past && (given < live.length || keep === "locked") ? <button className="btn btn-primary" disabled={busy || saving} onClick={() => void make()}>{tx("Prepare a proposal", "جهّز التوزيع")}</button> : undefined}>
            {!past && live.length > 0 && <><p>{tx("The system fills each driver's day and shows it to you first. Nothing changes until you apply it, and no driver is told.", "يملأ النظام يوم كل سائق ويعرضه عليك أولًا. لا يتغير شيء حتى تطبّقه، ولا يصل أي إشعار للسائقين.")}</p>{me.can_edit && <>{choice}{toDo}</>}</>}
          </Empty>)
        : status !== "done" && !making ? (
          <Empty className="tr-none" title={status === "cancelled" ? tx("This proposal was stopped", "أُوقف هذا التوزيع قبل أن يكتمل") : tx("The proposal could not be finished", "لم يكتمل التوزيع")} action={me.can_edit && !past && <button className="btn btn-primary" disabled={busy} onClick={() => setOpen("new")}>{tx("Try again", "حاول مرة أخرى")}</button>}>
            {x?.error ? said(x.error, lang) : tx("No trip was changed.", "لم تتغير أي رحلة.")}
          </Empty>)
        : x?.gone && !making ? (
          <Empty className="tr-none" title={tx("The sheet of this plan was removed", "حُذف شيت هذه الخطة")} action={me.can_edit && !past && live.length > 0 ? <button className="btn btn-primary" disabled={busy} onClick={() => setOpen("new")}>{tx("Make a new one", "جهّز توزيعًا جديدًا")}</button> : undefined}>
            {tx("Its trips are no longer in the system, so they cannot be shown.", "لم تعد رحلاتها موجودة في النظام، لذلك لا يمكن عرضها.")}
          </Empty>)
        : (making || (p && s && x)) && <>
          {x && !making && !on(x) && !fits && <div className={cx("note mb-6 items-center", x.usable?.code !== "over" && "note-warn")}><Ic n={x.usable?.code === "over" ? "clock" : "warn"} size={17} /><span>{lang === "ar" ? x.usable?.ar : x.usable?.en}</span></div>}
          {refs.sites.length > 1 && <h2 className="t-sec mb-3">{sitesText((x ?? head).sites, refs, lang)}</h2>}
          <StatRow cols={4}>
            <Stat label={tx("Trips with a driver", "رحلات لها سائق")} value={<Rolling n={making ? g?.covered : s!.covered} />} delta={making ? (g?.covered != null ? tx(`of ${num(g.covered + (g.open ?? 0), "en")}, on ${driversN(busyNow, "en")}`, `من ${num(g.covered + (g.open ?? 0), lang)}، على ${after(driversN(busyNow, lang))}`) : tx(`${driversN(onDuty.length, "en")} that day`, `${driversN(onDuty.length, lang)} في هذا اليوم`))
              : tx(`of ${num(s!.trips + left + (s!.outside ?? 0), "en")}, on ${driversN(s!.drivers_used, "en")}`, `من ${num(s!.trips + left + (s!.outside ?? 0), lang)}، على ${after(driversN(s!.drivers_used, lang))}`) + (s!.outside ? tx(`, ${num(s!.outside, "en")} from outside`, `، و${tripsN(s!.outside, lang)} من الخارج`) : "")} />
            <Stat label={tx("Trips still open", "رحلات بلا سائق")} value={<Rolling n={making ? g?.open : s!.uncovered + left} />} delta={making ? tx("so far", "حتى الآن") : s!.uncovered + left > 0 ? tx("nobody of yours can reach them in time", "لا يلحق بها أحد من سائقيك") : s!.outside ? tx("the rest are covered from outside", "الباقي تغطيه سيارات من الخارج") : tx("nothing is left", "لا توجد رحلات باقية")} />
            <Stat label={tx("Outside vehicles", "سيارات من الخارج")} value={<Rolling n={making ? g?.vehicles : s!.external_buses + s!.external_cars} />} delta={making ? tx("so far", "حتى الآن") : hiredText(s!, tx, lang, refs) || tx("nothing to hire", "لا تحتاج إلى أي سيارة")} />
            <Stat label={tx("Longest day", "أطول يوم")} value={making && g?.longest == null ? "–" : hoursN(making ? g!.longest! : s!.longest_day_min, lang)} delta={making ? tx("so far", "حتى الآن") : s!.days_over_soft > 0 ? tx(`${driversN(s!.days_over_soft, "en")} over ${num(refs.raw.settings.dispatch?.soft_hours ?? 14, "en")} hours`, `${driversN(s!.days_over_soft, lang)} فوق ${num(refs.raw.settings.dispatch?.soft_hours ?? 14, lang)} ساعة`) : tx("no one is over the limit", "لا أحد فوق الحد")} />
          </StatRow>
          <Fold open={making || settling}><div className="pt-5">{(making || settling || seenLive.current) && <Making g={g ?? lastG.current} live={making} queued={status === "queued"} since={head.created_at} can={me.can_edit} busy={busy} onStop={() => void run(() => act(`/dispatch/plans/${head.id}/cancel`), tx("Stopped", "تم الإيقاف"))} />}</div></Fold>
          <Fold open={!making && !settling}>{p && s && x && <>
          <ByHand asks={asks} refs={refs} rowOf={rowOf} busy={busy} onBack={fix.can ? () => void back() : undefined} />
          {old.size > 0 && <ul className="mt-6"><Todo text={staleText(texts.data!.drivers.filter(stale), tx, lang)} act={tx("Open the messages", "افتح الرسائل")} go={() => setOpen("texts")} /></ul>}
          {broken.length > 0 && <ul className="mt-6">{broken.map((b) => <Todo key={b.driver} red text={b.text} act={tx("See the day", "راجع يومه")} go={() => setOpen({ driver: b.driver })} />)}</ul>}
          {!on(x) && !past && (bare.length > 0 || nowhere.length > 0 || left > 0 || clash.length > 0 || !!s.first_night || !!s.night_from_list || !!s.better || spare.length > 0 || !!s.cut || !!dayOld) && toDo}
          </>}</Fold>

          <div ref={tabs} className="scroll-mt-4 pt-8" /><Tabs className="mb-4" value={tab} onChange={setTab} tabs={[{ value: "days", label: tx("Drivers' days", "أيام السائقين"), n: making ? busyNow : peopleOf(p!, refs).length }, ...(making ? [] : [{ value: "open" as const, label: tx("Without a driver", "بلا سائق"), n: s!.uncovered + left }, { value: "free" as const, label: tx("Busy and free", "المشغول والمتاح") }])]} />
          {making || tab === "days" ? <Days key={head.id} p={p ?? early} refs={refs} rowOf={rowOf} old={old} live={making ? onDuty : undefined} onOpen={(driver) => setOpen({ driver })} /> : tab === "free" ? <Free p={p!} refs={refs} rowOf={rowOf} day={day} onOpen={(driver) => setOpen({ driver })} onPerson={(person) => setOpen({ person })} /> : <OpenTrips key={running ? "day" : "proposal"} x={x!} p={p!} refs={refs} rowOf={rowOf} day={day} busy={busy} onTrip={(trip) => setOpen({ trip })} onNamed={running && fix.can ? async () => { await Promise.all([now.reload(), plan.reload()]); void texts.reload(); } : undefined} onOutside={fix.can ? (ids) => void say(ids.map((trip) => ({ kind: "trip_given", trip, driver: null })), tx(`${tripsN(ids.length, "en")} covered from outside`, `${tripsN(ids.length, lang)} تغطيها سيارات من الخارج`)) : undefined} />}
          {p && x && !making && <div className="mt-10">
            <Idle p={p} refs={refs} can={me.can_edit} onPerson={(person) => setOpen({ person })} />
            <LeftOut p={p} by={x.outside ?? []} refs={refs} rowOf={rowOf} />
            <Before list={all} at={head.id} onPick={pick} />
          </div>}
        </>}
      {head && status !== "done" && !working(status) && all.length > 1 && <div className="mt-10"><Before list={all} at={head.id} onPick={pick} /></div>}

      {open === "apply" && x && <Confirm open danger={false} busy={busy} onClose={() => setOpen(null)} onConfirm={() => void apply()} title={tx(`Apply it to ${short}?`, `تطبيق التوزيع على ${short}؟`)} action={busy ? tx("Applying…", "جارٍ التطبيق…") : tx("Apply", "طبّق")}><Changes ch={x.changes ?? []} left={(s?.uncovered ?? 0) + left} /></Confirm>}
      {open === "undo" && <Confirm open danger={false} busy={busy} onClose={() => setOpen(null)} onConfirm={() => void undo()} title={tx("Take the proposal back?", "التراجع عن التطبيق؟")} action={busy ? tx("Working…", "جارٍ التنفيذ…") : tx("Take it back", "تراجع")}>
        <p>{tx("The trips go back to what they were before it. If someone has changed one of them since, nothing is taken back and you are told.", "تعود الرحلات كما كانت قبله. إذا غيّر شخص إحداها بعد التطبيق، فلن يتغير شيء وسنخبرك.")}</p></Confirm>}
      {open === "new" && <Confirm open danger={false} busy={busy || saving} onClose={() => setOpen(null)} onConfirm={() => void make()} title={tx("Make a new proposal?", "تجهيز توزيع جديد؟")} action={tx("Prepare it", "جهّزه")}>
        <p>{on(x) ? tx("The one that was applied stays in the plan until you apply the new one.", "يبقى التوزيع المطبّق في الخطة إلى أن تطبّق الجديد.") : tx("It starts from the trips as they are now. This one stays in the list below.", "يبدأ من حالة الرحلات الآن، ويبقى هذا التوزيع في القائمة بالأسفل.")}</p>{choice}</Confirm>}
      {open === "hours" && <Dialog open onClose={() => setOpen(null)} title={tx("Drivers without working hours", "سائقون بلا ساعات عمل")}>
        <ul>{bare.map((d) => <li key={d.id} className="border-t border-line first:border-t-0"><button type="button" className="flex min-h-[48px] w-full items-center gap-3 text-start text-[14px] text-fg hover:text-accent" onClick={() => setOpen({ person: d.id })}><bdi className="min-w-0 truncate">{d.name}</bdi><Ic n="next" size={15} flip className="ms-auto shrink-0 text-muted" /></button></li>)}</ul></Dialog>}
      {open === "real" && <Dialog open onClose={() => setOpen(null)} title={tx("Written hours and real ones", "المواعيد المكتوبة والفعلية")}>
        {gaps.length ? <ul>{gaps.map((g) => <li key={g.driver} className="border-t border-line py-2 first:border-t-0"><bdi className="text-[14.5px] font-medium text-fg">{refs.driver.get(g.driver)?.name}</bdi><HoursGap g={g} can={me.can_edit} onDone={() => void list.reload()} /></li>)}</ul> : <p className="text-[14px] text-muted">{tx("Nothing is left to look at.", "لا يوجد ما تراجعه.")}</p>}</Dialog>}
      {open === "homes" && <PlaceHomes ids={nowhere.map((d) => d.id)} onClose={(n) => { setOpen(null); if (n) void one.reload(); }} />}
      {open && typeof open === "object" && !("person" in open) && p && x && <Side at={open} x={x} refs={refs} rowOf={rowOf} day={day} fix={fix} go={setOpen} onClose={() => setOpen(null)} stops={{ of: stations.data?.trips, onFit: running && fix.can ? (trip, s) => void plan.change([{ id: trip, set: s }], { scope: "day" }) : undefined }} foot={(id) => { const m = running ? texts.data?.drivers.find((d) => d.driver === id) : undefined; return m && <Send x={m} day={day} held={texts} onConfirm={() => setOpen("texts")} />; }} />}
      {open === "texts" && <Messages day={day} held={texts} onClose={() => setOpen(null)} />}
      {open && typeof open === "object" && "person" in open && <PersonDrawer kind="driver" id={open.person} onClose={() => { setOpen(null); void one.reload(); }} />}
    </>
  );
}

/** A thing to do before saying yes: what it is, and the way to it. */
function Todo({ text, act: label, go, red }: { text: string; act?: string; go?: () => void; red?: boolean }) {
  return <li className={cx("tr-todo", red && "is-red")}><span className="min-w-0 flex-1 text-[14px] text-fg">{text}</span>{label && go && <button type="button" className="btn btn-line btn-sm" onClick={go}>{label}</button>}</li>;
}

/** What saying yes will write, in numbers. */
function Changes({ ch, left }: { ch: Moved[]; left: number }) {
  const { tx, lang } = useT();
  const { refs } = useTransport();
  const has = (c: Moved, k: keyof Row) => k in c.set;
  const fresh = ch.filter((c) => !c.was.driver_id && c.set.driver_id).length, moved = ch.filter((c) => c.was.driver_id && has(c, "driver_id") && c.set.driver_id).length, lost = ch.filter((c) => c.was.driver_id && has(c, "driver_id") && !c.set.driver_id).length;
  const time = ch.filter((c) => c.was.driver_id && !has(c, "driver_id") && has(c, "depart_min")).length;
  const line = (n: number, en: string, ar: string, tone = "text-body") => n > 0 && <li className="flex justify-between gap-6 border-t border-line py-2.5 first:border-t-0"><span className={tone}>{tx(en, ar)}</span><span className="font-medium tnum text-fg">{num(n, lang)}</span></li>;
  return (
    <>
      <ul className="text-[14px]">
        {line(fresh, "Trips that get a driver, a bus and a time to leave", `رحلات تأخذ سائقًا و${fleet(refs).n[3]} وموعد تحرك`)}
        {line(moved, "Trips that move from their driver to another", "رحلات تنتقل من سائقها إلى غيره", "text-warn")}
        {line(lost, "Trips that lose their driver", "رحلات تفقد سائقها", "text-warn")}
        {line(time, "Trips that keep their driver and leave at another time", "رحلات تبقى مع سائقها ويتغير موعدها")}
        {line(left, "Trips that stay without a driver", "رحلات تبقى بلا سائق")}
      </ul>
      <p className="mt-3 text-[13.5px] text-muted">{tx("No driver is told. You can take it back.", "لن يصل أي إشعار للسائقين، ويمكنك التراجع.")}</p>
    </>
  );
}

function Before({ list, at, onPick }: { list: Head[]; at: string; onPick: (id: string) => void }) {
  const { tx, lang } = useT();
  const { refs } = useTransport();
  if (list.length < 2) return null;
  const word = (h: Head) => (on(h) ? tx("applied", "مطبّق") : h.undone_at ? tx("taken back", "تم التراجع عنه") : h.status === "failed" ? tx("not finished", "لم يكتمل") : h.status === "cancelled" ? tx("stopped", "أُوقف") : working(h.status) ? tx("being prepared", "قيد التجهيز") : "");
  return (
    <details className="tr-more">
      <summary><span className="t-sec">{tx("All proposals for this day", "كل توزيعات هذا اليوم")}</span><span className="text-[13.5px] text-muted tnum">{num(list.length, lang)}</span><Ic n="chevron" size={16} className="chev" /></summary>
      <ul className="in">{list.map((h) => (
        <li key={h.id} className="tr-item"><span className="min-w-0 flex-1"><span className="block text-fg tnum">{fmtDateTime(h.created_at, lang)}</span><span className="block text-[13px] text-muted">{refs.sites.length > 1 ? `${sitesText(h.sites, refs, lang)}${lang === "ar" ? "، " : ", "}` : ""}<bdi>{h.created_by_name}</bdi>{h.summary ? `${lang === "ar" ? "، " : ", "}${tx(`${num(h.summary.covered, "en")} of ${num(h.summary.trips, "en")} trips`, `${num(h.summary.covered, lang)} من ${num(h.summary.trips, lang)} رحلة`)}` : ""}</span></span>
          <span className="text-[13.5px] text-muted">{word(h)}</span>
          {h.id === at ? <span className="w-[52px] text-end text-[13.5px] text-faint">{tx("Shown", "معروض")}</span> : <button className="btn btn-quiet btn-sm" onClick={() => { onPick(h.id); window.scrollTo({ top: 0, behavior: "smooth" }); }}>{tx("Show", "اعرض")}</button>}</li>))}</ul>
    </details>
  );
}
