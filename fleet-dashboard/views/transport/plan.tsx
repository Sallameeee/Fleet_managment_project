"use client";

// The day's plan. It arrives already filled from the dispatcher's own last
// comparable day, opens on what needs a decision, and everything is changed in
// place: tap, pick, done. Publishing is one button.

import { useCallback, useEffect, useMemo, useRef, useState } from "react";
import { usePathname, useRouter, useSearchParams } from "next/navigation";
import { Bus as Plate, Chip, Dialog, Empty, ErrorNote, Ic, Menu, PageHeader, Popover, SearchBox, SkRows, cx, num } from "@/components/ui";
import { useT } from "@/lib/i18n";
import { useToast } from "@/lib/toast";
import { fmtTime } from "@/lib/time";
import { addDays, alive, api, clock, dayName, dow, fold, match, today, type Change, type DayOut, type Row, type Scope, type Suggest } from "@/lib/transport";
import { Filters, Pick } from "@/components/transport/filters";
import { useGet, useInsights, usePlan, useTransport, type Plan } from "@/components/transport/store";
import { giveBus, giveDriver, swapLines, useWithBus } from "@/components/transport/picker";
import { PlanRow, SlotButton, changedRow, groupsOf, unsentRow, type Group, type PlanActions } from "@/components/transport/plan-row";
import { PlanBoard } from "@/components/transport/plan-board";
import { PublishDialog } from "@/components/transport/plan-publish";
import { CopyDialog, DriverMessage, ExtraDialog, FillDialog, HistoryDrawer, PasteDialog, Unconfirmed } from "@/components/transport/plan-tools";
import { PersonDrawer } from "@/components/transport/person";
import { SheetPlan } from "@/components/transport/sheet-plan";
import { after, agree, LineName, dirWord, driversN, issueText, linesN, tripsN, whyText } from "@/components/transport/words";

type Filter = "all" | "need" | "changed" | "waiting";
type Open = null | "publish" | "copy" | "templates" | "extra" | "paste" | "fill" | "history" | "help" | "start" | "scope" | { note: Group } | { message: string } | { person: ["driver" | "vehicle", string] } | { who: Group } | { pub: string[] };

/** A company that receives daily sheets plans by trips; every other company plans by lines. */
export default function PlanPage() {
  const { refs } = useTransport();
  return refs.sites.length ? <SheetPlan /> : <LinePlan />;
}

