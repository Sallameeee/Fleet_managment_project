"use client";

// The proposal while the engine is still at it. What it says comes from the engine
// itself every couple of seconds: the stage it is in, what has just got better, and
// the best plan so far. The page shows that plan with the same rows as the finished
// one, so there is no other screen to go to when it is done.

import { useEffect, useLayoutEffect, useRef, useState, type ReactNode } from "react";
import { Ic, cx, num } from "@/components/ui";
import { useT } from "@/lib/i18n";
import type { Proposal } from "./dispatch";
import { minutes, tripsN } from "./words";

type Stage = "read" | "first" | "improve" | "outside" | "check";
export type Progress = {
  stage: Stage; trips: number; drivers: number; covered?: number; open?: number; vehicles?: number; longest?: number; tried?: number;
  news?: { what: "covered" | "km" | "wait" | "same"; n: number }; duties?: [string, [string, number, number][]][];
};

const still = () => typeof window !== "undefined" && window.matchMedia("(prefers-reduced-motion: reduce)").matches;

/** The best plan so far, in the shape of a finished one. What is not known yet is empty. */
export function sofar(g: Progress | null | undefined, busOf: (driver: string) => string | null): Proposal {
  return {
    status: "ok", reserved: [], outside: [], warnings: [], idle: [], uncovered: [], external: { buses: 0, cars: 0, vehicles: [] }, check: { ok: true, problems: [], notes: [] },
    duties: (g?.duties ?? []).map(([driver, ts], window) => ({
      driver, window, bus: busOf(driver), start_min: ts[0][1], end_min: ts[ts.length - 1][2], length_min: 0, empty_km: 0, waiting_min: 0, longest_stretch_min: 0,
      trips: ts.map(([trip, start_min, end_min]) => ({ trip, start_min, end_min, drive_min: 0, empty_km: 0, wait_min: 0, spare_min: null, locked: false, why: { ar: "", en: "" } })),
    })),
  };
}

/** A number that walks to its new value. */
export function Rolling({ n }: { n: number | null | undefined }) {
  const { lang } = useT();
  const [at, setAt] = useState(n ?? 0), now = useRef(at);
  now.current = at;
  useEffect(() => {
    if (n == null || n === now.current) return;
    if (still() || document.hidden) { setAt(n); return; }
    const from = now.current, t0 = performance.now();
    let h = requestAnimationFrame(function step(t) {
      const x = Math.min(1, (t - t0) / 800);
      setAt(Math.round(from + (n - from) * (1 - (1 - x) ** 3)));
      if (x < 1) h = requestAnimationFrame(step);
    });
    return () => cancelAnimationFrame(h);
  }, [n]);
  return <>{n == null ? "–" : num(at, lang)}</>;
}

/** Opens and closes its content without moving the page in one go. */
export function Fold({ open, children }: { open: boolean; children: ReactNode }) {
  return <div className={cx("tr-fold", open && "is-open")} inert={open ? undefined : true}><div>{children}</div></div>;
}

/** Rows that change places slide to them. `order` is what they are now; nothing moves unless `on`. */
export function useGlide(order: string, on: boolean) {
  const box = useRef<HTMLDivElement>(null), tops = useRef(new Map<string, number>());
  useLayoutEffect(() => {
    const now = new Map<string, number>(), move = on && !still() && !document.hidden;
    box.current?.querySelectorAll<HTMLElement>("[data-who]").forEach((el) => {
      const id = el.dataset.who!, was = tops.current.get(id);
      now.set(id, el.offsetTop);
      if (!move || was === undefined || was === el.offsetTop) return;
      const far = Math.abs(was - el.offsetTop) > 3 * el.offsetHeight;            // a row that comes from far away appears in its place
      el.animate(far ? [{ opacity: 0 }, { opacity: 1 }] : [{ transform: `translateY(${was - el.offsetTop}px)` }, { transform: "none" }], { duration: 800, easing: "cubic-bezier(.3,.7,.2,1)" });
    });
    tops.current = now;
  }, [order, on]);
  return box;
}

const AT: Record<Stage, number> = { read: 0, first: 1, improve: 2, outside: 3, check: 3 };

