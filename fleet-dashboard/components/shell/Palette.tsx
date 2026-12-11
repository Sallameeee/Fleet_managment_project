"use client";

// Find anything from the keyboard (Ctrl K or /): a page, a trip by its number,
// a driver, a bus, a route, a student. The lists are fetched once, when the box
// is first opened, with the calls the pages already make.

import { useRouter } from "next/navigation";
import { useEffect, useMemo, useRef, useState } from "react";
import { createPortal } from "react-dom";
import { Ic, Sk, cx, type IconKey } from "@/components/ui";
import { useT } from "@/lib/i18n";
import { canAccess, listDrivers, listPassengers, listRoutes, listVehicles, type ManagerProfile } from "@/lib/manager";
import type { NavGroup } from "@/lib/nav";
import { findTrip, tripHref } from "@/lib/trips";

interface Hit { key: string; icon: IconKey; label: string; note?: string; href: string; hay: string }

/** Arabic letters people type interchangeably (أ إ آ ا, ة ه, ى ي) match each other. */
const fold = (s: string) =>
  s.toLowerCase().replace(/[ً-ْـ]/g, "").replace(/[أإآ]/g, "ا").replace(/ة/g, "ه").replace(/ى/g, "ي").replace(/[٠-٩]/g, (c) => String("٠١٢٣٤٥٦٧٨٩".indexOf(c)));

