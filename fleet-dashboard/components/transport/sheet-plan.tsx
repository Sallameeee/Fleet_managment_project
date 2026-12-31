"use client";

// The plan of a company whose work sites send a sheet of people every day. The
// day is a list of hours; opening one shows its trips, and opening a trip shows
// what can be done with it. Hundreds of trips stay light because an hour draws
// its trips only when it is open.

import { useCallback, useEffect, useMemo, useRef, useState } from "react";
import Link from "next/link";
import { usePathname, useRouter, useSearchParams } from "next/navigation";
import { Bus as Plate, Confirm, Dialog, Drawer, Empty, ErrorNote, Field, Ic, Menu, PageHeader, Popover, SearchBox, Segmented, Sk, Tabs, cx, num } from "@/components/ui";
import { useT } from "@/lib/i18n";
import { fmtDateTime } from "@/lib/time";
import { useToast } from "@/lib/toast";
import { act as send, addDays, alive, clock, dayName, fold, fromInput, match, today, toInput, type Change, type Dir, type Refs, type Row } from "@/lib/transport";
import type { Head } from "./dispatch";
import { PersonDrawer } from "./person";
import { giveBus, giveDriver, useWithBus } from "./picker";
import { groupsOf, SlotButton, unsentRow, type PlanActions } from "./plan-row";
import { PublishDialog } from "./plan-publish";
import { DriverMessage, ExtraDialog, HistoryDrawer } from "./plan-tools";
import { AnswerDialog, UploadDialog, hourText, type Import } from "./sheet";
import { useGet, useInsights, usePlan, useTransport, type Plan } from "./store";
import { agree, dirWord, issueText, issueTone, peopleN, rowsN, tripsN } from "./words";

const sep = (l: string) => (l === "ar" ? "، " : ", ");
/** The hour people know a trip by: when their shift begins or ends. A line's trip has only its own time. */
const hourOf = (r: Row) => r.shift_min ?? Math.floor(r.depart_min / 60) * 60;
const kindOf = (r: Row, few: number) => r.vehicle_kind ?? (r.expected != null && r.expected < few ? "car" : "bus");

type Open = null | "upload" | "add" | "copy" | "history" | "publish" | "line" | "answer" | { trip: string } | { undo: Import } | { person: ["driver" | "vehicle", string] } | { message: string };