function LinePlan() {
  const { tx, lang } = useT();
  const { refs, me } = useTransport();
  const toast = useToast();
  const router = useRouter(), path = usePathname(), params = useSearchParams();
  const now = today(), next = today(1);
  const day = /^\d{4}-\d{2}-\d{2}$/.test(params.get("day") ?? "") ? params.get("day")! : next;
  const plan = usePlan(day);
  const ins = useInsights(day, 0);
  const [withBus, setWithBus] = useWithBus();
  const [view, setView] = useState<"list" | "board">("list");
  const [filter, setFilter] = useState<Filter>("all");
  const [q, setQ] = useState(params.get("q") ?? "");
  const [client, setClient] = useState("");
  const [sel, setSel] = useState<Set<string>>(new Set());
  const [at, setAt] = useState<string | null>(null);
  const [open, setOpen] = useState<Open>(null);
  const [scope, setScope] = useState<Scope>("on");
  const [until, setUntil] = useState(addDays(day, 6));
  const [done, setDone] = useState<DayOut["result"] | null>(null);
  const [intro, setIntro] = useState(true);
  const past = day < now;
  const edit = me.can_edit && !past;
  const published = !!plan.meta?.published_at;

  useEffect(() => { setSel(new Set()); setFilter("all"); setDone(null); setIntro(true); setUntil(addDays(day, 6)); }, [day]);
  useEffect(() => { if (plan.rows.length && intro) { const h = setTimeout(() => setIntro(false), 1500); return () => clearTimeout(h); } }, [plan.rows.length, intro]);
  const go = useCallback((d: string) => router.replace(`${path}?day=${d}`, { scroll: false }), [router, path]);

  const groups = useMemo(() => groupsOf(plan.rows, refs, plan.issues, fold), [plan.rows, plan.issues, refs]);
  const byKey = useMemo(() => new Map(groups.map((g) => [g.key, g])), [groups]);
  const run = groups.filter((g) => g.live.length);
  const need = groups.filter((g) => g.open.length && g.live.length);
  const waiting = (g: Group) => g.live.some((r) => r.pub && r.driver_id && !r.confirmed_at && !r.started_at);
  const shown = useMemo(() => {
    const s = fold(q);
    return groups.filter((g) => (!client || g.clientId === client) && (!s || match(g.hay, s) > 0) && (filter === "all" || (filter === "need" ? g.open.length > 0 && g.live.length > 0 : filter === "changed" ? (published ? g.unsent || g.changed : g.changed) : waiting(g))));
  }, [groups, q, client, filter, published]);
  const n = { changed: groups.filter((g) => g.changed).length, waiting: groups.filter(waiting).length };
  const unsent = published ? plan.rows.filter(unsentRow) : [];
  const flash = useMemo(() => new Set([...plan.fresh].map((id) => { const r = plan.byId.get(id); return r ? (r.line_id && r.run_id ? r.line_id : r.id) : ""; })), [plan.fresh, plan.byId]);

  /* ------------------------------------------------------------ editing --- */
  const o = useMemo(() => ({ scope, until: scope === "until" ? until : undefined }), [scope, until]);
  const live = useRef({ plan, o, withBus, byKey, refs });
  live.current = { plan, o, withBus, byKey, refs };
  const act = useMemo<PlanActions>(() => {
    const L = () => live.current;
    const nm = (r?: Row) => L().refs.nameOf(r);
    return {
      driver: (take, id) => {
        const x = giveDriver(L().refs, L().plan.rows, take, id, L().plan.day, L().withBus);
        void L().plan.change(x.changes, { ...L().o, source: x.swapped ? "swap" : "manual", say: x.swapped ? tx(`Swapped with ${nm(x.swapped[0])}`, `تم التبديل مع ${nm(x.swapped[0])}`) : undefined });
      },
      bus: (take, id) => {
        const x = giveBus(L().plan.rows, take, id);
        void L().plan.change(x.changes, { ...L().o, source: x.swapped ? "swap" : "manual", say: x.swapped ? tx(`Swapped with ${nm(x.swapped[0])}`, `تم التبديل مع ${nm(x.swapped[0])}`) : undefined });
      },
      time: (r, m) => void L().plan.change([{ id: r.id, set: { depart_min: m } }], L().o),
      cancel: (rs) => void L().plan.change(rs.map((r) => ({ id: r.id, set: { status: "cancelled" } })), { scope: "day", say: tx("Cancelled for this day. Undo brings it back.", "أُلغي لهذا اليوم. يمكنك التراجع.") }),
      restore: (rs) => void L().plan.change(rs.map((r) => ({ id: r.id, set: { status: "planned" } })), { scope: "day" }),
      lock: (rs, v) => void L().plan.change(rs.map((r) => ({ id: r.id, set: { locked: v } })), { scope: "day" }),
      accept: (g) => {
        const by = new Map<string, string[]>();
        for (const { i, r } of g.issues) if (i.sev === "warn") by.set(r.id, [...(by.get(r.id) ?? r.ack ?? []), i.code]);
        // the same warning on both trips is shown once, so both are accepted
        for (const r of g.live) for (const i of L().plan.issues[r.id] ?? []) if (i.sev === "warn") by.set(r.id, [...new Set([...(by.get(r.id) ?? r.ack ?? []), i.code])]);
        void L().plan.change([...by].map(([id, ack]) => ({ id, set: { ack } })), { scope: "day" });
      },
      note: (g) => setOpen({ note: g }),
      drop: (from, to, what) => {
        const a = L().byKey.get(from), b = L().byKey.get(to);
        if (!a || !b) return;
        void L().plan.change(swapLines(a.live, b.live, what === "driver" && L().withBus ? "both" : what), { ...L().o, source: "swap", say: tx(`${a.name} and ${b.name} were swapped`, `تم التبديل بين ${a.name} و${b.name}`) });
      },
      person: (kind, id) => setOpen({ person: [kind, id] }),
      history: (g) => setOpen({ who: g }),
      save: (c, say) => void L().plan.change(c, { ...L().o, say }),
    };
    // eslint-disable-next-line react-hooks/exhaustive-deps
  }, [lang]);

  const clearAll = useCallback((gs: Group[]) => {
    const ch: Change[] = gs.flatMap((g) => g.live.filter((r) => !r.locked && !r.trip_id && (r.driver_id || r.vehicle_id)).map((r) => ({ id: r.id, set: { driver_id: null, vehicle_id: null } })));
    void live.current.plan.change(ch, { scope: "day", source: "clear", say: tx(`${linesN(gs.length, "en")} cleared. Undo brings everything back.`, `أُفرغت ${linesN(gs.length, "ar")}. التراجع يعيد كل شيء.`) });
  }, [tx]);

  const last = useRef<string | null>(null);
  const onSel = useCallback((k: string, range: boolean) => {
    const keys = shown.map((g) => g.key);
    setSel((s) => {
      const x = new Set(s);
      if (range && last.current) {
        const [a, b] = [keys.indexOf(last.current), keys.indexOf(k)].sort((m, z) => m - z);
        for (const i of keys.slice(a, b + 1)) x.add(i);
      } else if (x.has(k)) x.delete(k);
      else x.add(k);
      return x;
    });
    last.current = k;
  }, [shown]);

  /* --------------------------------------------------------- suggestions --- */
  // only for a handful of open lines: a day being filled from scratch asks for nobody's advice
  const open14 = need.filter((g) => g.empty);
  const holes = view === "board" || open14.length > 14 ? "" : open14.flatMap((g) => g.live.filter((r) => !r.driver_id || !r.vehicle_id).map((r) => r.id)).join(",");
  const [sug, setSug] = useState<Suggest>({});
  useEffect(() => {
    if (!holes || !edit) return;
    let on = true;
    const h = setTimeout(() => api<{ lines: Suggest } | Suggest>(`/plan/${day}/suggest`, { method: "POST", body: { ids: holes.split(","), limit: 3 } }).then((x) => on && setSug((x as { lines?: Suggest }).lines ?? (x as Suggest))).catch(() => undefined), 250);
    return () => { on = false; clearTimeout(h); };
  }, [holes, day, edit, plan.meta?.revision]);

  /* ----------------------------------------------------------- keyboard --- */
  useEffect(() => {
    const key = (e: KeyboardEvent) => {
      const el = e.target as HTMLElement;
      const typing = /INPUT|TEXTAREA|SELECT/.test(el.tagName) || el.isContentEditable;
      const mod = e.ctrlKey || e.metaKey;
      const k = e.code;
      if (document.querySelector('[role="dialog"]')) return;
      if (mod && k === "KeyZ" && !typing) { e.preventDefault(); void (e.shiftKey ? plan.redo() : plan.undo()); return; }
      if (mod && k === "KeyY" && !typing) { e.preventDefault(); void plan.redo(); return; }
      if (typing || mod || e.altKey) return;
      if (e.key === "/" || k === "Slash" && !e.shiftKey) { e.preventDefault(); document.getElementById("plan-q")?.querySelector("input")?.focus(); return; }
      if (e.key === "?" || e.key === "؟") { e.preventDefault(); setOpen("help"); return; }
      if (view !== "list" || !shown.length) return;
      const i = shown.findIndex((g) => g.key === at);
      const move = (n: number) => { e.preventDefault(); const g = shown[Math.max(0, Math.min(shown.length - 1, i + n))]; setAt(g.key); document.getElementById(`g-${g.key}`)?.scrollIntoView({ block: "nearest" }); };
      if (k === "ArrowDown") return move(1);
      if (k === "ArrowUp") return move(i < 0 ? 1 : -1);
      const g = shown[i];
      if (!g || !edit) return;
      const click = (s: string) => { e.preventDefault(); document.querySelector<HTMLButtonElement>(`#g-${CSS.escape(g.key)} [data-slot="${s}"]`)?.click(); };
      if (k === "Enter" || k === "KeyD") click("driver");
      else if (k === "KeyB") click("bus");
      else if (k === "Space") { e.preventDefault(); onSel(g.key, e.shiftKey); }
      else if (k === "KeyL") act.lock(g.rows, !g.rows[0].locked);
      else if (k === "KeyX") (g.live.length ? act.cancel(g.live) : act.restore(g.rows));
      else if (k === "KeyN") act.note(g);
      else if (k === "Escape") setSel(new Set());
    };
    window.addEventListener("keydown", key);
    return () => window.removeEventListener("keydown", key);
  }, [plan, shown, at, view, edit, act, onSel]);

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
  const COLS = [30, 60, 170, 130, 40, 60, 120, 20];

  return (
    <>
      <PageHeader title={title} meta={head} />

      {(plan.loading || groups.length > 0) && <div className="tr-bar !mb-6">
        {view === "list" ? <>
          <span id="plan-q" className="min-w-[180px] flex-1 sm:max-w-[300px]"><SearchBox value={q} onChange={setQ} placeholder={tx("Line, driver, bus or client", "خط أو سائق أو حافلة أو عميل")} /></span>
          <Filters n={Number(filter !== "all") + Number(!!client)} onClear={() => { setFilter("all"); setClient(""); }}>
            <Pick label={tx("Show", "اعرض")} value={filter === "all" ? "" : filter} onChange={(v) => setFilter((v || "all") as Filter)} all={tx("Every line", "كل الخطوط")} options={[...(need.length || filter === "need" ? [{ id: "need", label: `${tx("Need you", "تحتاج قرارك")} (${num(need.length, lang)})` }] : []), ...(n.changed || filter === "changed" ? [{ id: "changed", label: `${tx("Changed", "المتغيّرة")} (${num(n.changed, lang)})` }] : []), ...(published && (n.waiting || filter === "waiting") ? [{ id: "waiting", label: `${tx("Not confirmed", "لم يؤكدها السائق")} (${num(n.waiting, lang)})` }] : [])]} />
            <Pick label={tx("Client", "العميل")} value={client} onChange={setClient} all={tx("All clients", "كل العملاء")} options={refs.clients.map((c) => ({ id: c.id, label: c.name }))} />
          </Filters>
        </> : <button className="btn btn-line" onClick={() => setView("list")}><Ic n="back" size={15} flip />{tx("Back to the list", "العودة إلى القائمة")}</button>}
        <span className="flex-1" />
        {edit && <>
          <span className="hidden text-[13px] text-muted md:inline" aria-live="polite">{plan.saving ? tx("Saving…", "جارٍ الحفظ…") : plan.savedAt ? tx(`Saved ${fmtTime(new Date(plan.savedAt).toISOString(), "en")}`, `حُفظت ${fmtTime(new Date(plan.savedAt).toISOString(), lang)}`) : ""}</span>
          {scope !== "on" && <button type="button" className="btn btn-quiet !text-info" onClick={() => setOpen("scope")}>{tx("Changes last ", "التعديلات تسري ")}{scopeText(scope, until, tx, lang)}</button>}
          {plan.canUndo && <button className="btn btn-icon" onClick={() => void plan.undo()} title={tx("Undo (Ctrl Z)", "تراجع (Ctrl Z)")} aria-label={tx("Undo", "تراجع")}><Undo /></button>}
          {plan.canRedo && <button className="btn btn-icon" onClick={() => void plan.redo()} title={tx("Redo (Ctrl Y)", "إعادة (Ctrl Y)")} aria-label={tx("Redo", "إعادة")}><Undo redo /></button>}
          <Menu label={tx("More tools", "أدوات أخرى")} button={<>{tx("More", "المزيد")}<Ic n="chevron" size={14} /></>} width={270} items={[
            view === "list" ? { label: tx("Fast board", "اللوحة السريعة"), icon: "layers", onClick: () => setView("board") } : { label: tx("List", "القائمة"), icon: "layers", onClick: () => setView("list") },
            { label: tx("How long my changes last", "مدة سريان تعديلاتي"), icon: "sliders", onClick: () => setOpen("scope") },
            "line",
            { label: tx("Copy another day", "نسخ يوم آخر"), icon: "schedule", onClick: () => setOpen("copy") },
            { label: tx("Saved plans", "الخطط المحفوظة"), icon: "download", onClick: () => setOpen("templates") },
            { label: tx("Add an extra trip", "إضافة رحلة إضافية"), icon: "plus", onClick: () => setOpen("extra") },
            { label: tx("Paste a list", "لصق قائمة"), icon: "edit", onClick: () => setOpen("paste") },
            { label: tx("Suggest for all empty lines", "اقتراح لكل الخطوط الفارغة"), icon: "person", onClick: () => setOpen("fill") },
            "line",
            { label: tx("What was changed, and by whom", "ما تغيّر، ومن غيّره"), icon: "clock", onClick: () => setOpen("history") },
            { label: tx("Keyboard shortcuts", "اختصارات لوحة المفاتيح"), icon: "info", onClick: () => setOpen("help") },
          ]} />
          <button className="btn btn-primary" disabled={!plan.rows.length || (published && !unsent.length)} onClick={() => setOpen("publish")}><Send />{published ? (unsent.length ? tx("Send the changes", "أرسل التعديلات") : tx("Published", "تم النشر")) : tx("Publish to all", "نشر للجميع")}</button>
        </>}
      </div>}

      {plan.error && <ErrorNote onRetry={() => void plan.reload()}>{plan.error}</ErrorNote>}
      {done && <Sent r={done} onClose={() => setDone(null)} />}

      {!plan.loading && !!groups.length && (
        <div className="mb-6">
          <p className="t-lead max-w-[62ch]">
            {need.length ? <>{tx(`${linesN(run.length - need.length, "en")} ready, `, `${linesN(run.length - need.length, lang)} ${agree(run.length - need.length, "جاهز", "جاهزان", "جاهزة", "جاهز")}، `)}<button type="button" className="text-warn underline decoration-warn-line underline-offset-4" onClick={() => { setView("list"); setFilter("need"); }}>{tx(`${num(need.length, "en")} need you`, `و${linesN(need.length, lang)} ${agree(need.length, "يحتاج", "يحتاجان", "تحتاج", "يحتاج")} قرارك`)}</button></>
              : tx(`All ${linesN(run.length, "en")} are ready.`, `كل الخطوط جاهزة: ${linesN(run.length, lang)}.`)}
          </p>
          <p className="mt-1 text-[13.5px] text-muted">
            {published ? tx(`Published ${fmtTime(plan.meta!.published_at, "en")}. `, `نُشرت ${fmtTime(plan.meta!.published_at, lang)}. `) : plan.meta?.source_date ? tx(`Started from your plan for ${dayName(plan.meta.source_date, "en")}, adjusted for leave, maintenance and working days. `, `بدأت من خطتك ليوم ${dayName(plan.meta.source_date, lang)}، بعد مراعاة الإجازات والصيانة وأيام العمل. `) : tx("Started from each line's usual driver and bus. ", "بدأت من السائق والحافلة المعتادين لكل خط. ")}
            {edit && !published && <button className="link" onClick={() => setOpen("start")}>{tx("Start from another day", "ابدأ من يوم آخر")}</button>}
          </p>
        </div>
      )}

      {published && !past && filter === "all" && view === "list" && !q && !client && <Unconfirmed plan={plan} onMessage={(d) => setOpen({ message: d })} />}

      {need.length > 0 && filter === "all" && view === "list" && !q && !client && edit && (
        <section className="mb-8">
          <h2 className="t-sec mb-1.5">{tx("Needs your decision", "يحتاج قرارك")} <span className="ms-1 font-normal text-muted tnum">{num(need.length, lang)}</span></h2>
          <ul className="border-t border-line">
            {need.slice(0, 6).map((g, i) => <Need key={g.key} {...{ g, plan, ins, act, withBus, setWithBus, i: intro ? i : -1 }} sug={sug[g.live.find((r) => !r.driver_id || !r.vehicle_id)?.id ?? ""] ?? Object.values(sug).find((s) => s.ids?.some((id) => g.live.some((r) => r.id === id)))} />)}
          </ul>
          {need.length > 6 && <button className="link mt-3.5 text-[13.5px]" onClick={() => setFilter("need")}>{tx(`See all ${need.length}`, `اعرض الكل (${num(need.length, lang)})`)}</button>}
        </section>
      )}

      {!plan.loading && !groups.length ? null : view === "board" && !plan.loading ? <PlanBoard {...{ groups, refs, rows: plan.rows, day, ins, act, withBus, setWithBus }} onClear={clearAll} /> : (
        <div className="tbl-wrap">
          <table className="tbl tr-plan">
            <thead><tr>
              <th className="!pe-0">{edit && shown.length > 0 && <input type="checkbox" checked={shown.every((g) => sel.has(g.key))} onChange={(e) => setSel(e.target.checked ? new Set(shown.map((g) => g.key)) : new Set())} aria-label={tx("Select all", "تحديد الكل")} />}</th>
              <th>{tx("To work", "الذهاب")}</th><th>{tx("Line", "الخط")}</th><th>{tx("Driver", "السائق")}</th><th>{tx("Bus", "الحافلة")}</th><th>{tx("Return", "العودة")}</th><th>{published ? tx("Confirmation", "التأكيد") : tx("Status", "الحالة")}</th><th />
            </tr></thead>
            <tbody>
              {plan.loading ? <SkRows rows={12} cols={COLS} /> : shown.map((g, i) => <PlanRow key={g.key} {...{ g, refs, rows: plan.rows, byId: plan.byId, day, ins, edit, published, onSel, act, withBus, setWithBus, i, intro }} sel={sel.has(g.key)} at={at === g.key} onAt={setAt} flash={flash.has(g.key)} />)}
            </tbody>
          </table>
        </div>
      )}
      {!plan.loading && !groups.length && !plan.error && (past ? <Empty className="tr-none" title={tx("There was no plan on this day", "لم تكن هناك خطة في هذا اليوم")} />
        : !refs.lines.length ? <Empty className="tr-none" title={tx("The plan needs lines first", "الخطة تحتاج إلى خطوط أولًا")} action={edit && <button className="btn btn-primary" onClick={() => router.push("/transport/lines?new=1")}>{tx("Add the first line", "أضف أول خط")}</button>}>{tx("Each line has its days, times and stops. The plan of every day is made from them, then you choose the drivers and publish.", "لكل خط أيامه ومواعيده ومحطاته، ومنها تتكون خطة كل يوم، ثم تختار السائقين وتنشرها.")}</Empty>
        : <Empty className="tr-none" title={tx("No lines run on this day", "لا توجد خطوط تعمل في هذا اليوم")} action={<button className="btn btn-line" onClick={() => router.push("/transport/lines")}>{tx("See the lines and their days", "راجع الخطوط وأيامها")}</button>}>{tx("It is a day off for every line.", "هذا اليوم عطلة لكل الخطوط.")}</Empty>)}
      {!plan.loading && groups.length > 0 && !shown.length && view === "list" && <p className="py-10 text-muted">{tx("No line matches.", "لا يوجد خط مطابق.")} <button className="link" onClick={() => { setQ(""); setClient(""); setFilter("all"); }}>{tx("Show all", "اعرض الكل")}</button></p>}

      {sel.size > 0 && edit && <Bulk {...{ plan, ins, act, withBus, setWithBus, published }} gs={groups.filter((g) => sel.has(g.key))} onClear={() => setSel(new Set())} clearLines={clearAll} onFill={() => setOpen("fill")} onPublish={(ids) => setOpen({ pub: ids })} opts={o} />}

      {(open === "publish" || (open && typeof open === "object" && "pub" in open)) && <PublishDialog plan={plan} groups={groups} open only={typeof open === "object" && "pub" in open ? open.pub : null} onClose={() => setOpen(null)} onDone={(d) => { setDone(d.result ?? null); setSel(new Set()); window.scrollTo({ top: 0, behavior: "smooth" }); }} />}
      {open === "copy" && <CopyDialog plan={plan} onClose={() => setOpen(null)} />}
      {open === "templates" && <CopyDialog plan={plan} start="templates" onClose={() => setOpen(null)} />}
      {open === "extra" && <ExtraDialog plan={plan} onClose={() => setOpen(null)} />}
      {open === "paste" && <PasteDialog plan={plan} onClose={() => setOpen(null)} />}
      {open === "fill" && <FillDialog plan={plan} ids={sel.size ? groups.filter((g) => sel.has(g.key)).flatMap((g) => g.live.map((r) => r.id)) : undefined} onClose={() => setOpen(null)} />}
      {open === "history" && <HistoryDrawer day={day} plan={plan} onClose={() => setOpen(null)} />}
      {open === "scope" && <ScopeDialog {...{ scope, setScope, until, setUntil, day }} onClose={() => setOpen(null)} />}
      {open === "help" && <Help onClose={() => setOpen(null)} />}
      {open === "start" && <StartDialog plan={plan} onClose={() => setOpen(null)} onDone={() => { setIntro(true); toast.success(tx("The plan starts from that day", "تبدأ الخطة من ذلك اليوم")); }} />}
      {open && typeof open === "object" && "note" in open && <NoteDialog g={open.note} plan={plan} onClose={() => setOpen(null)} />}
      {open && typeof open === "object" && "message" in open && <DriverMessage day={day} did={open.message} kind={published ? "reminder" : "publish"} plan={plan} onClose={() => setOpen(null)} />}
      {open && typeof open === "object" && "who" in open && <HistoryDrawer day={day} plan={plan} rowIds={open.who.rows.map((r) => r.id)} title={open.who.name} onClose={() => setOpen(null)} />}
      {open && typeof open === "object" && "person" in open && <PersonDrawer kind={open.person[0]} id={open.person[1]} onClose={() => setOpen(null)} onMessage={open.person[0] === "driver" ? () => setOpen({ message: open.person[1] }) : undefined} />}
    </>
  );
}

