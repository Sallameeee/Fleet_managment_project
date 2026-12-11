"use client";

import { useEffect, useState } from "react";
import Link from "next/link";
import { Section, num } from "@/components/ui";
import { useT } from "@/lib/i18n";
import { bi, getHighlight, type Highlight } from "@/lib/scoring";

/** The best of the week and up to three people who could use a word, each with
 *  the one sentence that explains why. Hidden until there is something to say. */
export default function EvaluationHighlight() {
  const { tx, lang } = useT();
  const [h, setH] = useState<Highlight | null>(null);

  useEffect(() => {
    getHighlight().then(setH).catch(() => setH(null));
  }, []);

  if (!h?.ready || !h.best) return null;
  const link = (kind: string, id: string) => `/manager/evaluation/person?kind=${kind}&id=${id}`;
  return (
    <Section title={tx("Drivers this week", "السائقون هذا الأسبوع")} action={<Link href="/manager/evaluation" className="link text-[13px]">{tx("Evaluation", "التقييم")}</Link>}>
      <ul className="border-t border-line">
        {[h.best, ...(h.attention ?? [])].map((a, i) => (
          <li key={a.id} className="border-b border-line">
            <Link href={link(a.kind, a.id)} className="group flex items-start gap-3 py-2.5">
              <span className={`w-8 shrink-0 text-[17px] font-semibold leading-6 tnum ${i ? "text-warn" : "text-accent"}`}>{num(Math.round(a.score ?? 0), lang)}</span>
              <span className="min-w-0">
                <span className="block truncate font-medium text-fg group-hover:underline"><bdi>{a.name}</bdi></span>
                <span className="block text-[12.5px] text-muted">{bi(a.headline, lang)}</span>
              </span>
            </Link>
          </li>
        ))}
      </ul>
    </Section>
  );
}
