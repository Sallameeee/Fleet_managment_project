"use client";

import Link from "next/link";
import { useT } from "@/lib/i18n";

// "How the evaluation works" in plain words, for admins and for the
// conversation with a driver who asks why. Short paragraphs, no formulas.

const SECTIONS = ["what", "fair", "absolute", "phone", "data", "score", "dispute"] as const;

export default function HowPage() {
  const { t } = useT();
  return (
    <div className="max-w-2xl pb-16">
      <Link href="/manager/evaluation" className="text-sm text-muted hover:text-fg">
        {t("ev.back")}
      </Link>
      <h1 className="mt-3 t-page">{t("ev.howTitle")}</h1>
      <div className="mt-6 space-y-7">
        {SECTIONS.map((k) => (
          <section key={k}>
            <h2 className="t-sec">{t(`ev.how.${k}.h`)}</h2>
            <p className="mt-1.5 text-[0.97rem] leading-relaxed text-body">{t(`ev.how.${k}.p`)}</p>
          </section>
        ))}
      </div>
    </div>
  );
}