const Undo = ({ redo = false }: { redo?: boolean }) => <svg width="17" height="17" viewBox="0 0 20 20" fill="none" stroke="currentColor" strokeWidth="1.6" strokeLinecap="round" strokeLinejoin="round" style={redo ? { transform: "scaleX(-1)" } : undefined} aria-hidden><path d="M7 4 3.5 7.5 7 11M4 7.5h7.5a4.5 4.5 0 0 1 0 9H8" /></svg>;
const Send = () => <svg width="15" height="15" viewBox="0 0 20 20" fill="none" stroke="currentColor" strokeWidth="1.7" strokeLinejoin="round" strokeLinecap="round" className="rtl:-scale-x-100" aria-hidden><path d="M17 3 8.5 11.5M17 3l-5 14-3.5-5.5L3 8z" /></svg>;

/* ----------------------------------------------------- one thing to decide --- */
function Need({ g, plan, ins, act, withBus, setWithBus, sug, i }: { g: Group; plan: Plan; ins: ReturnType<typeof useInsights>; act: PlanActions; withBus: boolean; setWithBus: (v: boolean) => void; sug?: Suggest[string]; i: number }) {
  const { tx, lang } = useT();
  const { refs } = useTransport();
  const sep = lang === "ar" ? "، " : ", ";
  const first = g.open[0], hole = g.live.filter((r) => !r.driver_id), noBus = g.live.filter((r) => !r.vehicle_id);
  const best = hole.length ? sug?.driver?.[0] : undefined, bus = !hole.length && noBus.length ? sug?.bus?.[0] : undefined;
  const why = best?.why.map((w) => whyText(w, tx, lang)).filter(Boolean).slice(0, 2).join(sep);
  const kind = first.i.code.startsWith("bus") || first.i.code === "no_bus" ? "bus" : "driver";
  const all = { refs, rows: plan.rows, day: plan.day, ins, act, withBus, setWithBus };
  return (
    <li className={cx("grid items-center gap-x-5 gap-y-1.5 border-b border-line py-3.5 sm:grid-cols-[72px_minmax(0,1fr)_minmax(0,1.25fr)_minmax(214px,auto)]", i >= 0 && "tr-in")} style={i >= 0 ? { animationDelay: `${i * 40}ms` } : undefined}>
      <span className="text-[13.5px] font-medium tnum text-fg">{clock(first.r.depart_min, lang)}</span>
      <LineName name={g.name} client={g.client} />
      <span className="min-w-0 text-[13.5px]">
        <span className={cx("block", first.i.sev === "warn" ? "text-warn" : "text-bad")}>{g.live.length > 1 && !["no_driver", "no_bus"].includes(first.i.code) ? `${dirWord(first.r.direction, tx)}: ` : ""}{issueText(first.i, refs, plan.byId, tx, lang)}</span>
        {best ? <span className="block truncate text-muted">{tx("Suggested: ", "المقترح: ")}<bdi className="text-fg">{refs.driver.get(best.driver_id)?.name}</bdi>{why ? `${sep}${why}` : ""}</span>
          : bus ? <span className="flex items-center gap-1.5 text-muted">{tx("Suggested:", "المقترح:")} <Plate n={refs.bus.get(bus.vehicle_id)?.no} />{tx(`${refs.bus.get(bus.vehicle_id)?.seats} seats`, `${num(refs.bus.get(bus.vehicle_id)?.seats, lang)} مقعدًا`)}</span>
          : g.open.length > 1 ? <span className="block truncate text-muted">{issueText(g.open[1].i, refs, plan.byId, tx, lang)}</span> : null}
      </span>
      <span className="flex flex-wrap items-center gap-2 sm:justify-end">
        {best && <button type="button" className="btn btn-line btn-sm" onClick={() => act.save(hole.map((r) => ({ id: r.id, set: { driver_id: best.driver_id, ...(best.vehicle_id && best.vehicle_id !== r.vehicle_id ? { vehicle_id: best.vehicle_id } : {}) } })), tx("Assigned", "تم التعيين"))}>{tx("Assign", "عيّنه")}</button>}
        {bus && <button type="button" className="btn btn-line btn-sm" onClick={() => act.save(noBus.map((r) => ({ id: r.id, set: { vehicle_id: bus.vehicle_id } })), tx("Assigned", "تم التعيين"))}>{tx("Use this bus", "استخدم هذه الحافلة")}</button>}
        <SlotButton {...all} kind={kind} all={g.live} start={kind === "driver" && hole.length ? hole : g.live} id={`need-${kind}`} className="btn btn-quiet btn-sm">{kind === "driver" ? tx("Choose a driver", "اختر سائقًا") : tx("Choose a bus", "اختر حافلة")}</SlotButton>
        {!g.empty && !g.stop && <button type="button" className="btn btn-quiet btn-sm" onClick={() => act.accept(g)}>{tx("Accept", "اقبله")}</button>}
      </span>
    </li>
  );
}

