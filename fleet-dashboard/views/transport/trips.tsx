"use client";

// Every trip that ran or should have run: find one by date, client, line,
// driver, bus or its number, and open its full record.

import Link from "next/link";
import { usePathname, useRouter, useSearchParams } from "next/navigation";
import { useEffect, useMemo, useState } from "react";
import { Bus as Plate, Dot, Empty, ErrorNote, PageHeader, Pager, SearchBox, SkRows, cx, num, type Tone } from "@/components/ui";
import { useT } from "@/lib/i18n";
import { addDays, clock, dayName, today, type Cover, type Dir } from "@/lib/transport";
import { Filters, Pick } from "@/components/transport/filters";
import { PACE_TONE, paceOfTrip, paceText } from "@/components/transport/pace";
import { useGet, useTransport } from "@/components/transport/store";
import { DirMark, LineName, tripsN } from "@/components/transport/words";

type Li = { id: string; plan_date: string; line_id: string | null; client_id: string | null; direction: Dir; name: string | null; depart_min: number; driver_id: string | null; vehicle_id: string | null; status: string; outcome: string | null; started_at: string | null; ended_at: string | null; cover: Cover | null; code: string | null; delay_s: number | null; km: number | null; speeding: number | null };
const SPANS = ["1", "7", "30", "90"] as const;

