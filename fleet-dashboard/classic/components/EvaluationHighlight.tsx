"use client";

import { useEffect, useState } from "react";
import Link from "next/link";
import Stars from "@/classic/components/Stars";
import { useT } from "@/lib/i18n";
import { bi, getHighlight, nf, type Highlight } from "@/lib/scoring";

/** A quiet strip for Today / Overview: the best of the week and up to three
 *  people who need attention, each with the one sentence that explains why. */
export default function EvaluationHighlight() {
  const { t, lang } = useT();
  const [h, setH] = useState<Highlight | null>(null);

  useEffect(() => {
    getHighlight()
      .then(setH)
      .catch(() => setH(null));
  }, []);

  if (!h || !h.ready) return null;
  const f = nf(lang);
  const link = (kind: string, id: string) => `/manager/evaluation/person?kind=${kind}&id=${id}`;
  return (
    <section className="rounded-xl border border-ink-800 bg-ink-900/40 px-4 py-4 sm:px-5">
      <div className="flex items-baseline justify-between gap-3">
        <h2 className="text-[0.95rem] font-semibold text-white">{t("ev.hlTitle")}</h2>
        <Link href="/manager/evaluation" className="text-sm text-brand-sage hover:underline">
          {t("ev.hlOpen")}
        </Link>
      </div>
      {!h.best ? (
        <p className="mt-2 text-sm text-slate-400">{t("ev.hlNone")}</p>
      ) : (
        <div className="mt-3 grid gap-4 sm:grid-cols-2">
          <Link href={link(h.best.kind, h.best.id)} className="block rounded-lg focus:outline-none focus-visible:ring-2 focus-visible:ring-brand">
            <span className="block text-xs text-slate-500">{t("ev.hlBest")}</span>
            <span className="mt-1 flex flex-wrap items-center gap-x-2.5 gap-y-1">
              <span className="font-medium text-white">{h.best.name}</span>
              <Stars value={h.best.stars} size={14} />
              <span className="text-sm tabular-nums text-slate-400">{f.format(Math.round(h.best.score ?? 0))}</span>
            </span>
            <span className="mt-0.5 block text-sm text-slate-300">{bi(h.best.headline, lang)}</span>
          </Link>
          {(h.attention?.length ?? 0) > 0 && (
            <div>
              <span className="block text-xs text-slate-500">{t("ev.hlAttention")}</span>
              <ul className="mt-1 space-y-1.5">
                {h.attention!.map((a) => (
                  <li key={a.id}>
                    <Link href={link(a.kind, a.id)} className="text-sm hover:underline">
                      <span className="font-medium text-white">{a.name}</span>{" "}
                      <span className="text-amber-500">{bi(a.headline, lang)}</span>
                    </Link>
                  </li>
                ))}
              </ul>
            </div>
          )}
        </div>
      )}
    </section>
  );
}
