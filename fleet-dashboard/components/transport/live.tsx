"use client";

// The live day, shared by Today and the full map: one poll, one way to say what
// a trip is doing, one card for a bus.

import Link from "next/link";
import { useCallback, useEffect, useMemo } from "react";
import { Bus as Plate, Dot, Ic, StopLine, cx, num, telHref, type Tone } from "@/components/ui";
import { useT } from "@/lib/i18n";
import { fmtTime } from "@/lib/time";
import { clock, today, type Attention, type LiveState, type Refs, type Row, type TodayOut } from "@/lib/transport";
import type { BusTone, MapBus } from "./map";
import { useGet, usePlan, useTransport } from "./store";
import { PROBLEM, delayText, minutes, offText, untilText } from "./words";

type Tx = (e: string, a: string) => string;
export type LiveDay = ReturnType<typeof useLiveDay>;

export function useLiveDay() {
  const plan = usePlan(today(), { poll: 6000 });
  const live = useGet<TodayOut>("/today", 5000);
  const { refs, seen } = useTransport();
  const d = live.data;
  const reloadPlan = plan.reload, reloadLive = live.reload;
  // the live answer knows of a newer plan before our own poll does
  useEffect(() => { if (d && plan.meta && d.revision > plan.meta.revision && !plan.saving) void reloadPlan(); }, [d, plan.meta, plan.saving, reloadPlan]);
  useEffect(() => { const h = () => { void reloadPlan(); void reloadLive(); }; window.addEventListener("transport:day", h); return () => window.removeEventListener("transport:day", h); }, [reloadPlan, reloadLive]);
  const rows = useMemo(() => [...plan.rows, ...(d?.extra ?? []).filter((x) => !plan.byId.has(x.id))], [plan.rows, plan.byId, d]);
  const byId = useMemo(() => new Map(rows.map((r) => [r.id, r])), [rows]);
  const refresh = useCallback(async () => { await Promise.all([reloadPlan(), reloadLive()]); }, [reloadPlan, reloadLive]);
  return { plan, live: d, rows, byId, refs, seen, error: live.error ?? plan.error, loading: !d || plan.loading, refresh };
}

export type Say = { tone: Tone; text: string; sub?: string };
/** What this trip is doing, in two or three words. */
export function stateText(r: Row, s: LiveState | undefined, refs: Refs, minute: number, tx: Tx, lang: string): Say {
  const left = r.depart_min - minute;
  if (!s) return { tone: "none", text: tx("Planned", "مخططة") };
  switch (s.s) {
    case "cancelled": return { tone: "none", text: tx("Cancelled", "ملغاة") };
    case "merged": return { tone: "info", text: tx("Carried by another line", "ينقلها خط آخر") };
    case "missed": return { tone: "bad", text: tx("Did not run", "لم تتم") };
    case "done": return { tone: "good", text: tx("Arrived", "وصلت"), sub: r.ended_at ? fmtTime(r.ended_at, lang) : undefined };
    case "done_late": return { tone: "warn", text: tx("Arrived late", "وصلت متأخرة"), sub: s.delay_s ? minutes(s.delay_s / 60, lang) : r.ended_at ? fmtTime(r.ended_at, lang) : undefined };
    case "running":
      if (s.lost) return { tone: "warn", text: tx("No signal", "انقطعت الإشارة"), sub: s.at ? tx(`since ${fmtTime(s.at, "en")}`, `منذ ${fmtTime(s.at, lang)}`) : undefined };
      if (s.not_moving) return { tone: "warn", text: tx("Started, not moving", "بدأت ولم تتحرك") };
      if (s.late) return { tone: "warn", text: delayText(s.delay_s, tx, lang) };
      return { tone: "good", text: s.next?.at_stop ? tx("At a stop", "عند محطة") : tx("On the way", "في الطريق"), sub: s.delay_s != null ? delayText(s.delay_s, tx, lang) : undefined };
    default: {
      const bad: Record<string, [string, string]> = { no_driver: ["No driver", "بلا سائق"], no_bus: ["No bus", "بلا حافلة"], absent: ["Driver absent", "السائق غائب"], problem: ["Driver has a problem", "السائق أبلغ عن مشكلة"], bus_out: ["Bus not available", "الحافلة غير متاحة"], not_started: ["Not started", "لم تبدأ"], will_miss: ["Will not make it", "لن يلحق بالموعد"], driver_twice: ["Driver on two trips", "السائق على رحلتين"], bus_twice: ["Bus on two trips", "الحافلة على رحلتين"], breakdown: ["Broke down", "تعطلت"] };
      if (s.need && bad[s.need]) return { tone: "bad", text: tx(...bad[s.need]), sub: untilText(left, tx, lang) };
      const c = r.confirmed_at || s.ok === "confirmed";
      return { tone: "none", text: untilText(left, tx, lang), sub: c ? tx("confirmed", "أكّد السائق") : r.pub ? tx("not confirmed", "لم يؤكد") : tx("not published", "لم تُنشر") };
    }
  }
}

