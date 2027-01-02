"use client";

// One driver or one bus, opened from anywhere the name appears: details edited
// in place, leave, suspension, a new app code, and what they still hold, handed
// over in one step. History is never deleted.

import Link from "next/link";
import { useMemo, useState, type ReactNode } from "react";
import { Avatar, Bus as Plate, Chip, Confirm, Dialog, Drawer, Field, Ic, Menu, Segmented, Sk, Switch, cx, num, telHref, type Tone } from "@/components/ui";
import { useT } from "@/lib/i18n";
import { fmtDateTime } from "@/lib/time";
import { useToast } from "@/lib/toast";
import { act, addDays, clock, fromInput, toInput, dayName, phoneShow, shortName, today, type Absence, type Bus, type Driver, type Pref, type Row } from "@/lib/transport";
import { PlaceSearch } from "./places";
import { TrackerFact } from "./itrack";
import { DriverRating } from "./rating";
import { paceOfTrip, paceText } from "./pace";
import { OwnNames, useGet, useTransport } from "./store";
import { DirMark, LEAVE, LICENCE, agree, fleet, hoursText, linesN, offText, tripsN } from "./words";

type Kind = "driver" | "vehicle";
type Past = Row & { plan_date: string; facts: { delay_s?: number | null; start_delay_s?: number | null } | null };
type Data = { trips: Past[]; leave: Absence[]; holds: { lines: string[]; trips: { id: string; plan_date: string; line_id: string }[] } };
const sep = (l: string) => (l === "ar" ? "، " : ", ");
const shortDay = (d: string, l: string) => dayName(d, l, { weekday: "short", day: "numeric", month: "short" });

export function stateOf(kind: Kind, x: Driver | Bus, refs: ReturnType<typeof useTransport>["refs"], tx: (e: string, a: string) => string, lang: string): { tone: Tone; text: string } {
  const off = kind === "driver" ? refs.driverOff(x.id, today(), Infinity) : refs.busOff(x.id, today(), Infinity);
  if (!off) return { tone: "good", text: kind === "driver" ? tx("Working", "على رأس العمل") : tx("In service", "في الخدمة") };
  return { tone: off.why === "leave" || off.why === "maintenance" ? "warn" : "bad", text: off.why === "left" || off.why === "removed" ? tx("Removed", "تمت إزالته") : offText(off, tx, lang) };
}
/** Expired, or expiring within 30 days. */
export function expiry(d: string | null | undefined, tx: (e: string, a: string) => string, lang: string): { tone: Tone; text: string } | null {
  if (!d) return null;
  const days = Math.round((Date.parse(d) - Date.parse(today())) / 86400000);
  const s = dayName(d, lang, { day: "numeric", month: "short", year: "numeric" });
  return { tone: days < 0 ? "bad" : days <= 30 ? "warn" : "none", text: days < 0 ? tx(`Expired ${s}`, `انتهت ${s}`) : s };
}

export function PersonDrawer(p: { kind: Kind; id: string; onClose: () => void; onMessage?: () => void }) {
  return <OwnNames><Person {...p} /></OwnNames>;
}