export function SheetPlan() {
  const { tx, lang } = useT();
  const { refs, me } = useTransport();
  const toast = useToast();
  const router = useRouter(), path = usePathname(), params = useSearchParams();
  const now = today(), next = today(1);
  const day = /^\d{4}-\d{2}-\d{2}$/.test(params.get("day") ?? "") ? params.get("day")! : next;
  const plan = usePlan(day);
  const sheets = useGet<{ sheets: Import[] }>(`/sheets/day/${day}`);
  const shared = useGet<{ plans: Head[] }>(`/dispatch/${day}`);              // the proposals made for this day
  const ins = useInsights(day, 0);
  const [withBus, setWithBus] = useWithBus();
  const [picked, setDir] = useState<Dir | null>(null);
  const [atSite, setSite] = useState<string | null>(null);
  const [q, setQ] = useState(params.get("q") ?? "");
  const [shut, setShut] = useState<Record<string, boolean>>({});          // hours a person opened or closed
  const [open, setOpen] = useState<Open>(params.get("upload") && me.can_edit ? "upload" : null);
  const past = day < now, edit = me.can_edit && !past;
  const go = useCallback((d: string) => router.replace(`${path}?day=${d}`, { scroll: false }), [router, path]);
  useEffect(() => { setShut({}); setDir(null); }, [day]);
  const fresh = useCallback(() => { void plan.reload(); void sheets.reload(); }, [plan, sheets]);

  // the day opens on the site the system hands out; the others are one press away
  const ours = refs.shared, site = atSite ?? (ours.length === 1 && refs.sites.length > 1 && plan.rows.some((r) => r.site_id === ours[0].id) ? ours[0].id : "");
  const here = plan.rows.filter((r) => alive(r) && (!site || r.site_id === site)), arr = here.filter((r) => r.direction === "in").length, dep = here.length - arr;
  const dir: Dir = picked ?? (arr || !dep ? "in" : "out");                 // a day may hold only the morning departures of the sheet before it
  const inSite = useMemo(() => plan.rows.filter((r) => !site || r.site_id === site), [plan.rows, site]);
  const found = useMemo(() => { const s = fold(q); return !s ? inSite : inSite.filter((r) => match(fold(`${refs.nameOf(r)} ${refs.forOf(r)} ${refs.driver.get(r.driver_id ?? "")?.name ?? ""} ${refs.bus.get(r.vehicle_id ?? "")?.no ?? ""}`), s) > 0); }, [inSite, q, refs]);
  const hours = useMemo(() => {
    const by = new Map<number, Row[]>();
    for (const r of found) if (r.direction === dir) { const h = hourOf(r); if (by.has(h)) by.get(h)!.push(r); else by.set(h, [r]); }
    return [...by].sort((a, b) => a[0] - b[0]).map(([h, rs]) => ({ h, rs: rs.sort((a, b) => Number(!alive(a)) - Number(!alive(b)) || refs.nameOf(a).localeCompare(refs.nameOf(b), "ar") || (b.expected ?? 0) - (a.expected ?? 0)) }));
  }, [found, dir, refs]);
  const few = hours.reduce((n, x) => n + x.rs.length, 0) <= 40;            // a short list, or a search, needs no opening
  const isOpen = (h: number) => shut[`${dir}${h}`] ?? few;
  // who has a driver is said of the sites the system hands out, unless the person is looking at another one
  const part = !site && ours.length < refs.sites.length, on = inSite.filter(alive), mine = part ? on.filter((r) => !r.site_id || ours.some((s) => s.id === r.site_id)) : on;
  const given = mine.filter((r) => r.driver_id).length, bare = mine.filter((r) => !r.driver_id && !r.outside).length, hidden = q ? found.filter((r) => r.direction !== dir).length : 0;
  const asks = (sheets.data?.sheets ?? []).filter((s) => s.open?.length && (!atSite || s.site_id === atSite));
  const askN = asks.reduce((n, s) => n + s.counts.ask_rows, 0);
  const lineRows = plan.rows.filter((r) => r.run_id);

  const live = useRef({ plan, withBus, refs });
  live.current = { plan, withBus, refs };
  const act = useMemo<PlanActions>(() => {
    const L = () => live.current, no = () => undefined;
    const swapped = (rs?: Row[]) => (rs ? tx(`Swapped with ${L().refs.nameOf(rs[0])}`, `تم التبديل مع ${L().refs.nameOf(rs[0])}`) : undefined);
    const put = (x: { changes: Change[]; swapped?: Row[] }) => void L().plan.change(x.changes, { scope: "day", source: x.swapped ? "swap" : "manual", say: swapped(x.swapped) });
    return {
      // a driver chosen here is a person's decision: it is fixed, and a new proposal does not touch it
      driver: (take, id) => { const x = giveDriver(L().refs, L().plan.rows, take, id, L().plan.day, L().withBus), mine = new Set(take.map((r) => r.id)); put({ ...x, changes: x.changes.map((c) => ("id" in c && mine.has(c.id!) ? { ...c, set: { ...c.set, locked: !!id } } : c)) }); },
      bus: (take, id) => put(giveBus(L().plan.rows, take, id)),
      time: no, accept: no, note: no, drop: no, history: no, lock: no, cancel: no, restore: no,
      person: (kind, id) => setOpen({ person: [kind, id] }),
      save: (c, say) => void L().plan.change(c, { scope: "day", say }),
    };
    // eslint-disable-next-line react-hooks/exhaustive-deps
  }, [lang]);

  const title = day === next ? tx("Tomorrow's plan", "خطة الغد") : day === now ? tx("Today's plan", "خطة اليوم") : tx("Plan", "الخطة");
  const head = (
    <span className="flex flex-wrap items-center gap-x-2">
      <button type="button" className="btn btn-icon btn-sm" onClick={() => go(addDays(day, -1))} aria-label={tx("Previous day", "اليوم السابق")}><Ic n="back" size={16} flip /></button>
      <Popover align="start" className="p-3" trigger={({ toggle, ref }) => <button ref={ref} type="button" onClick={toggle} className="tr-cell px-1.5 text-fg">{dayName(day, lang)}<Ic n="chevron" size={14} className="text-faint" /></button>}>
        {(close) => <input autoFocus type="date" className="field" value={day} onChange={(e) => { if (e.target.value) { go(e.target.value); close(); } }} />}
      </Popover>
      <button type="button" className="btn btn-icon btn-sm" onClick={() => go(addDays(day, 1))} aria-label={tx("Next day", "اليوم التالي")}><Ic n="next" size={16} flip /></button>
      {day !== next && <button className="link text-[13px]" onClick={() => go(next)}>{tx("Tomorrow", "الغد")}</button>}
      {day !== now && <button className="link text-[13px]" onClick={() => go(now)}>{tx("Today", "اليوم")}</button>}
    </span>
  );
  const props = (shared.data?.plans ?? []).filter((p) => p.kind === "day" && p.plan_date === day && p.status !== "cancelled"), last = props[0], used = props.some((p) => p.applied_at && !p.undone_at);
  const toShare = edit && on.length > 0 && plan.rows.some((r) => alive(r) && !r.driver_id && ours.some((s) => s.id === r.site_id)) && !!shared.data;
  const share = toShare && <Link className={cx("btn", used && last?.status === "done" ? "btn-line" : "btn-primary")} href={`/transport/plan/drivers?day=${day}`}>{last && (last.status === "queued" || last.status === "running") ? tx("Drivers are being shared out", "التوزيع قيد التجهيز") : last?.status === "done" && !last.applied_at ? tx("Review the proposed drivers", "راجع التوزيع المقترح") : used ? tx("The applied proposal", "التوزيع المطبّق") : tx("Share out the drivers", "وزّع على السائقين")}</Link>;
  const upload = me.can_edit && <button className={cx("btn", toShare ? "btn-line" : "btn-primary")} onClick={() => setOpen("upload")}><Ic n="upload" size={16} />{tx("Upload the sheet", "ارفع الشيت")}</button>;
  const add = edit && <button className="btn btn-line" onClick={() => setOpen("add")}>{tx("Add a trip", "إضافة رحلة")}</button>;
  const none = !plan.loading && !plan.rows.length && !plan.error;
  const trip = open && typeof open === "object" && "trip" in open ? plan.byId.get(open.trip) : undefined;
  const slot = { refs, rows: plan.rows, day, ins, act, withBus, setWithBus };

  return (
    <>
      <PageHeader title={title} meta={head} actions={none ? undefined : <>{upload}{share}</>} />
      {plan.error && <ErrorNote onRetry={() => void plan.reload()}>{plan.error}</ErrorNote>}

      {askN > 0 && (
        <div className="note note-warn mb-6 items-center"><Ic n="warn" size={17} />
          <span className="min-w-0 flex-1">{tx(`${rowsN(askN, "en")} ${askN === 1 ? "needs" : "need"} you, from `, `${rowsN(askN, lang)} ${agree(askN, "يحتاج", "يحتاجان", "تحتاج", "يحتاج")} قرارك، من `)}{asks.length === 1 ? tx(`the ${refs.site.get(asks[0].site_id)?.name} sheet`, `شيت ${refs.site.get(asks[0].site_id)?.name}`) : tx(`${asks.length} sheets`, asks.length === 2 ? "شيتين" : `${num(asks.length, lang)} شيتات`)}{asks.length === 1 && asks[0].sheet_date !== day ? `${sep(lang)}${dayName(asks[0].sheet_date, lang, { day: "numeric", month: "long" })}` : ""}</span>
          {me.can_edit && <button className="btn btn-line btn-sm" onClick={() => setOpen("answer")}>{tx("Answer", "أجب عنها")}</button>}
        </div>
      )}

      {plan.loading ? <div className="space-y-5 pt-1"><Sk w={320} h={22} />{[1, 2, 3, 4, 5, 6].map((i) => <Sk key={i} w={`${92 - i * 5}%`} h={16} />)}</div>
        : none ? <Empty className="tr-none" title={past ? tx("There was no plan on this day", "لم تكن هناك خطة في هذا اليوم") : tx("No sheet for this day yet", "لم يُرفع شيت لهذا اليوم بعد")} action={<>{upload}{add}</>}>{past ? null : tx("Upload the Excel sheet you get from the site. Its people become the day's trips.", "ارفع شيت Excel الذي يصلك من الموقع، فيتحول الموظفون إلى رحلات اليوم.")}</Empty> : <>
        <div className="mb-6">
          {refs.sites.length > 1 && <h2 className="t-sec mb-1.5">{refs.site.get(site)?.name ?? tx("All sites", "كل المواقع")}</h2>}
          <p className="t-lead">{tripsN(on.length, lang)}<span className="text-muted">{lang === "ar" ? "، " : ", "}{!arr ? tx("all departures", "كلها انصراف") : !dep ? tx("all arrivals", "كلها حضور") : tx(`${num(arr, "en")} arrivals and ${num(dep, "en")} departures`, `${num(arr, lang)} حضور و${num(dep, lang)} انصراف`)}</span></p>
          <p className="mt-1 text-[13.5px] text-muted">{part && mine.length > 0 && tx(`${ours.map((s) => s.name).join(" and ")}: `, `${ours.map((s) => s.name).join(" و")}: `)}{!given ? tx("Not given to drivers yet.", "لم تُوزّع على السائقين بعد.") : !bare ? tx("Every trip has a driver.", "لكل رحلة سائق.") : tx(`${num(given, "en")} have a driver, ${num(bare, "en")} do not.`, `${num(given, lang)} لها سائق، و${num(bare, lang)} بلا سائق.`)}</p>
        </div>

        <Tabs className="mb-4" value={dir} onChange={setDir} tabs={(["in", "out"] as Dir[]).map((d) => ({ value: d, label: d === "in" ? tx("Arrivals", "الحضور") : tx("Departures", "الانصراف"), n: d === "in" ? arr : dep }))} />
        <div className="tr-bar !mb-5">
          <SearchBox value={q} onChange={setQ} placeholder={tx("Zone, driver or bus", "منطقة أو سائق أو حافلة")} className="w-full sm:w-[260px]" />
          {refs.sites.length > 1 && (refs.sites.length <= 3 ? <Segmented value={site} onChange={setSite} label={tx("Work site", "موقع العمل")} options={[{ value: "", label: tx("All sites", "كل المواقع") }, ...refs.sites.map((s) => ({ value: s.id, label: s.name }))]} />
            : <select className="field !w-[180px]" value={site} onChange={(e) => setSite(e.target.value)} aria-label={tx("Work site", "موقع العمل")}><option value="">{tx("All sites", "كل المواقع")}</option>{refs.sites.map((s) => <option key={s.id} value={s.id}>{s.name}</option>)}</select>)}
          <span className="flex-1" />
          {edit && plan.canUndo && <button className="btn btn-quiet" onClick={() => void plan.undo()} title={tx("Undo (Ctrl Z)", "تراجع (Ctrl Z)")}>{tx("Undo", "تراجع")}</button>}
          <button className="btn btn-line" onClick={() => setOpen("copy")}><Ic n="copy" size={15} />{tx("Copy the list", "انسخ القائمة")}</button>
          <Menu label={tx("More tools", "أدوات أخرى")} width={250} button={<>{tx("More", "المزيد")}<Ic n="chevron" size={14} /></>} items={[
            edit && { label: tx("Add a trip", "إضافة رحلة"), icon: "plus", onClick: () => setOpen("add") },
            edit && refs.lines.length > 0 && { label: tx("Extra trip on a line", "رحلة إضافية على خط"), icon: "route", onClick: () => setOpen("line") },
            edit && lineRows.length > 0 && { label: tx("Publish the lines", "نشر رحلات الخطوط"), icon: "mail", onClick: () => setOpen("publish") },
            !toShare && props.length > 0 && { label: tx("Proposed drivers", "التوزيع المقترح"), icon: "people", onClick: () => router.push(`/transport/plan/drivers?day=${day}`) },
            { label: tx("What was changed, and by whom", "ما تغيّر، ومن غيّره"), icon: "clock", onClick: () => setOpen("history") },
          ]} />
        </div>

        {hours.length > 0 && <div className="mb-1 flex items-center justify-between text-[13px] text-muted"><span>{dir === "in" ? tx("By the hour the shift starts", "حسب ساعة بدء الوردية") : tx("By the hour the shift ends", "حسب ساعة نهاية الوردية")}</span>
          {hours.length > 1 && <button className="link" onClick={() => { const all = hours.every((x) => isOpen(x.h)); setShut(Object.fromEntries(hours.map((x) => [`${dir}${x.h}`, !all]))); }}>{hours.every((x) => isOpen(x.h)) ? tx("Close all", "أغلق الكل") : tx("Open all", "افتح الكل")}</button>}</div>}
        <div className="border-b border-line">
          {hours.map(({ h, rs }) => <Hour key={`${dir}${h}`} {...{ h, rs, slot, edit, plan }} showSite={!site && refs.sites.length > 1} open={isOpen(h)} onOpen={() => setShut((s) => ({ ...s, [`${dir}${h}`]: !isOpen(h) }))} onTrip={(id) => setOpen({ trip: id })} />)}
        </div>
        {!hours.length && <p className="py-8 text-muted">{q ? tx("No trip matches here.", "لا توجد رحلة مطابقة هنا.") : dir === "in" ? tx("No arrivals.", "لا توجد رحلات حضور.") : tx("No departures.", "لا توجد رحلات انصراف.")}</p>}
        {hidden > 0 && <button className="link mt-3 text-[13.5px]" onClick={() => setDir(dir === "in" ? "out" : "in")}>{dir === "in" ? tx(`${tripsN(hidden, "en")} more in the departures`, `${tripsN(hidden, lang)} أخرى في الانصراف`) : tx(`${tripsN(hidden, "en")} more in the arrivals`, `${tripsN(hidden, lang)} أخرى في الحضور`)}</button>}

        {!!sheets.data?.sheets.length && <Uploads list={sheets.data.sheets} day={day} can={me.can_edit} onUndo={(s) => setOpen({ undo: s })} />}
      </>}

      {open === "upload" && <UploadDialog onClose={() => setOpen(null)} onSaved={(d) => { if (d === day) fresh(); else go(d); }} />}
      {open === "add" && <AddDialog plan={plan} start={{ site, dir }} onClose={() => setOpen(null)} />}
      {open === "line" && <ExtraDialog plan={plan} onClose={() => setOpen(null)} />}
      {open === "copy" && <CopyList rows={plan.rows} day={day} site={site} onClose={() => setOpen(null)} />}
      {open === "history" && <HistoryDrawer day={day} plan={plan} onClose={() => setOpen(null)} />}
      {open === "publish" && <PublishDialog plan={plan} groups={groupsOf(lineRows, refs, plan.issues, fold)} open only={lineRows.filter(unsentRow).map((r) => r.id)} onClose={() => setOpen(null)} onDone={() => toast.success(tx("Published", "تم النشر"))} />}
      {trip && <TripDrawer key={trip.id} r={trip} {...{ plan, slot, edit }} onClose={() => setOpen(null)} />}
      {open === "answer" && asks.length > 0 && <AnswerDialog list={asks} onClose={() => setOpen(null)} onDone={fresh} />}
      {open && typeof open === "object" && "undo" in open && <UndoSheet s={open.undo} onClose={() => setOpen(null)} onDone={fresh} />}
      {open && typeof open === "object" && "message" in open && <DriverMessage day={day} did={open.message} kind="publish" plan={plan} onClose={() => setOpen(null)} />}
      {open && typeof open === "object" && "person" in open && <PersonDrawer kind={open.person[0]} id={open.person[1]} onClose={() => setOpen(null)} />}
    </>
  );
}

