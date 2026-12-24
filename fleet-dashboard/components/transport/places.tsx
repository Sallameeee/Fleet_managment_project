"use client";

// Finding a place by name or by a pasted map link / coordinates.

import { useEffect, useRef, useState } from "react";
import { Ic, cx } from "@/components/ui";
import { useT } from "@/lib/i18n";
import { MAPBOX_TOKEN, type GeocodeResult } from "@/lib/mapbox";

const DIG = "٠١٢٣٤٥٦٧٨٩";
const en = (s: string) => s.replace(/[٠-٩]/g, (c) => String(DIG.indexOf(c))).replace(/٫/g, ".").replace(/،/g, ",");
/** "30.05, 31.33" or a Google Maps link that carries coordinates. */
export function readPoint(text: string): [number, number] | null {
  const t = en(text);
  const m = /!3d(-?\d{1,2}\.\d{3,})!4d(-?\d{1,3}\.\d{3,})/.exec(t) ?? /(-?\d{1,2}\.\d{3,})\s*[, ]\s*(-?\d{1,3}\.\d{3,})/.exec(t);
  if (!m) return null;
  const a = Number(m[1]), b = Number(m[2]);
  return a >= 21.5 && a <= 32 && b >= 24.5 && b <= 37 ? [b, a] : a >= 24.5 && a <= 37 && b >= 21.5 && b <= 32 ? [a, b] : null;
}
export async function findPlaces(q: string, lang: string): Promise<GeocodeResult[]> {
  const p = readPoint(q);
  if (p) return [{ name: (await nameOf(p[0], p[1], lang)) ?? `${p[1].toFixed(4)}, ${p[0].toFixed(4)}`, place: `${p[1].toFixed(5)}, ${p[0].toFixed(5)}`, center: p }];
  if (q.trim().length < 2 || !MAPBOX_TOKEN) return [];
  try {
    const r = await fetch(`https://api.mapbox.com/geocoding/v5/mapbox.places/${encodeURIComponent(q.trim())}.json?access_token=${MAPBOX_TOKEN}&country=eg&proximity=31.2357,30.0444&language=${lang === "ar" ? "ar" : `${lang},ar`}&limit=6`);
    const d = await r.json();
    return (d.features ?? []).map((f: { text: string; place_name: string; center: [number, number] }) => ({ name: f.text, place: f.place_name, center: f.center }));
  } catch { return []; }
}
export async function nameOf(lng: number, lat: number, lang: string): Promise<string | null> {
  if (!MAPBOX_TOKEN) return null;
  try {
    const r = await fetch(`https://api.mapbox.com/geocoding/v5/mapbox.places/${lng},${lat}.json?access_token=${MAPBOX_TOKEN}&language=${lang === "ar" ? "ar" : `${lang},ar`}&types=poi,address,neighborhood,locality,place&limit=1`);
    return (await r.json()).features?.[0]?.text ?? null;
  } catch { return null; }
}

export function PlaceSearch({ onPick, placeholder, value, onText, className = "", autoFocus }: { onPick: (r: GeocodeResult) => void; placeholder: string; value?: string; onText?: (s: string) => void; className?: string; autoFocus?: boolean }) {
  const { lang, tx } = useT();
  const [q, setQ] = useState(value ?? "");
  const [list, setList] = useState<GeocodeResult[] | null>(null);
  const [at, setAt] = useState(0);
  const skip = useRef(true);
  useEffect(() => {
    if (skip.current) { skip.current = false; return; }
    if (q.trim().length < 2) { setList(null); return; }
    let on = true;
    const h = setTimeout(() => void findPlaces(q, lang).then((r) => { if (on) { setList(r); setAt(0); } }), 320);
    return () => { on = false; clearTimeout(h); };
  }, [q, lang]);
  const take = (r: GeocodeResult) => { onPick(r); setList(null); skip.current = true; setQ(value === undefined ? "" : r.name); };
  return (
    <div className={cx("relative", className)}>
      <Ic n="search" size={15} className="pointer-events-none absolute start-2.5 top-1/2 -translate-y-1/2 text-faint" />
      <input className="field field-sm !ps-8" value={q} autoFocus={autoFocus} placeholder={placeholder} aria-label={placeholder} onChange={(e) => { setQ(e.target.value); onText?.(e.target.value); }} onBlur={() => setTimeout(() => setList(null), 150)}
        onKeyDown={(e) => { if (!list?.length) return; if (e.key === "ArrowDown") { e.preventDefault(); setAt((x) => Math.min(x + 1, list.length - 1)); } else if (e.key === "ArrowUp") { e.preventDefault(); setAt((x) => Math.max(0, x - 1)); } else if (e.key === "Enter") { e.preventDefault(); take(list[at]); } else if (e.key === "Escape") { e.stopPropagation(); setList(null); } }} />
      {list && <ul className="pop absolute inset-x-0 top-full z-20 mt-1 max-h-[260px] overflow-y-auto py-1">{list.length ? list.map((r, i) => <li key={i}><button type="button" className={cx("pop-item !block", i === at && "is-active")} onMouseDown={(e) => { e.preventDefault(); take(r); }}><span className="block truncate text-fg">{r.name}</span><span className="block truncate text-[12px] text-muted">{r.place}</span></button></li>) : <li className="px-3 py-2 text-[13px] text-muted">{tx("No place found. Paste its coordinates or a map link, or tap the map.", "لم نجد المكان. الصق الإحداثيات أو رابط الخريطة، أو انقر على الخريطة.")}</li>}</ul>}
    </div>
  );
}
