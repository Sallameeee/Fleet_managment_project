"use client";

// Evidence for an off-route alert: how far the bus was from the planned route
// line, moment by moment, against the distance the alert allows. The line is
// quiet while on the route and turns red once past the allowed distance.
// Click on the chart to move the map cursor there.

import { useEffect, useMemo, useRef, useState } from "react";
import { useT } from "@/lib/i18n";
import { fmtTime, localizeDigits } from "@/lib/time";
import type { TripTrack } from "@/lib/trips";

const PAD = { l: 40, r: 10, t: 10, b: 22 };

/** metres from (lng, lat) to the nearest point of the polyline */
export function distToLine(lng: number, lat: number, line: [number, number][]): number {
  const kx = 111_320 * Math.cos((lat * Math.PI) / 180);
  const ky = 110_574;
  let best = Infinity;
  for (let i = 0; i + 1 < line.length; i++) {
    const ax = (line[i][0] - lng) * kx, ay = (line[i][1] - lat) * ky;
    const bx = (line[i + 1][0] - lng) * kx, by = (line[i + 1][1] - lat) * ky;
    const dx = bx - ax, dy = by - ay;
    const L = dx * dx + dy * dy;
    const u = L > 0 ? Math.max(0, Math.min(1, -(ax * dx + ay * dy) / L)) : 0;
    const d = Math.hypot(ax + u * dx, ay + u * dy);
    if (d < best) best = d;
  }
  return best;
}

export default function RouteDistanceChart({
  track,
  line,
  allowed,
  cursor,
  onSeek,
  height = 170,
}: {
  track: TripTrack;
  line: [number, number][];
  /** metres the alert allows before it counts as off the route */
  allowed?: number | null;
  cursor?: number | null;
  onSeek?: (ms: number) => void;
  height?: number;
}) {
  const { t, lang } = useT();
  const box = useRef<HTMLDivElement>(null);
  const [w, setW] = useState(600);

  useEffect(() => {
    const el = box.current;
    if (!el) return;
    const ro = new ResizeObserver(() => setW(Math.max(240, el.clientWidth)));
    ro.observe(el);
    setW(Math.max(240, el.clientWidth));
    return () => ro.disconnect();
  }, []);

  const dist = useMemo(() => track.t.map((_, i) => distToLine(track.lng[i], track.lat[i], line)), [track, line]);
  const n = track.t.length;
  const t0 = n ? track.t[0] : 0;
  const span = Math.max(1, (n ? track.t[n - 1] : 1) - t0);
  const peak = dist.reduce((m, v) => (v > m ? v : m), 0);
  const vmax = Math.max(100, Math.ceil((Math.max(peak, allowed ?? 0) * 1.15) / 50) * 50);
  const iw = w - PAD.l - PAD.r;
  const ih = height - PAD.t - PAD.b;
  const x = (ms: number) => PAD.l + ((ms - t0) / span) * iw;
  const y = (v: number) => PAD.t + ih - (Math.min(v, vmax) / vmax) * ih;

  const { base, over } = useMemo(() => {
    const base: string[] = [];
    const over: string[] = [];
    let cur = "";
    let red = "";
    for (let i = 0; i < n; i++) {
      const brk = i > 0 && track.t[i] - track.t[i - 1] > track.gap_ms;
      if (brk) {
        if (cur) base.push(cur);
        if (red) over.push(red);
        cur = red = "";
      }
      const p = `${x(track.t[i]).toFixed(1)},${y(dist[i]).toFixed(1)}`;
      cur += (cur ? " L" : "M") + p;
      if (allowed != null && dist[i] > allowed) red += (red ? " L" : "M") + p;
      else if (red) {
        over.push(red);
        red = "";
      }
    }
    if (cur) base.push(cur);
    if (red) over.push(red);
    return { base, over };
    // eslint-disable-next-line react-hooks/exhaustive-deps
  }, [dist, n, w, height, vmax, allowed]);

  const ticks = [0, vmax / 2, vmax];
  const unit = lang === "ar" ? "م" : "m";
  const seek = (e: React.MouseEvent<SVGSVGElement>) => {
    if (!onSeek || !n) return;
    const r = (e.currentTarget as SVGSVGElement).getBoundingClientRect();
    const f = Math.max(0, Math.min(1, (e.clientX - r.left - PAD.l) / iw));
    onSeek(t0 + f * span);
  };

  return (
    <div ref={box} className="w-full" dir="ltr">
      <svg width={w} height={height} onClick={seek} className={onSeek ? "cursor-pointer" : undefined} role="img" aria-label={t("al.d.offDist")}>
        {ticks.map((v) => (
          <g key={v}>
            <line x1={PAD.l} x2={w - PAD.r} y1={y(v)} y2={y(v)} stroke="var(--line, #e5e7eb)" strokeWidth={1} />
            <text x={PAD.l - 6} y={y(v) + 4} textAnchor="end" fontSize={11} fill="#94a3b8">
              {localizeDigits(String(Math.round(v)), lang)}
            </text>
          </g>
        ))}
        {allowed != null && (
          <g>
            <line x1={PAD.l} x2={w - PAD.r} y1={y(allowed)} y2={y(allowed)} stroke="#d68e1b" strokeDasharray="5 4" strokeWidth={1.5} />
            <text x={w - PAD.r} y={y(allowed) - 4} textAnchor="end" fontSize={11} fill="#d68e1b">
              {localizeDigits(`${Math.round(allowed)} ${unit}`, lang)}
            </text>
          </g>
        )}
        {base.map((d, i) => <path key={"b" + i} d={d} fill="none" stroke="#3AA76D" strokeWidth={1.8} />)}
        {over.map((d, i) => <path key={"o" + i} d={d} fill="none" stroke="#cb3a2d" strokeWidth={2.4} />)}
        {cursor != null && cursor >= t0 && cursor <= t0 + span && (
          <line x1={x(cursor)} x2={x(cursor)} y1={PAD.t} y2={PAD.t + ih} stroke="#64748b" strokeWidth={1} />
        )}
        {n > 0 && (
          <>
            <text x={PAD.l} y={height - 6} fontSize={11} fill="#94a3b8">{fmtTime(new Date(t0).toISOString(), lang)}</text>
            <text x={w - PAD.r} y={height - 6} textAnchor="end" fontSize={11} fill="#94a3b8">{fmtTime(new Date(t0 + span).toISOString(), lang)}</text>
          </>
        )}
      </svg>
      <p className="mt-1 text-[12px] text-muted" dir={lang === "ar" ? "rtl" : "ltr"}>
        {localizeDigits(`${t("al.d.offPeak")} ${Math.round(peak)} ${unit}`, lang)}
        {allowed != null && localizeDigits(`${lang === "ar" ? "، " : ", "}${t("al.d.offAllowed")} ${Math.round(allowed)} ${unit}`, lang)}
      </p>
    </div>
  );
}