export function busTone(s: LiveState): BusTone { return s.lost ? "idle" : s.red ? "bad" : s.late || s.not_moving ? "late" : "ok"; }

export function useBuses(day: LiveDay, pick: string | null, show: (r: Row, s: LiveState) => boolean, parked: boolean): MapBus[] {
  const { live, byId, refs } = day;
  return useMemo(() => {
    if (!live) return [];
    const out: MapBus[] = [];
    for (const [id, s] of Object.entries(live.states)) {
      const r = byId.get(id);
      if (s.s !== "running" || s.lat == null || !r) continue;
      out.push({ id, no: refs.bus.get(r.vehicle_id ?? "")?.no ?? "", lat: s.lat, lng: s.lng!, hd: (s.kmh ?? 0) > 3 ? s.heading ?? null : null, tone: busTone(s), on: id === pick, dim: !show(r, s) });
    }
    if (parked) for (const p of live.parked) out.push({ id: `v:${p.v}`, no: refs.bus.get(p.v)?.no ?? "", lat: p.lat, lng: p.lng, hd: null, tone: "idle", on: pick === `v:${p.v}`, dim: false });
    return out;
  }, [live, byId, refs, pick, show, parked]);
}

/** The card of one bus on the road. */
export function BusCard({ r, s, onClose, onCover, minute }: { r: Row; s: LiveState; onClose: () => void; onCover?: () => void; minute: number }) {
  const { tx, lang } = useT();
  const { refs, me } = useTransport();
  const d = refs.driver.get(r.driver_id ?? ""), say = stateText(r, s, refs, minute, tx, lang);
  const line = refs.line.get(r.line_id ?? "");
  const Fact = ({ k, children }: { k: string; children: React.ReactNode }) => <div className="min-w-0"><dt className="text-[12px] text-faint">{k}</dt><dd className="truncate text-fg">{children}</dd></div>;
  return (
    <div className="map-card rise w-[320px] max-w-full p-3.5 text-[13.5px]">
      <div className="flex items-start gap-2.5">
        <Plate n={refs.bus.get(r.vehicle_id ?? "")?.no} className="mt-0.5" />
        <span className="min-w-0 flex-1"><span className="block truncate font-medium text-fg">{r.name ?? line?.name}</span><span className="block truncate text-[12.5px] text-muted">{refs.client.get(r.client_id ?? "")?.name}</span></span>
        <button onClick={onClose} className="btn btn-icon btn-sm -me-1.5 -mt-1" aria-label={tx("Close", "إغلاق")}><Ic n="close" size={16} /></button>
      </div>
      <p className="mt-2.5 flex items-center gap-2"><Dot tone={say.tone} live={s.s === "running" && !s.lost} /><span className={cx("font-medium", say.tone === "good" ? "text-accent" : say.tone === "warn" ? "text-warn" : say.tone === "bad" ? "text-bad" : "text-fg")}>{say.text}</span>{say.sub && <span className="text-muted">{say.sub}</span>}</p>
      {s.stops_n ? <div className="mt-2"><StopLine total={s.stops_n} done={s.done_n ?? 0} live={s.s === "running"} width={288} /></div> : null}
      <dl className="mt-3 grid grid-cols-2 gap-x-4 gap-y-2.5">
        <Fact k={tx("Driver", "السائق")}><bdi>{d?.name ?? "–"}</bdi></Fact>
        <Fact k={tx("Speed", "السرعة")}><span className="tnum">{s.kmh != null ? `${num(s.kmh, lang)} ${tx("km/h", "كم/س")}` : "–"}</span></Fact>
        <Fact k={tx("Next stop", "المحطة التالية")}>{s.next?.name ?? "–"}</Fact>
        <Fact k={tx("Arrives", "يصل إليها")}><span className="tnum">{s.next?.eta ? fmtTime(s.next.eta, lang) : "–"}</span></Fact>
        <Fact k={tx("End of the line", "نهاية الخط")}><span className="tnum">{s.end_eta ? fmtTime(s.end_eta, lang) : clock(r.depart_min + r.duration_min, lang)}</span></Fact>
        <Fact k={tx("Last update", "آخر تحديث")}><span className="tnum">{s.ago_s == null ? "–" : s.ago_s < 20 ? tx("now", "الآن") : s.ago_s < 90 ? tx(`${s.ago_s} s ago`, `منذ ${num(s.ago_s, lang)} ث`) : fmtTime(s.at, lang)}</span>{s.source && <span className="text-muted">{lang === "ar" ? "، " : ", "}{s.source === "device" ? tx("device", "جهاز الحافلة") : tx("phone", "هاتف السائق")}</span>}</Fact>
      </dl>
      <div className="mt-3 flex gap-2 border-t border-line pt-3">
        <Link className="btn btn-line btn-sm" href={`/transport/trips/${r.id}`}>{tx("Trip details", "تفاصيل الرحلة")}</Link>
        {telHref(d?.phone) && <a className="btn btn-line btn-sm" href={telHref(d?.phone)!}><Ic n="phone" size={14} />{tx("Call", "اتصال")}</a>}
        {onCover && me.can_edit && <button className="btn btn-quiet btn-sm" onClick={onCover}>{tx("Replace", "استبدال")}</button>}
      </div>
    </div>
  );
}

