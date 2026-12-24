"use client";

// Speed over the trip against the limit in force at each moment: the speed
// line is drawn quietly, every stretch above the limit in red, the limit as a
// stepped dashed line, stretches without signal shaded. The cursor follows the
// replay; click or drag on the chart to move the replay there.

import { dot } from "./ui";
import { useEffect, useMemo, useRef, useState } from "react";
import { useT } from "@/lib/i18n";
import { fmtTime, localizeDigits } from "@/lib/time";
import type { TripTrack } from "@/lib/trips";

const PAD = { l: 34, r: 10, t: 10, b: 22 };

export default function SpeedChart({
  track,
  cursor,
  onSeek,
  height = 180,
  marks = [],
  onHover,
}: {
  track: TripTrack;
  cursor?: number | null;
  onSeek?: (ms: number) => void;
  height?: number;
  /** event moments to tick on the time axis (severity colours) */
  marks?: { at: number; color: string }[];
  /** the moment under the pointer, null when it leaves */
  onHover?: (ms: number | null) => void;
}) {
  const { t, lang } = useT();
  const box = useRef<HTMLDivElement>(null);
  const [w, setW] = useState(600);
  const [hover, setHover] = useState<number | null>(null);
  const dragging = useRef(false);

  useEffect(() => {
    const el = box.current;
    if (!el) return;
    const ro = new ResizeObserver(() => setW(Math.max(240, el.clientWidth)));
    ro.observe(el);
    setW(Math.max(240, el.clientWidth));
    return () => ro.disconnect();
  }, []);

  const n = track.t.length;
  const t0 = n ? track.t[0] : 0;
  const t1 = n ? track.t[n - 1] : 1;
  const span = Math.max(1, t1 - t0);
  const vmax = useMemo(() => {
    let m = 40;
    for (let i = 0; i < n; i++) {
      const v = track.kmh[i];
      const l = track.limit[i];
      if (v != null && v > m) m = v;
      if (l != null && l > m) m = l;
    }
    return Math.ceil((m + 8) / 20) * 20;
  }, [track, n]);

  const iw = w - PAD.l - PAD.r;
  const ih = height - PAD.t - PAD.b;
  const x = (ms: number) => PAD.l + ((ms - t0) / span) * iw;
  const y = (v: number) => PAD.t + ih - (Math.min(v, vmax) / vmax) * ih;

  const geo = useMemo(() => {
    const speed: string[] = [];
    const over: string[] = [];
    const limit: string[] = [];
    const gaps: [number, number][] = [];
    let cur = "";
    let lim = "";
    for (let i = 0; i < n; i++) {
      const ms = track.t[i];
      const v = track.kmh[i];
      const brk = i > 0 && ms - track.t[i - 1] > track.gap_ms;
      if (brk) {
        gaps.push([track.t[i - 1], ms]);
        if (cur) speed.push(cur);
        cur = "";
      }
      if (v != null) cur += `${cur ? "L" : "M"}${x(ms).toFixed(1)},${y(v).toFixed(1)}`;
      const l = track.limit[i];
      if (l != null) {
        const px = x(ms).toFixed(1);
        lim += lim ? `H${px}V${y(l).toFixed(1)}` : `M${px},${y(l).toFixed(1)}`;
      } else if (lim) {
        limit.push(lim);
        lim = "";
      }
      if (i > 0 && !brk) {
        const a = track.kmh[i - 1];
        const la = track.limit[i - 1];
        const lb = track.limit[i];
        if (a != null && v != null && ((la != null && a > la) || (lb != null && v > lb))) {
          over.push(`M${x(track.t[i - 1]).toFixed(1)},${y(a).toFixed(1)}L${x(ms).toFixed(1)},${y(v).toFixed(1)}`);
        }
      }
    }
    if (cur) speed.push(cur);
    if (lim) limit.push(lim);
    return { speed: speed.join(""), over: over.join(""), limit: limit.join(""), gaps };
    // eslint-disable-next-line react-hooks/exhaustive-deps
  }, [track, w, height, vmax]);

  const ticks = useMemo(() => {
    const out: number[] = [];
    const k = Math.max(2, Math.min(7, Math.floor(iw / 110)));
    for (let i = 0; i <= k; i++) out.push(t0 + (span * i) / k);
    return out;
  }, [t0, span, iw]);

  function msAt(clientX: number): number {
    const r = box.current!.getBoundingClientRect();
    const px = Math.min(Math.max(clientX - r.left, PAD.l), PAD.l + iw);
    return t0 + ((px - PAD.l) / iw) * span;
  }
  function nearest(ms: number): number {
    let lo = 0, hi = n - 1;
    while (lo < hi) {
      const mid = (lo + hi) >> 1;
      if (track.t[mid] < ms) lo = mid + 1;
      else hi = mid;
    }
    if (lo > 0 && Math.abs(track.t[lo - 1] - ms) < Math.abs(track.t[lo] - ms)) return lo - 1;
    return lo;
  }

  if (n < 2) return <p className="py-8 text-center text-sm text-muted">{t("tr.noData")}</p>;

  const hi = hover != null ? nearest(hover) : null;
  const yt = [0, vmax / 4, vmax / 2, (vmax * 3) / 4, vmax].map((v) => Math.round(v));

  return (
    <div ref={box} dir="ltr" className="relative select-none" style={{ height }}>
      <svg
        width={w}
        height={height}
        className="block cursor-crosshair"
        onPointerDown={(e) => {
          dragging.current = true;
          (e.target as Element).setPointerCapture?.(e.pointerId);
          onSeek?.(msAt(e.clientX));
        }}
        onPointerMove={(e) => {
          const at = msAt(e.clientX);
          setHover(at);
          onHover?.(at);
          if (dragging.current) onSeek?.(msAt(e.clientX));
        }}
        onPointerUp={() => (dragging.current = false)}
        onPointerLeave={() => {
          setHover(null);
          onHover?.(null);
          dragging.current = false;
        }}
      >
        {yt.map((v) => (
          <g key={v}>
            <line x1={PAD.l} x2={PAD.l + iw} y1={y(v)} y2={y(v)} stroke="rgb(var(--line))" strokeWidth={1} />
            <text x={PAD.l - 6} y={y(v) + 3} textAnchor="end" fontSize={10} fill="rgb(var(--muted))" style={{ fontVariantNumeric: "tabular-nums" }}>{localizeDigits(String(v), lang)}</text>
          </g>
        ))}
        {geo.gaps.map(([a, b], i) => (
          <rect key={i} x={x(a)} y={PAD.t} width={Math.max(1, x(b) - x(a))} height={ih} fill="rgb(var(--hover))" />
        ))}
        <path d={geo.limit} fill="none" stroke="rgb(var(--warn-solid))" strokeWidth={1.25} strokeDasharray="4 3" opacity={0.85} />
        <path d={geo.speed} fill="none" stroke="rgb(var(--accent-solid))" strokeWidth={1.4} opacity={0.9} strokeLinejoin="round" />
        <path d={geo.over} fill="none" stroke="rgb(var(--bad-solid))" strokeWidth={2.2} strokeLinecap="round" />
        {marks.map((m, i) => (
          <line key={i} x1={x(m.at)} x2={x(m.at)} y1={PAD.t + ih} y2={PAD.t + ih + 5} stroke={m.color} strokeWidth={2} />
        ))}
        {ticks.map((ms, i) => (
          <text key={i} x={x(ms)} y={height - 5} textAnchor={i === 0 ? "start" : i === ticks.length - 1 ? "end" : "middle"} fontSize={10} fill="rgb(var(--muted))" style={{ fontVariantNumeric: "tabular-nums" }}>
            {fmtTime(new Date(ms), lang)}
          </text>
        ))}
        {cursor != null && cursor >= t0 && cursor <= t1 && (
          <line x1={x(cursor)} x2={x(cursor)} y1={PAD.t} y2={PAD.t + ih} stroke="rgb(var(--fg))" strokeWidth={1.5} />
        )}
        {hi != null && (
          <circle cx={x(track.t[hi])} cy={y(track.kmh[hi] ?? 0)} r={3.5} fill="rgb(var(--surface))" stroke="rgb(var(--accent-solid))" strokeWidth={1.5} />
        )}
      </svg>
      {hi != null && (
        <div
          className="pointer-events-none absolute top-1 rounded-md border border-line-strong bg-raised px-2 py-1 text-[12px] text-fg shadow-lg"
          style={{ left: Math.min(Math.max(x(track.t[hi]) + 8, 0), w - 150) }}
        >
          <span className="tnum">{fmtTime(new Date(track.t[hi]), lang, true)}</span>
          {dot(lang)}
          <span className={(track.kmh[hi] ?? 0) > (track.limit[hi] ?? Infinity) ? "font-semibold text-bad" : "font-semibold text-fg"}>
            {localizeDigits(String(Math.round(track.kmh[hi] ?? 0)), lang)} {t("tr.kmh")}
          </span>
          {track.limit[hi] != null && (
            <span className="text-muted"> / {localizeDigits(String(Math.round(track.limit[hi]!)), lang)}</span>
          )}
        </div>
      )}
    </div>
  );
}
