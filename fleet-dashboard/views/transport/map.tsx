"use client";

// The whole day on one map: 200 buses and one slim list beside it. A row is a
// bus and its line; words appear only where a bus is not simply on time.

import { useCallback, useEffect, useMemo, useState } from "react";
import { useSearchParams } from "next/navigation";
import Link from "next/link";
import { Bus as Plate, Dot, Ic, SearchBox, Sk, cx, num } from "@/components/ui";
import { useT } from "@/lib/i18n";
import { fold, match, type LiveState, type Row } from "@/lib/transport";
import { CoverSheet, useRoad } from "@/components/transport/cover";
import { BusCard, stateText, useBuses, useLiveDay } from "@/components/transport/live";
import { Filters, Pick } from "@/components/transport/filters";
import FleetMap, { type Fit } from "@/components/transport/map";
import { paceOf } from "@/components/transport/pace";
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
  const ok = useCallback((r: Row, st: LiveState) => (!client || r.client_id === client) && (show === "all" || (show === "ok") === (paceOf(st) === "on_time" && !st.red))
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
  const late = running.filter((x) => paceOf(x.s) !== "on_time" || x.s.red).length;
  return (
    <div className="relative h-[calc(100dvh-52px)] w-full lg:h-dvh">
      <FleetMap buses={buses} fit={fit} switcher onPick={(id) => setPick(id && !id.startsWith("v:") ? id : null)} lines={road && picked ? [{ id: "r", coords: road.coords, width: 5 }] : []}
        stops={road && picked ? road.stops.map((x, i) => ({ id: x.id, lat: x.lat, lng: x.lng, label: x.name, tone: i < (ps?.done_n ?? 0) ? "done" : "main" })) : []} />
      <div className={cx("map-card absolute start-3 top-3 z-10 flex w-[284px] max-w-[calc(100%-24px)] flex-col overflow-hidden", side && running.length ? "bottom-3 max-lg:bottom-auto max-lg:max-h-[42vh]" : "")}>
        <div className={cx("px-3.5 pb-3 pt-3", side && running.length > 0 && "border-b border-line")}>
          <div className="flex items-start justify-between gap-2">
            <div className="min-w-0">
              <h1 className="text-[15px] font-semibold text-fg">{live && running.length ? tx(`${busesN(running.length, "en")} on the road`, `${busesN(running.length, lang)} على الطريق`) : tx("Live map", "الخريطة المباشرة")}</h1>
              {live && running.length > 0 && <p className={cx("text-[13px]", late ? "text-warn" : "text-muted")}>{late ? tx(`${late} to look at`, `${num(late, lang)} تحتاج إلى متابعة`) : tx("All on time", "كلها في الموعد")}</p>}
            </div>
            {running.length > 0 && <button className="btn btn-icon btn-sm" onClick={() => setSide(!side)} aria-expanded={side} aria-label={tx("Show or hide the list", "إظهار القائمة أو إخفاؤها")}><Ic n="chevron" size={16} className={side ? "rotate-180" : ""} /></button>}
          </div>
          {live && !running.length && <p className="mt-1.5 text-[13.5px] text-muted">{refs.lines.length ? tx("No bus is on the road now. Each one appears here by itself when its trip starts.", "لا توجد حافلات على الطريق الآن. تظهر كل حافلة هنا تلقائيًا عند بدء رحلتها.") : tx("Buses appear here once they have trips and a driver starts one.", "تظهر الحافلات هنا عندما تصبح لها رحلات ويبدأ السائق رحلته.")}</p>}
          {live && !running.length && <p className="mt-3 flex flex-wrap items-center gap-x-4 gap-y-2"><Link className="link text-[13.5px]" href={refs.lines.length ? "/transport/plan" : "/transport/today"}>{refs.lines.length ? tx("Open tomorrow's plan", "افتح خطة الغد") : tx("See what is left to set up", "اعرض خطوات التجهيز")}</Link>
            {live.parked.length > 0 && <label className="flex cursor-pointer items-center gap-2 text-[13.5px] text-body"><input type="checkbox" checked={parked} onChange={(e) => setParked(e.target.checked)} />{tx("Parked buses", "الحافلات المتوقفة")}</label>}</p>}
          {running.length > 0 && side && <div className="mt-3 flex gap-2">
            <SearchBox value={q} onChange={setQ} placeholder={tx("Bus, driver or line", "حافلة أو سائق أو خط")} className="min-w-0 flex-1" onEnter={() => list[0] && go(list[0].r.id)} />
            <Filters className="!h-[34px] !px-2.5" n={Number(show !== "all") + Number(!!client) + Number(parked)} onClear={() => { setShow("all"); setClient(""); setParked(false); }}>
              <Pick label={tx("State", "الحالة")} value={show === "all" ? "" : show} onChange={(v) => setShow((v || "all") as Show)} all={tx("All", "الكل")} options={[{ id: "late", label: `${tx("Need a look", "تحتاج إلى متابعة")} (${num(late, lang)})` }, { id: "ok", label: tx("On time", "في الموعد") }]} />
              <Pick label={tx("Client", "العميل")} value={client} onChange={setClient} all={tx("All clients", "كل العملاء")} options={refs.clients.map((c) => ({ id: c.id, label: c.name }))} />
              <label className="flex cursor-pointer items-center gap-2 text-[14px] text-body"><input type="checkbox" checked={parked} onChange={(e) => setParked(e.target.checked)} />{tx("Show parked buses too", "أظهر الحافلات المتوقفة أيضًا")}</label>
            </Filters>
          </div>}
        </div>
        {!live && <div className="space-y-4 px-3.5 pb-4">{[1, 2, 3, 4, 5].map((i) => <Sk key={i} w={`${90 - i * 7}%`} />)}</div>}
        {live && side && running.length > 0 && <div className="min-h-0 flex-1 overflow-y-auto py-1.5">
          {list.map(({ r, s: x }) => {
            const say = stateText(r, x, refs, live.minute, tx, lang), quiet = say.tone === "good";
            return (
              <button key={r.id} onClick={() => go(r.id)} className={cx("pop-item !min-h-[42px] !gap-2.5 !px-3.5 !py-1.5", pick === r.id && "is-active")}>
                <Dot tone={say.tone} hollow={say.tone === "none"} />
                <span className="w-[40px] shrink-0"><Plate n={refs.bus.get(r.vehicle_id ?? "")?.no} /></span>
                <span className="min-w-0 flex-1"><span className="block truncate text-fg">{r.name ?? refs.line.get(r.line_id ?? "")?.name}</span>{!quiet && <span className={cx("block text-[13px]", say.tone === "bad" ? "text-bad" : say.tone === "warn" ? "text-warn" : "text-muted")}>{say.text}{say.sub ? ` ${say.sub}` : ""}</span>}</span>
                {quiet && <span className="sr-only">{say.text}</span>}
              </button>
            );
          })}
          {!list.length && <p className="px-3.5 py-6 text-[13.5px] text-muted">{tx("No bus matches.", "لا توجد حافلة مطابقة.")}</p>}
        </div>}
      </div>
      {picked && ps && <div className="absolute bottom-3 end-3 z-10 max-w-[calc(100%-24px)]"><BusCard r={picked} s={ps} minute={live!.minute} onClose={() => setPick(null)} onCover={() => setCover({ row: picked, why: tx("Replace the driver", "استبدال السائق") })} /></div>}
      {cover && <CoverSheet row={cover.row} why={cover.why} onClose={() => setCover(null)} onDone={() => void day.refresh()} />}
    </div>
  );
}
