"use client";

// A line, made in one place: who it is for, when it runs, and its stops drawn
// on the map. The road, the length and the minute at every stop work themselves
// out; anything can still be typed over.

import { useCallback, useEffect, useMemo, useRef, useState } from "react";
import { createPortal } from "react-dom";
import { Chip, Field, Ic, Sk, Switch, cx, num } from "@/components/ui";
import { useT } from "@/lib/i18n";
import { useToast } from "@/lib/toast";
import { DAY_ORDER, act, api, clock, fromInput, toInput, weekday, type Dir, type Line } from "@/lib/transport";
import FleetMap, { type Fit, type MapLine, type MapStop } from "./map";
import { PlaceSearch, nameOf } from "./places";
import { useTransport } from "./store";
import { dirWord, minutes, stopsN } from "./words";

type S = { key: string; name: string; lat: number; lng: number; at_min: number | null; fixed: boolean };
type R = { key: string; id?: string; direction: Dir; depart_min: number; stops: S[]; mirror: boolean; duration_min?: number; expected?: number | null; default_driver_id?: string | null; default_vehicle_id?: string | null; touched: boolean };
type Road = { geometry: { coordinates: [number, number][] } | null; km: number | null; minutes: number[]; duration_min: number; road: boolean };
type Loaded = Line & { runs: { id: string; direction: Dir; depart_min: number; duration_min: number; expected: number | null; default_driver_id: string | null; default_vehicle_id: string | null; stops: { name: string; lat: number; lng: number; at_min: number }[] }[] };
let seq = 0;
const k = () => `k${++seq}`;
const rev = (s: S[]): S[] => [...s].reverse().map((x) => ({ ...x, key: k(), at_min: null, fixed: false }));
const same = (a: S[], b: S[]) => a.length === b.length && a.length > 0 && a.every((x, i) => x.name === b[i].name && Math.abs(x.lat - b[i].lat) < 1e-5 && Math.abs(x.lng - b[i].lng) < 1e-5);