/* ----------------------------------------------- how long a change lasts --- */
const scopeText = (scope: Scope, until: string, tx: (e: string, a: string) => string, lang: string) => ({ on: tx("from this day on", "من هذا اليوم فصاعدًا"), day: tx("this day only", "هذا اليوم فقط"), until: tx(`until ${dayName(until, "en", { day: "numeric", month: "short" })}`, `حتى ${dayName(until, lang, { day: "numeric", month: "long" })}`) })[scope];
function ScopeDialog({ scope, setScope, until, setUntil, day, onClose }: { scope: Scope; setScope: (s: Scope) => void; until: string; setUntil: (d: string) => void; day: string; onClose: () => void }) {
  const { tx } = useT();
  const row = (s: Scope, a: string, b: string) => (
    <label className="flex cursor-pointer items-start gap-2.5 border-t border-line py-3"><input type="radio" name="scope" className="mt-1" checked={scope === s} onChange={() => setScope(s)} /><span><span className="block font-medium text-fg">{a}</span><span className="block text-[13px] text-muted">{b}</span></span></label>
  );
  return (
    <Dialog open onClose={onClose} size="sm" title={tx("How long my changes last", "مدة سريان تعديلاتي")} footer={<div className="flex justify-end"><button className="btn btn-primary" onClick={onClose}>{tx("Done", "تم")}</button></div>}>
      {row("on", tx("From this day on", "من هذا اليوم فصاعدًا"), tx("Tomorrow's change is the next day's starting point.", "تعديل الغد هو نقطة بداية اليوم الذي يليه."))}
      {row("day", tx("This day only", "هذا اليوم فقط"), tx("The next day goes back to what it was.", "يعود اليوم التالي إلى ما كان عليه."))}
      {row("until", tx("Until a date", "حتى تاريخ محدد"), tx("Then it goes back by itself.", "ثم يعود تلقائيًا."))}
      {scope === "until" && <div className="pb-3 ps-7"><input type="date" min={day} value={until} onChange={(e) => e.target.value && setUntil(e.target.value)} className="field field-sm" /></div>}
      <p className="border-t border-line pt-3 text-[13px] text-muted">{tx("Covering someone on leave always ends with the leave.", "تغطية من هو في إجازة تنتهي دائمًا بانتهاء إجازته.")}</p>
    </Dialog>
  );
}