/* ---------------------------------------------------------------- the list --- */
type Slot = { refs: Refs; rows: Row[]; day: string; ins: ReturnType<typeof useInsights>; act: PlanActions; withBus: boolean; setWithBus: (v: boolean) => void };

function Hour({ h, rs, slot, edit, plan, showSite, open, onOpen, onTrip }: { h: number; rs: Row[]; slot: Slot; edit: boolean; plan: Plan; showSite: boolean; open: boolean; onOpen: () => void; onTrip: (id: string) => void }) {
  const { tx, lang } = useT();
  const on = rs.filter(alive), people = on.reduce((n, r) => n + (r.expected ?? 0), 0), given = on.filter((r) => r.driver_id).length;
  return (
    <section className="border-t border-line">
      <button type="button" className="flex min-h-[54px] w-full items-center gap-x-4 text-start hover:bg-hover" aria-expanded={open} onClick={onOpen}>
        <span className="w-[92px] shrink-0 text-[15px] font-semibold tnum text-fg">{clock(h, lang)}</span>
        <span className="min-w-0 flex-1 truncate text-[14px] text-body">{tripsN(on.length, lang)}{people > 0 && <span className="text-muted">{sep(lang)}{peopleN(people, lang)}</span>}{h >= 1440 && <span className="text-muted">{sep(lang)}{tx("after midnight", "بعد منتصف الليل")}</span>}</span>
        {given > 0 && <span className="shrink-0 text-[13px] text-muted">{given === on.length ? <span className="inline-flex items-center gap-1.5"><Ic n="check" size={14} className="text-accent" />{tx("all have drivers", "لها سائقون")}</span> : tx(`${num(given, "en")} of ${num(on.length, "en")} have drivers`, `${num(given, lang)} من ${num(on.length, lang)} بسائق`)}</span>}
        <Ic n="chevron" size={16} className={cx("shrink-0 text-muted transition-transform", open && "rotate-180")} />
      </button>
      {open && <ul className="pb-3">{rs.map((r) => <Trip key={r.id} {...{ r, slot, edit, plan, showSite, onTrip }} />)}</ul>}
    </section>
  );
}

