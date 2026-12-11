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
          "w-40 rounded-lg border bg-canvas px-3 py-1.5 tnum text-xs text-fg placeholder:font-sans focus:w-52 focus:border-accent-solid focus:outline-none " +
          (miss ? "border-bad-line placeholder:text-bad" : "border-line-strong placeholder:text-muted")
        }
      />
    </form>
  );
}
