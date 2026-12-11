"use client";

// The day drawn as a dispatcher's board: one row per route, every trip a bar
// from the minute it left to the minute it ended, the present as a line across.
// It answers "how is today going" before a word is read.

import Link from "next/link";
import { useMemo, useState } from "react";
import { Bus, cx, routeName, type Tone } from "@/components/ui";
import type { TodayRow } from "@/lib/manager";
import { useT } from "@/lib/i18n";
import { tripHref } from "@/lib/trips";
import { fmtTime, localeFor, TZ } from "@/lib/time";

const HOUR = 3600_000;
const ms = (s: string | null) => (s ? Date.parse(s) : NaN);

export function rowTone(r: TodayRow): Tone {
  if (r.group === "attention") return r.tone === "red" ? "bad" : "warn";
  return r.group === "running" ? "good" : "none";
}

type Bar = { r: TodayRow; a: number; b: number | null; lane: number };

export default function DayBoard({ rows, now }: { rows: TodayRow[]; now: string }) {
  const { lang, tx } = useT();
  const [all, setAll] = useState(false);
  const [on, setOn] = useState<TodayRow | null>(null);
  const t = ms(now);

  const { routes, from, to, hours } = useMemo(() => {
    const byRoute = new Map<string, Bar[]>();
    let lo = t, hi = t;
    for (const r of rows) {
      const ran = ms(r.started_at);
      const a = Number.isNaN(ran) ? ms(r.start_at) : ran;
      if (Number.isNaN(a)) continue;
      const b = Number.isNaN(ran) ? null : Number.isNaN(ms(r.ended_at)) ? t : ms(r.ended_at);
      lo = Math.min(lo, a);
      hi = Math.max(hi, b ?? a);
      const k = r.route_name ?? "–";
      byRoute.set(k, [...(byRoute.get(k) ?? []), { r, a, b, lane: 0 }]);
    }
    const from = Math.floor((lo - 0.25 * HOUR) / HOUR) * HOUR;
    const to = Math.max(from + 4 * HOUR, Math.ceil((hi + 0.25 * HOUR) / HOUR) * HOUR);
    const pad = (to - from) * 0.012;
    const routes = [...byRoute.entries()].map(([name, bars]) => {
      const ends: number[] = [];
      bars.sort((x, y) => x.a - y.a).forEach((b) => {
        const end = (b.b ?? b.a) + pad;
        const l = ends.findIndex((e) => e <= b.a);
        b.lane = l < 0 ? ends.length : l;
        ends[b.lane] = end;
      });
      const heat = bars.some((b) => b.r.tone === "red") ? 0 : bars.some((b) => b.r.group === "running") ? 1 : 2;
      return { name, bars, lanes: ends.length, heat };
    });
    // Routes keep one order all day (by name), except when there are too many to
    // show: then the ones with something happening come first.
    routes.sort((x, y) => (byRoute.size > 10 ? x.heat - y.heat : 0) || x.name.localeCompare(y.name, "ar"));
    const step = to - from > 12 * HOUR ? 2 : 1;
    const hours: number[] = [];
    for (let h = from; h <= to; h += step * HOUR) hours.push(h);
    return { routes, from, to, hours };
  }, [rows, t]);

  const x = (v: number) => `${(Math.max(0, Math.min(1, (v - from) / (to - from))) * 100).toFixed(3)}%`;
  const hour = (v: number) => new Intl.DateTimeFormat(localeFor(lang), { hour: "numeric", hour12: true, timeZone: TZ }).format(v);
  const shown = all ? routes : routes.slice(0, 10);

  return (
    <div className="select-none">
      <div className="grid grid-cols-[minmax(96px,176px)_minmax(0,1fr)]">
        <div />
        <div className="relative h-5 text-[11.5px] text-muted tnum">
          {hours.map((h, i) => (
            <span key={h} className={cx("absolute whitespace-nowrap", i === hours.length - 1 ? "-translate-x-full rtl:translate-x-full" : i > 0 && "-translate-x-1/2 rtl:translate-x-1/2", i % 2 === 1 && "max-sm:hidden")} style={{ insetInlineStart: x(h) }}>
              {hour(h)}
            </span>
          ))}
        </div>
      </div>
      <div className="relative border-y border-line">
        {shown.map((r, i) => (
          <div key={r.name} className={cx("grid grid-cols-[minmax(96px,176px)_minmax(0,1fr)]", i > 0 && "border-t border-line")}>
            <p className="truncate py-[7px] pe-3 text-[13px] leading-5 text-body" title={r.name}><bdi>{r.name}</bdi></p>
            <div className="relative" style={{ height: 10 + r.lanes * 14 + 10 - 4 }}>
              {hours.slice(1, -1).map((h) => <span key={h} className="absolute inset-y-0 w-px bg-line/70" style={{ insetInlineStart: x(h) }} />)}
              {r.bars.map((b) => <Mark key={b.r.assignment_id + b.a} b={b} x={x} on={on} setOn={setOn} />)}
            </div>
          </div>
        ))}
        <div className="pointer-events-none absolute inset-y-0 end-0 start-0 grid grid-cols-[minmax(96px,176px)_minmax(0,1fr)]" aria-hidden>
          <span />
          <span className="relative">
            <span className="absolute -bottom-px -top-[5px] w-[1.5px] bg-fg" style={{ insetInlineStart: x(t) }}>
              <span className="absolute -top-px start-1/2 h-[7px] w-[7px] -translate-x-1/2 rounded-full bg-fg rtl:translate-x-1/2" />
            </span>
          </span>
        </div>
      </div>
      <div className="mt-2 flex min-h-[22px] flex-wrap items-center justify-between gap-x-5 gap-y-1 text-[12.5px] text-muted">
        {on ? (
          <p className="flex min-w-0 items-center gap-2 text-body">
            <span className="font-medium text-fg tnum">{fmtTime(on.started_at ?? on.start_at, lang)}{on.ended_at ? ` – ${fmtTime(on.ended_at, lang)}` : ""}</span>
            <Bus n={on.bus_number} />
            <bdi className="truncate">{routeName(on.route_name, on.shift_label)}</bdi>
            <span className="truncate text-muted max-md:hidden">{lang === "ar" ? on.sentence_ar : on.sentence_en}</span>
          </p>
        ) : (
          <p className="flex flex-wrap gap-x-4 gap-y-1">
            <Key c="bg-accent-solid" l={tx("On the road", "على الطريق")} />
            <Key c="bg-done" l={tx("Finished", "انتهت")} />
            <Key c="bg-warn-solid" l={tx("Missed stops", "محطات فائتة")} />
            <Key c="bg-bad-solid" l={tx("Needs you", "تحتاج إليك")} />
            {rows.some((r) => r.group === "scheduled") && <Key c="shadow-[inset_0_0_0_1.5px_rgb(var(--faint))]" l={tx("Still to leave", "لم تنطلق بعد")} />}
          </p>
        )}
        {routes.length > 10 && (
          <button className="link" onClick={() => setAll((v) => !v)}>
            {all ? tx("Show fewer routes", "عرض مسارات أقل") : tx(`Show all ${routes.length} routes`, `عرض كل المسارات (${new Intl.NumberFormat("ar-EG").format(routes.length)})`)}
          </button>
        )}
      </div>
    </div>
  );
}