function Trip({ r, slot, edit, plan, showSite, onTrip }: { r: Row; slot: Slot; edit: boolean; plan: Plan; showSite: boolean; onTrip: (id: string) => void }) {
  const { tx, lang } = useT();
  const { refs } = slot, gone = !alive(r), can = edit && !gone;
  const bad = (plan.issues[r.id] ?? []).find((i) => !i.ok && !["no_driver", "no_bus"].includes(i.code));
  const few = refs.raw.settings.sheet?.bus_from ?? 3;
  const sub = [showSite && refs.forOf(r), gone ? tx("cancelled", "ملغاة") : r.direction === "in" || r.depart_min !== r.shift_min ? tx(`leaves ${r.duration_est ? "about " : ""}${clock(r.depart_min, "en")}`, `تتحرك ${r.duration_est ? "نحو " : ""}${clock(r.depart_min, lang)}`) : "", r.note].filter(Boolean).join(sep(lang));
  const d = refs.driver.get(r.driver_id ?? ""), b = refs.bus.get(r.vehicle_id ?? "");
  const driver = d ? <><bdi className="truncate text-fg">{d.name}</bdi>{r.locked && <Ic n="lock" size={12} className="shrink-0 text-faint" />}</> : r.outside ? <span className="text-body">{tx("From outside", "من الخارج")}</span> : <span className="text-muted">{can ? tx("Choose a driver", "اختر سائقًا") : tx("No driver", "بلا سائق")}</span>;
  const bus = b ? <Plate n={b.no} /> : <span className="text-muted">{can ? tx("Choose a bus", "اختر حافلة") : "–"}</span>;
  return (
    <li className={cx("tr-trip", gone && "opacity-60", plan.fresh.has(r.id) && "is-fresh")}>
      <button type="button" className="z min-w-0 rounded-[5px] text-start" onClick={() => onTrip(r.id)}>
        <span className={cx("block truncate font-medium text-fg hover:underline", gone && "line-through decoration-faint")}>{refs.nameOf(r)}</span>
        {sub && <span className="block truncate text-[13px] text-muted">{sub}</span>}
      </button>
      <span className="n text-[14px] text-body tnum">{r.expected != null ? peopleN(r.expected, lang) : "–"}</span>
      <span className="k text-[14px] text-muted">{kindOf(r, few) === "car" ? tx("Private car", "سيارة خاصة") : tx("Bus", "حافلة")}</span>
      <span className="d min-w-0 text-[14px]">{can ? <SlotButton {...slot} kind="driver" all={[r]} start={[r]}>{driver}</SlotButton> : driver}
        {bad && <span className={cx("block truncate text-[13px]", issueTone(bad) === "bad" ? "text-bad" : "text-warn")}>{issueText(bad, refs, plan.byId, tx, lang)}</span>}</span>
      <span className="b text-[14px]">{can ? <SlotButton {...slot} kind="bus" all={[r]} start={[r]}>{bus}</SlotButton> : bus}</span>
    </li>
  );
}