export default function TripsPage() {
  const { tx, lang } = useT();
  const { refs } = useTransport();
  const params = useSearchParams(), router = useRouter(), path = usePathname();
  const g = (k: string) => params.get(k) ?? "";
  const [q, setQ] = useState(g("q"));
  const span = g("span") || (g("driver") || g("bus") || g("line") ? "30" : "7"), page = Number(g("page") || 1);
  const set = (x: Record<string, string | null>) => { const p = new URLSearchParams(params.toString()); for (const [k, v] of Object.entries(x)) if (v) p.set(k, v); else p.delete(k); if (!("page" in x)) p.delete("page"); router.replace(`${path}?${p}`, { scroll: false }); };
  useEffect(() => { const h = setTimeout(() => { if (q !== g("q")) set({ q: q || null }); }, 300); return () => clearTimeout(h); /* eslint-disable-next-line react-hooks/exhaustive-deps */ }, [q]);
  const to = g("to") || today(), from = g("from") || addDays(to, -(Number(span) - 1));
  const url = useMemo(() => { const p = new URLSearchParams({ start: from, end: to, page: String(page - 1) }); for (const k of ["client", "line", "driver", "bus", "state", "q"]) if (params.get(k)) p.set(k, params.get(k)!); return `/trips?${p}`; }, [params, from, to, page]);
  const { data, error, loading, reload } = useGet<{ rows: Li[]; total: number; size: number }>(url);
  const spanName: Record<string, string> = { "1": tx("Today", "اليوم"), "7": tx("Last 7 days", "آخر ٧ أيام"), "30": tx("Last 30 days", "آخر ٣٠ يومًا"), "90": tx("Last 90 days", "آخر ٩٠ يومًا") };
  const say = (r: Li): { tone: Tone; t: string; sub?: string } => r.status === "cancelled" ? { tone: "none", t: tx("Cancelled", "ملغاة") } : r.status === "merged" ? { tone: "info", t: tx("Carried by another line", "نقلها خط آخر") }
    : r.outcome === "missed" ? { tone: "bad", t: tx("Did not run", "لم تتم") } : r.outcome ? { tone: PACE_TONE[paceOfTrip(r.outcome)], t: paceText(paceOfTrip(r.outcome), r.delay_s, tx, lang) }
    // this list does not follow the bus, so it says where the trip is and claims nothing about its time
    : r.started_at ? { tone: "info", t: tx("On the road", "في الطريق") } : { tone: "none", t: tx("Not started", "لم تبدأ") };
  const some = ["client", "line", "driver", "bus", "state", "q"].some((k) => params.get(k));
  const RESULT: [string, string][] = [["done", tx("Done", "تمت")], ["late", tx("Late", "متأخرة")], ["missed", tx("Did not run", "لم تتم")], ["covered", tx("Driver replaced", "استُبدل سائقها")], ["merged", tx("Joined with another line", "دُمجت مع خط آخر")], ["speeding", tx("With speeding", "بها تجاوز سرعة")], ["cancelled", tx("Cancelled", "ملغاة")], ["running", tx("On the road", "في الطريق")], ["upcoming", tx("Not started yet", "لم تبدأ بعد")]];
  // what is being shown, in words: a filter that came with a link is never hidden behind the button
  const chosen = [refs.client.get(g("client"))?.name, refs.line.get(g("line"))?.name, refs.driver.get(g("driver"))?.name, g("bus") && tx(`Bus ${refs.bus.get(g("bus"))?.no ?? ""}`, `الحافلة ${refs.bus.get(g("bus"))?.no ?? ""}`), RESULT.find(([k]) => k === g("state"))?.[1]].filter(Boolean) as string[];
  const clear = () => { setQ(""); router.replace(path, { scroll: false }); };
  const start = !refs.lines.length && !!data && !data.total && !some;       // a company that has not run a day yet
  let last = "";
  return (
    <>
      <PageHeader title={tx("Trips", "الرحلات")} meta={data && !refs.lines.length && !data.total ? undefined : data ? <>{data.total > 0 && <>{tripsN(data.total, lang)}{lang === "ar" ? "، " : ", "}</>}{from === to ? dayName(to, lang) : `${dayName(from, lang, { day: "numeric", month: "long" })} – ${dayName(to, lang, { day: "numeric", month: "long" })}`}</> : " "} />
      {error && <ErrorNote onRetry={() => void reload()}>{error}</ErrorNote>}
      {start ? <Empty className="tr-none" title={tx("No trips yet", "لا توجد رحلات بعد")} action={<Link className="btn btn-primary" href="/transport/today">{tx("See what is left to set up", "اعرض خطوات التجهيز")}</Link>}>{tx("Every trip is kept here once its plan is published, with its times, its path and its result.", "تُحفظ كل رحلة هنا بعد نشر خطتها، بمواعيدها ومسارها ونتيجتها.")}</Empty> : <>
      <div className="tr-bar">
        <SearchBox value={q} onChange={setQ} placeholder={tx("Trip number, line, driver or bus", "رقم رحلة أو خط أو سائق أو حافلة")} className="w-full sm:w-[300px]" />
        <Filters n={chosen.length + Number(!!g("from") || !!g("span"))} onClear={clear}>
          <label className="block"><span className="lbl">{tx("Period", "الفترة")}</span><select className="field" value={g("from") ? "" : span} onChange={(e) => set({ span: e.target.value, from: null, to: null })}>{g("from") && <option value="">{tx("Chosen days", "أيام محددة")}</option>}{SPANS.map((s) => <option key={s} value={s}>{spanName[s]}</option>)}</select></label>
          <div className="grid grid-cols-2 gap-2.5">
            <label className="block"><span className="lbl">{tx("From", "من")}</span><input type="date" className="field !px-2" value={from} max={to} onChange={(e) => e.target.value && set({ from: e.target.value, to })} /></label>
            <label className="block"><span className="lbl">{tx("To", "إلى")}</span><input type="date" className="field !px-2" value={to} min={from} onChange={(e) => e.target.value && set({ from, to: e.target.value })} /></label>
          </div>
          <Pick label={tx("Result", "النتيجة")} value={g("state")} onChange={(v) => set({ state: v })} all={tx("Any result", "كل النتائج")} options={RESULT.map(([id, label]) => ({ id, label }))} />
          <Pick label={tx("Client", "العميل")} value={g("client")} onChange={(v) => set({ client: v })} all={tx("All clients", "كل العملاء")} options={refs.clients.map((c) => ({ id: c.id, label: c.name }))} />
          <Pick label={tx("Line", "الخط")} value={g("line")} onChange={(v) => set({ line: v })} all={tx("All lines", "كل الخطوط")} options={refs.lines.map((l) => ({ id: l.id, label: l.name }))} />
          <Pick label={tx("Driver", "السائق")} value={g("driver")} onChange={(v) => set({ driver: v })} all={tx("All drivers", "كل السائقين")} options={refs.raw.drivers.map((d) => ({ id: d.id, label: d.name }))} />
          <Pick label={tx("Bus", "الحافلة")} value={g("bus")} onChange={(v) => set({ bus: v })} all={tx("All buses", "كل الحافلات")} options={refs.raw.vehicles.map((b) => ({ id: b.id, label: b.no }))} />
        </Filters>
        {chosen.length > 0 && <p className="text-[13.5px] text-muted"><bdi className="text-body">{chosen.join(lang === "ar" ? "، " : ", ")}</bdi> <button className="link ms-2" onClick={clear}>{tx("Clear", "مسح")}</button></p>}
      </div>
      <div className="tbl-wrap"><table className={cx("tbl", loading && data && "opacity-60")}>
        <thead><tr><th>{tx("Trip", "الرحلة")}</th><th>{tx("Departure", "التحرك")}</th><th>{tx("Line", "الخط")}</th><th>{tx("Driver", "السائق")}</th><th>{tx("Bus", "الحافلة")}</th><th>{tx("Result", "النتيجة")}</th></tr></thead>
        <tbody>
          {!data ? <SkRows rows={10} cols={[70, 64, 200, 150, 44, 90]} /> : data.rows.flatMap((r) => {
            const x = say(r), head = r.plan_date !== last && from !== to;
            last = r.plan_date;
            const href = `/transport/trips/${r.id}`;
            return [
              head && <tr key={r.plan_date} className="!cursor-default"><td colSpan={6} className="!h-auto !border-b-line !pb-2 !pt-6 text-[14px] font-medium text-fg">{dayName(r.plan_date, lang)}</td></tr>,
              <tr key={r.id} className="cursor-pointer" onClick={() => router.push(href)}>
                <td className="whitespace-nowrap"><Link href={href} className="tnum text-muted hover:text-fg hover:underline" onClick={(e) => e.stopPropagation()}><bdi>{r.code ?? "–"}</bdi></Link></td>
                <td className="whitespace-nowrap"><span className="flex items-center gap-1.5 tnum"><DirMark d={r.direction} />{clock(r.depart_min, lang)}</span></td>
                <td className="min-w-[190px]"><LineName name={r.name ?? refs.line.get(r.line_id ?? "")?.name} client={refs.client.get(r.client_id ?? "")?.name} /></td>
                <td className="min-w-[150px]"><bdi>{refs.driver.get(r.driver_id ?? "")?.name ?? "–"}</bdi>{r.cover?.kind === "driver" || r.cover?.kind === "swap" ? <span className="block text-[13px] text-info">{tx("Covered for ", "بدلًا من ")}{refs.driver.get(r.cover.from_driver_id ?? "")?.name ?? "–"}</span> : r.cover?.kind === "helper" ? <span className="block text-[13px] text-info">{tx("Also carried another line", "نقلت خطًا آخر معها")}</span> : null}</td>
                <td><Plate n={refs.bus.get(r.vehicle_id ?? "")?.no} /></td>
                <td className="whitespace-nowrap"><span className="flex items-center gap-2"><Dot tone={x.tone} hollow={x.tone === "none"} /><span className={x.tone === "bad" ? "text-bad" : x.tone === "warn" ? "text-warn" : "text-fg"}>{x.t}</span></span>{!!r.speeding && <span className="ms-[15px] block text-[13px] text-warn">{tx(`Speeding ${r.speeding}`, `تجاوز السرعة ${num(r.speeding, lang)}`)}</span>}</td>
              </tr>,
            ];
          })}
        </tbody>
      </table></div>
      {data && !data.rows.length && <Empty className="mt-2" title={some ? tx("No trip matches", "لا توجد رحلات مطابقة") : tx("No trips in this period", "لا توجد رحلات في هذه الفترة")} action={some && <button className="btn btn-line" onClick={clear}>{tx("Clear the filters", "امسح التصفية")}</button>}>{some ? tx("Widen the period or clear the filters.", "وسّع الفترة أو امسح عوامل التصفية.") : tx("Trips appear here once their plan is published.", "تظهر الرحلات هنا بعد نشر خطتها.")}</Empty>}
      {data && <Pager page={page} size={data.size} total={data.total} onPage={(p) => { set({ page: String(p) }); window.scrollTo({ top: 0 }); }} />}
      </>}
    </>
  );
}