export function Making({ g, live, queued, since, can, busy, onStop }: { g: Progress | null | undefined; live: boolean; queued: boolean; since: string; can: boolean; busy: boolean; onStop: () => void }) {
  const { tx, lang } = useT();
  const [, tick] = useState(0);
  useEffect(() => { if (!live) return; const h = setInterval(() => tick((n) => n + 1), 1000); return () => clearInterval(h); }, [live]);
  const secs = Math.max(0, Math.floor((Date.now() - new Date(since).getTime()) / 1000)), two = (n: number) => num(n, lang).padStart(2, num(0, lang));
  const at = !live ? 4 : queued || !g ? 0 : AT[g.stage], x = g?.news;
  const say = !live ? tx("Checked: no driver is in two places at once", "راجعنا الخطة: لا يوجد سائق في مكانين")
    : queued ? tx("Another proposal is being prepared. This one is next", "يوجد توزيع آخر قيد التجهيز، وهذا بعده")
      : !g || g.stage === "read" ? tx("Reading the trips and the drivers' hours", "نقرأ رحلات اليوم وساعات السائقين")
        : g.stage === "first" || (g.stage === "improve" && !g.tried) ? tx("Looking for the nearest driver for every trip", "نبحث عن أقرب سائق لكل رحلة")
          : g.stage === "outside" ? tx("Counting the fewest outside vehicles for the rest", "نحسب أقل عدد من السيارات الخارجية للباقي")
            : g.stage === "check" ? tx("Checking that no driver is in two places at once", "نراجع أنه لا يوجد سائق في مكانين")
              : x?.what === "covered" ? tx(`Found a driver for ${num(x.n, "en")} more ${x.n === 1 ? "trip" : "trips"}`, `وجدنا سائقًا ${x.n === 1 ? "لرحلة أخرى" : x.n === 2 ? "لرحلتين أخريين" : `لـ${tripsN(x.n, lang)} أخرى`}`)
                : x?.what === "km" ? tx(`Shortened the empty road by ${num(x.n, "en")} km`, `قصّرنا الطريق بلا ركاب ${num(x.n, lang)} كم`)
                  : x?.what === "wait" ? tx(`Cut the drivers' waiting by ${minutes(x.n, "en")}`, `قلّلنا انتظار السائقين ${minutes(x.n, lang)}`)
                    : tx("Trying the trips in another order", "نجرّب ترتيبًا آخر للرحلات");
  const steps = [tx("Reading the trips", "قراءة الرحلات"), tx("A first plan", "توزيع أولي"), tx("Making it better", "تحسين التوزيع"), tx("Checking it", "المراجعة")];
  return (
    <div className="tr-making">
      <div className="flex flex-wrap items-start justify-between gap-x-6 gap-y-3">
        <div className="min-w-0 flex-1">
          <p className="line flex items-center gap-3 text-[16px] font-medium text-fg">{live ? <span className="dot dot-good live-dot" /> : <Ic n="check" size={16} className="text-accent" />}<span key={say} className="say">{say}</span></p>
          <p className="mt-0.5 ps-[19px] text-[13.5px] text-muted"><bdi className="tnum" dir="ltr">{num(Math.floor(secs / 60), lang)}:{two(secs % 60)}</bdi>{live && !!g?.tried && <>{lang === "ar" ? "، " : ", "}<span className="tnum">{tx(`${num(g.tried, "en")} other ways tried so far`, `جرّبنا ${num(g.tried, lang)} ترتيبًا حتى الآن`)}</span></>}</p>
        </div>
        {live && can && <button className="btn btn-line btn-sm" disabled={busy} onClick={onStop}>{tx("Stop", "أوقف")}</button>}
      </div>
      <div className="flex flex-wrap items-center justify-between gap-x-6 gap-y-2">
        <ol className="steps">{steps.map((s, i) => <li key={s} className={cx(i < at && "is-done", i === at && "is-now")} aria-current={i === at ? "step" : undefined}><i />{s}</li>)}</ol>
        {live && <p className="text-[13px] text-muted">{tx("It takes two or three minutes. You can leave this page and come back.", "يستغرق دقيقتين أو ثلاثًا. يمكنك ترك الصفحة والعودة إليها.")}</p>}
      </div>
      <span className="sr-only" role="status">{live ? steps[at] : say}</span>
    </div>
  );
}
