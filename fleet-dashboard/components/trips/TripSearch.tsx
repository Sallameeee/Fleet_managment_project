"use client";

// Header box: type a trip number (TR-1042, 1042) or a trip id and press Enter
// to open that trip from any page.

import { useState } from "react";
import { useRouter } from "next/navigation";
import { useT } from "@/lib/i18n";
import { findTrip, tripHref } from "@/lib/trips";

export default function TripSearch() {
  const { t } = useT();
  const router = useRouter();
  const [q, setQ] = useState("");
  const [miss, setMiss] = useState(false);
  return (
    <form
      onSubmit={async (e) => {
        e.preventDefault();
        const s = q.trim();
        if (!s) return;
        try {
          const hit = await findTrip(s);
          if (hit) {
            setQ("");
            router.push(tripHref(hit.id));
          } else {
            setMiss(true);
            setTimeout(() => setMiss(false), 1800);
          }
        } catch {
          setMiss(true);
          setTimeout(() => setMiss(false), 1800);
        }
      }}
      className="hidden lg:block"
    >
      <input
        value={q}
        onChange={(e) => setQ(e.target.value)}
        placeholder={miss ? t("tr.notFound") : t("tr.searchGlobal")}
        aria-label={t("tr.searchGlobal")}
        dir="ltr"
        className={
          "w-40 rounded-lg border bg-ink-850 px-3 py-1.5 font-mono text-xs text-slate-100 placeholder:font-sans focus:w-52 focus:border-brand focus:outline-none " +
          (miss ? "border-red-500/60 placeholder:text-red-300" : "border-ink-700 placeholder:text-slate-500")
        }
      />
    </form>
  );
}
