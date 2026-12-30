"use client";

// Ctrl K: type "أحمد", "12" or "القرية الذكية" and jump, or act at once.

import { useRouter } from "next/navigation";
import { useEffect, useMemo, useRef, useState } from "react";
import { createPortal } from "react-dom";
import { Bus as Plate, Ic, cx, telHref, type IconKey } from "@/components/ui";
import { useT } from "@/lib/i18n";
import { fold, match, phoneShow, today, type Bus, type Driver, type Line } from "@/lib/transport";
import { useTransport } from "./store";
import { PersonDrawer } from "./person";

type Hit = { key: string; icon: IconKey; label: React.ReactNode; note?: React.ReactNode; hay: string; go: () => void; d?: Driver; b?: Bus; l?: Line };

export function Finder() {
  const { tx } = useT();
  const { refs } = useTransport();
  const router = useRouter();
  const [open, setOpen] = useState(false);
  const [q, setQ] = useState("");
  const [at, setAt] = useState(0);
  const [who, setWho] = useState<["driver" | "vehicle", string] | null>(null);
  const input = useRef<HTMLInputElement>(null), list = useRef<HTMLDivElement>(null);
  useEffect(() => {
    const key = (e: KeyboardEvent) => { if ((e.ctrlKey || e.metaKey) && e.code === "KeyK") { e.preventDefault(); setOpen((o) => !o); } };
    document.addEventListener("keydown", key);
    return () => document.removeEventListener("keydown", key);
  }, []);
  useEffect(() => { if (open) { setQ(""); setAt(0); setTimeout(() => input.current?.focus(), 0); } }, [open]);
  const pages: Hit[] = useMemo(() => ([
    ["today", "/transport/today", tx("Today", "اليوم")], ["schedule", "/transport/plan", tx("Tomorrow's plan", "خطة الغد")], ["schedule", `/transport/plan?day=${today()}`, tx("Today's plan", "خطة اليوم")], ["map", "/transport/map", tx("Live map", "الخريطة المباشرة")], ["trips", "/transport/trips", tx("Trips", "الرحلات")], ["route", "/transport/lines", tx("Lines", "الخطوط")], ["building", "/transport/clients", tx("Clients", "العملاء")], ["person", "/transport/drivers", tx("Drivers", "السائقون")], ["bus", "/transport/buses", tx("Buses", "الحافلات")], ["report", "/transport/reports", tx("Reports", "التقارير")], ["sliders", "/transport/settings", tx("Settings", "الإعدادات")],
  ] as [IconKey, string, string][]).map(([icon, href, label]) => ({ key: href, icon, label, hay: fold(label), go: () => router.push(href) })), [tx, router]);
  const recs: Hit[] = useMemo(() => [
    ...refs.drivers.map((d) => ({ key: "d" + d.id, icon: "person" as const, label: <bdi>{d.name}</bdi>, note: <bdi dir="ltr">{phoneShow(d.phone)}</bdi>, hay: fold(`${d.name} ${d.phone ?? ""}`), go: () => setWho(["driver", d.id]), d })),
    ...refs.buses.map((b) => ({ key: "b" + b.id, icon: "bus" as const, label: <Plate n={b.no} />, note: b.plate, hay: fold(`${b.no} ${b.plate ?? ""} ${tx("bus", "حافلة باص")} ${b.no}`), go: () => setWho(["vehicle", b.id]), b })),
    ...refs.lines.map((l) => ({ key: "l" + l.id, icon: "route" as const, label: l.name, note: refs.client.get(l.client_id ?? "")?.name, hay: fold(`${l.name} ${l.code} ${refs.client.get(l.client_id ?? "")?.name ?? ""}`), go: () => router.push(`/transport/lines?line=${l.id}`), l })),
    ...refs.sites.flatMap((s) => refs.zonesOf(s.id).map((z) => ({ key: "z" + z.id, icon: "locate" as const, label: z.name, note: s.name, hay: fold(`${z.name} ${s.name}`), go: () => router.push(`/transport/plan?q=${encodeURIComponent(z.name)}`) }))),
  ], [refs, tx, router]);
  const hits = useMemo(() => {
    const s = fold(q);
    if (!s) return pages;
    return [...pages, ...recs].map((h) => ({ h, m: match(h.hay, s) })).filter((x) => x.m).sort((a, b) => b.m - a.m).slice(0, 30).map((x) => x.h);
  }, [q, pages, recs]);
  useEffect(() => setAt(0), [q]);
  useEffect(() => { list.current?.querySelector(".is-active")?.scrollIntoView({ block: "nearest" }); }, [at]);
  const act = (f: () => void) => { setOpen(false); f(); };
  return (
    <>
      <button onClick={() => setOpen(true)} className="flex h-[34px] w-full items-center gap-2 rounded-[6px] bg-rail-hover px-2.5 text-[13px] text-rail-muted transition-colors hover:text-rail-fg max-lg:h-10 max-lg:w-10 max-lg:justify-center max-lg:bg-transparent max-lg:text-rail-fg" aria-label={tx("Search", "بحث")}>
        <Ic n="search" size={16} /><span className="flex-1 text-start max-lg:hidden">{tx("Search", "بحث")}</span><kbd className="rounded-[4px] border border-rail-line px-1.5 font-sans text-[13px] leading-[17px] max-lg:hidden" dir="ltr">Ctrl K</kbd>
      </button>
      {open && createPortal(
        <div className="fixed inset-0 z-[90] flex items-start justify-center p-3 pt-[12vh]" role="dialog" aria-modal="true" aria-label={tx("Search", "بحث")}>
          <div className="scrim absolute inset-0" onClick={() => setOpen(false)} aria-hidden />
          <div className="sheet relative w-full max-w-[600px] overflow-hidden rounded-[10px]">
            <div className="flex items-center gap-3 border-b border-line px-4"><Ic n="search" size={18} className="text-muted" />
              <input ref={input} value={q} onChange={(e) => setQ(e.target.value)} className="h-[52px] w-full bg-transparent text-[15px] text-fg !outline-none" placeholder={tx("A driver, a bus number, a line or a client", "سائق أو رقم حافلة أو خط أو عميل")}
                onKeyDown={(e) => { if (e.key === "Escape") setOpen(false); else if (e.key === "ArrowDown") { e.preventDefault(); setAt((a) => Math.min(hits.length - 1, a + 1)); } else if (e.key === "ArrowUp") { e.preventDefault(); setAt((a) => Math.max(0, a - 1)); } else if (e.key === "Enter" && hits[at]) { e.preventDefault(); act(hits[at].go); } }} />
            </div>
            <div ref={list} className="max-h-[50vh] overflow-y-auto py-2">
              {hits.map((h, i) => (
                <div key={h.key} onMouseMove={() => setAt(i)} className={cx("pop-item !px-4 !py-0", i === at && "is-active")}>
                  <button className="flex min-w-0 flex-1 items-center gap-2.5 py-2 text-start" onClick={() => act(h.go)}><Ic n={h.icon} size={17} className="text-muted" /><span className="min-w-0 truncate text-fg">{h.label}</span>{h.note && <span className="min-w-0 truncate text-[13px] text-muted">{h.note}</span>}</button>
                  {i === at && (h.d || h.b || h.l) && <span className="flex shrink-0 gap-3 text-[13px]">
                    <button className="link" onClick={() => act(() => router.push(`/transport/plan?q=${encodeURIComponent(h.d?.name ?? h.b?.no ?? h.l!.name)}`))}>{tx("In tomorrow's plan", "في خطة الغد")}</button>
                    {h.d && telHref(h.d.phone) && <a className="link" href={telHref(h.d.phone)!}>{tx("Call", "اتصال")}</a>}
                    {h.l && <button className="link" onClick={() => act(() => router.push(`/transport/trips?line=${h.l!.id}`))}>{tx("Trips", "الرحلات")}</button>}
                  </span>}
                </div>
              ))}
              {!hits.length && <p className="px-4 py-5 text-muted">{tx("Nothing matches. Try part of a name or a bus number.", "لا نتائج. جرّب جزءًا من الاسم أو رقم الحافلة.")}</p>}
            </div>
          </div>
        </div>, document.body)}
      {who && createPortal(<PersonDrawer kind={who[0]} id={who[1]} onClose={() => setWho(null)} />, document.body)}
    </>
  );
}