/* --------------------------------------------------------- several lines --- */
function Bulk({ gs, plan, ins, act, withBus, setWithBus, onClear, clearLines, onFill, onPublish, published, opts }: { gs: Group[]; plan: Plan; ins: ReturnType<typeof useInsights>; act: PlanActions; withBus: boolean; setWithBus: (v: boolean) => void; onClear: () => void; clearLines: (g: Group[]) => void; onFill: () => void; onPublish: (ids: string[]) => void; published: boolean; opts: { scope: Scope; until?: string } }) {
  const { tx, lang } = useT();
  const { refs } = useTransport();
  const live = gs.flatMap((g) => g.live);
  const [step, setStep] = useState(15);
  const shift = (m: number, dir?: "in" | "out") => { void plan.change(live.filter((r) => !dir || r.direction === dir).map((r) => ({ id: r.id, set: { depart_min: Math.max(0, r.depart_min + m) } })), { ...opts, source: "bulk", say: tx("Times changed", "تغيّرت المواعيد") }); };
  const drivers = new Set(live.map((r) => r.driver_id).filter(Boolean));
  return (
    <div className="tr-bulk" role="region" aria-label={tx("Selected lines", "الخطوط المحددة")}>
      <span className="font-medium text-fg">{tx(`${linesN(gs.length, "en")} selected`, `حُدد ${linesN(gs.length, lang)}`)}</span>
      {gs.length === 2 && <button className="btn btn-line btn-sm" onClick={() => { void plan.change(swapLines(gs[0].live, gs[1].live, withBus ? "both" : "driver"), { ...opts, source: "swap", say: tx("Swapped", "تم التبديل") }); onClear(); }}><Ic n="refresh" size={14} />{withBus ? tx("Swap drivers and buses", "بدّل السائقين والحافلات") : tx("Swap the two drivers", "بدّل السائقين")}</button>}
      <Popover align="start" width={268} className="p-3" trigger={({ toggle, ref }) => <button ref={ref} className="btn btn-line btn-sm" onClick={toggle}><Ic n="clock" size={14} />{tx("Move the time", "غيّر الموعد")}</button>}>
        {(close) => (
          <>
            <div className="mb-2.5 flex items-center gap-2"><input type="number" min={1} max={600} value={step} onChange={(e) => setStep(Math.max(1, Number(e.target.value) || 1))} className="field field-sm !w-[84px]" /><span className="text-[13px] text-muted">{tx("minutes", "دقيقة")}</span></div>
            {([["in", tx("To work", "رحلات الذهاب")], ["out", tx("Return", "رحلات العودة")]] as const).map(([d, l]) => (
              <div key={d} className="flex items-center justify-between gap-2 py-1 text-[13px]"><span>{l}</span><span className="flex gap-1.5"><button className="btn btn-line btn-sm" onClick={() => { shift(-step, d); close(); }}>{tx("Earlier", "قبل")}</button><button className="btn btn-line btn-sm" onClick={() => { shift(step, d); close(); }}>{tx("Later", "بعد")}</button></span></div>
            ))}
          </>
        )}
      </Popover>
      {gs.length === 1 && <><SlotButton {...{ refs, rows: plan.rows, day: plan.day, ins, act, withBus, setWithBus }} kind="driver" all={live} start={live} className="btn btn-line btn-sm">{tx("Driver", "السائق")}</SlotButton><SlotButton {...{ refs, rows: plan.rows, day: plan.day, ins, act, withBus, setWithBus }} kind="bus" all={live} start={live} className="btn btn-line btn-sm">{tx("Bus", "الحافلة")}</SlotButton></>}
      <button className="btn btn-line btn-sm" onClick={() => { clearLines(gs); onClear(); }}>{tx("Empty them", "أفرغها")}</button>
      <Menu label={tx("More for these lines", "المزيد لهذه الخطوط")} width={250} button={<>{tx("More", "المزيد")}<Ic n="chevron" size={13} /></>} items={[
        { label: tx("Suggest for the empty ones", "اقترح للفارغ منها"), icon: "person", onClick: onFill },
        published ? { label: tx("Send only these", "أرسل هذه فقط"), icon: "mail", onClick: () => onPublish(live.map((r) => r.id)) } : { label: tx("Publish only these", "انشر هذه فقط"), icon: "mail", onClick: () => onPublish(live.map((r) => r.id)) },
        { label: tx("Lock", "تثبيت"), icon: "key", onClick: () => act.lock(live, true) },
        { label: tx("Unlock", "إلغاء التثبيت"), icon: "key", onClick: () => act.lock(live, false) },
        "line",
        { label: tx(`Cancel for this day (${gs.length})`, `إلغاء لهذا اليوم (${num(gs.length, lang)})`), icon: "close", danger: true, onClick: () => { act.cancel(live); onClear(); } },
      ]} />
      <span className="hidden text-[13px] text-muted lg:inline">{driversN(drivers.size, lang)}</span>
      <button className="btn btn-icon btn-sm" onClick={onClear} aria-label={tx("Clear the selection", "إلغاء التحديد")}><Ic n="close" size={16} /></button>
    </div>
  );
}

