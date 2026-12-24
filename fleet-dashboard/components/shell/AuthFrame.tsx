"use client";

// The sign-in pages: the brand rail on one side (the same dark green as the
// menu inside), the form on the other. No card, no hero line: the rail shows a
// route with its stops, which is what the product is about.

import type { ReactNode } from "react";
import { Ic, Mark } from "@/components/ui";
import { useT } from "@/lib/i18n";
import { useTheme } from "./theme";

export default function AuthFrame({ title, sub, foot, children }: { title: string; sub?: string; foot?: ReactNode; children: ReactNode }) {
  const { lang, setLang, tx } = useT();
  const { light, toggle } = useTheme();
  return (
    <main className="grid min-h-screen bg-canvas lg:grid-cols-[minmax(380px,5fr)_7fr]">
      <aside className="relative hidden flex-col justify-between overflow-hidden border-e border-rail-line bg-rail px-10 py-9 text-rail-fg lg:flex">
        <div className="flex items-center gap-2.5">
          <Mark size={30} />
          <span className="text-[15px] font-semibold tracking-tight">RouteMind Fleet</span>
        </div>
        <RouteArt />
        <p className="max-w-[340px] text-[13px] leading-relaxed text-rail-muted">
          {tx("Transport for universities, schools and companies: the plan, the buses live, trips and alerts, in one place.", "نقل الجامعات والمدارس والشركات: الخطة، والحافلات مباشرة، والرحلات، والتنبيهات، في مكان واحد.")}
        </p>
      </aside>

      <section className="flex min-h-screen flex-col px-6 py-6 sm:px-10">
        <div className="flex items-center justify-between gap-3">
          <span className="flex items-center gap-2 lg:invisible">
            <Mark size={26} />
            <span className="text-[14px] font-semibold text-fg">RouteMind Fleet</span>
          </span>
          <span className="flex items-center gap-1">
            <button onClick={() => setLang(lang === "ar" ? "en" : "ar")} className="btn btn-quiet btn-sm" lang={lang === "ar" ? "en" : "ar"}>
              {lang === "ar" ? "English" : "العربية"}
            </button>
            <button onClick={toggle} className="btn btn-quiet btn-icon btn-sm" title={light ? tx("Dark mode", "الوضع الداكن") : tx("Light mode", "الوضع الفاتح")} aria-label={light ? tx("Dark mode", "الوضع الداكن") : tx("Light mode", "الوضع الفاتح")}>
              <Ic n={light ? "moon" : "sun"} size={16} />
            </button>
          </span>
        </div>

        <div className="flex flex-1 items-center">
          <div className="w-full max-w-[360px] py-10 lg:ms-[12%]">
            <h1 className="t-page">{title}</h1>
            {sub && <p className="mt-1.5 text-[13.5px] text-muted">{sub}</p>}
            <div className="mt-8">{children}</div>
            {foot && <div className="mt-6 text-[12.5px] text-muted">{foot}</div>}
          </div>
        </div>
      </section>
    </main>
  );
}

/** A route drawn as the product draws it: a line, its stops, one bus on the way. */
function RouteArt() {
  const stops = [
    [60, 300],
    [150, 230],
    [190, 140],
    [300, 110],
    [360, 40],
  ];
  return (
    <svg viewBox="0 0 420 340" className="my-8 w-full max-w-[440px] self-center" aria-hidden>
      <path d="M60 300 C 110 290, 130 250, 150 230 S 175 160, 190 140 S 260 120, 300 110 S 345 70, 360 40" fill="none" stroke="#1D2621" strokeWidth="14" strokeLinecap="round" />
      <path d="M60 300 C 110 290, 130 250, 150 230 S 175 160, 190 140 S 260 120, 300 110" fill="none" stroke="#3AA76D" strokeWidth="5" strokeLinecap="round" />
      <path d="M300 110 S 345 70, 360 40" fill="none" stroke="#62C492" strokeOpacity=".35" strokeWidth="4" strokeDasharray="1 9" strokeLinecap="round" />
      {stops.map(([x, y], i) => (
        <g key={i}>
          <circle cx={x} cy={y} r="9" fill="#0B100D" stroke={i < 4 ? "#3AA76D" : "#62C492"} strokeOpacity={i < 4 ? 1 : 0.45} strokeWidth="3" />
          {i < 3 && <circle cx={x} cy={y} r="3.5" fill="#3AA76D" />}
        </g>
      ))}
      {/* the bus, on its way to the last stop */}
      <g transform="translate(333 76)">
        <circle r="17" fill="#3AA76D" fillOpacity=".16" />
        <rect x="-15" y="-10" width="30" height="20" rx="4" fill="#fff" />
        <text x="0" y="4.5" textAnchor="middle" fontSize="11" fontWeight="600" fill="#123321" fontFamily="var(--font-latin), sans-serif">
          U-04
        </text>
      </g>
    </svg>
  );
}