/** Why a line is in the list of things to do. */
export function attentionText(a: Attention, r: Row, refs: Refs, byId: Map<string, Row>, tx: Tx, lang: string): string {
  const name = refs.driver.get(a.was ?? r.driver_id ?? "")?.name ?? "";
  const other = a.other ? byId.get(a.other) : undefined, on = other ? other.name ?? refs.line.get(other.line_id ?? "")?.name ?? "" : "";
  const p = a.problem ? tx(...(PROBLEM[a.problem] ?? PROBLEM.other)) : "";
  switch (a.kind) {
    case "no_driver": return name ? tx(`No driver. ${name} was removed from it.`, `بلا سائق. كان عليه ${name}.`) : tx("No driver", "بلا سائق");
    case "no_bus": return tx("No bus", "بلا حافلة");
    case "absent": return tx(`${name}: `, `${name}: `) + offText({ why: a.why ?? "leave", reason: refs.absence("driver", r.driver_id ?? "", today())?.reason }, tx, lang);
    case "problem": return `${name}: ${p}${a.note ? `. ${a.note}` : ""}`;
    case "breakdown": return `${p}${a.note ? `. ${a.note}` : ""}`;
    case "bus_out": return tx(`Bus ${refs.bus.get(r.vehicle_id ?? "")?.no} is not available`, `الحافلة ${refs.bus.get(r.vehicle_id ?? "")?.no} غير متاحة`);
    case "driver_twice": return tx(`${name} is also on ${on}`, `${name} على خط آخر في الوقت نفسه: ${on}`);
    case "bus_twice": return tx(`The bus is also on ${on}`, `الحافلة على خط آخر في الوقت نفسه: ${on}`);
    case "not_started": return tx(`${name} has not started. ${minutes(a.late_min ?? 0, "en")} past departure.`, `لم يبدأ ${name}، ومضى على موعد التحرك ${minutes(a.late_min ?? 0, lang)}.`);
    case "will_miss": return tx(`${name} cannot reach the first stop in time (${minutes(a.late_min ?? 0, "en")} late)`, `لن يصل ${name} إلى أول محطة في الموعد (متأخر ${minutes(a.late_min ?? 0, lang)})`);
    case "unconfirmed": return a.seen ? tx(`${name} saw it and has not confirmed`, `${name} شاهد التكليف ولم يؤكد`) : tx(`${name} has not seen it yet`, `${name} لم يشاهد التكليف بعد`);
    case "not_moving": return tx(`${name} pressed start, but the bus is not moving`, `ضغط ${name} بدء الرحلة، لكن الحافلة لا تتحرك`);
    case "late": return tx(`Arrives ${minutes(a.late_min ?? 0, "en")} late${a.eta ? `, at ${fmtTime(a.eta, "en")}` : ""}`, `تصل متأخرة ${minutes(a.late_min ?? 0, lang)}${a.eta ? `، نحو ${fmtTime(a.eta, lang)}` : ""}`);
    case "lost": return tx(`No signal since ${fmtTime(a.since, "en")}`, `انقطعت الإشارة منذ ${fmtTime(a.since, lang)}`);
    case "unpublished": return tx("Changed and not published yet", "تغيّرت ولم تُنشر بعد");
    default: return a.kind;
  }
}