/* ---------------------------------------------------------------- one trip --- */
function TripDrawer({ r, plan, slot, edit, onClose }: { r: Row; plan: Plan; slot: Slot; edit: boolean; onClose: () => void }) {
  const { tx, lang } = useT();
  const { refs } = slot, gone = !alive(r), can = edit && !gone && !r.trip_id;
  const cfg = refs.raw.settings.sheet, n = r.expected ?? 0;
  const [mode, setMode] = useState<null | "split" | "join">(null);
  const [two, setTwo] = useState(Math.floor(n / 2));
  const [busy, setBusy] = useState(false);
  const mates = plan.rows.filter((x) => x.id !== r.id && alive(x) && !!r.site_id && x.site_id === r.site_id && x.direction === r.direction && x.shift_min === r.shift_min && !x.pub && !x.trip_id);
  const set = (s: Partial<Row>, say?: string) => void plan.change([{ id: r.id, set: s }], { scope: "day", say });
  const run = async (path: string, body: unknown, say: string) => { setBusy(true); const ok = await plan.post(path, body, say); setBusy(false); setMode(null); if (ok) onClose(); };
  const Fact = ({ k, children }: { k: string; children: React.ReactNode }) => <div className="flex min-h-[44px] items-center justify-between gap-6 border-t border-line py-2 first:border-t-0 first:pt-0"><dt className="shrink-0 text-muted">{k}</dt><dd className="min-w-0 text-end text-fg [&_.tr-cell]:mx-0 [&_.tr-cell]:px-0">{children}</dd></div>;
  const kind = kindOf(r, cfg?.bus_from ?? 3);
  return (
    <Drawer open onClose={onClose} width={440} title={<><span className="block">{refs.nameOf(r)}</span><span className="block text-[13.5px] font-normal text-muted">{refs.forOf(r)}{refs.forOf(r) ? sep(lang) : ""}{r.direction === "in" ? tx("arrival", "حضور") : tx("departure", "انصراف")} {hourText(hourOf(r), tx, lang)}</span></>}>
      {gone && <p className="note mb-4">{tx("Cancelled for this day.", "ملغاة لهذا اليوم.")}{edit && <button className="link ms-2" onClick={() => set({ status: "planned" })}>{tx("Run it again", "أعد تشغيلها")}</button>}</p>}
      <dl className="border-b border-line text-[14px]">
        <Fact k={tx("Driver", "السائق")}>{can ? <SlotButton {...slot} kind="driver" all={[r]} start={[r]}>{r.driver_id ? <bdi>{refs.driver.get(r.driver_id)?.name}</bdi> : r.outside ? tx("From outside", "من الخارج") : <span className="text-accent">{tx("Choose", "اختر")}</span>}</SlotButton> : <bdi>{refs.driver.get(r.driver_id ?? "")?.name ?? (r.outside ? tx("From outside", "من الخارج") : "–")}</bdi>}</Fact>
        <Fact k={tx("Bus", "الحافلة")}>{can ? <SlotButton {...slot} kind="bus" all={[r]} start={[r]}>{r.vehicle_id ? <Plate n={refs.bus.get(r.vehicle_id)?.no} /> : <span className="text-accent">{tx("Choose", "اختر")}</span>}</SlotButton> : r.vehicle_id ? <Plate n={refs.bus.get(r.vehicle_id)?.no} /> : "–"}</Fact>
        <Fact k={tx("People", "عدد الموظفين")}><span className="tnum">{num(r.expected, lang)}</span></Fact>
        <Fact k={tx("Vehicle", "نوع السيارة")}>{can ? <Segmented value={kind} onChange={(v) => set({ vehicle_kind: v })} options={[{ value: "bus", label: tx("Bus", "حافلة") }, { value: "car", label: tx("Private car", "سيارة خاصة") }]} /> : kind === "car" ? tx("Private car", "سيارة خاصة") : tx("Bus", "حافلة")}</Fact>
        <Fact k={tx("Leaves", "التحرك")}>{can ? <input type="time" className="field field-sm !w-[126px]" value={toInput(r.depart_min)} aria-label={tx("Leaves", "التحرك")} onChange={(e) => { const m = fromInput(e.target.value, r.depart_min); if (m !== null && m !== r.depart_min) set({ depart_min: m }); }} /> : clock(r.depart_min, lang)}</Fact>
        <Fact k={tx("Time on the road", "مدة الطريق")}><span className="tnum">{num(r.duration_min, lang)} {tx("min", "دقيقة")}</span>{r.duration_est && <span className="text-muted">{sep(lang)}{tx("an estimate", "تقديرية")}</span>}</Fact>
      </dl>

      {!!r.points?.length && <section className="mt-6"><h3 className="t-sec mb-1.5">{tx("Pickup points", "نقاط الركوب")}</h3>
        <ul className="text-[14px]">{r.points.map((p, i) => <li key={i} className="flex justify-between gap-4 border-t border-line py-2 last:border-b"><bdi className="min-w-0 text-body">{p.name || tx("Not written", "غير مكتوبة")}</bdi><span className="tnum text-muted">{num(p.n, lang)}</span></li>)}</ul></section>}

      {can && !!r.site_id && <section className="mt-6">
        {mode === null && <div className="flex flex-wrap gap-2">
          <button className="btn btn-line" onClick={() => set(r.outside ? { outside: false } : { outside: true, driver_id: null, vehicle_id: null })}>{r.outside ? tx("Not from outside after all", "لم تعد من الخارج") : tx("Covered from outside", "تغطيها سيارة من الخارج")}</button>
          {n >= 2 && <button className="btn btn-line" onClick={() => setMode("split")}>{tx("Divide into two vehicles", "قسّمها على سيارتين")}</button>}
          {mates.length > 0 && <button className="btn btn-line" onClick={() => setMode("join")}>{tx("Join with another trip", "ادمجها مع رحلة أخرى")}</button>}
          <button className="btn btn-quiet !text-bad" onClick={() => { set({ status: "cancelled" }, tx("Cancelled for this day. Undo brings it back.", "أُلغيت لهذا اليوم. يمكنك التراجع.")); onClose(); }}>{tx("Cancel the trip", "ألغِ الرحلة")}</button>
        </div>}
        {mode === "split" && <div className="rounded-[8px] border border-line p-4">
          <p className="mb-3 font-medium text-fg">{tx("How many in each vehicle?", "كم موظفًا في كل سيارة؟")}</p>
          <div className="flex items-center gap-4">
            <button className="btn btn-icon btn-line" disabled={two <= 1} onClick={() => setTwo(two - 1)} aria-label={tx("Fewer in the second", "أقل في الثانية")}>−</button>
            <span className="text-[15px] tnum text-fg">{tx(`${n - two} and ${two}`, `${num(n - two, lang)} و${num(two, lang)}`)}</span>
            <button className="btn btn-icon btn-line" disabled={two >= n - 1} onClick={() => setTwo(two + 1)} aria-label={tx("More in the second", "أكثر في الثانية")}>+</button>
          </div>
          <p className="mt-2.5 text-[13px] text-muted">{tx("People of one pickup point stay together where possible. The first keeps the driver.", "يبقى موظفو النقطة الواحدة معًا قدر الإمكان، ويبقى السائق مع الأولى.")}</p>
          <div className="mt-3.5 flex gap-2"><button className="btn btn-primary" disabled={busy} onClick={() => void run("/split", { id: r.id, ...(two === Math.floor(n / 2) ? {} : { n: two }) }, tx("Divided into two trips", "قُسمت إلى رحلتين"))}>{tx("Divide", "قسّم")}</button><button className="btn btn-quiet" onClick={() => setMode(null)}>{tx("Back", "رجوع")}</button></div>
        </div>}
        {mode === "join" && <div>
          <div className="mb-1.5 flex items-center justify-between"><h3 className="t-sec">{tx("Join with", "ادمجها مع")}</h3><button className="link text-[13px]" onClick={() => setMode(null)}>{tx("Back", "رجوع")}</button></div>
          <ul>{mates.sort((a, b) => (a.expected ?? 0) - (b.expected ?? 0)).map((x) => { const sum = n + (x.expected ?? 0), big = sum > (cfg?.seats ?? 9); return (
            <li key={x.id}><button type="button" disabled={busy} className="flex min-h-[48px] w-full items-center gap-3 border-t border-line py-2 text-start text-[14px] hover:bg-hover" onClick={() => void run("/join", { ids: [r.id, x.id] }, tx("Joined into one trip", "أصبحتا رحلة واحدة"))}>
              <span className="min-w-0 flex-1 truncate text-fg">{refs.nameOf(x)}</span><span className="tnum text-muted">{num(x.expected, lang)}</span><span className={cx("w-[104px] shrink-0 text-end text-[13px] tnum", big ? "text-warn" : "text-muted")}>{tx(`${num(sum, "en")} together`, `${num(sum, lang)} معًا`)}</span></button></li>); })}</ul>
        </div>}
      </section>}
      {can && <NoteField key={r.note ?? ""} r={r} onSave={(v) => set({ note: v })} />}
    </Drawer>
  );
}