export function LineEditor({ id, client, onClose, onSaved }: { id?: string; client?: string; onClose: () => void; onSaved?: (id: string) => void }) {
  const { tx, lang } = useT();
  const { refs, me, reload } = useTransport();
  const toast = useToast();
  const [v, setV] = useState<Record<string, string>>({ name: "", code: "", client_id: client ?? "", shift_id: "", expected: "", min_seats: "", price: "", default_driver_id: "", default_vehicle_id: "", notes: "" });
  const [days, setDays] = useState<number[]>([0, 1, 2, 3, 4]);
  const [active, setActive] = useState(true);
  const [runs, setRuns] = useState<R[]>([]);
  const [at, setAt] = useState(0);
  const [roads, setRoads] = useState<Record<string, Road>>({});
  const [ready, setReady] = useState(!id);
  const [err, setErr] = useState<string | null>(null);
  const [busy, setBusy] = useState(false);
  const [add, setAdd] = useState(!id);
  const [fit, setFit] = useState<Fit | null>(null);
  const [dirty, setDirty] = useState(false);

  useEffect(() => {
    if (id) {
      api<Loaded>(`/lines/${id}`).then((l) => {
        setV({ name: l.name, code: l.code, client_id: l.client_id ?? "", shift_id: l.shift_id ?? "", expected: l.expected != null ? String(l.expected) : "", min_seats: l.min_seats ? String(l.min_seats) : "", price: l.price != null ? String(l.price) : "", default_driver_id: l.default_driver_id ?? "", default_vehicle_id: l.default_vehicle_id ?? "", notes: l.notes ?? "" });
        setDays(l.days ?? []); setActive(l.active);
        const rs: R[] = l.runs.map((r) => ({ key: k(), id: r.id, direction: r.direction, depart_min: r.depart_min, duration_min: r.duration_min, expected: r.expected, default_driver_id: r.default_driver_id, default_vehicle_id: r.default_vehicle_id, stops: r.stops.map((s) => ({ key: k(), name: s.name, lat: s.lat, lng: s.lng, at_min: s.at_min, fixed: true })), mirror: false, touched: false }));
        const first = rs.find((r) => r.direction === "in");
        for (const r of rs) if (r !== first && first && same(r.direction === "out" ? [...first.stops].reverse() : first.stops, r.stops)) r.mirror = true;
        setRuns(rs); setReady(true);
        const pts = rs.flatMap((r) => r.stops.map((s) => [s.lng, s.lat] as [number, number]));
        if (pts.length) setFit({ key: "open", pts, pad: 60, max: 14 });
      }).catch((e) => setErr(e.message));
    } else {
      api<{ code: string }>("/lines/next-code").then((c) => setV((x) => (x.code ? x : { ...x, code: c.code }))).catch(() => undefined);
      setRuns([{ key: k(), direction: "in", depart_min: 420, stops: [], mirror: false, touched: true }]);
    }
  }, [id]);

  const main = runs.find((r) => !r.mirror) ?? runs[0];
  const stopsOf = useCallback((r: R): S[] => (r.mirror && main ? (r.direction === main.direction ? main.stops : [...main.stops].reverse()) : r.stops), [main]);
  const cur = runs[Math.min(at, runs.length - 1)];
  const list = useMemo(() => (cur ? stopsOf(cur) : []), [cur, stopsOf]);
  const owner = cur?.mirror ? main : cur;

  // the road and the minutes, half a second after the last change
  const key = cur ? `${cur.key}|${cur.depart_min}|${list.map((s) => `${s.lat.toFixed(5)},${s.lng.toFixed(5)},${s.fixed && !cur.mirror ? s.at_min : ""}`).join(";")}` : "";
  const asked = useRef("");
  useEffect(() => {
    if (!cur || list.length < 2 || !ready || asked.current === key) return;
    const h = setTimeout(() => {
      asked.current = key;
      act("/lines/preview", { depart_min: cur.depart_min, stops: list.map((s) => ({ name: s.name, lat: s.lat, lng: s.lng, at_min: s.fixed && !cur.mirror ? s.at_min : null })) }).then((r) => setRoads((x) => ({ ...x, [cur.key]: r as unknown as Road }))).catch((e) => setErr(e.message));
    }, 450);
    return () => clearTimeout(h);
  }, [key, cur, list, ready]);
  const road = cur ? roads[cur.key] : undefined;

  const edit = (fn: (s: S[]) => S[]) => {
    if (!owner) return;
    setDirty(true);
    const flip = !!cur?.mirror && cur.direction !== owner.direction;
    setRuns((rs) => rs.map((r) => {
      if (r.key !== owner.key) return r;
      const base = flip ? [...r.stops].reverse() : r.stops;
      const next = fn(base).map((s) => ({ ...s, fixed: false, at_min: null }));
      return { ...r, stops: flip ? next.reverse() : next, touched: true };
    }));
  };
  const put = async (lng: number, lat: number, name?: string) => {
    const s: S = { key: k(), name: name ?? "", lat, lng, at_min: null, fixed: false };
    edit((x) => {
      // before the last stop when the line already has both ends and the point is on the way
      if (x.length < 2) return [...x, s];
      const d = (a: S, b: S) => Math.hypot((a.lng - b.lng) * 0.87, a.lat - b.lat);
      let best = x.length, cost = d(x[x.length - 1], s);
      for (let i = 1; i < x.length; i++) { const c = d(x[i - 1], s) + d(s, x[i]) - d(x[i - 1], x[i]); if (c < cost * 0.75) { best = i; cost = c; } }
      return [...x.slice(0, best), s, ...x.slice(best)];
    });
    if (!name) { const n = await nameOf(lng, lat, "ar"); if (n) setRuns((rs) => rs.map((r) => ({ ...r, stops: r.stops.map((y) => (y.key === s.key && !y.name ? { ...y, name: n } : y)) }))); }
    else setFit({ key: s.key, pts: [...list.map((x) => [x.lng, x.lat] as [number, number]), [lng, lat]], pad: 70, max: 14 });
  };
  const setRun = (f: Partial<R>) => { setDirty(true); setRuns((rs) => rs.map((r) => (r.key === cur!.key ? { ...r, ...f } : r))); };
  const addRun = (d: Dir) => { setDirty(true); setRuns((rs) => [...rs, { key: k(), direction: d, depart_min: d === "in" ? 420 : 1020, stops: [], mirror: true, touched: true }]); setAt(runs.length); };
  const lines = useMemo<MapLine[]>(() => (list.length > 1 ? [{ id: "l", coords: road?.geometry?.coordinates ?? list.map((s) => [s.lng, s.lat]), tone: road?.road === false ? "old" : "main", width: 5 }] : []), [list, road]);
  const framed = useRef(false);                                       // an opened line is framed by its road, not only its stops
  useEffect(() => {
    const c = road?.geometry?.coordinates;
    if (!id || framed.current || dirty || !c || c.length < 2) return;
    framed.current = true; setFit({ key: "road", pts: c as [number, number][], pad: 60, max: 14 });
  }, [id, road, dirty]);
  const marks = useMemo<MapStop[]>(() => list.map((s, i) => ({ id: s.key, lat: s.lat, lng: s.lng, label: s.name || String(i + 1), tone: i === list.length - 1 ? "done" : "main", big: true })), [list]);

  const close = () => { if (!dirty || window.confirm(tx("Leave without saving?", "الخروج دون حفظ؟"))) onClose(); };
  const save = async () => {
    setErr(null);
    if (!v.name.trim()) return setErr(tx("Give the line a name.", "اكتب اسم الخط."));
    if (!runs.length) return setErr(tx("Add a trip to work or a return trip.", "أضف رحلة ذهاب أو رحلة عودة."));
    if (runs.some((r) => stopsOf(r).some((s) => !s.name.trim()))) return setErr(tx("One of the stops has no name.", "توجد محطة بلا اسم."));
    setBusy(true);
    const n = (s: string) => (s.trim() === "" ? null : Number(s.replace(/[٠-٩]/g, (c) => String("٠١٢٣٤٥٦٧٨٩".indexOf(c)))));
    const body: Record<string, unknown> = { name: v.name, code: v.code, client_id: v.client_id || null, shift_id: v.shift_id || null, expected: n(v.expected), min_seats: n(v.min_seats), default_driver_id: v.default_driver_id || null, default_vehicle_id: v.default_vehicle_id || null, notes: v.notes || null, days, active,
      ...(me.can_admin ? { price: n(v.price) } : {}),
      runs: runs.map((r) => { const t = stopsOf(r), m = roads[r.key]; return { id: r.id, direction: r.direction, depart_min: r.depart_min, expected: r.expected ?? null, default_driver_id: r.default_driver_id ?? null, default_vehicle_id: r.default_vehicle_id ?? null, ...(t.length || !r.id ? { stops: t.map((s, i) => ({ name: s.name, lat: s.lat, lng: s.lng, at_min: r.mirror ? null : s.at_min ?? (m && m.minutes.length === t.length ? m.minutes[i] : null) })) } : {}), ...(t.length < 2 && r.duration_min ? { duration_min: r.duration_min } : {}) }; }) };
    try {
      const got = id ? await act(`/lines/${id}`, body, "PATCH") : await act("/lines", body);
      await reload();
      toast.success(tx("The line is saved", "تم حفظ الخط"));
      onSaved?.(got.id as string);
      onClose();
    } catch (e) { setErr((e as Error).message); setBusy(false); }
  };
  const set = (f: string) => (e: { target: { value: string } }) => { setDirty(true); setV((x) => ({ ...x, [f]: e.target.value })); };

  return createPortal(
    <div className="fixed inset-0 z-[60] flex flex-col bg-canvas lg:flex-row" role="dialog" aria-modal="true" aria-label={tx("Line", "الخط")}>
      <div className="flex min-h-0 w-full flex-col border-line max-lg:order-2 max-lg:flex-1 lg:h-full lg:w-[520px] lg:border-e">
        <header className="flex items-center gap-3 border-b border-line px-5 py-3.5"><h2 className="min-w-0 flex-1 truncate text-[18px] font-semibold text-fg">{id ? v.name || tx("Line", "خط") : tx("New line", "خط جديد")}</h2>{id && !active && <Chip>{tx("Stopped", "متوقف")}</Chip>}<button className="btn btn-icon btn-sm" onClick={close} aria-label={tx("Close", "إغلاق")}><Ic n="close" size={17} /></button></header>
        <div className="min-h-0 flex-1 overflow-y-auto px-5 py-4">
          {err && <p className="note note-bad mb-4">{err}</p>}
          {!ready ? <div className="space-y-4"><Sk w="70%" /><Sk w="100%" h={36} /><Sk w="100%" h={36} /><Sk w="60%" /></div> : <>
            <div className="grid gap-x-4 gap-y-3.5 sm:grid-cols-2">
              <Field label={tx("Line name", "اسم الخط")} className="sm:col-span-2"><input className="field" autoFocus={!id} value={v.name} onChange={set("name")} maxLength={120} placeholder={tx("Nasr City to Smart Village", "القرية الذكية من مدينة نصر")} /></Field>
              <Field label={tx("Client", "العميل")}><select className="field" value={v.client_id} onChange={set("client_id")}><option value="">{tx("Choose", "اختر")}</option>{refs.clients.map((c) => <option key={c.id} value={c.id}>{c.name}</option>)}</select></Field>
              <Field label={tx("Code", "الكود")}><input className="field" dir="ltr" value={v.code} onChange={set("code")} maxLength={20} /></Field>
              <Field label={tx("People expected", "عدد الموظفين المتوقع")} hint={tx("Leave it empty if you do not know.", "اتركه فارغًا إذا لم تعرفه.")}><input className="field" inputMode="numeric" value={v.expected} onChange={set("expected")} /></Field>
              <Field label={tx("Bus size needed (seats)", "حجم الحافلة المطلوب (مقاعد)")}><input className="field" inputMode="numeric" value={v.min_seats} onChange={set("min_seats")} /></Field>
            </div>
            <p className="lbl mt-4">{tx("Runs on", "أيام التشغيل")}</p>
            <div className="mt-1.5 flex flex-wrap gap-1.5">{DAY_ORDER.map((d) => <button key={d} type="button" aria-pressed={days.includes(d)} className={cx("tr-day", days.includes(d) && "is-on")} onClick={() => { setDirty(true); setDays((x) => (x.includes(d) ? x.filter((y) => y !== d) : [...x, d])); }}>{weekday(d, lang)}</button>)}</div>

            <div className="mt-6 flex items-end gap-1 border-b border-line">
              {runs.map((r, i) => <button key={r.key} type="button" onClick={() => setAt(i)} className={cx("-mb-px border-b-2 px-3 pb-2 text-[14px]", i === at ? "border-accent-solid font-medium text-fg" : "border-transparent text-muted hover:text-fg")}>{dirWord(r.direction, tx)} <span className="tnum">{clock(r.depart_min, lang)}</span></button>)}
              <span className="ms-auto flex gap-1 pb-1">{!runs.some((r) => r.direction === "out") && <button type="button" className="btn btn-quiet btn-sm" onClick={() => addRun("out")}><Ic n="plus" size={14} />{tx("Return trip", "رحلة عودة")}</button>}{runs.some((r) => r.direction === "out") && <button type="button" className="btn btn-quiet btn-sm" onClick={() => addRun("in")}><Ic n="plus" size={14} />{tx("Another time", "موعد آخر")}</button>}</span>
            </div>
            {cur && <>
              <div className="mt-3 flex flex-wrap items-end gap-3">
                <Field label={tx("Leaves at", "موعد التحرك")}><input type="time" className="field tnum !w-[130px]" value={toInput(cur.depart_min)} onChange={(e) => { const m = fromInput(e.target.value); if (m !== null) setRun({ depart_min: m }); }} /></Field>
                <Field label={tx("Direction", "الاتجاه")}><select className="field !w-[120px]" value={cur.direction} onChange={(e) => setRun({ direction: e.target.value as Dir })}><option value="in">{tx("To work", "ذهاب")}</option><option value="out">{tx("Return", "عودة")}</option></select></Field>
                {runs.length > 1 && <button type="button" className="btn btn-quiet mb-0.5 text-bad" onClick={() => { setDirty(true); if (cur.key === main?.key) setRuns((rs) => { const o = rs.filter((r) => r.key !== cur.key), heir = o.find((r) => r.mirror); return o.map((r) => (r === heir ? { ...r, mirror: false, stops: r.direction === cur.direction ? cur.stops : rev(cur.stops) } : r)); }); else setRuns((rs) => rs.filter((r) => r.key !== cur.key)); setAt(0); }}>{tx("Remove this trip", "حذف هذه الرحلة")}</button>}
              </div>
              {cur.key !== main?.key && <label className="mt-3 flex cursor-pointer items-center gap-2.5 text-[13.5px]"><Switch checked={cur.mirror} label={tx("Same stops", "المحطات نفسها")} onChange={(on) => setRun(on ? { mirror: true } : { mirror: false, stops: cur.direction === main!.direction ? main!.stops.map((s) => ({ ...s, key: k() })) : rev(main!.stops), touched: true })} />{cur.direction === main?.direction ? tx("Same stops as the first trip", "محطات الرحلة الأولى نفسها") : tx("Same stops, in reverse", "المحطات نفسها بترتيب عكسي")}</label>}
              <div className="mt-4 flex items-baseline justify-between"><h3 className="t-sec">{tx("Stops", "المحطات")}</h3><span className="text-[12.5px] text-muted tnum">{list.length > 1 && road ? `${stopsN(list.length, lang)}${lang === "ar" ? "، " : ", "}${road.km ? `${num(road.km, lang, 1)} ${tx("km", "كم")}${lang === "ar" ? "، " : ", "}` : ""}${minutes(road.duration_min, lang)}` : ""}</span></div>
              {road && !road.road && list.length > 1 && <p className="mt-1 text-[12.5px] text-warn">{tx("The road is not known yet; the times are estimates.", "لم نتمكن من رسم الطريق، والأوقات تقديرية.")}</p>}
              <ol className="mt-2">
                {list.map((s, i) => (
                  <li key={s.key} className="group flex items-center gap-2 border-b border-line py-1.5">
                    <span className={cx("grid h-[22px] w-[22px] shrink-0 place-items-center rounded-full text-[12px] tnum", i === 0 || i === list.length - 1 ? "bg-accent-solid text-on-accent" : "bg-hover text-body")}>{num(i + 1, lang)}</span>
                    <input className="tr-bare min-w-0 flex-1" value={s.name} placeholder={tx("Name of the stop", "اسم المحطة")} onChange={(e) => { const t = e.target.value; setDirty(true); setRuns((rs) => rs.map((r) => (r.key === owner!.key ? { ...r, stops: r.stops.map((y) => (y.key === s.key ? { ...y, name: t } : y)), touched: true } : r))); }} />
                    <span className="w-[62px] shrink-0 text-end text-[13px] tnum text-muted">{clock(cur.depart_min + (road?.minutes.length === list.length ? road.minutes[i] : s.at_min ?? 0), lang)}</span>
                    <span className="flex shrink-0 opacity-40 transition-opacity group-hover:opacity-100"><button type="button" className="btn btn-icon btn-sm !h-6 !w-6" disabled={i === 0} aria-label={tx("Earlier", "للأعلى")} onClick={() => edit((x) => { const y = [...x]; [y[i - 1], y[i]] = [y[i], y[i - 1]]; return y; })}><Ic n="chevron" size={14} className="rotate-180" /></button><button type="button" className="btn btn-icon btn-sm !h-6 !w-6" disabled={i === list.length - 1} aria-label={tx("Later", "للأسفل")} onClick={() => edit((x) => { const y = [...x]; [y[i + 1], y[i]] = [y[i], y[i + 1]]; return y; })}><Ic n="chevron" size={14} /></button><button type="button" className="btn btn-icon btn-sm !h-6 !w-6" aria-label={tx("Delete the stop", "حذف المحطة")} onClick={() => edit((x) => x.filter((_, j) => j !== i))}><Ic n="close" size={14} /></button></span>
                  </li>
                ))}
              </ol>
              <div className="mt-2.5 flex items-center gap-2"><PlaceSearch className="flex-1" placeholder={tx("Add a stop: place, coordinates or map link", "أضف محطة: مكان أو إحداثيات أو رابط خريطة")} onPick={(r) => void put(r.center[0], r.center[1], r.name)} /><button type="button" className={cx("btn btn-sm", add ? "btn-primary" : "btn-line")} aria-pressed={add} onClick={() => setAdd(!add)}><Ic n="locate" size={14} />{tx("Tap the map", "انقر على الخريطة")}</button></div>
              {!list.length && <p className="mt-3 text-[13px] text-muted">{tx("The first stop is where the bus starts, the last is the workplace. A line works in the plan without stops, but it cannot be followed on the map until you add them.", "أول محطة هي بداية الخط، وآخر محطة هي مقر العمل. يعمل الخط في الخطة دون محطات، لكن لا يمكن متابعته على الخريطة قبل إضافتها.")}</p>}
            </>}

            <h3 className="t-sec mt-7">{tx("Usually", "المعتاد")}</h3>
            <div className="mt-2 grid gap-x-4 gap-y-3.5 sm:grid-cols-2">
              <Field label={tx("Driver", "السائق")}><select className="field" value={v.default_driver_id} onChange={(e) => { const d = refs.driver.get(e.target.value); setDirty(true); setV((x) => ({ ...x, default_driver_id: e.target.value, default_vehicle_id: x.default_vehicle_id || d?.usual_vehicle_id || "" })); }}><option value="">–</option>{refs.drivers.map((d) => <option key={d.id} value={d.id}>{d.name}</option>)}</select></Field>
              <Field label={tx("Bus", "الحافلة")}><select className="field" value={v.default_vehicle_id} onChange={set("default_vehicle_id")}><option value="">–</option>{refs.buses.map((b) => <option key={b.id} value={b.id}>{b.no}{b.seats ? ` (${num(b.seats, lang)})` : ""}</option>)}</select></Field>
              <Field label={tx("Shift", "الوردية")}><select className="field" value={v.shift_id} onChange={set("shift_id")}><option value="">–</option>{refs.raw.shifts.map((s) => <option key={s.id} value={s.id}>{s.name}</option>)}</select></Field>
              {me.can_admin && <Field label={tx(`Price per trip (${refs.raw.settings.currency})`, `سعر الرحلة (${refs.raw.settings.currency === "EGP" ? "جنيه" : refs.raw.settings.currency})`)}><input className="field" inputMode="decimal" value={v.price} onChange={set("price")} /></Field>}
              <Field label={tx("Notes", "ملاحظات")} className="sm:col-span-2"><textarea className="field min-h-[56px]" value={v.notes} onChange={set("notes")} /></Field>
            </div>
            {id && <label className="mt-4 flex cursor-pointer items-center gap-2.5 text-[13.5px]"><Switch checked={active} label={tx("Active", "الخط يعمل")} onChange={(x) => { setDirty(true); setActive(x); }} />{active ? tx("The line is running", "الخط يعمل") : tx("Stopped: it does not enter new plans", "متوقف: لا يدخل في الخطط الجديدة")}</label>}
          </>}
        </div>
        <footer className="flex items-center justify-end gap-2 border-t border-line px-5 py-3"><button className="btn btn-quiet" onClick={close}>{tx("Cancel", "إلغاء")}</button>{me.can_edit && <button className="btn btn-primary" disabled={busy || !ready} onClick={() => void save()}>{busy ? tx("Saving…", "جارٍ الحفظ…") : tx("Save the line", "حفظ الخط")}</button>}</footer>
      </div>
      <div className="relative min-h-[34vh] flex-1 max-lg:order-1">
        <FleetMap buses={[]} lines={lines} stops={marks} fit={fit} switcher onMapClick={add && me.can_edit ? (x, y) => void put(x, y) : undefined} onStopMove={me.can_edit ? (key2, x, y) => edit((l) => l.map((s) => (s.key === key2 ? { ...s, lng: x, lat: y } : s))) : undefined} />
        {add && me.can_edit && <p className="map-card absolute start-1/2 top-3 z-10 -translate-x-1/2 whitespace-nowrap px-3 py-1.5 text-[13px] text-body rtl:translate-x-1/2">{tx("Tap the map to add a stop. Drag a stop to move it.", "انقر على الخريطة لإضافة محطة، واسحب المحطة لنقلها.")}</p>}
      </div>
    </div>, document.body);
}