function Person({ kind, id, onClose, onMessage }: { kind: Kind; id: string; onClose: () => void; onMessage?: () => void }) {
  const { tx, lang } = useT();
  const { refs, me, reload } = useTransport();
  const toast = useToast();
  const { data, reload: again } = useGet<Data>(`/people/${kind}/${id}`);
  const [pop, setPop] = useState<null | "leave" | "hand" | "code" | "remove" | "edit" | "note">(null);
  const d = kind === "driver" ? refs.driver.get(id) : undefined, b = kind === "vehicle" ? refs.bus.get(id) : undefined;
  const x = d ?? b;
  if (!x) return null;
  const st = stateOf(kind, x, refs, tx, lang), t0 = today();
  const leave = data?.leave.find((a) => a.from_date <= t0 && (!a.to_date || a.to_date >= t0));
  const next = data?.leave.filter((a) => a.from_date > t0) ?? [];
  const coming = (data?.trips ?? []).filter((t) => t.plan_date >= t0 && t.status === "planned" && !t.outcome).reverse();
  const past = (data?.trips ?? []).filter((t) => t.outcome && t.status === "planned");
  const late = past.filter((t) => t.outcome === "late").length, missed = past.filter((t) => t.outcome === "missed").length;
  const prefs = refs.raw.prefs.filter((p) => (kind === "driver" ? p.driver_id : p.vehicle_id) === id);
  const run = async (fn: () => Promise<unknown>, ok: string) => { try { await fn(); await reload(); void again(); toast.success(ok); } catch (e) { toast.error((e as Error).message); } };
  const path = kind === "driver" ? "drivers" : "vehicles";
  const status = (s: string, ok: string) => run(async () => { const r = await act(`/${path}/${id}/status`, { status: s }); if (s !== "active" && (r.lines as string[])?.length) setPop("hand"); }, ok);
  const holds = data?.holds.lines ?? [];
  const gone = x.status === "removed";
  const mates = refs.driversOf(d ? d.usual_vehicle_id : id), shared = mates.length > 1 ? mates.filter((q) => q.id !== id) : [];
  const usual = refs.lines.filter((l) => (kind === "driver" ? l.default_driver_id : l.default_vehicle_id) === id);

  return (
    <Drawer open onClose={onClose} width={520} title={<span className="flex items-center gap-3">{d ? <Avatar name={d.name} size={34} /> : null}<span className="min-w-0"><bdi className="block truncate">{d ? d.name : tx(`Bus ${b!.no}`, `${fleet(refs).the} ${b!.no}`)}</bdi><span className="mt-0.5 block text-[13px] font-normal"><Chip tone={st.tone}>{st.text}</Chip></span></span></span>}>
      <div className="flex flex-wrap gap-2">
        {d && telHref(d.phone) && <a className="btn btn-line btn-sm" href={telHref(d.phone)!}><Ic n="phone" size={14} />{tx("Call", "اتصال")}</a>}
        {onMessage && <button className="btn btn-line btn-sm" onClick={onMessage}><Ic n="mail" size={14} />{tx("Message", "رسالة")}</button>}
        {me.can_edit && !gone && <>
          {leave ? <button className="btn btn-line btn-sm" onClick={() => run(() => act(`/absences/${leave.id}`, undefined, "DELETE"), kind === "driver" ? tx("Back at work from today", "عاد إلى العمل من اليوم") : tx("Back in service from today", "عادت إلى الخدمة من اليوم"))}><Ic n="check" size={14} />{kind === "driver" ? tx("Back at work", "عاد إلى العمل") : tx("Back in service", "عادت إلى الخدمة")}</button>
            : x.status === "active" ? <button className="btn btn-line btn-sm" onClick={() => setPop("leave")}><Ic n="schedule" size={14} />{kind === "driver" ? tx("Leave", "إجازة") : tx("Maintenance", "صيانة")}</button>
            : <button className="btn btn-primary btn-sm" onClick={() => status("active", tx("Active again", "عاد للعمل"))}>{kind === "driver" ? tx("Reactivate", "إعادة التفعيل") : tx("Put back in service", "إعادة إلى الخدمة")}</button>}
          {d && d.status === "active" && <button className="btn btn-line btn-sm" onClick={() => setPop("code")}><Ic n="key" size={14} />{d.has_code ? tx("New app code", "رمز دخول جديد") : tx("App code", "رمز الدخول")}</button>}
          <Menu label={tx("More", "المزيد")} width={230} items={[
            { label: tx("Edit the details", "تعديل البيانات"), icon: "edit", onClick: () => setPop("edit") },
            holds.length > 0 && { label: tx("Hand over all lines", "نقل كل الخطوط لغيره"), icon: "refresh", onClick: () => setPop("hand") },
            "line",
            x.status === "active" && (kind === "driver" ? { label: tx("Suspend", "إيقاف مؤقت"), icon: "close", danger: true, onClick: () => status("suspended", tx("Suspended. Sign-in is stopped.", "تم الإيقاف، ولم يعد يمكنه الدخول.")) } : { label: tx("Out of service", "خارج الخدمة"), icon: "close", danger: true, onClick: () => status("out", tx("Out of service", "خرجت من الخدمة")) }),
            { label: tx("Remove", "إزالة"), icon: "trash", danger: true, onClick: () => setPop("remove") },
          ]} />
        </>}
      </div>

      {holds.length > 0 && (x.status !== "active" || leave) && me.can_edit && (
        <div className="note note-warn mt-4 items-center"><Ic n="warn" size={17} /><span className="min-w-0 flex-1">{tx(`Still holds ${linesN(holds.length, "en")}.`, `ما زال يحمل ${linesN(holds.length, lang)}.`)}</span><button className="btn btn-primary btn-sm" onClick={() => setPop("hand")}>{tx("Hand them over", "انقلها الآن")}</button></div>
      )}

      <dl className="mt-6 grid grid-cols-2 gap-x-6 gap-y-4 text-[14px]">
        {d ? <>
          <Fact k={tx("Mobile", "الموبايل")}>{d.phone ? <bdi dir="ltr" className="tnum">{phoneShow(d.phone)}</bdi> : <span className={refs.sites.length ? "text-muted" : "text-warn"}>{tx("Missing", "غير مسجل")}</span>}</Fact>
          <Fact k={tx("Usual bus", fleet(refs).usual)}>{d.usual_vehicle_id || usual[0]?.default_vehicle_id ? <Plate n={refs.bus.get((d.usual_vehicle_id ?? usual[0]?.default_vehicle_id)!)?.no} /> : "–"}</Fact>
          <Fact k={tx("Licence", "الرخصة")}><Exp d={d.licence_expiry} t={d.licence_type ? tx(...LICENCE[d.licence_type]) : null} /></Fact>
          <Fact k={tx("Works as", "جهة العمل")}>{d.employment === "subcontractor" ? d.contractor || tx("Subcontractor", "متعاقد") : tx("Company driver", "سائق الشركة")}</Fact>
          <Fact k={refs.sites.length ? tx("The bus sleeps at", fleet(refs).sleeps) : tx("Lives in", "السكن")}>{d.home_name || "–"}{refs.sites.length > 0 && (d.home_lat == null ? <span className="block text-[13px] text-muted">{tx("Not on the map", "غير محدد على الخريطة")}</span> : d.home_approx ? <span className="block text-[13px] text-muted">{tx("Approximate place", "مكان تقريبي")}</span> : null)}</Fact>
          <Fact k={tx("Driver app", "تطبيق السائق")}>{d.app_seen_at ? fmtDateTime(d.app_seen_at, lang) : d.last_login_at ? fmtDateTime(d.last_login_at, lang) : d.has_code ? tx("Has a code, not signed in", "لديه رمز ولم يدخل بعد") : <span className={refs.sites.length ? "text-muted" : "text-warn"}>{tx("No code yet", "بلا رمز بعد")}</span>}</Fact>
          {(refs.sites.length > 0 || hoursText(d, tx, lang)) && <div className="col-span-2 min-w-0"><dt className="text-[13px] text-muted">{refs.sites.length ? tx("Shift hours", "ساعات الورديات") : tx("Working hours", "ساعات العمل")}</dt><dd className="mt-0.5 text-fg">{hoursText(d, tx, lang) ?? <span className="text-muted">{tx("Not known yet", "غير معروفة بعد")}</span>}{d.private_car ? `${sep(lang)}${tx("drives a private car", fleet(refs).drivesCar)}` : ""}{d.work_text ? <span className="block text-[13px] text-muted">{d.work_text}</span> : null}
            {d.hours_guess && <span className="block text-[13px] text-warn">{tx("From the lists, not confirmed by the company", "من القوائم، ولم تؤكدها الشركة")}{me.can_edit && !gone && <button type="button" className="link ms-2.5" onClick={() => run(() => act(`/drivers/${id}`, { hours_guess: false }, "PATCH"), tx("The hours are confirmed", "تأكدت الساعات"))}>{tx("They are right", "هي صحيحة")}</button>}</span>}</dd></div>}
        </> : <>
          <Fact k={tx("Plate", "اللوحة")}><bdi>{b!.plate || "–"}</bdi></Fact>
          <Fact k={tx("Seats", "المقاعد")}>{b!.seats ? num(b!.seats, lang) : <span className={refs.sites.length ? "text-muted" : "text-warn"}>{tx("Unknown", "غير معروفة")}</span>}</Fact>
          <Fact k={tx("Model", "الطراز")}>{b!.model || "–"}</Fact>
          <Fact k={tx("Licence", "الرخصة")}><Exp d={b!.licence_expiry} /></Fact>
          <Fact k={tx("Owner", "الملكية")}>{b!.ownership === "subcontractor" ? b!.contractor || tx("Subcontractor", "متعاقد") : tx("The company", "الشركة")}</Fact>
          <Fact k={shared.length ? tx("Usual drivers", "السائقون المعتادون") : tx("Usual driver", "السائق المعتاد")}>{mates.map((q) => q.name).join(sep(lang)) || "–"}</Fact>
        </>}
        {b && b.status !== "removed" && <TrackerFact id={b.id} />}
        <div className="col-span-2 min-w-0"><dt className="text-[13px] text-muted">{usual.length > 1 ? tx("Usual lines", "الخطوط المعتادة") : tx("Usual line", "الخط المعتاد")}</dt><dd className="mt-0.5 text-fg">{usual.length ? usual.map((l) => l.name).join(sep(lang)) : <span className="text-muted">{kind === "driver" ? tx("None", "لا يوجد") : tx("Spare", "احتياطية")}</span>}</dd></div>
      </dl>
      {shared.length > 0 && <p className="note mt-4"><Ic n="people" size={16} className="mt-0.5" /><span>{d ? tx(`Shares bus ${refs.bus.get(d.usual_vehicle_id!)?.no} with ${shared.map((q) => q.name).join(" and ")}.`, `يتشارك ${fleet(refs).the} ${refs.bus.get(d.usual_vehicle_id!)?.no} مع ${shared.map((q) => q.name).join(" و")}.`) : <>{tx("Shared by:", "يتشاركها:")}{mates.map((q) => <span key={q.id} className="block"><bdi>{q.name}</bdi>{hoursText(q, tx, lang) ? <span className="text-muted">{sep(lang)}{hoursText(q, tx, lang)}</span> : null}</span>)}</>}</span></p>}
      {x.status !== "active" && x.status_note && <p className="mt-3 text-[13px] text-muted">{x.status_note}</p>}
      {d?.notes && <p className="mt-3 text-[13px] text-muted">{d.notes}</p>}

      {d && refs.sites.length > 0 && <Areas d={d} can={me.can_edit && !gone} />}
      {d && (
        <Block title={tx("Preferences and notes", "تفضيلات وملاحظات")} action={me.can_edit && !gone ? <button className="link text-[13px]" onClick={() => setPop("note")}>{tx("Add", "إضافة")}</button> : null}>
          {prefs.length ? <ul className="divide-y divide-line">{prefs.map((p) => <PrefRow key={p.id} p={p} />)}</ul> : <p className="py-2 text-[13px] text-muted">{tx("Say where the driver is preferred or not allowed, and the plan reminds you.", "سجّل أين يُفضَّل أو يُمنع، وستذكّرك الخطة.")}</p>}
        </Block>
      )}

      {d && <Block title={tx("Rating, last four weeks", "التقييم، آخر أربعة أسابيع")}><DriverRating id={id} /></Block>}
      <Block title={tx("Coming trips", "الرحلات القادمة")}>
        {!data ? <Sk w="70%" className="my-3" /> : coming.length ? <ul className="divide-y divide-line">{coming.slice(0, 8).map((t) => <TripLine key={t.id} t={t} kind={kind} />)}</ul> : <p className="py-2 text-[13px] text-muted">{tx("Nothing planned.", "لا توجد رحلات مخططة.")}</p>}
      </Block>
      {next.length > 0 && <Block title={tx("Coming leave", "إجازات قادمة")}><ul className="divide-y divide-line">{next.map((a) => <li key={a.id} className="flex items-center justify-between gap-3 py-2 text-[13.5px]"><span>{a.reason && LEAVE[a.reason] ? tx(...LEAVE[a.reason]) : tx("Leave", "إجازة")}{sep(lang)}{shortDay(a.from_date, lang)}{a.from_min != null ? tx(` from ${clock(a.from_min, "en")}`, ` من ${clock(a.from_min, lang)}`) : ""}{a.to_date && a.to_date !== a.from_date ? ` – ${shortDay(a.to_date, lang)}` : ""}</span>{me.can_edit && <button className="link-quiet text-[13px]" onClick={() => run(() => act(`/absences/${a.id}`, undefined, "DELETE"), tx("Cancelled", "أُلغيت"))}>{tx("Cancel", "إلغاء")}</button>}</li>)}</ul></Block>}
      <Block title={tx("Last 60 days", "آخر ٦٠ يومًا")} action={past.length ? <Link className="link text-[13px]" href={`/transport/trips?${kind === "driver" ? "driver" : "bus"}=${id}`}>{tx("All trips", "كل الرحلات")}</Link> : null}>
        {!data ? <Sk w="60%" className="my-3" /> : past.length ? <>
          <p className="mb-1 text-[13.5px]">{tripsN(past.length, lang)}{late ? <span className="text-warn">{sep(lang)}{tx(`${late} late`, `${num(late, lang)} متأخرة`)}</span> : null}{missed ? <span className="text-bad">{sep(lang)}{tx(`${missed} missed`, `${num(missed, lang)} لم تتم`)}</span> : null}</p>
          <ul className="divide-y divide-line">{past.slice(0, 6).map((t) => <TripLine key={t.id} t={t} kind={kind} past />)}</ul>
        </> : <p className="py-2 text-[13px] text-muted">{tx("No finished trips yet.", "لا توجد رحلات منتهية بعد.")}</p>}
      </Block>

      {pop === "leave" && <LeaveDialog kind={kind} ids={[id]} onClose={() => setPop(null)} onDone={(h) => { void again(); setPop(h ? "hand" : null); }} />}
      {pop === "hand" && data && <HandOver kind={kind} id={id} lines={holds} until={leave?.to_date ?? null} away={x.status !== "active"} onClose={() => { setPop(null); void again(); }} />}
      {pop === "code" && <CodeDialog ids={[id]} onClose={() => { setPop(null); void reload(); }} />}
      {pop === "edit" && (d ? <DriverForm d={d} onClose={() => setPop(null)} /> : <BusForm b={b} onClose={() => setPop(null)} />)}
      {pop === "note" && <PrefDialog driver={id} onClose={() => setPop(null)} />}
      <Confirm open={pop === "remove"} onClose={() => setPop(null)} title={d ? tx(`Remove ${d.name}?`, `إزالة ${d.name}؟`) : tx(`Remove bus ${b!.no}?`, `إزالة ${fleet(refs).the} ${b!.no}؟`)} action={tx("Remove", "إزالة")} onConfirm={() => { setPop(null); void status("removed", tx("Removed. The history stays.", "تمت الإزالة، والسجل محفوظ.")); }}>
        {tx("Past trips and reports stay exactly as they are.", "تبقى الرحلات والتقارير السابقة كما هي تمامًا.")}{d ? ` ${tx("Sign-in to the app is stopped.", "ولن يستطيع الدخول إلى التطبيق.")}` : ""}
      </Confirm>
    </Drawer>
  );
}