function NoteField({ r, onSave }: { r: Row; onSave: (v: string | null) => void }) {
  const { tx } = useT();
  const [v, setV] = useState(r.note ?? "");
  return <Field label={tx("Note for the driver", "ملاحظة للسائق")} className="mt-6"><input className="field" value={v} maxLength={300} onChange={(e) => setV(e.target.value)} onBlur={() => { if (v.trim() !== (r.note ?? "")) onSave(v.trim() || null); }} onKeyDown={(e) => { if (e.key === "Enter") (e.target as HTMLInputElement).blur(); }} /></Field>;
}

/* -------------------------------------------------------------- add a trip --- */
function AddDialog({ plan, start, onClose }: { plan: Plan; start: { site: string; dir: Dir }; onClose: () => void }) {
  const { tx, lang } = useT();
  const { refs } = useTransport();
  const [site, setSite] = useState(start.site || (refs.sites.length === 1 ? refs.sites[0].id : ""));
  const [dir, setDir] = useState<Dir>(start.dir);
  const [time, setTime] = useState(start.dir === "in" ? "09:00" : "18:00");
  const [zone, setZone] = useState("");
  const [n, setN] = useState("");
  const [busy, setBusy] = useState(false);
  const m = fromInput(time), ok = !!site && !!zone && m !== null && Number(n) > 0;
  const save = async () => {
    setBusy(true);
    const r = await plan.change([{ new: { site_id: site, zone_ids: [zone], direction: dir, shift_min: m!, expected: Number(n) } }], { source: "extra", scope: "day", say: tx("The trip was added", "أُضيفت الرحلة") });
    setBusy(false);
    if (r) onClose();
  };
  return (
    <Dialog open onClose={onClose} title={tx("Add a trip", "إضافة رحلة")} footer={<div className="flex justify-end gap-2"><button className="btn btn-quiet" onClick={onClose}>{tx("Cancel", "إلغاء")}</button><button className="btn btn-primary" disabled={!ok || busy} onClick={() => void save()}>{tx("Add", "أضف")}</button></div>}>
      <div className="grid gap-4 sm:grid-cols-2">
        <Field label={tx("Work site", "موقع العمل")}><select className="field" value={site} onChange={(e) => { setSite(e.target.value); setZone(""); }}><option value="">{tx("Choose the site", "اختر الموقع")}</option>{refs.sites.map((s) => <option key={s.id} value={s.id}>{s.name}</option>)}</select></Field>
        <div><span className="lbl">{tx("Direction", "الاتجاه")}</span><Segmented value={dir} onChange={setDir} options={[{ value: "in", label: tx("Arrival", "حضور") }, { value: "out", label: tx("Departure", "انصراف") }]} /></div>
        <Field label={tx("Zone", "المنطقة")}><select className="field" value={zone} disabled={!site} onChange={(e) => setZone(e.target.value)}><option value="">{site ? tx("Choose the zone", "اختر المنطقة") : tx("The site first", "الموقع أولًا")}</option>{refs.zonesOf(site).map((z) => <option key={z.id} value={z.id}>{z.name}</option>)}</select></Field>
        <Field label={tx("People", "عدد الموظفين")}><input className="field" inputMode="numeric" value={n} onChange={(e) => setN(e.target.value.replace(/[٠-٩]/g, (c) => String("٠١٢٣٤٥٦٧٨٩".indexOf(c))).replace(/\D/g, "").slice(0, 3))} /></Field>
        <Field label={dir === "in" ? tx("The shift starts at", "بداية الوردية") : tx("The shift ends at", "نهاية الوردية")} hint={m !== null && m < (refs.raw.settings.sheet?.cutoff_min ?? 180) ? tx(`After midnight, on the night of ${dayName(plan.day, "en", { day: "numeric", month: "long" })}`, `بعد منتصف ليل ${dayName(plan.day, lang, { day: "numeric", month: "long" })}`) : undefined}><input type="time" className="field" value={time} onChange={(e) => setTime(e.target.value)} /></Field>
      </div>
    </Dialog>
  );
}

