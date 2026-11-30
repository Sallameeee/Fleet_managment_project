"use client";

import Link from "next/link";
import { useT } from "@/lib/i18n";

// "How the evaluation works" in plain words, for admins and for the
// conversation with a driver who asks why. Short paragraphs, no formulas.

const SECTIONS = ["what", "fair", "absolute", "phone", "data", "score", "dispute"] as const;

export default function HowPage() {
  const { t } = useT();
  return (
    <div className="mx-auto max-w-2xl pb-16">
      <Link href="/manager/evaluation" className="text-sm text-slate-400 hover:text-white">
        {t("ev.back")}
      </Link>
      <h1 className="mt-3 text-[1.75rem] font-semibold tracking-tight text-white">{t("ev.howTitle")}</h1>
      <div className="mt-6 space-y-7">
        {SECTIONS.map((k) => (
          <section key={k}>
            <h2 className="text-base font-semibold text-white">{t(`ev.how.${k}.h`)}</h2>
            <p className="mt-1.5 text-[0.97rem] leading-relaxed text-slate-300">{t(`ev.how.${k}.p`)}</p>
          </section>
        ))}
      </div>
    </div>
  );
}