const Key = ({ c, l }: { c: string; l: string }) => (
  <span className="inline-flex items-center gap-1.5"><span className={cx("h-2 w-3.5 rounded-[2px]", c)} aria-hidden />{l}</span>
);

function Mark({ b, x, on, setOn }: { b: Bar; x: (v: number) => string; on: TodayRow | null; setOn: (r: TodayRow | null) => void }) {
  const { lang } = useT();
  const r = b.r;
  const tone = rowTone(r);
  const bg = tone === "bad" ? "bg-bad-solid" : tone === "warn" ? "bg-warn-solid" : tone === "good" ? "bg-accent-solid" : "bg-done";
  const style = { insetInlineStart: x(b.a), top: 10 + b.lane * 14, width: b.b === null ? undefined : `calc(${x(b.b)} - ${x(b.a)})` };
  const cls = cx(
    "absolute block h-[10px] min-w-[10px] rounded-[3px] transition-opacity",
    b.b === null ? cx("w-[10px]", tone === "bad" ? "bg-bad-solid" : tone === "warn" ? "bg-warn-solid" : "bg-canvas shadow-[inset_0_0_0_1.5px_rgb(var(--faint))]") : bg,
    on && on !== r && "opacity-45",
  );
  const p = { className: cls, style, onMouseEnter: () => setOn(r), onMouseLeave: () => setOn(null), onFocus: () => setOn(r), onBlur: () => setOn(null), "aria-label": `${r.route_name ?? ""} ${r.bus_number ?? ""} ${fmtTime(r.started_at ?? r.start_at, lang)} ${lang === "ar" ? r.sentence_ar : r.sentence_en}` };
  return r.trip_id ? <Link href={tripHref(r.trip_id)} {...p} /> : <span {...p} />;
}