/** The written hours of a driver, and the ones he really had. */
export type Gap = { driver: string; start: number | null; end: number | null; was_start: [number, number]; was_end: [number, number]; day: string; days: number };
/** Both, and the two answers: the real hours with one press, or leave them. Nothing changes without it. */
export function HoursGap({ g, can, onDone }: { g: Gap; can: boolean; onDone: () => void }) {
  const { tx, lang } = useT();
  const { reload } = useTransport();
  const toast = useToast();
  const [busy, setBusy] = useState(false);
  const late = g.start != null && g.start > g.was_start[1], on = dayName(g.day, lang, { weekday: "long", day: "numeric", month: "long" });
  const answer = async (take: boolean) => {
    setBusy(true);
    try { await act(`/learned/driver/${g.driver}/hours`, { take }, "PUT"); await reload(); onDone(); if (take) toast.success(tx("His hours were changed", "تغيّرت مواعيده")); } catch (e) { toast.error((e as Error).message); }
    setBusy(false);
  };
  return (
    <div className="py-1.5 text-[14px]">
      {g.start != null && <p className="text-body">{late ? tx(`Written to start at ${clock(g.was_start[0], "en")}, but on the last days known his first arrival was never before ${clock(g.start, "en")}.`, `مكتوب أنه يبدأ ${clock(g.was_start[0], lang)}، لكن أول حضور له في الأيام المحفوظة لم يكن قبل ${clock(g.start, lang)}.`)
        : tx(`Written to start at ${clock(g.was_start[0], "en")}, but on ${on} his first arrival was at ${clock(g.start, "en")}.`, `مكتوب أنه يبدأ ${clock(g.was_start[0], lang)}، لكن أول حضور له ${on} كان ${clock(g.start, lang)}.`)}</p>}
      {g.end != null && <p className="text-body">{tx(`Written to end at ${clock(g.was_end[1], "en")}, but his last trip went on until ${clock(g.end, "en")}.`, `مكتوب أنه ينتهي ${clock(g.was_end[1], lang)}، لكن آخر رحلة له كانت ${clock(g.end, lang)}.`)}</p>}
      {can && <div className="mt-2.5 flex flex-wrap gap-2"><button type="button" className="btn btn-line btn-sm" disabled={busy} onClick={() => void answer(true)}>{g.start != null && g.end != null ? tx(`Write ${clock(g.start, "en")} to ${clock(g.end, "en")}`, `اكتبها من ${clock(g.start, lang)} إلى ${clock(g.end, lang)}`) : g.start != null ? tx(`Write ${clock(g.start, "en")}`, `اكتب أنه يبدأ ${clock(g.start, lang)}`) : tx(`Write ${clock(g.end!, "en")}`, `اكتب أنه ينتهي ${clock(g.end!, lang)}`)}</button>
        <button type="button" className="btn btn-quiet btn-sm" disabled={busy} onClick={() => void answer(false)}>{tx("Leave them", "اتركها كما هي")}</button></div>}
    </div>
  );
}

