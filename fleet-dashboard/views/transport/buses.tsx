"use client";

import { useSearchParams } from "next/navigation";
import { useEffect, useMemo, useState } from "react";
import { Bus as Plate, Dot, Empty, FilterSelect, Ic, PageHeader, SearchBox, cx, num } from "@/components/ui";
import { useT } from "@/lib/i18n";
import { useToast } from "@/lib/toast";
import { act, fold, match, today, type Bus, type Line } from "@/lib/transport";
import { ImportDialog } from "@/components/transport/import";
import { BusForm, LeaveDialog, PersonDrawer, expiry, stateOf } from "@/components/transport/person";
import { useTransport } from "@/components/transport/store";
import { busesN } from "@/components/transport/words";

type F = "all" | "shop" | "noline" | "expiring" | "nodriver" | "removed";
export default function BusesPage() {
  const { tx, lang } = useT();
  const { refs, me, reload } = useTransport();
  const toast = useToast();
  const params = useSearchParams();
  const [q, setQ] = useState("");
  const [f, setF] = useState<F>("all");
  const [size, setSize] = useState("");
  const [sel, setSel] = useState<Set<string>>(new Set());
  const [open, setOpen] = useState<string | null>(params.get("bus"));
  const [pop, setPop] = useState<null | "new" | "import" | "leave">(null);
  const [n, setN] = useState(150);
  useEffect(() => { const b = params.get("bus"); if (b) setOpen(b); }, [params]);
  const day = today();
  const lines = useMemo(() => { const m = new Map<string, Line[]>(); for (const l of refs.lines) if (l.default_vehicle_id) m.set(l.default_vehicle_id, [...(m.get(l.default_vehicle_id) ?? []), l]); return m; }, [refs]);
  const own = useMemo(() => new Map(refs.drivers.filter((d) => d.usual_vehicle_id).map((d) => [d.usual_vehicle_id!, d])), [refs]);
  const sizes = useMemo(() => [...new Set(refs.buses.map((b) => b.seats).filter((x): x is number => !!x))].sort((a, b) => a - b), [refs]);
  const has = (b: Bus, k: F): boolean => {
    if (k === "removed") return b.status === "removed";
    if (b.status === "removed") return false;
    switch (k) { case "shop": return !!refs.busOff(b.id, day); case "noline": return !refs.busOff(b.id, day) && !lines.has(b.id); case "nodriver": return !own.has(b.id) && !lines.get(b.id)?.some((l) => l.default_driver_id); case "expiring": return !!b.licence_expiry && Date.parse(b.licence_expiry) - Date.parse(day) <= 30 * 86400000; default: return true; }
  };
  const base = useMemo(() => { const s = fold(q); return refs.raw.vehicles.filter((b) => (!size || String(b.seats) === size) && (!s || match(fold(`${b.no} ${b.plate ?? ""} ${b.model ?? ""} ${own.get(b.id)?.name ?? ""} ${(lines.get(b.id) ?? []).map((l) => l.name).join(" ")}`), s) > 0)); }, [refs, q, size, own, lines]);
  const list = useMemo(() => base.filter((b) => has(b, f)).sort((a, b) => a.no.localeCompare(b.no, "en", { numeric: true })), [base, f]); // eslint-disable-line react-hooks/exhaustive-deps
  const tabs: [F, string][] = [["all", tx("All", "الكل")], ["shop", tx("Not in service", "خارج الخدمة")], ["noline", tx("Spare", "احتياطية")], ["nodriver", tx("No usual driver", "بلا سائق معتاد")], ["expiring", tx("Licence ending", "رخصة تنتهي قريبًا")], ["removed", tx("Removed", "تمت إزالتها")]];
  return (
    <>
      <PageHeader title={tx("Drivers and buses", "السائقون والحافلات")} meta={busesN(refs.buses.length, lang)} actions={me.can_edit && <><button className="btn btn-line" onClick={() => setPop("import")}><Ic n="upload" size={15} />{tx("From Excel", "من Excel")}</button><button className="btn btn-primary" onClick={() => setPop("new")}><Ic n="plus" size={16} />{tx("New bus", "حافلة جديدة")}</button></>} />
      {!refs.raw.vehicles.length ? <Empty title={tx("No buses yet", "لا توجد حافلات بعد")} action={me.can_edit && <button className="btn btn-primary" onClick={() => setPop("new")}>{tx("Add a bus", "أضف حافلة")}</button>}>{tx("A number and the seats are enough to start.", "يكفي الرقم وعدد المقاعد للبداية.")}</Empty> : <>
        <div className="mb-3 flex flex-wrap items-center gap-2"><div className="seg max-w-full overflow-x-auto" role="group" aria-label={tx("Filter", "تصفية")}>{tabs.filter(([k]) => k === "all" || base.some((b) => has(b, k))).map(([k, l]) => <button key={k} aria-pressed={f === k} onClick={() => setF(k)}>{l}<span className="tnum text-faint">{num(base.filter((x) => has(x, k)).length, lang)}</span></button>)}</div><SearchBox value={q} onChange={setQ} placeholder={tx("Number, plate, driver or line", "رقم أو لوحة أو سائق أو خط")} className="w-full sm:w-[290px]" /><FilterSelect value={size} onChange={(v) => setSize(v ?? "")} all={tx("Any size", "كل الأحجام")} options={sizes.map((s) => ({ id: String(s), label: tx(`${s} seats`, `${num(s, lang)} مقعدًا`) }))} /></div>
        <div className="tbl-wrap"><table className="tbl">
          <thead><tr>{me.can_edit && <th className="w-[34px]"><input type="checkbox" aria-label={tx("All", "الكل")} checked={!!list.length && list.every((b) => sel.has(b.id))} onChange={(e) => setSel(e.target.checked ? new Set(list.map((b) => b.id)) : new Set())} /></th>}<th>{tx("Bus", "الحافلة")}</th><th>{tx("Plate", "اللوحة")}</th><th className="num">{tx("Seats", "المقاعد")}</th><th>{tx("Today", "اليوم")}</th><th>{tx("Usual line", "الخط المعتاد")}</th><th>{tx("Usual driver", "السائق المعتاد")}</th><th>{tx("Licence", "الرخصة")}</th></tr></thead>
          <tbody>{list.slice(0, n).map((b) => {
            const st = stateOf("vehicle", b, refs, tx, lang), ls = lines.get(b.id) ?? [], e = expiry(b.licence_expiry, tx, lang), d = own.get(b.id);
            return (
              <tr key={b.id} className="cursor-pointer" onClick={() => setOpen(b.id)}>
                {me.can_edit && <td onClick={(ev) => ev.stopPropagation()}><input type="checkbox" aria-label={b.no} checked={sel.has(b.id)} onChange={(ev) => setSel((s) => { const x = new Set(s); if (ev.target.checked) x.add(b.id); else x.delete(b.id); return x; })} /></td>}
                <td className="whitespace-nowrap"><span className="flex items-center gap-2.5"><Plate n={b.no} /><span className="text-muted">{b.model}</span></span>{b.ownership === "subcontractor" && <span className="block text-[12.5px] text-muted">{b.contractor || tx("Subcontractor", "متعاقد")}</span>}</td>
                <td className="whitespace-nowrap"><bdi>{b.plate || <span className="text-faint">–</span>}</bdi></td>
                <td className="num tnum">{b.seats ? num(b.seats, lang) : <span className="text-warn">–</span>}</td>
                <td className="whitespace-nowrap"><span className="flex items-center gap-2"><Dot tone={st.tone} /><span className={st.tone === "good" ? "" : st.tone === "warn" ? "text-warn" : "text-bad"}>{st.text}</span></span></td>
                <td className="min-w-[180px]">{ls.length ? <><span className="block truncate">{ls[0].name}</span>{ls.length > 1 && <span className="block text-[12.5px] text-muted">{tx(`and ${ls.length - 1} more`, `و${num(ls.length - 1, lang)} غيره`)}</span>}</> : <span className="text-faint">{tx("Spare", "احتياطية")}</span>}</td>
                <td className="min-w-[150px]" onClick={(ev) => ev.stopPropagation()}>{me.can_edit && b.status !== "removed" ? <select className="tr-pick !max-w-[190px]" aria-label={tx("Usual driver", "السائق المعتاد")} value={d?.id ?? ""} onChange={async (ev) => { const to = ev.target.value; try { if (d) await act(`/drivers/${d.id}`, { usual_vehicle_id: null }, "PATCH"); if (to) await act(`/drivers/${to}`, { usual_vehicle_id: b.id }, "PATCH"); await reload(); toast.success(tx("Saved", "تم الحفظ")); } catch (x) { toast.error((x as Error).message); } }}><option value="">{refs.driver.get(lines.get(b.id)?.find((l) => l.default_driver_id)?.default_driver_id ?? "")?.name ?? "–"}</option>{refs.drivers.map((x) => <option key={x.id} value={x.id}>{x.name}</option>)}</select> : <bdi>{d?.name ?? refs.driver.get(lines.get(b.id)?.find((l) => l.default_driver_id)?.default_driver_id ?? "")?.name ?? "–"}</bdi>}</td>
                <td className="whitespace-nowrap">{e ? <span className={cx(e.tone === "bad" ? "text-bad" : e.tone === "warn" ? "text-warn" : "")}>{e.text}</span> : <span className="text-faint">–</span>}</td>
              </tr>
            );
          })}</tbody>
        </table></div>
        {!list.length && <p className="py-8 text-muted">{tx("No bus matches.", "لا توجد حافلة مطابقة.")}</p>}
        {list.length > n && <button className="btn btn-line mt-4" onClick={() => setN(n + 200)}>{tx(`Show ${list.length - n} more`, `اعرض ${num(list.length - n, lang)} غيرها`)}</button>}
      </>}
      {sel.size > 0 && <div className="tr-bulk"><span className="font-medium tnum">{busesN(sel.size, lang)}</span><button className="btn btn-line btn-sm" onClick={() => setPop("leave")}>{tx("Maintenance", "صيانة")}</button><button className="btn btn-icon btn-sm" onClick={() => setSel(new Set())} aria-label={tx("Clear", "إلغاء التحديد")}><Ic n="close" size={16} /></button></div>}
      {open && <PersonDrawer kind="vehicle" id={open} onClose={() => setOpen(null)} />}
      {pop === "new" && <BusForm onClose={() => setPop(null)} />}
      {pop === "import" && <ImportDialog kind="buses" onClose={() => setPop(null)} />}
      {pop === "leave" && <LeaveDialog kind="vehicle" ids={[...sel]} onClose={() => setPop(null)} onDone={() => { setPop(null); setSel(new Set()); }} />}
    </>
  );
}