/* ------------------------------------------------------------- after publish --- */
function Sent({ r, onClose }: { r: NonNullable<DayOut["result"]>; onClose: () => void }) {
  const { tx, lang } = useT();
  const w = r.whatsapp;
  return (
    <div className="note note-good rise mb-5" role="status">
      <Ic n="check" size={18} className="mt-px" />
      <span className="min-w-0 flex-1">
        <span className="block font-medium">{r.first ? tx(`Published. ${driversN(r.drivers, "en")} have their schedule in the app.`, `تم النشر. وصل الجدول إلى ${after(driversN(r.drivers, lang))} في التطبيق.`) : tx(`Sent. Only ${driversN(r.drivers, "en")} were told.`, `تم الإرسال. وصل التعديل إلى ${after(driversN(r.drivers, lang))} فقط.`)}</span>
        <span className="block text-[13px]">
          {w.off ? tx("WhatsApp is turned off in Settings.", "واتساب متوقف من الإعدادات.") : w.active ? tx(`WhatsApp: ${w.sent} sent${w.failed ? `, ${w.failed} failed` : ""}.`, `واتساب: أُرسلت ${num(w.sent, lang)}${w.failed ? `، وتعذر إرسال ${num(w.failed, lang)}` : ""}.`) : tx("Nothing went out on WhatsApp: the company's number is not connected yet.", "لم يُرسل شيء على واتساب: رقم الشركة غير مربوط بعد.")}
          {r.left.length ? ` ${tx(`Not published, still waiting for you: ${tripsN(r.left.length, "en")}.`, `لم يُنشر، وينتظر قرارك: ${tripsN(r.left.length, lang)}.`)}` : ""}
        </span>
      </span>
      <button onClick={onClose} aria-label={tx("Close", "إغلاق")}><Ic n="close" size={16} /></button>
    </div>
  );
}