/* ---------------------------------------------------- the list they send --- */
const AR = (n: number) => String(n).replace(/\d/g, (d) => "٠١٢٣٤٥٦٧٨٩"[Number(d)]);
/** "٩ صباحاً", "٥:٣٠ مساءً": the way the company writes an hour. */
export function sayHour(min: number): string {
  const m = ((min % 1440) + 1440) % 1440, h = Math.floor(m / 60), x = m % 60, t = `${AR(h % 12 || 12)}${x ? `:${AR(x).padStart(2, "٠")}` : ""}`;
  return `${t} ${h === 0 ? "بعد منتصف الليل" : h < 12 ? "صباحاً" : h === 12 ? "ظهراً" : "مساءً"}`;
}
const FACE = ["🕛", "🕐", "🕑", "🕒", "🕓", "🕔", "🕕", "🕖", "🕗", "🕘", "🕙", "🕚"], HALF = ["🕧", "🕜", "🕝", "🕞", "🕟", "🕠", "🕡", "🕢", "🕣", "🕤", "🕥", "🕦"];
export function listText(rows: Row[], refs: Refs, day: string, siteName: string): string {
  const on = rows.filter(alive), few = refs.raw.settings.sheet?.bus_from ?? 3, out = [`*${dayName(day, "ar")}*`, `*${siteName}*`];
  for (const d of ["in", "out"] as Dir[]) {
    const by = new Map<number, Row[]>();
    for (const r of on) if (r.direction === d) by.set(hourOf(r), [...(by.get(hourOf(r)) ?? []), r]);
    for (const [h, rs] of [...by].sort((a, b) => a[0] - b[0])) {
      const m = ((h % 1440) + 1440) % 1440;
      out.push("", `*${(m % 60 >= 30 ? HALF : FACE)[Math.floor(m / 60) % 12]} ${d === "in" ? "حضور" : "انصراف"} ${sayHour(h)}*`);
      const name = (r: Row) => (r.zone_ids?.length ? r.zone_ids.map((z) => refs.zone.get(z)?.name).filter(Boolean).join(" + ") : refs.nameOf(r));
      for (const r of rs.sort((a, b) => name(a).localeCompare(name(b), "ar"))) out.push([name(r), kindOf(r, few) === "bus" ? "باص" : "", refs.driver.get(r.driver_id ?? "")?.name ?? ""].filter(Boolean).join(" "));
    }
  }
  return out.join("\n");
}

