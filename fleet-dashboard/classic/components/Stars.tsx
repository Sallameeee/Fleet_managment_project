// Half-star rating (1-5) drawn as five outlines with a clipped fill, so a value
// like 3.5 reads exactly. Mirrors itself in RTL (the fill starts on the reading
// side). The accessible label carries the number.

export default function Stars({ value, size = 16, label }: { value: number | null; size?: number; label?: string }) {
  const v = value ?? 0;
  return (
    <span className="ev-stars inline-flex items-center gap-[2px] align-middle" role="img" aria-label={label ?? `${v} / 5`}>
      {[0, 1, 2, 3, 4].map((i) => {
        const fill = Math.max(0, Math.min(1, v - i));
        return (
          <svg key={i} width={size} height={size} viewBox="0 0 24 24" aria-hidden className="shrink-0">
            <defs>
              <clipPath id={`sc-${i}-${fill}`}>
                <rect x="0" y="0" width={24 * fill} height="24" className="ev-star-clip" />
              </clipPath>
            </defs>
            <path
              d="m12 2.8 2.75 5.7 6.25.9-4.5 4.4 1.05 6.25L12 17.1l-5.55 2.95L7.5 13.8 3 9.4l6.25-.9L12 2.8Z"
              fill="none"
              stroke="currentColor"
              strokeWidth="1.4"
              className="text-ink-700"
            />
            {fill > 0 && (
              <path
                d="m12 2.8 2.75 5.7 6.25.9-4.5 4.4 1.05 6.25L12 17.1l-5.55 2.95L7.5 13.8 3 9.4l6.25-.9L12 2.8Z"
                clipPath={`url(#sc-${i}-${fill})`}
                className="ev-star-fill"
              />
            )}
          </svg>
        );
      })}
    </span>
  );
}

export function Trend({ trend, delta, lang }: { trend: string | null; delta: number | null; lang: string }) {
  if (!trend) return <span className="text-slate-500">—</span>;
  if (trend === "steady")
    return (
      <span className="inline-flex items-center text-slate-500" title={lang === "ar" ? "ثابت" : "Steady"}>
        <svg width="14" height="14" viewBox="0 0 24 24" fill="none" stroke="currentColor" strokeWidth="2.4" strokeLinecap="round" aria-hidden>
          <path d="M6 12h12" />
        </svg>
        <span className="sr-only">{lang === "ar" ? "ثابت" : "Steady"}</span>
      </span>
    );
  const f = new Intl.NumberFormat(lang === "ar" ? "ar-EG" : "en-GB", { maximumFractionDigits: 0, signDisplay: "exceptZero" });
  const tone = trend === "up" ? "text-brand-sage" : trend === "down" ? "text-amber-500" : "text-slate-400";
  const path = trend === "up" ? "M5 15l7-7 7 7" : trend === "down" ? "M5 9l7 7 7-7" : "M5 12h14";
  return (
    <span className={`inline-flex items-center gap-1 tabular-nums ${tone}`}>
      <svg width="14" height="14" viewBox="0 0 24 24" fill="none" stroke="currentColor" strokeWidth="2.4" strokeLinecap="round" strokeLinejoin="round" aria-hidden>
        <path d={path} />
      </svg>
      <span className="text-sm">{delta === null ? "" : f.format(Math.round(delta))}</span>
    </span>
  );
}