/** Where he usually goes, learned from the days before, and the last word: a person's. */
function Areas({ d, can }: { d: Driver; can: boolean }) {
  const { tx, lang } = useT();
  const { refs, reload } = useTransport();
  const toast = useToast();
  const known = useGet<{ days: number; gap?: Gap | null; areas: { zone: string; trips: number; share: number }[] }>(`/learned/driver/${d.id}`);
  const [mine, setMine] = useState<Record<string, "own" | "never">>(d.areas ?? {});
  const [full, setFull] = useState(false);
  const put = async (zone: string, v: string) => {
    const was = mine, now = { ...mine }; if (v) now[zone] = v as "own" | "never"; else delete now[zone];
    setMine(now);
    try { await act(`/drivers/${d.id}`, { areas: now }, "PATCH"); await reload(); } catch (e) { setMine(was); toast.error((e as Error).message); }
  };
  const seen = known.data?.areas ?? [], ids = [...new Set([...Object.keys(mine), ...seen.map((a) => a.zone)])].filter((z) => refs.zone.has(z));
  const n = (z: string) => seen.find((a) => a.zone === z)?.trips ?? 0, rank = (z: string) => (mine[z] === "own" ? 2 : mine[z] === "never" ? 0 : 1);
  ids.sort((a, b) => rank(b) - rank(a) || n(b) - n(a));
  const times = (k: number) => (lang === "ar" ? (k === 1 ? "راحها مرة واحدة" : k === 2 ? "راحها مرتين" : `راحها ${num(k, lang)} ${agree(k, "", "", "مرات", "مرة")}`) : `been there ${k === 1 ? "once" : `${k} times`}`);
  const show = full ? ids : ids.slice(0, 6), others = (refs.raw.zones ?? []).filter((z) => !z.archived_at && !ids.includes(z.id));
  return (<>
    {known.data?.gap && <Block title={tx("His hours", "مواعيده")}><HoursGap g={known.data.gap} can={can} onDone={() => void known.reload()} /></Block>}
    <Block title={tx("Areas", "مناطقه")} action={known.data?.days ? <span className="text-[13px] text-muted">{tx(`from ${known.data.days} ${known.data.days === 1 ? "day" : "days"}`, `من ${known.data.days === 1 ? "يوم واحد" : known.data.days === 2 ? "يومين" : `${num(known.data.days, lang)} ${agree(known.data.days, "", "", "أيام", "يومًا")}`}`)}</span> : null}>
      {!known.data && !known.error ? <Sk w="60%" className="my-3" /> : !ids.length ? <p className="py-2 text-[13px] text-muted">{tx("Nothing is known yet.", "لا نعرف شيئًا بعد.")}</p>
        : <ul className="divide-y divide-line">{show.map((z) => <li key={z} className="flex items-center gap-3 py-2 text-[13.5px]">
          <span className={cx("min-w-0 flex-1 truncate", mine[z] === "never" ? "text-muted line-through decoration-faint" : "text-fg")}>{refs.zone.get(z)!.name}{refs.sites.length > 1 && refs.shared.length !== 1 && <span className="text-muted">{sep(lang)}{refs.site.get(refs.zone.get(z)!.site_id)?.name}</span>}</span>
          <span className="shrink-0 text-[13px] text-muted">{n(z) ? times(n(z)) : ""}</span>
          {can ? <select className="field field-sm !w-[142px] shrink-0" value={mine[z] ?? ""} aria-label={refs.zone.get(z)!.name} onChange={(e) => void put(z, e.target.value)}>
            <option value="">{tx("As he usually does", "حسب المعتاد")}</option><option value="own">{tx("His area", "منطقته")}</option><option value="never">{tx("Does not go there", "لا يذهب إليها")}</option></select>
            : mine[z] ? <span className="shrink-0">{mine[z] === "own" ? tx("His area", "منطقته") : tx("Does not go there", "لا يذهب إليها")}</span> : null}
        </li>)}</ul>}
      <div className="flex flex-wrap items-center gap-x-4 gap-y-2 pt-2">
        {ids.length > 6 && <button type="button" className="link text-[13px]" onClick={() => setFull(!full)}>{full ? tx("Show fewer", "أقل") : tx("Show all", "اعرض الكل")}</button>}
        {can && others.length > 0 && <select className="field field-sm !w-[170px]" value="" aria-label={tx("Add an area", "أضف منطقة")} onChange={(e) => e.target.value && void put(e.target.value, "own")}><option value="">{tx("Add an area", "أضف منطقة")}</option>
          {refs.sites.map((s) => { const zs = others.filter((z) => z.site_id === s.id); return zs.length ? <optgroup key={s.id} label={s.name}>{zs.map((z) => <option key={z.id} value={z.id}>{z.name}</option>)}</optgroup> : null; })}</select>}
      </div>
    </Block></>
  );
}

const Fact = ({ k, children }: { k: ReactNode; children: ReactNode }) => <div className="min-w-0"><dt className="text-[13px] text-muted">{k}</dt><dd className="mt-0.5 truncate text-fg">{children}</dd></div>;
const Block = ({ title, action, children }: { title: ReactNode; action?: ReactNode; children: ReactNode }) => <section className="mt-8"><div className="flex items-baseline justify-between border-b border-line pb-1.5"><h3 className="text-[14px] font-medium text-fg">{title}</h3>{action}</div>{children}</section>;
function Exp({ d, t }: { d?: string | null; t?: string | null }) {
  const { tx, lang } = useT();
  const e = expiry(d, tx, lang);
  if (!e && !t) return <>–</>;
  return <>{t}{t && e ? sep(lang) : ""}{e && <span className={e.tone === "bad" ? "text-bad" : e.tone === "warn" ? "text-warn" : ""}>{e.text}</span>}</>;
}
function TripLine({ t, kind, past = false }: { t: Past; kind: Kind; past?: boolean }) {
  const { tx, lang } = useT();
  const { refs } = useTransport();
  return (
    <li className="flex items-center gap-3 py-2 text-[13.5px]">
      <span className="w-[86px] shrink-0 text-muted">{shortDay(t.plan_date, lang)}</span>
      <DirMark d={t.direction} />
      <span className="w-[64px] shrink-0 tnum">{clock(t.depart_min, lang)}</span>
      {past ? <Link className="min-w-0 flex-1 truncate text-fg hover:underline" href={`/transport/trips/${t.id}`}>{refs.nameOf(t)}</Link> : <span className="min-w-0 flex-1 truncate text-fg">{refs.nameOf(t)}</span>}
      {past ? <span className={cx("shrink-0 text-[13px]", t.outcome === "missed" ? "text-bad" : t.outcome === "late" ? "text-warn" : "text-muted")}>{t.outcome === "missed" ? tx("Missed", "لم تتم") : paceText(paceOfTrip(t.outcome), t.facts?.delay_s, tx, lang)}</span> : kind === "driver" ? <Plate n={refs.bus.get(t.vehicle_id ?? "")?.no} /> : <span className="shrink-0 text-muted">{shortName(refs.driver.get(t.driver_id ?? "")?.name)}</span>}
    </li>
  );
}