function CopyList({ rows, day, site, onClose }: { rows: Row[]; day: string; site: string; onClose: () => void }) {
  const { tx, lang } = useT();
  const { refs } = useTransport();
  const toast = useToast();
  const [at, setAt] = useState(site || refs.sites.find((s) => rows.some((r) => r.site_id === s.id))?.id || refs.sites[0]?.id || "");
  const mine = useMemo(() => rows.filter((r) => r.site_id === at), [rows, at]);
  const text = useMemo(() => listText(mine, refs, day, refs.site.get(at)?.name ?? ""), [mine, refs, day, at]);
  const box = useRef<HTMLTextAreaElement>(null);
  const copy = async () => {
    try { await navigator.clipboard.writeText(text); } catch { box.current?.select(); document.execCommand("copy"); }
    toast.success(tx("Copied. Paste it in WhatsApp.", "نُسخت. الصقها في واتساب."));
    onClose();
  };
  return (
    <Dialog open onClose={onClose} title={tx("Copy the list", "انسخ القائمة")} footer={<div className="flex items-center justify-between gap-3"><span className="text-[13px] text-muted">{tripsN(mine.filter(alive).length, lang)}</span><button className="btn btn-primary" disabled={!mine.length} onClick={() => void copy()}><Ic n="copy" size={15} />{tx("Copy", "انسخ")}</button></div>}>
      {refs.sites.length > 1 && <div className="mb-3">{refs.sites.length <= 3 ? <Segmented value={at} onChange={setAt} options={refs.sites.map((s) => ({ value: s.id, label: s.name }))} /> : <select className="field" value={at} onChange={(e) => setAt(e.target.value)}>{refs.sites.map((s) => <option key={s.id} value={s.id}>{s.name}</option>)}</select>}</div>}
      {mine.length ? <textarea ref={box} readOnly dir="rtl" className="field h-[46vh] min-h-[220px] text-[14px] leading-[1.75]" value={text} aria-label={tx("The list", "القائمة")} /> : <p className="py-8 text-muted">{tx("This site has no trips on this day.", "لا توجد رحلات لهذا الموقع في هذا اليوم.")}</p>}
    </Dialog>
  );
}

/* ----------------------------------------------------------- what was uploaded --- */
function Uploads({ list, day, can, onUndo }: { list: Import[]; day: string; can: boolean; onUndo: (s: Import) => void }) {
  const { tx, lang } = useT();
  const { refs } = useTransport();
  return (
    <details className="tr-more mt-10">
      <summary><span className="t-sec">{tx("Uploaded sheets", "الشيتات المرفوعة")}</span><span className="text-[13.5px] text-muted tnum">{num(list.length, lang)}</span><Ic n="chevron" size={16} className="chev" /></summary>
      <ul className="in">{list.map((s) => (
        <li key={s.id} className="tr-item flex-wrap !gap-y-1">
          <span className="min-w-[200px] flex-1"><span className="block text-fg">{refs.site.get(s.site_id)?.name}{sep(lang)}{dayName(s.sheet_date, lang, { day: "numeric", month: "long" })}</span>
            <span className="block text-[13px] text-muted">{s.sheet_date !== day ? tx("Only its morning departures are in this day. ", "في هذا اليوم رحلات انصرافه الصباحية فقط. ") : ""}<bdi>{s.created_by_name}</bdi>{sep(lang)}{fmtDateTime(s.created_at, lang)}{s.version > 1 ? `${sep(lang)}${tx(`upload ${s.version}`, `الرفع رقم ${num(s.version, lang)}`)}` : ""}</span></span>
          <span className="text-[13.5px] text-muted">{tripsN(s.counts.trips, lang)}</span>
          {can && <button className="btn btn-quiet btn-sm" onClick={() => onUndo(s)}>{tx("Take it out", "تراجع عن الرفع")}</button>}
        </li>))}</ul>
    </details>
  );
}

function UndoSheet({ s, onClose, onDone }: { s: Import; onClose: () => void; onDone: () => void }) {
  const { tx, lang } = useT();
  const { refs } = useTransport();
  const toast = useToast();
  const [busy, setBusy] = useState(false);
  const days = s.days.map((d) => dayName(d, lang, { day: "numeric", month: "long" })).join(tx(" and ", " و"));
  return (
    <Confirm open onClose={onClose} busy={busy} title={tx("Take this upload out?", "التراجع عن هذا الرفع؟")} action={busy ? tx("Working…", "جارٍ التنفيذ…") : tx("Take it out", "تراجع عن الرفع")} onConfirm={() => { setBusy(true); void send(`/sheets/${s.id}/undo`).then(() => { toast.success(tx("The upload was taken out", "أُلغي الرفع")); onDone(); onClose(); }).catch((e) => { toast.error((e as Error).message); setBusy(false); }); }}>
      <p>{refs.site.get(s.site_id)?.name}{sep(lang)}{days}.</p>
      <p className="mt-1.5 text-muted">{s.version > 1 ? tx("The day goes back to the upload before it. Trips you added by hand stay.", "يعود اليوم إلى الرفع السابق. رحلاتك المضافة يدويًا تبقى.") : tx("Its trips leave both days. Trips you added by hand and the other sites stay.", "تخرج رحلاته من اليومين. رحلاتك المضافة يدويًا والمواقع الأخرى تبقى.")}</p>
    </Confirm>
  );
}