function NoteDialog({ g, plan, onClose }: { g: Group; plan: Plan; onClose: () => void }) {
  const { tx } = useT();
  const [v, setV] = useState(g.rows.find((r) => r.note)?.note ?? "");
  const save = async () => { if (await plan.change(g.rows.map((r) => ({ id: r.id, set: { note: v.trim() || null } })), { scope: "day" }) !== null || !v) onClose(); else onClose(); };
  return (
    <Dialog open onClose={onClose} size="sm" title={tx("Note for the driver", "ملاحظة للسائق")} footer={<div className="flex justify-end gap-2"><button className="btn btn-quiet" onClick={onClose}>{tx("Cancel", "إلغاء")}</button><button className="btn btn-primary" onClick={save}>{tx("Save", "حفظ")}</button></div>}>
      <p className="mb-2 text-[13px] text-muted">{tx(`On ${g.name}, this day only. The driver sees it with the trip.`, `على ${g.name}، لهذا اليوم فقط. تظهر له مع الرحلة.`)}</p>
      <textarea autoFocus className="field min-h-[90px]" maxLength={200} value={v} onChange={(e) => setV(e.target.value)} />
    </Dialog>
  );
}

function StartDialog({ plan, onClose, onDone }: { plan: Plan; onClose: () => void; onDone: () => void }) {
  const { tx, lang } = useT();
  const toast = useToast();
  const { data } = useGet<{ days: { plan_date: string }[] }>("/plan-days");
  const [busy, setBusy] = useState<string | null>(null);
  const go = async (d: string | null) => {
    setBusy(d ?? "usual");
    try { plan.take(await api<DayOut>(`/plan/${plan.day}/start-from`, { method: "POST", body: { from_date: d } })); onDone(); onClose(); } catch (e) { toast.error((e as Error).message); setBusy(null); }
  };
  const same = (data?.days ?? []).filter((d) => d.plan_date < plan.day);
  return (
    <Dialog open onClose={onClose} title={tx("Start this plan from", "ابدأ هذه الخطة من")}>
      <p className="mb-3 text-[13px] text-muted">{tx("Lines you already changed by hand stay as you left them.", "الخطوط التي غيّرتها بيدك تبقى كما تركتها.")}</p>
      <ul className="max-h-[50vh] overflow-y-auto">
        {same.slice(0, 40).map((d) => <li key={d.plan_date}><button className={cx("pop-item justify-between rounded-[6px]", plan.meta?.source_date === d.plan_date && "is-active")} disabled={!!busy} onClick={() => go(d.plan_date)}><span>{dayName(d.plan_date, lang)}</span>{busy === d.plan_date ? <span className="text-muted">{tx("Preparing…", "جارٍ التجهيز…")}</span> : plan.meta?.source_date === d.plan_date ? <Chip tone="good">{tx("Current", "الحالية")}</Chip> : dow(d.plan_date) === dow(plan.day) ? <span className="text-[13px] text-muted">{tx("Same weekday", "اليوم نفسه من الأسبوع")}</span> : null}</button></li>)}
        {data && !same.length && <li className="py-4 text-muted">{tx("No published day before this one.", "لا يوجد يوم منشور قبل هذا اليوم.")}</li>}
      </ul>
    </Dialog>
  );
}

