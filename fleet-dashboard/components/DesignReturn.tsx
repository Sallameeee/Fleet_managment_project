"use client";

// The way back from the classic look. The classic pages are the previous design
// kept whole, so they never knew about the new one: without these, choosing
// "classic" once left the whole dashboard (sign-in included) old with no switch.
//   * NewLookButton: in the classic headers, next to the theme toggle.
//   * ClassicAppearance: the classic Settings page's "Dashboard look" card.
//   * ClassicReturnPill: on the classic sign-in pages (no header there).
// Off with NEXT_PUBLIC_DESIGN_RETURN=0.

import { usePathname } from "next/navigation";
import { useT } from "@/lib/i18n";
import { setDesign, useDesign } from "@/lib/design";
import { runtimeEnv } from "@/lib/runtimeEnv";

export const DESIGN_RETURN_ON = runtimeEnv("NEXT_PUBLIC_DESIGN_RETURN") !== "0";

const Icon = () => (
  <svg width="14" height="14" viewBox="0 0 24 24" fill="none" stroke="currentColor" strokeWidth="2" strokeLinecap="round" strokeLinejoin="round" aria-hidden>
    <path d="M12 3l1.9 4.6L18.5 9.5 13.9 11.4 12 16l-1.9-4.6L5.5 9.5l4.6-1.9z" />
    <path d="M19 15l.8 1.9 1.9.8-1.9.8L19 20.4l-.8-1.9-1.9-.8 1.9-.8z" />
  </svg>
);

export function NewLookButton() {
  const { tx } = useT();
  const design = useDesign();
  if (!DESIGN_RETURN_ON || design !== "classic") return null;
  return (
    <button
      type="button"
      onClick={() => setDesign("new")}
      title={tx("Switch to the new design", "التبديل إلى التصميم الجديد")}
      className="inline-flex items-center gap-1.5 rounded-lg border border-brand/60 px-3 py-1.5 text-brand-sage transition-colors hover:border-brand hover:text-white"
    >
      <Icon />
      {tx("New look", "الشكل الجديد")}
    </button>
  );
}

export function ClassicAppearance() {
  const { tx } = useT();
  if (!DESIGN_RETURN_ON) return null;
  return (
    <section className="flex flex-wrap items-center justify-between gap-3 rounded-xl border border-ink-800 bg-ink-900/40 p-5">
      <div>
        <h2 className="text-lg font-semibold text-white">{tx("Dashboard look", "شكل لوحة التحكم")}</h2>
        <p className="mt-1 text-sm text-slate-400">
          {tx(
            "You are using the classic look. The new design is the default; you can come back here from Settings → Appearance at any time.",
            "أنت تستخدم الشكل الكلاسيكي. التصميم الجديد هو الافتراضي، ويمكنك الرجوع إلى هذا الشكل من الإعدادات ← المظهر في أي وقت.",
          )}
        </p>
      </div>
      <button
        type="button"
        onClick={() => setDesign("new")}
        className="inline-flex items-center gap-2 rounded-lg bg-brand px-4 py-2 text-sm font-medium text-white hover:bg-brand/90"
      >
        <Icon />
        {tx("Use the new design", "استخدام التصميم الجديد")}
      </button>
    </section>
  );
}

const SIGN_IN = ["/", "/login", "/org-login"];

export function ClassicReturnPill() {
  const { tx } = useT();
  const path = usePathname();
  const design = useDesign();
  if (!DESIGN_RETURN_ON || design !== "classic" || !SIGN_IN.includes(path ?? "")) return null;
  return (
    <button
      type="button"
      onClick={() => setDesign("new")}
      className="fixed bottom-4 start-4 z-50 inline-flex items-center gap-2 rounded-full border border-ink-700 bg-ink-900/95 px-4 py-2 text-sm text-slate-200 shadow-lg transition-colors hover:border-brand hover:text-white"
    >
      <Icon />
      {tx("Switch to the new design", "التبديل إلى التصميم الجديد")}
    </button>
  );
}
