"use client";

// The board for days when most assignments change. Lines on one side, whoever
// is still free on the other. Pick a line, pick a person: the person leaves the
// list, the line fills, and the next empty line is already selected. Dragging
// does the same. What is left on both sides is always in plain sight.

import { useEffect, useMemo, useRef, useState } from "react";
import { Bus as Plate, Ic, SearchBox, Segmented, cx, num } from "@/components/ui";
import { useT } from "@/lib/i18n";
import { alive, clock, fold, match, type Insights, type Refs, type Row } from "@/lib/transport";
import { busCands, driverCands, rank, type Cand } from "./picker";
import type { Group, PlanActions } from "./plan-row";
import { busesN, driversN, linesN } from "./words";

export function PlanBoard({ groups, refs, rows, day, ins, act, withBus, setWithBus, onClear }: {
  groups: Group[]; refs: Refs; rows: Row[]; day: string; ins: Insights | null; act: PlanActions; withBus: boolean; setWithBus: (v: boolean) => void; onClear: (gs: Group[]) => void;
}) {
  const { tx, lang } = useT();
  const [at, setAt] = useState<string | null>(null);
  const [show, setShow] = useState<"all" | "empty">("all");
  const [client, setClient] = useState("");
  const [q, setQ] = useState("");
  const [pq, setPq] = useState("");
  const [side, setSide] = useState<"driver" | "bus">("driver");
  const [over, setOver] = useState<string | null>(null);
  const [done, setDone] = useState<string | null>(null);
  const list = useRef<HTMLDivElement>(null);

  const usable = useMemo(() => groups.filter((g) => g.live.length), [groups]);
  const lacks = (g: Group) => g.live.some((r) => !r.driver_id) || g.live.some((r) => !r.vehicle_id);
  const seen = useMemo(() => usable.filter((g) => (!client || g.clientId === client) && (!q || match(g.hay, fold(q)) > 0) && (show === "all" || lacks(g) || g.key === at)), [usable, client, q, show, at]);
  const empty = useMemo(() => usable.filter(lacks), [usable]);
  const cur = usable.find((g) => g.key === at) ?? null;

  useEffect(() => {
    if (cur && !cur.live.some((r) => !r.driver_id) && cur.live.some((r) => !r.vehicle_id)) setSide("bus");
    else if (cur && cur.live.some((r) => !r.driver_id)) setSide("driver");
    // eslint-disable-next-line react-hooks/exhaustive-deps
  }, [at]);
  useEffect(() => { list.current?.querySelector(`[data-b="${at}"]`)?.scrollIntoView({ block: "nearest", behavior: "smooth" }); }, [at]);

  const take = cur?.live ?? [];
  const busyD = useMemo(() => new Set(rows.filter((r) => alive(r) && r.driver_id).map((r) => r.driver_id)), [rows]);
  const busyB = useMemo(() => new Set(rows.filter((r) => alive(r) && r.vehicle_id).map((r) => r.vehicle_id)), [rows]);
  const usualD = cur ? (take[0]?.base?.driver_id ?? refs.line.get(cur.line ?? "")?.default_driver_id ?? null) : null;
  const usualB = cur ? (take[0]?.base?.vehicle_id ?? refs.line.get(cur.line ?? "")?.default_vehicle_id ?? null) : null;

  const people: Cand[] = useMemo(() => {
    const all = side === "driver" ? driverCands(refs, rows, take, day, ins, tx, lang) : busCands(refs, rows, take, day, tx, lang);
    const busy = side === "driver" ? busyD : busyB, usual = side === "driver" ? usualD : usualB;
    const free = all.filter((c) => c.group !== "off" && (cur ? c.group !== "swap" && (!busy.has(c.id) || c.group === "then" || c.group === "tight") : !busy.has(c.id)));
    const r = rank(free, pq);
    const u = r.find((c) => c.id === usual);
    return u && !pq ? [{ ...u, best: true, note: tx("Usually on this line", "المعتاد على هذا الخط") }, ...r.filter((c) => c !== u)] : r;
    // eslint-disable-next-line react-hooks/exhaustive-deps
  }, [side, refs, rows, day, ins, at, pq, lang, busyD, busyB]);
  const leftD = refs.drivers.filter((d) => !busyD.has(d.id) && !refs.driverOff(d.id, day)).length, leftB = refs.buses.filter((b) => !busyB.has(b.id) && !refs.busOff(b.id, day)).length;

  const place = (g: Group, id: string, kind: "driver" | "bus") => {
    (kind === "driver" ? act.driver : act.bus)(g.live, id);
    setDone(g.key);
    setTimeout(() => setDone((d) => (d === g.key ? null : d)), 900);
    // on to the next line that is still empty (this one stays if it still lacks its bus)
    const order = seen.length ? seen : usable;
    const i = order.findIndex((x) => x.key === g.key);
    const own = refs.driver.get(id)?.usual_vehicle_id;
    const full = kind === "driver" ? g.live.every((r) => r.vehicle_id) || (withBus && !!own && !busyB.has(own)) : g.live.every((r) => r.driver_id);
    if (!full) { setSide(kind === "driver" ? "bus" : "driver"); setAt(g.key); return; }
    const next = [...order.slice(i + 1), ...order.slice(0, i)].find(lacks);
    setAt(next?.key ?? null);
    setPq("");
  };

  return (
    <div className="grid min-h-0 gap-0 overflow-hidden rounded-[8px] border border-line lg:grid-cols-[minmax(0,1fr)_340px]" style={{ height: "calc(100dvh - 236px)", minHeight: 460 }}>
      <div className="flex min-h-0 min-w-0 flex-col">
        <div className="flex flex-wrap items-center gap-2 border-b border-line px-3 py-2">
          <Segmented value={show} onChange={setShow} options={[{ value: "all", label: <>{tx("All lines", "كل الخطوط")} <span className="tnum text-faint">{num(usable.length, lang)}</span></> }, { value: "empty", label: <>{tx("Still empty", "ما زالت فارغة")} <span className={cx("tnum", empty.length ? "text-bad" : "text-faint")}>{num(empty.length, lang)}</span></> }]} />
          <select value={client} onChange={(e) => setClient(e.target.value)} className={cx("field field-sm !w-auto max-w-[190px]", client && "is-set")} aria-label={tx("Client", "العميل")}>
            <option value="">{tx("All clients", "كل العملاء")}</option>
            {refs.clients.map((c) => <option key={c.id} value={c.id}>{c.name}</option>)}
          </select>
          <SearchBox value={q} onChange={setQ} placeholder={tx("Line, driver or bus", "خط أو سائق أو حافلة")} className="w-[190px]" />
          <span className="flex-1" />
          <button type="button" className="btn btn-line btn-sm" disabled={!seen.some((g) => g.driver || g.bus || g.splitD || g.splitB)} onClick={() => onClear(seen)}>
            <Ic n="refresh" size={14} />{client || q ? tx(`Clear these ${linesN(seen.length, "en")}`, `أفرغ هذه الخطوط (${num(seen.length, lang)})`) : tx("Clear all lines", "أفرغ كل الخطوط")}
          </button>
        </div>
        <div ref={list} className="min-h-0 flex-1 overflow-y-auto p-2">
          <div className="grid gap-1 [grid-template-columns:repeat(auto-fill,minmax(286px,1fr))]">
            {seen.map((g) => {
              const d = g.live.find((r) => r.driver_id)?.driver_id, b = g.live.find((r) => r.vehicle_id)?.vehicle_id;
              const need = lacks(g), warn = g.open.some(({ i }) => i.sev === "warn"), stop = g.stop;
              return (
                <button key={g.key} type="button" data-b={g.key} onClick={() => setAt((x) => (x === g.key ? null : g.key))}
                  draggable={!!d || !!b}
                  onDragStart={(e) => { e.dataTransfer.setData("text/tr", JSON.stringify({ g: g.key, what: "driver" })); e.dataTransfer.setData("tr/driver", "1"); }}
                  onDragOver={(e) => { if ([...e.dataTransfer.types].some((t) => t.startsWith("tr/"))) { e.preventDefault(); setOver(g.key); } }} onDragLeave={() => setOver((o) => (o === g.key ? null : o))}
                  onDrop={(e) => {
                    e.preventDefault(); setOver(null);
                    const x = JSON.parse(e.dataTransfer.getData("text/tr") || "{}");
                    if (x.id) place(g, x.id, x.what);
                    else if (x.g && x.g !== g.key) act.drop(x.g, g.key, "driver");
                  }}
                  className={cx("tr-tile", need && "is-empty", at === g.key && "is-at", over === g.key && "is-over", done === g.key && "is-done", stop && "is-stop")}>
                  <span className="w-[62px] shrink-0 text-[12.5px] font-medium tnum text-fg">{clock(g.first, lang)}</span>
                  <span className="min-w-0 flex-1">
                    <span className="block truncate text-[13px] text-fg" title={g.name}>{g.name}</span>
                    <span className="flex h-[20px] items-center gap-1.5 text-[12.5px]">
                      {d ? <bdi className="truncate text-body">{refs.driver.get(d)?.name}</bdi> : <span className="text-bad">{tx("No driver", "بلا سائق")}</span>}
                      {b ? <Plate n={refs.bus.get(b)?.no} /> : <span className="text-bad">{d ? tx("no bus", "بلا حافلة") : ""}</span>}
                    </span>
                  </span>
                  {(warn || stop) && !need && <Ic n="warn" size={14} className={stop ? "text-bad" : "text-warn"} />}
                </button>
              );
            })}
          </div>
          {!seen.length && <p className="px-3 py-10 text-muted">{show === "empty" ? tx("Every line has a driver and a bus.", "كل خط له سائق وحافلة.") : tx("No line matches.", "لا يوجد خط مطابق.")}</p>}
        </div>
      </div>
      <aside className="flex min-h-0 flex-col border-line bg-sunken max-lg:border-t lg:border-s">
        <div className="border-b border-line px-3 pb-2.5 pt-3">
          <p className="min-h-[42px] text-[13.5px] leading-snug">
            {cur ? <><span className="text-muted">{side === "driver" ? tx("Who takes", "من يقود") : tx("Which bus for", "أي حافلة تخدم")}</span> <span className="font-medium text-fg">{cur.name}</span><span className="text-muted">{lang === "ar" ? "، " : ", "}{clock(cur.first, lang)}{cur.live[0]?.expected ? tx(`, ${cur.live[0].expected} people`, `، ${num(cur.live[0].expected, lang)} موظفًا`) : ""}</span></>
              : <span className="text-muted">{empty.length ? tx("Pick a line, then a driver. The next empty line is selected for you.", "اختر خطًا ثم سائقًا، وسننتقل بك إلى الخط الفارغ التالي.") : tx("Nothing is empty. Pick a line to change it.", "لا يوجد خط فارغ. اختر أي خط لتغييره.")}</span>}
          </p>
          <div className="mt-2 flex items-center gap-2">
            <Segmented value={side} onChange={setSide} options={[{ value: "driver", label: <>{tx("Drivers", "السائقون")} <span className="tnum text-faint">{num(leftD, lang)}</span></> }, { value: "bus", label: <>{tx("Buses", "الحافلات")} <span className="tnum text-faint">{num(leftB, lang)}</span></> }]} />
            <SearchBox value={pq} onChange={setPq} placeholder={tx("Search", "بحث")} className="min-w-0 flex-1" onEnter={() => cur && people[0] && place(cur, people[0].id, side)} />
          </div>
          {side === "driver" && <label className="mt-2 flex cursor-pointer items-center gap-2 text-[12.5px] text-muted"><input type="checkbox" checked={withBus} onChange={(e) => setWithBus(e.target.checked)} />{tx("The bus moves with its driver", "تنتقل الحافلة مع سائقها")}</label>}
        </div>
        <div className="min-h-0 flex-1 overflow-y-auto p-1.5">
          {people.map((c) => {
            const d = side === "driver" ? refs.driver.get(c.id) : null, b = side === "bus" ? refs.bus.get(c.id) : null;
            const own = d?.usual_vehicle_id && !busyB.has(d.usual_vehicle_id) ? refs.bus.get(d.usual_vehicle_id) : null;
            return (
              <button key={c.id} type="button" draggable onDragStart={(e) => { e.dataTransfer.setData("text/tr", JSON.stringify({ id: c.id, what: side })); e.dataTransfer.setData(`tr/${side}`, "1"); }} onClick={() => cur && place(cur, c.id, side)}
                className={cx("tr-person", c.best && "is-best", !cur && "cursor-grab")}>
                <span className="min-w-0 flex-1">
                  <span className="flex items-center gap-2"><bdi className="truncate font-medium text-fg">{d ? d.name : tx(`${b?.seats ?? "?"} seats`, b?.seats ? `${num(b.seats, lang)} مقعدًا` : "المقاعد غير معروفة")}</bdi></span>
                  {(c.warn || c.note || c.group === "tight") && <span className={cx("block truncate text-[12px]", c.warn || c.group === "tight" ? "text-warn" : c.best ? "text-accent" : "text-muted")}>{c.warn ?? (c.group === "tight" ? tx("The time is tight", "الوقت ضيق") : c.note)}</span>}
                </span>
                {own && <Plate n={own.no} />}
                {b && <Plate n={b.no} />}
              </button>
            );
          })}
          {!people.length && <p className="px-3 py-8 text-[13px] text-muted">{side === "driver" ? tx("Every available driver is on a line.", "كل السائقين المتاحين على خطوطهم.") : tx("Every available bus is on a line.", "كل الحافلات المتاحة على خطوطها.")}</p>}
        </div>
        <p className="border-t border-line px-3 py-2 text-[12.5px] text-muted">
          {tx("Left: ", "المتبقي: ")}{driversN(leftD, lang)}{lang === "ar" ? "، " : ", "}{busesN(leftB, lang)}{lang === "ar" ? "، " : ", "}<span className={empty.length ? "text-bad" : "text-accent"}>{empty.length ? tx(`${linesN(empty.length, "en")} empty`, `${linesN(empty.length, lang)} بلا تعيين`) : tx("no empty lines", "لا خطوط فارغة")}</span>
        </p>
      </aside>
    </div>
  );
}