/* ----------------------------------------------- preferences and notes --- */
export const PREF: Record<string, [string, string, Tone]> = { prefer: ["Preferred on", "مفضَّل على", "good"], avoid: ["Better avoided on", "يُفضَّل تجنبه على", "warn"], never: ["Not allowed on", "ممنوع على", "bad"], note: ["Note on", "ملاحظة على", "info"] };
export function PrefRow({ p, who = false }: { p: Pref; who?: boolean }) {
  const { tx, lang } = useT();
  const { refs, me, reload } = useTransport();
  const toast = useToast();
  const w = PREF[p.kind], place = p.line_id ? refs.line.get(p.line_id)?.name : refs.client.get(p.client_id ?? "")?.name;
  return (
    <li className="group flex items-start gap-3 py-2 text-[13.5px]">
      <span className="min-w-0 flex-1">
        {who && p.driver_id && <bdi className="font-medium text-fg">{refs.driver.get(p.driver_id)?.name} </bdi>}
        <span className={w[2] === "bad" ? "text-bad" : w[2] === "warn" ? "text-warn" : w[2] === "good" ? "text-accent" : "text-info"}>{place ? tx(w[0], w[1]) : tx("Note", "ملاحظة")}</span> {place}
        {p.note && <span className="block text-[13px] text-muted">{p.note}</span>}
        {p.created_by_name && <span className="block text-[13px] text-faint">{p.created_by_name}{p.created_at ? `${sep(lang)}${fmtDateTime(p.created_at, lang)}` : ""}</span>}
      </span>
      {me.can_edit && <button className="btn btn-icon btn-sm opacity-60 group-hover:opacity-100" aria-label={tx("Delete", "حذف")} onClick={async () => { try { await act(`/prefs/${p.id}`, undefined, "DELETE"); await reload(); } catch (e) { toast.error((e as Error).message); } }}><Ic n="trash" size={14} /></button>}
    </li>
  );
}
export function PrefDialog({ driver, line, client, onClose }: { driver?: string; line?: string; client?: string; onClose: () => void }) {
  const { tx } = useT();
  const { refs, reload } = useTransport();
  const [kind, setKind] = useState<Pref["kind"]>(driver ? "prefer" : "note");
  const [did, setDid] = useState(driver ?? "");
  const [on, setOn] = useState(line ? `l:${line}` : client ? `c:${client}` : "");
  const [note, setNote] = useState("");
  const [err, setErr] = useState<string | null>(null);
  const save = async () => {
    try {
      await act("/prefs", { kind, driver_id: did || null, line_id: on.startsWith("l:") ? on.slice(2) : null, client_id: on.startsWith("c:") ? on.slice(2) : null, note: note || null });
      await reload();
      onClose();
    } catch (e) { setErr((e as Error).message); }
  };
  return (
    <Dialog open onClose={onClose} title={tx("A preference or a note", "تفضيل أو ملاحظة")} footer={<div className="flex justify-end gap-2"><button className="btn btn-quiet" onClick={onClose}>{tx("Cancel", "إلغاء")}</button><button className="btn btn-primary" onClick={save}>{tx("Save", "حفظ")}</button></div>}>
      {err && <p className="note note-bad mb-3">{err}</p>}
      <Segmented value={kind} onChange={setKind} options={[{ value: "prefer", label: tx("Preferred", "مفضَّل") }, { value: "avoid", label: tx("Avoid", "تجنّبه") }, { value: "never", label: tx("Not allowed", "ممنوع") }, { value: "note", label: tx("Just a note", "ملاحظة فقط") }]} />
      <div className="mt-4 grid gap-4 sm:grid-cols-2">
        {(kind !== "note" || driver) && !driver && <Field label={tx("Driver", "السائق")}><select className="field" value={did} onChange={(e) => setDid(e.target.value)}><option value="">{tx("Choose", "اختر")}</option>{refs.drivers.map((d) => <option key={d.id} value={d.id}>{d.name}</option>)}</select></Field>}
        <Field label={tx("On", "على")} className={driver || kind === "note" ? "sm:col-span-2" : ""}><select className="field" value={on} onChange={(e) => setOn(e.target.value)}><option value="">{tx("Choose a client or a line", "اختر عميلًا أو خطًا")}</option><optgroup label={tx("Client", "العميل")}>{refs.clients.map((c) => <option key={c.id} value={`c:${c.id}`}>{c.name}</option>)}</optgroup><optgroup label={tx("Line", "الخط")}>{refs.lines.map((l) => <option key={l.id} value={`l:${l.id}`}>{l.name}</option>)}</optgroup></select></Field>
        <Field label={kind === "note" ? tx("The note", "الملاحظة") : tx("Why (optional)", "السبب (اختياري)")} className="sm:col-span-2"><textarea className="field min-h-[72px]" maxLength={400} value={note} onChange={(e) => setNote(e.target.value)} /></Field>
      </div>
      <p className="mt-3 text-[13px] text-muted">{tx("It shows as a warning in the plan and in the suggestions. It never blocks you.", "تظهر تنبيهًا في الخطة والاقتراحات، ولا تمنعك من قرارك.")}</p>
    </Dialog>
  );
}

/* ------------------------------------------------------ leave, maintenance --- */
export function LeaveDialog({ kind, ids, onClose, onDone, from }: { kind: Kind; ids: string[]; onClose: () => void; onDone: (holds: boolean) => void; from?: string }) {
  const { tx, lang } = useT();
  const { reload } = useTransport();
  const toast = useToast();
  const [a, setA] = useState(from ?? today());
  const [b, setB] = useState(from ?? today());
  const [open, setOpen] = useState(false);
  const reasons = kind === "driver" ? ["annual", "sick", "family", "no_show", "other"] : ["service", "repair", "accident", "other"];
  const [reason, setReason] = useState(reasons[0]);
  const [note, setNote] = useState("");
  const [err, setErr] = useState<string | null>(null);
  const [busy, setBusy] = useState(false);
  const save = async () => {
    setBusy(true);
    try {
      const r = await act("/absences", { kind, ids, from_date: a, to_date: open ? null : b, reason, note: note || null });
      await reload();
      toast.success(kind === "driver" ? tx("Leave saved", "سُجّلت الإجازة") : tx("Maintenance saved", "سُجّلت الصيانة"));
      const h = r.holds as Record<string, { lines: string[] }>;
      onDone(ids.length === 1 && !!h[ids[0]]?.lines.length);
    } catch (e) { setErr((e as Error).message); setBusy(false); }
  };
  const quick = [[0, tx("One day", "يوم واحد")], [1, tx("Two days", "يومان")], [6, tx("A week", "أسبوع")]] as const;
  return (
    <Dialog open onClose={onClose} title={kind === "driver" ? (ids.length > 1 ? tx(`Leave for ${ids.length} drivers`, `إجازة لعدد ${num(ids.length, lang)} سائقين`) : tx("Leave", "تسجيل إجازة")) : tx("Maintenance", "تسجيل صيانة")} footer={<div className="flex justify-end gap-2"><button className="btn btn-quiet" onClick={onClose}>{tx("Cancel", "إلغاء")}</button><button className="btn btn-primary" disabled={busy} onClick={save}>{tx("Save", "حفظ")}</button></div>}>
      {err && <p className="note note-bad mb-3">{err}</p>}
      <div className="mb-3 flex flex-wrap gap-1.5">{quick.map(([n, l]) => <button key={n} type="button" className={cx("btn btn-sm", !open && b === addDays(a, n) ? "btn-primary" : "btn-line")} onClick={() => { setOpen(false); setB(addDays(a, n)); }}>{l}</button>)}<button type="button" className={cx("btn btn-sm", open ? "btn-primary" : "btn-line")} onClick={() => setOpen(true)}>{tx("Until further notice", "حتى إشعار آخر")}</button></div>
      <div className="grid gap-4 sm:grid-cols-2">
        <Field label={tx("From", "من")}><input type="date" className="field" value={a} onChange={(e) => { if (!e.target.value) return; const n = Math.max(0, Math.round((Date.parse(b) - Date.parse(a)) / 86400000)); setA(e.target.value); setB(addDays(e.target.value, n)); }} /></Field>
        <Field label={tx("To", "إلى")}><input type="date" className="field" min={a} value={open ? "" : b} disabled={open} onChange={(e) => e.target.value && setB(e.target.value)} /></Field>
        <Field label={tx("Reason", "السبب")}><select className="field" value={reason} onChange={(e) => setReason(e.target.value)}>{reasons.map((r) => <option key={r} value={r}>{tx(...LEAVE[r])}</option>)}</select></Field>
        <Field label={tx("Note", "ملاحظة")}><input className="field" value={note} onChange={(e) => setNote(e.target.value)} maxLength={200} /></Field>
      </div>
      <p className="mt-3 text-[13px] text-muted">{tx("The lines are left empty for these days and come back by themselves after.", "تُترك خطوطه فارغة في هذه الأيام، ثم تعود إليه تلقائيًا.")}</p>
    </Dialog>
  );
}