export default function Palette({ groups, profile }: { groups: NavGroup[]; profile: ManagerProfile }) {
  const { tx } = useT();
  const router = useRouter();
  const school = profile.module === "school";
  const [open, setOpen] = useState(false);
  const [q, setQ] = useState("");
  const [at, setAt] = useState(0);
  const [recs, setRecs] = useState<Hit[] | null>(null);
  const [trip, setTrip] = useState<{ code: string; id: string } | null>(null);
  const [looking, setLooking] = useState(false);
  const input = useRef<HTMLInputElement>(null);
  const list = useRef<HTMLDivElement>(null);
  const asked = useRef(false);

  useEffect(() => {
    const key = (e: KeyboardEvent) => {
      const typing = /^(INPUT|TEXTAREA|SELECT)$/.test((e.target as HTMLElement)?.tagName ?? "");
      if ((e.ctrlKey || e.metaKey) && e.key.toLowerCase() === "k") {
        e.preventDefault();
        setOpen((o) => !o);
      } else if (e.key === "/" && !typing && !e.ctrlKey && !e.metaKey) {
        e.preventDefault();
        setOpen(true);
      }
    };
    document.addEventListener("keydown", key);
    return () => document.removeEventListener("keydown", key);
  }, []);

  useEffect(() => {
    if (!open) return;
    setQ("");
    setAt(0);
    setTrip(null);
    setTimeout(() => input.current?.focus(), 0);
    if (asked.current) return;
    asked.current = true;
    const safe = <T,>(perm: string, p: () => Promise<T[]>) => (canAccess(profile, perm) ? p().catch(() => [] as T[]) : Promise.resolve([] as T[]));
    const see = canAccess(profile, "view_tracking");
    Promise.all([safe("view_tracking", listDrivers), safe("view_tracking", listVehicles), safe("view_tracking", listRoutes), safe("manage_passengers", listPassengers)]).then(([d, v, r, p]) => {
      setRecs([
        ...d.map((x) => ({ key: "d" + x.id, icon: "person" as const, label: x.name ?? "–", note: school ? tx("Supervisor, last 30 days of trips", "مشرف، رحلات آخر ٣٠ يومًا") : tx("Driver, last 30 days of trips", "سائق، رحلات آخر ٣٠ يومًا"), href: `/manager/trips?driver=${x.id}&preset=30d`, hay: fold(`${x.name} ${x.username ?? ""} ${x.phone ?? ""}`) })),
        ...v.map((x) => ({ key: "v" + x.id, icon: "bus" as const, label: x.bus_number ?? "–", note: tx("Bus, last 30 days of trips", "حافلة، رحلات آخر ٣٠ يومًا"), href: see ? `/manager/trips?vehicle=${x.id}&preset=30d` : "/manager/vehicles", hay: fold(x.bus_number ?? "") })),
        ...r.map((x) => ({ key: "r" + x.id, icon: "route" as const, label: x.name ?? "–", note: tx("Route, last 30 days of trips", "مسار، رحلات آخر ٣٠ يومًا"), href: `/manager/trips?route=${x.id}&preset=30d`, hay: fold(x.name ?? "") })),
        ...p.map((x) => ({ key: "p" + x.id, icon: "people" as const, label: x.name ?? x.email ?? "–", note: school ? tx("Student", "طالب") : tx("Passenger", "راكب"), href: `/manager/passengers?q=${encodeURIComponent(x.name ?? x.email ?? "")}`, hay: fold(`${x.name ?? ""} ${x.email ?? ""} ${x.student_phone ?? ""} ${x.parent_phone ?? ""}`) })),
      ]);
    });
    // eslint-disable-next-line react-hooks/exhaustive-deps
  }, [open]);

  // A trip number (TR-1042, 1042, ١٠٤٢) is looked up on the server.
  const tripNo = /^(tr-?)?\s*\d{3,}$/i.test(fold(q.trim()));
  useEffect(() => {
    setTrip(null);
    if (!tripNo) return;
    setLooking(true);
    const h = setTimeout(() => {
      findTrip(fold(q.trim()))
        .then((x) => setTrip(x ? { id: x.id, code: x.code ?? q.trim() } : null))
        .catch(() => setTrip(null))
        .finally(() => setLooking(false));
    }, 220);
    return () => clearTimeout(h);
  }, [q, tripNo]);

  const pages: Hit[] = useMemo(
    () => groups.flatMap((g) => g.entries.flatMap((e) => e.pages.map((p) => ({ key: p.href, icon: e.icon, label: e.pages.length > 1 && p.label !== e.label ? `${e.label}: ${p.label}` : e.label, href: p.href, hay: fold(`${e.label} ${p.label} ${p.href}`) })))),
    [groups],
  );
  const hits: Hit[] = useMemo(() => {
    const s = fold(q.trim());
    const t: Hit[] = trip ? [{ key: "trip", icon: "trips", label: trip.code, note: tx("Open this trip", "افتح هذه الرحلة"), href: tripHref(trip.id), hay: "" }] : [];
    if (!s) return pages;
    const w = s.split(/\s+/);
    const ok = (h: Hit) => w.every((x) => h.hay.includes(x));
    return [...t, ...pages.filter(ok).slice(0, 5), ...(recs ?? []).filter(ok).slice(0, 24)];
    // eslint-disable-next-line react-hooks/exhaustive-deps
  }, [q, trip, recs, pages]);
  useEffect(() => setAt(0), [q, trip]);
  useEffect(() => {
    list.current?.querySelector(".is-active")?.scrollIntoView({ block: "nearest" });
  }, [at]);

  const go = (h?: Hit) => {
    if (!h) return;
    setOpen(false);
    router.push(h.href);
  };

  return (
    <>
      <button onClick={() => setOpen(true)} className="flex h-[34px] w-full items-center gap-2 rounded-[6px] bg-rail-hover px-2.5 text-[13px] text-rail-muted transition-colors hover:text-rail-fg max-lg:h-10 max-lg:w-10 max-lg:justify-center max-lg:bg-transparent max-lg:text-rail-fg" aria-label={tx("Search", "بحث")}>
        <Ic n="search" size={16} />
        <span className="flex-1 text-start max-lg:hidden">{tx("Search", "بحث")}</span>
        <kbd className="rounded-[4px] border border-rail-line px-1.5 font-sans text-[11px] leading-[17px] max-lg:hidden" dir="ltr">Ctrl K</kbd>
      </button>
      {open && createPortal(
        <div className="fixed inset-0 z-[90] flex items-start justify-center p-3 pt-[12vh]" role="dialog" aria-modal="true" aria-label={tx("Search", "بحث")}>
          <div className="scrim absolute inset-0" onClick={() => setOpen(false)} aria-hidden />
          <div className="sheet relative w-full max-w-[580px] overflow-hidden rounded-[10px]">
            <div className="flex items-center gap-3 border-b border-line px-4">
              <Ic n="search" size={18} className="text-muted" />
              <input
                ref={input}
                value={q}
                onChange={(e) => setQ(e.target.value)}
                onKeyDown={(e) => {
                  if (e.key === "Escape") setOpen(false);
                  else if (e.key === "ArrowDown") { e.preventDefault(); setAt((a) => Math.min(hits.length - 1, a + 1)); }
                  else if (e.key === "ArrowUp") { e.preventDefault(); setAt((a) => Math.max(0, a - 1)); }
                  else if (e.key === "Enter") { e.preventDefault(); go(hits[at]); }
                }}
                placeholder={school ? tx("Trip number, supervisor, bus, route or student", "رقم رحلة أو مشرف أو حافلة أو مسار أو طالب") : tx("Trip number, driver, bus, route or passenger", "رقم رحلة أو سائق أو حافلة أو مسار أو راكب")}
                className="h-[52px] w-full bg-transparent text-[15px] text-fg !outline-none"
              />
            </div>
            <div ref={list} className="max-h-[46vh] overflow-y-auto py-2">
              {hits.map((h, i) => (
                <button key={h.key} onMouseMove={() => setAt(i)} onClick={() => go(h)} className={cx("pop-item !px-4", i === at && "is-active")}>
                  <Ic n={h.icon} size={17} className="text-muted" />
                  <span className="min-w-0 flex-1 truncate text-fg"><bdi>{h.label}</bdi></span>
                  {h.note && <span className="shrink-0 text-[12.5px] text-muted">{h.note}</span>}
                </button>
              ))}
              {!hits.length && ((looking && tripNo) || (recs === null && q) ? (
                <div className="space-y-3 px-4 py-3"><Sk w="60%" /><Sk w="45%" /></div>
              ) : (
                <p className="px-4 py-5 text-muted">{tripNo ? tx("No trip with this number.", "لا توجد رحلة بهذا الرقم.") : tx("Nothing matches. Try part of a name, a bus number or a trip number.", "لا نتائج. جرّب جزءًا من الاسم أو رقم حافلة أو رقم رحلة.")}</p>
              ))}
            </div>
          </div>
        </div>,
        document.body,
      )}
    </>
  );
}