function Help({ onClose }: { onClose: () => void }) {
  const { tx } = useT();
  const rows: [string, string][] = [["↑ ↓", tx("Move between lines", "التنقل بين الخطوط")], ["Enter", tx("Choose the driver", "اختيار السائق")], ["B", tx("Choose the bus", "اختيار الحافلة")], ["Space", tx("Select the line (Shift for a range)", "تحديد الخط (Shift لمجموعة متتالية)")], ["X", tx("Cancel or run it again", "إلغاء الخط أو إعادته")], ["L", tx("Lock or unlock", "تثبيت أو إلغاء التثبيت")], ["N", tx("Note for the driver", "ملاحظة للسائق")], ["/", tx("Search in the plan", "البحث في الخطة")], ["Ctrl K", tx("Jump to any driver, bus or line", "الانتقال إلى أي سائق أو حافلة أو خط")], ["Ctrl Z", tx("Undo", "تراجع")], ["Ctrl Y", tx("Redo", "إعادة")], ["Esc", tx("Clear the selection", "إلغاء التحديد")]];
  return (
    <Dialog open onClose={onClose} size="sm" title={tx("Keyboard shortcuts", "اختصارات لوحة المفاتيح")}>
      <dl className="divide-y divide-line">{rows.map(([k, v]) => <div key={k} className="flex items-center justify-between gap-4 py-2 text-[13.5px]"><dt>{v}</dt><dd dir="ltr"><kbd className="rounded-[5px] border border-line-strong px-1.5 py-0.5 font-sans text-[13px] text-muted">{k}</kbd></dd></div>)}</dl>
      <p className="mt-3 text-[13px] text-muted">{tx("With the mouse, drag a driver or a bus from one line to another to swap them.", "بالفأرة، اسحب سائقًا أو حافلة من خط إلى آخر للتبديل بينهما.")}</p>
    </Dialog>
  );
}

export { alive, changedRow };