/* --------------------------------------------------------- hand over --- */
export function HandOver({ kind, id, lines, until, away, onClose }: { kind: Kind; id: string; lines: string[]; until: string | null; away: boolean; onClose: () => void }) {
  const { tx, lang } = useT();
  const { refs, reload } = useTransport();
  const toast = useToast();
  const pool = useMemo(() => (kind === "driver" ? refs.drivers.filter((d) => d.id !== id && !refs.driverOff(d.id, today())).map((d) => ({ id: d.id, label: d.name })) : refs.buses.filter((b) => b.id !== id && !refs.busOff(b.id, today())).map((b) => ({ id: b.id, label: `${b.no}${b.seats ? ` (${num(b.seats, lang)})` : ""}` }))), [kind, id, refs, lang]);
  const free = useMemo(() => { const used = new Set(refs.lines.map((l) => (kind === "driver" ? l.default_driver_id : l.default_vehicle_id))); return new Set(pool.filter((p) => !used.has(p.id)).map((p) => p.id)); }, [pool, refs, kind]);
  const [to, setTo] = useState<Record<string, string>>({});
  const [mode, setMode] = useState<"leave" | "good">(until && !away ? "leave" : "good");
  const [busy, setBusy] = useState(false);
  const [err, setErr] = useState<string | null>(null);
  const opts = <><optgroup label={tx("Without a line of their own", "بلا خط ثابت")}>{pool.filter((p) => free.has(p.id)).map((p) => <option key={p.id} value={p.id}>{p.label}</option>)}</optgroup><optgroup label={tx("Everyone else", "الباقون")}>{pool.filter((p) => !free.has(p.id)).map((p) => <option key={p.id} value={p.id}>{p.label}</option>)}</optgroup></>;
  const go = async () => {
    setBusy(true);
    try {
      const r = await act(`/holds/${kind}/${id}/hand-over`, { to: Object.fromEntries(lines.map((l) => [l, to[l] || null])), from_date: today(), to_date: mode === "leave" ? until : null, usual: mode === "good" });
      await reload();
      toast.success(tx(`Handed over (${r.trips} coming trips)`, `تم النقل (${num(Number(r.trips), lang)} رحلات قادمة)`));
      onClose();
    } catch (e) { setErr((e as Error).message); setBusy(false); }
  };
  const left = lines.filter((l) => !to[l]).length;
  return (
    <Dialog open onClose={onClose} title={tx(`Who takes ${linesN(lines.length, "en")}?`, `من يتولى ${linesN(lines.length, lang)}؟`)} footer={<div className="flex flex-wrap items-center justify-between gap-3"><p className="text-[13px] text-muted">{left ? tx(`${linesN(left, "en")} will wait in the plan as uncovered.`, `${linesN(left, lang)} ستظهر في الخطة بلا تغطية.`) : ""}</p><div className="flex gap-2"><button className="btn btn-quiet" onClick={onClose}>{tx("Later", "لاحقًا")}</button><button className="btn btn-primary" disabled={busy} onClick={go}>{tx("Hand over", "انقل")}</button></div></div>}>
      {err && <p className="note note-bad mb-3">{err}</p>}
      {until && !away && <div className="mb-4"><Segmented value={mode} onChange={setMode} options={[{ value: "leave", label: tx(`Until ${shortDay(until, "en")}`, `حتى ${shortDay(until, lang)}`) }, { value: "good", label: tx("For good", "بشكل دائم") }]} /></div>}
      {lines.length > 1 && <Field label={tx("Everything to one", "الكل إلى واحد")} className="mb-3"><select className="field" value="" onChange={(e) => e.target.value && setTo(Object.fromEntries(lines.map((l) => [l, e.target.value])))}><option value="">{tx("Choose", "اختر")}</option>{opts}</select></Field>}
      <ul className="divide-y divide-line border-y border-line">{lines.map((l) => { const L = refs.line.get(l); return (
        <li key={l} className="grid items-center gap-2 py-2.5 sm:grid-cols-[minmax(0,1fr)_230px]"><span className="min-w-0"><span className="block truncate text-fg">{L?.name}</span><span className="block truncate text-[13px] text-muted">{refs.client.get(L?.client_id ?? "")?.name}{sep(lang)}{(refs.runsOf.get(l) ?? []).map((r) => clock(r.depart_min, lang)).join(sep(lang))}</span></span>
          <select className="field field-sm" value={to[l] ?? ""} onChange={(e) => setTo((x) => ({ ...x, [l]: e.target.value }))}><option value="">{tx("Leave it uncovered", "اتركه بلا تغطية")}</option>{opts}</select></li>); })}</ul>
    </Dialog>
  );
}

/* ---------------------------------------------------------- sign-in codes --- */
type Code = { driver_id: string; name: string; phone?: string; code?: string; text?: string; wa?: string; error?: string | { ar: string; en: string } };
export function CodeDialog({ ids, onClose, given }: { ids: string[]; onClose: () => void; given?: Code[] }) {
  const { tx, lang } = useT();
  const toast = useToast();
  const [codes, setCodes] = useState<Code[] | null>(given ?? null);
  const [busy, setBusy] = useState(false);
  const [err, setErr] = useState<string | null>(null);
  const go = async () => { setBusy(true); try { setCodes((await act("/drivers/codes", { ids })).codes as Code[]); } catch (e) { setErr((e as Error).message); } setBusy(false); };
  return (
    <Dialog open onClose={onClose} size={ids.length > 1 ? "lg" : "md"} title={tx("App sign-in code", "رمز دخول التطبيق")} footer={codes ? <div className="flex justify-end gap-2">{codes.length > 1 && <button className="btn btn-line" onClick={() => window.print()}><Ic n="print" size={15} />{tx("Print", "طباعة")}</button>}<button className="btn btn-primary" onClick={onClose}>{tx("Done", "تم")}</button></div> : <div className="flex justify-end gap-2"><button className="btn btn-quiet" onClick={onClose}>{tx("Cancel", "إلغاء")}</button><button className="btn btn-primary" disabled={busy} onClick={go}>{ids.length > 1 ? tx(`Issue ${ids.length} codes`, `إصدار ${num(ids.length, lang)} رمزًا`) : tx("Issue a code", "إصدار رمز")}</button></div>}>
      {err && <p className="note note-bad mb-3">{err}</p>}
      {!codes ? <p>{tx("The driver signs in with their mobile number and this code, once, and stays signed in. A new code stops the old one.", "يدخل السائق برقم موبايله وهذا الرمز مرة واحدة، ثم يبقى داخل التطبيق. الرمز الجديد يوقف القديم.")}</p> : codes.length === 1 && codes[0].code ? (
        <div>
          <p className="text-muted"><bdi>{codes[0].name}</bdi>{sep(lang)}<bdi dir="ltr" className="tnum">{phoneShow(codes[0].phone)}</bdi></p>
          <p className="my-3 text-[40px] font-semibold leading-none tracking-[.12em] tnum text-fg" dir="ltr">{codes[0].code}</p>
          <p className="text-[13px] text-muted">{tx("Shown once. Write it down or send it now.", "يظهر مرة واحدة. اكتبه أو أرسله الآن.")}</p>
          <div className="mt-4 flex gap-2">
            {codes[0].wa && <a className="btn btn-line" href={codes[0].wa} target="_blank" rel="noreferrer">{tx("Open in WhatsApp", "افتح في واتساب")}</a>}
            <button className="btn btn-line" onClick={() => { void navigator.clipboard.writeText(codes[0].text ?? codes[0].code!); toast.success(tx("Copied", "تم النسخ")); }}><Ic n="copy" size={15} />{tx("Copy the message", "نسخ الرسالة")}</button>
          </div>
        </div>
      ) : (
        <><p className="mb-2 text-[13px] text-muted">{tx("Shown once. Print the list or send each one now.", "تظهر مرة واحدة. اطبع القائمة أو أرسل كل رمز الآن.")}</p><table className="tbl"><tbody>{codes.map((c) => <tr key={c.driver_id}><td className="main"><bdi>{c.name}</bdi></td><td className="tnum" dir="ltr">{phoneShow(c.phone)}</td><td className="text-[16px] font-semibold tracking-[.08em] tnum" dir="ltr">{c.code ?? <span className="text-[13px] font-normal tracking-normal text-bad">{typeof c.error === "string" ? c.error : c.error?.[lang as "ar" | "en"]}</span>}</td><td className="text-end print:hidden">{c.wa && <a className="link text-[13px]" href={c.wa} target="_blank" rel="noreferrer">{tx("WhatsApp", "واتساب")}</a>}</td></tr>)}</tbody></table></>
      )}
    </Dialog>
  );
}

