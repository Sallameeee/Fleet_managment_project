"use client";

// The whole day on one map: 200 buses, one search, three filters. The list on
// the side says the same thing in words and finds a bus on the map with a tap.

import { useCallback, useEffect, useMemo, useState } from "react";
import { useSearchParams } from "next/navigation";
import { Bus as Plate, Dot, FilterSelect, Ic, SearchBox, Segmented, Sk, cx, num } from "@/components/ui";
import { useT } from "@/lib/i18n";
import { fold, match, shortName, type LiveState, type Row } from "@/lib/transport";
import { CoverSheet, useRoad } from "@/components/transport/cover";
import { BusCard, stateText, useBuses, useLiveDay } from "@/components/transport/live";
import FleetMap, { type Fit } from "@/components/transport/map";
import { busesN } from "@/components/transport/words";

type Show = "all" | "late" | "ok";
export default function MapPage() {
  const { tx, lang } = useT();
  const day = useLiveDay();
  const { live, byId, refs } = day;
  const params = useSearchParams();
  const [pick, setPick] = useState<string | null>(params.get("trip"));
  const [q, setQ] = useState("");
  const [client, setClient] = useState("");
  const [show, setShow] = useState<Show>("all");
  const [parked, setParked] = useState(false);
  const [side, setSide] = useState(true);
  const [cover, setCover] = useState<{ row: Row; why: string } | null>(null);
  const [fit, setFit] = useState<Fit | null>(null);
  const s = fold(q);
  const ok = useCallback((r: Row, st: LiveState) => (!client || r.client_id === client) && (show === "all" || (show === "late" ? !!(st.late || st.lost || st.not_moving || st.red) : !(st.late || st.lost || st.not_moving || st.red)))
    && (!s || match(fold(`${r.name ?? refs.line.get(r.line_id ?? "")?.name} ${refs.driver.get(r.driver_id ?? "")?.name ?? ""} ${refs.bus.get(r.vehicle_id ?? "")?.no ?? ""} ${refs.client.get(r.client_id ?? "")?.name ?? ""}`), s) > 0), [client, show, s, refs]);
  const buses = useBuses(day, pick, ok, parked);
  const running = useMemo(() => (live ? Object.entries(live.states).filter(([id, x]) => x.s === "running" && byId.has(id)).map(([id, x]) => ({ r: byId.get(id)!, s: x })) : []), [live, byId]);
  const list = useMemo(() => running.filter((x) => ok(x.r, x.s)).sort((a, b) => Number(!!b.s.red) - Number(!!a.s.red) || (b.s.delay_s ?? 0) - (a.s.delay_s ?? 0)), [running, ok]);
  const picked = pick ? byId.get(pick) : null, ps = pick && live ? live.states[pick] : undefined;
  const road = useRoad(ps ? pick : null);
  useEffect(() => {
    if (fit || buses.length < 3) return;
    const xs = buses.map((b) => b.lng).sort((a, b) => a - b), ys = buses.map((b) => b.lat).sort((a, b) => a - b), v = (a: number[], p: number) => a[Math.floor((a.length - 1) * p)];
    setFit({ key: "all", pts: [[v(xs, 0.02), v(ys, 0.02)], [v(xs, 0.98), v(ys, 0.98)]], pad: 70 });
  }, [buses, fit]);
  const go = (id: string) => { setPick(id); const x = live?.states[id]; if (x?.lat != null) setFit({ key: `b${id}`, pts: [[x.lng! - 0.03, x.lat - 0.02], [x.lng! + 0.03, x.lat + 0.02]], max: 13.2 }); };
  const late = running.filter((x) => x.s.late || x.s.lost || x.s.not_moving || x.s.red).length;
  return (
    <div className="relative h-[calc(100dvh-52px)] w-full lg:h-dvh">
      <FleetMap buses={buses} fit={fit} switcher onPick={(id) => setPick(id && !id.startsWith("v:") ? id : null)} lines={road && picked ? [{ id: "r", coords: road.coords, width: 5 }] : []}
        stops={road && picked ? road.stops.map((x, i) => ({ id: x.id, lat: x.lat, lng: x.lng, label: x.name, tone: i < (ps?.done_n ?? 0) ? "done" : "main" })) : []} />
      <div className={cx("map-card absolute start-3 top-3 z-10 flex w-[330px] max-w-[calc(100%-24px)] flex-col overflow-hidden", side ? "bottom-3 max-lg:bottom-auto max-lg:max-h-[42vh]" : "")}>
        <div className="border-b border-line p-3">
          <div className="flex items-center justify-between gap-2">
            <h1 className="text-[15px] font-semibold text-fg">{live ? tx(`${busesN(running.length, "en")} on the road`, `${busesN(running.length, lang)} في الطريق`) : tx("Live map", "الخريطة المباشرة")}</h1>
            <button className="btn btn-icon btn-sm" onClick={() => setSide(!side)} aria-expanded={side} aria-label={tx("Show or hide the list", "إظهار القائمة أو إخفاؤها")}><Ic n="chevron" size={16} className={side ? "rotate-180" : ""} /></button>
          </div>
          <SearchBox value={q} onChange={setQ} placeholder={tx("Bus, driver or line", "حافلة أو سائق أو خط")} className="mt-2" onEnter={() => list[0] && go(list[0].r.id)} />
          <div className="mt-2 flex flex-wrap items-center gap-2">
            <Segmented<Show> value={show} onChange={setShow} options={[{ value: "all", label: tx("All", "الكل") }, { value: "ok", label: tx("On time", "في الموعد") }, { value: "late", label: <>{tx("Need a look", "تحتاج متابعة")} <span className="text-warn tnum">{num(late, lang)}</span></> }]} />
          </div>
          <div className="mt-2 flex items-center justify-between gap-2"><FilterSelect value={client} onChange={(v) => setClient(v ?? "")} all={tx("All clients", "كل العملاء")} options={refs.clients.map((c) => ({ id: c.id, label: c.name }))} />
            <label className="flex cursor-pointer items-center gap-1.5 text-[12.5px] text-muted"><input type="checkbox" checked={parked} onChange={(e) => setParked(e.target.checked)} />{tx("Parked buses", "الحافلات المتوقفة")}</label></div>
        </div>
        {side && <div className="min-h-0 flex-1 overflow-y-auto py-1">
          {!live ? <div className="space-y-4 p-3">{[1, 2, 3, 4, 5].map((i) => <Sk key={i} w={`${90 - i * 7}%`} />)}</div> : list.map(({ r, s: x }) => {
            const say = stateText(r, x, refs, live.minute, tx, lang);
            return (
              <button key={r.id} onClick={() => go(r.id)} className={cx("pop-item !items-start !px-3 !py-2", pick === r.id && "is-active")}>
                <span className="w-[42px] shrink-0"><Plate n={refs.bus.get(r.vehicle_id ?? "")?.no} /></span>
                <span className="min-w-0 flex-1"><span className="block truncate text-fg">{r.name ?? refs.line.get(r.line_id ?? "")?.name}</span><span className="block truncate text-[12.5px] text-muted">{shortName(refs.driver.get(r.driver_id ?? "")?.name)}{x.next ? `${lang === "ar" ? "، " : ", "}${x.next.name}` : ""}</span></span>
                <span className="flex shrink-0 items-center gap-1.5 text-[12.5px]"><Dot tone={say.tone} /><span className={say.tone === "warn" ? "text-warn" : say.tone === "bad" ? "text-bad" : "text-muted"}>{say.sub ?? say.text}</span></span>
              </button>
            );
          })}
          {live && !list.length && <p className="px-3 py-6 text-[13px] text-muted">{running.length ? tx("No bus matches.", "لا توجد حافلة مطابقة.") : tx("No bus is on the road now.", "لا توجد حافلات على الطريق الآن.")}</p>}
        </div>}
      </div>
      {picked && ps && <div className="absolute bottom-3 end-3 z-10 max-w-[calc(100%-24px)]"><BusCard r={picked} s={ps} minute={live!.minute} onClose={() => setPick(null)} onCover={() => setCover({ row: picked, why: tx("Replace the driver", "استبدال السائق") })} /></div>}
      {cover && <CoverSheet row={cover.row} why={cover.why} onClose={() => setCover(null)} onDone={() => void day.refresh()} />}
    </div>
  );
}