/* --------------------------------------------------------------- forms --- */
/** An hour. An empty one opens at a full hour that makes sense, not at the minute of now. */
function Clock({ value, first, label, maybe = false, onChange }: { value: string; first: string; label: string; maybe?: boolean; onChange: (v: string) => void }) {
  const { tx } = useT();
  return (
    <span className="relative block">
      <input type="time" className={cx("field field-sm", maybe && value && "!pe-8")} aria-label={label} value={value} onMouseDown={() => { if (!value) onChange(first); }} onChange={(e) => onChange(e.target.value)} />
      {maybe && value && <button type="button" className="absolute inset-y-0 end-1.5 flex items-center px-1 text-muted hover:text-fg" aria-label={tx("Clear", "امسح")} onClick={() => onChange("")}><Ic n="close" size={13} /></button>}
    </span>
  );
}
export function DriverForm({ d, onClose, onSaved }: { d?: Driver; onClose: () => void; onSaved?: (id: string) => void }) {
  const { tx } = useT();
  const { refs, reload } = useTransport();
  const [v, setV] = useState<Record<string, string>>({ name: d?.name ?? "", phone: phoneShow(d?.phone).replace(/ /g, ""), licence_type: d?.licence_type ?? "", licence_expiry: d?.licence_expiry ?? "", employment: d?.employment ?? "employee", contractor: d?.contractor ?? "", usual_vehicle_id: d?.usual_vehicle_id ?? "", home_name: d?.home_name ?? "", home_lat: d?.home_lat != null ? String(d.home_lat) : "", home_lng: d?.home_lng != null ? String(d.home_lng) : "", notes: d?.notes ?? "", work_text: d?.work_text ?? "", name_aliases: (d?.name_aliases ?? []).join("، ") });
  const hh = (m?: number | null) => (m == null ? "" : toInput(m));
  const [h, setH] = useState({ a: hh(d?.work_start_min), b: d?.work_start_max !== d?.work_start_min ? hh(d?.work_start_max) : "", c: hh(d?.work_end_min), d: d?.work_end_max !== d?.work_end_min ? hh(d?.work_end_max) : "" });
  const [car, setCar] = useState(!!d?.private_car);
  const sheets = refs.sites.length > 0;
  const [round, setRound] = useState(0);
  const [err, setErr] = useState<string | null>(null);
  const [busy, setBusy] = useState(false);
  const [codes, setCodes] = useState<Code | null>(null);
  const set = (k: string) => (e: { target: { value: string } }) => setV((x) => ({ ...x, [k]: e.target.value }));
  const save = async (more: boolean) => {
    setBusy(true); setErr(null);
    const { work_text, name_aliases, ...rest } = v;
    const body: Record<string, unknown> = Object.fromEntries(Object.entries(rest).map(([k, x]) => [k, x.trim() === "" ? null : x.trim()]));
    if (sheets) {
      const start = fromInput(h.a), after = (m: number | null, from: number | null) => (m !== null && from !== null && m <= from ? m + 1440 : m);   // an end at or before the start is the next morning
      const start2 = fromInput(h.b), end = after(fromInput(h.c), start);
      Object.assign(body, { work_start_min: start, work_start_max: start2 ?? start, work_end_min: end, work_end_max: after(fromInput(h.d), start) ?? end, work_text: work_text.trim() || null, name_aliases: name_aliases.split(/[\n,،;]+/).map((x) => x.trim()).filter(Boolean), private_car: car });
    }
    try {
      if (d) { await act(`/drivers/${d.id}`, body, "PATCH"); await reload(); onClose(); return; }
      const r = await act("/drivers", { ...body, with_code: true });
      await reload();
      onSaved?.((r.driver as { id: string }).id);
      if (more) { setV((x) => ({ ...x, name: "", phone: "", home_name: "", home_lat: "", home_lng: "", notes: "", usual_vehicle_id: "", licence_expiry: "" })); setRound((n) => n + 1); document.getElementById("dr-name")?.focus(); }
      else if (r.code) setCodes(r.code as Code);
      else onClose();
    } catch (e) { setErr((e as Error).message); }
    setBusy(false);
  };
  if (codes) return <CodeDialog ids={[codes.driver_id]} given={[codes]} onClose={onClose} />;
  return (
    <Dialog open onClose={onClose} title={d ? tx("Driver's details", "بيانات السائق") : tx("New driver", "سائق جديد")} footer={<div className="flex justify-end gap-2"><button className="btn btn-quiet" onClick={onClose}>{tx("Cancel", "إلغاء")}</button>{!d && <button className="btn btn-line" disabled={busy || !v.name.trim()} onClick={() => save(true)}>{tx("Save and add another", "حفظ وإضافة آخر")}</button>}<button className="btn btn-primary" disabled={busy || !v.name.trim()} onClick={() => save(false)}>{d ? tx("Save", "حفظ") : tx("Save and issue a code", "حفظ وإصدار رمزه")}</button></div>}>
      {err && <p className="note note-bad mb-3">{err}</p>}
      <form className="grid gap-4 sm:grid-cols-2" onSubmit={(e) => { e.preventDefault(); void save(!d); }}>
        <Field label={tx("Name", "الاسم")}><input id="dr-name" autoFocus className="field" value={v.name} onChange={set("name")} maxLength={120} /></Field>
        <Field label={tx("Mobile", "الموبايل")} hint={tx("It is what they sign in with.", "يدخل به إلى التطبيق.")}><input className="field tnum" dir="ltr" inputMode="tel" value={v.phone} onChange={set("phone")} placeholder="010" /></Field>
        <Field label={tx("Licence", "نوع الرخصة")}><select className="field" value={v.licence_type} onChange={set("licence_type")}><option value="">–</option>{Object.entries(LICENCE).map(([k, w]) => <option key={k} value={k}>{tx(...w)}</option>)}</select></Field>
        <Field label={tx("Licence expires", "انتهاء الرخصة")}><input type="date" className="field" value={v.licence_expiry} onChange={set("licence_expiry")} /></Field>
        <Field label={tx("Usual bus", fleet(refs).usual)}><select className="field" value={v.usual_vehicle_id} onChange={set("usual_vehicle_id")}><option value="">–</option>{refs.buses.map((b) => <option key={b.id} value={b.id}>{b.no}</option>)}</select></Field>
        <Field label={sheets ? tx("The bus sleeps at", fleet(refs).sleeps) : tx("Lives in", "السكن")} hint={v.home_lat && d?.home_approx && Number(v.home_lat) === d.home_lat ? tx("On the map, but only roughly.", "محدد على الخريطة بشكل تقريبي.") : v.home_lat ? tx("Placed on the map, used to find who is nearest.", "حُدد مكانه على الخريطة، ويُستخدم لمعرفة الأقرب.") : tx("Pick it from the list, so it counts when looking for the nearest.", "اختره من القائمة ليُحسب عند البحث عن الأقرب.")}><PlaceSearch key={round} value={v.home_name} placeholder={tx("Area or street", "المنطقة أو الشارع")} onText={(t) => setV((x) => ({ ...x, home_name: t, home_lat: "", home_lng: "" }))} onPick={(r) => setV((x) => ({ ...x, home_name: r.name, home_lat: String(r.center[1]), home_lng: String(r.center[0]) }))} /></Field>
        {sheets && <>
          <div className="sm:col-span-2"><span className="lbl">{tx("Shift hours", "ساعات الورديات")}</span>
            <div className="grid grid-cols-[auto_1fr_auto_1fr] items-center gap-x-2.5 gap-y-2 text-[14px] text-muted sm:max-w-[420px]">
              <span>{tx("From", "من")}</span><Clock label={tx("Starts at", "يبدأ")} first="09:00" value={h.a} onChange={(a) => setH((x) => ({ ...x, a }))} /><span>{tx("or", "أو")}</span><Clock maybe label={tx("Or starts at", "أو يبدأ")} first={h.a || "09:00"} value={h.b} onChange={(b) => setH((x) => ({ ...x, b }))} />
              <span>{tx("To", "إلى")}</span><Clock label={tx("Ends at", "ينتهي")} first="21:00" value={h.c} onChange={(c) => setH((x) => ({ ...x, c }))} /><span>{tx("or", "أو")}</span><Clock maybe label={tx("Or ends at", "أو ينتهي")} first={h.c || "21:00"} value={h.d} onChange={(d) => setH((x) => ({ ...x, d }))} />
            </div>
            {d?.hours_guess && <p className="mt-1.5 text-[13px] text-warn">{tx("These hours come from the lists, the company has not confirmed them. Saving confirms them.", "هذه الساعات مأخوذة من القوائم ولم تؤكدها الشركة. الحفظ يعني أنك راجعتها.")}</p>}
            <p className="mt-1.5 text-[13px] text-muted">{tx("“8 to 8” is from the 8 AM arrival to the 8 PM departure, not from leaving home. “Or” is only for “8 or 9”, and an end before the start is the next morning.", "«٨ إلى ٨» تعني من حضور ٨ ص إلى انصراف ٨ م، وليس من خروجه من البيت. «أو» فقط إذا كان الموعد «٨ أو ٩»، والنهاية قبل البداية تعني صباح اليوم التالي.")}</p></div>
          <Field label={tx("The hours in your words", "الساعات بكلماتك")}><input className="field" value={v.work_text} maxLength={120} onChange={set("work_text")} /></Field>
          <Field label={tx("Other spellings of the name", "كتابات أخرى للاسم")}><input className="field" value={v.name_aliases} onChange={set("name_aliases")} /></Field>
          <label className="flex cursor-pointer items-center gap-2.5 text-[14px] sm:col-span-2"><Switch checked={car} label={tx("Drives a private car", fleet(refs).drivesCar)} onChange={setCar} />{tx("Drives a private car", fleet(refs).drivesCar)}</label>
        </>}
        <Field label={tx("Works as", "جهة العمل")}><select className="field" value={v.employment} onChange={set("employment")}><option value="employee">{tx("Company driver", "سائق الشركة")}</option><option value="subcontractor">{tx("Subcontractor", "متعاقد")}</option></select></Field>
        {v.employment === "subcontractor" && <Field label={tx("Contractor", "اسم المقاول")}><input className="field" value={v.contractor} onChange={set("contractor")} /></Field>}
        <Field label={tx("Notes", "ملاحظات")} className="sm:col-span-2"><textarea className="field min-h-[60px]" value={v.notes} onChange={set("notes")} /></Field>
        <button type="submit" hidden />
      </form>
    </Dialog>
  );
}

export function BusForm({ b, onClose }: { b?: Bus; onClose: () => void }) {
  const { tx } = useT();
  const { refs, reload } = useTransport();
  const mates = refs.driversOf(b?.id), many = mates.length > 1;               // a shared bus is changed from each driver
  const own = mates[0]?.id ?? "";
  const [v, setV] = useState<Record<string, string>>({ no: b?.no ?? "", plate: b?.plate ?? "", seats: b?.seats ? String(b.seats) : "", model: b?.model ?? "", ownership: b?.ownership ?? "owned", contractor: b?.contractor ?? "", licence_expiry: b?.licence_expiry ?? "" });
  const [who, setWho] = useState(own);
  const [err, setErr] = useState<string | null>(null);
  const [busy, setBusy] = useState(false);
  const set = (k: string) => (e: { target: { value: string } }) => setV((x) => ({ ...x, [k]: e.target.value }));
  const save = async (more: boolean) => {
    setBusy(true); setErr(null);
    const body = { ...Object.fromEntries(Object.entries(v).map(([k, x]) => [k, x.trim() === "" ? null : x.trim()])), seats: v.seats ? Number(v.seats) : null };
    try {
      const r = b ? await act(`/vehicles/${b.id}`, body, "PATCH") : await act("/vehicles", body);
      if (who !== own) { if (own) await act(`/drivers/${own}`, { usual_vehicle_id: null }, "PATCH"); if (who) await act(`/drivers/${who}`, { usual_vehicle_id: r.id }, "PATCH"); }
      await reload();
      if (more) { setV((x) => ({ ...x, no: "", plate: "", licence_expiry: "" })); setWho(""); document.getElementById("bus-no")?.focus(); } else onClose();
    } catch (e) { setErr((e as Error).message); }
    setBusy(false);
  };
  return (
    <Dialog open onClose={onClose} title={b ? tx(`Bus ${b.no}`, `${fleet(refs).the} ${b.no}`) : tx("New bus", fleet(refs).fresh)} footer={<div className="flex justify-end gap-2"><button className="btn btn-quiet" onClick={onClose}>{tx("Cancel", "إلغاء")}</button>{!b && <button className="btn btn-line" disabled={busy || !v.no.trim()} onClick={() => save(true)}>{tx("Save and add another", "حفظ وإضافة أخرى")}</button>}<button className="btn btn-primary" disabled={busy || !v.no.trim()} onClick={() => save(false)}>{tx("Save", "حفظ")}</button></div>}>
      {err && <p className="note note-bad mb-3">{err}</p>}
      <form className="grid gap-4 sm:grid-cols-2" onSubmit={(e) => { e.preventDefault(); void save(!b); }}>
        <Field label={tx("Number", `رقم ${fleet(refs).the}`)}><input id="bus-no" autoFocus className="field" value={v.no} onChange={set("no")} /></Field>
        <Field label={tx("Plate", "اللوحة")}><input className="field" value={v.plate} onChange={set("plate")} placeholder="س ص ع 1234" /></Field>
        <Field label={tx("Seats", "عدد المقاعد")}><input className="field" inputMode="numeric" value={v.seats} onChange={(e) => setV((x) => ({ ...x, seats: e.target.value.replace(/[٠-٩]/g, (c) => String("٠١٢٣٤٥٦٧٨٩".indexOf(c))).replace(/\D/g, "") }))} /></Field>
        <Field label={tx("Model", "الطراز")}><input className="field" value={v.model} onChange={set("model")} /></Field>
        <Field label={tx("Licence expires", "انتهاء الرخصة")}><input type="date" className="field" value={v.licence_expiry} onChange={set("licence_expiry")} /></Field>
        <Field label={many ? tx("Usual drivers", "السائقون المعتادون") : tx("Usual driver", "السائق المعتاد")}>{many ? <p className="py-2 text-[14px] text-body">{mates.map((d) => d.name).join(" + ")}</p> : <select className="field" value={who} onChange={(e) => setWho(e.target.value)}><option value="">–</option>{refs.drivers.map((d) => <option key={d.id} value={d.id}>{d.name}</option>)}</select>}</Field>
        <Field label={tx("Owner", "الملكية")}><select className="field" value={v.ownership} onChange={set("ownership")}><option value="owned">{tx("The company", "الشركة")}</option><option value="subcontractor">{tx("Subcontractor", "متعاقد")}</option></select></Field>
        {v.ownership === "subcontractor" && <Field label={tx("Contractor", "اسم المقاول")}><input className="field" value={v.contractor} onChange={set("contractor")} /></Field>}
        <button type="submit" hidden />
      </form>
    </Dialog>
  );
}
