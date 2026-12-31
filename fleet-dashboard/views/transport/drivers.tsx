"use client";

// Who drives, how to reach them, what they drive and whether they are here
// today. Everything else about a driver is one tap away, in their panel.

import { useSearchParams } from "next/navigation";
import { useEffect, useMemo, useState } from "react";
import { Avatar, Bus as Plate, Dialog, Dot, Empty, Ic, Menu, PageHeader, SearchBox, cx, num, plural, telHref, type Tone } from "@/components/ui";
import { useT } from "@/lib/i18n";
import { useToast } from "@/lib/toast";
import { act, fold, match, phoneShow, today, shortName, type Driver, type Line } from "@/lib/transport";
import { Filters, Pick } from "@/components/transport/filters";
import { ImportDialog } from "@/components/transport/import";
import { CodeDialog, DriverForm, LeaveDialog, PersonDrawer, expiry, stateOf } from "@/components/transport/person";
import { noHours } from "@/components/transport/dispatch";
import { Score, type Board } from "@/components/transport/rating";
import { useGet, useTransport } from "@/components/transport/store";
import { driversN, hoursText } from "@/components/transport/words";

type F = "all" | "off" | "nohours" | "noline" | "expiring" | "nocode" | "suspended" | "removed";
export default function DriversPage() {
  const { tx, lang } = useT();
  const { refs, me, reload } = useTransport();
  const toast = useToast();
  const params = useSearchParams();
  const { data: board } = useGet<Board>("/ratings");
  const [q, setQ] = useState(params.get("q") ?? "");
  const [f, setF] = useState<F>("all");
  const [emp, setEmp] = useState("");
  const [sort, setSort] = useState<"name" | "score">("name");
  const [sel, setSel] = useState<Set<string>>(new Set());
  const [open, setOpen] = useState<string | null>(params.get("driver"));
  const [pop, setPop] = useState<null | "new" | "many" | "import" | "leave" | "codes">(params.get("new") ? "new" : null);
  const [n, setN] = useState(120);
  useEffect(() => { const d = params.get("driver"); if (d) setOpen(d); }, [params]);
  const day = today();
  const lines = useMemo(() => { const m = new Map<string, Line[]>(); for (const l of refs.lines) if (l.default_driver_id) m.set(l.default_driver_id, [...(m.get(l.default_driver_id) ?? []), l]); return m; }, [refs]);
  const rate = useMemo(() => new Map((board?.drivers ?? []).map((d) => [d.driver_id, d])), [board]);
  const has = (d: Driver, k: F): boolean => {
    if (k === "removed") return d.status === "removed";
    if (d.status === "removed") return false;
    switch (k) { case "off": return refs.driverOff(d.id, day)?.why === "leave"; case "suspended": return d.status === "suspended"; case "nohours": return refs.sites.length > 0 && noHours(refs, d.id); case "noline": return d.status === "active" && !lines.has(d.id); case "expiring": return !!d.licence_expiry && Date.parse(d.licence_expiry) - Date.parse(day) <= 30 * 86400000; case "nocode": return d.status === "active" && !d.has_code; default: return true; }
  };
  const base = useMemo(() => { const s = fold(q); return refs.raw.drivers.filter((d) => (!emp || d.employment === emp) && (!s || match(fold(`${d.name} ${d.phone_norm ?? ""} ${phoneShow(d.phone).replace(/ /g, "")} ${refs.bus.get(d.usual_vehicle_id ?? "")?.no ?? ""} ${(lines.get(d.id) ?? []).map((l) => l.name).join(" ")} ${d.contractor ?? ""}`), s) > 0)); }, [refs, q, emp, lines]);
  const list = useMemo(() => base.filter((d) => has(d, f)).sort((a, b) => (sort === "score" ? (rate.get(b.id)?.score ?? -1) - (rate.get(a.id)?.score ?? -1) : a.name.localeCompare(b.name, "ar"))), [base, f, sort, rate]); // eslint-disable-line react-hooks/exhaustive-deps
  const tabs: [F, string][] = [["all", tx("All", "الكل")], ["off", tx("On leave today", "في إجازة اليوم")], ["nohours", tx("No working hours", "بلا ساعات عمل")], ["noline", tx("No line of their own", "بلا خط ثابت")], ["expiring", tx("Licence ending", "رخصة تنتهي قريبًا")], ["nocode", tx("No app code", "بلا رمز دخول")], ["suspended", tx("Suspended", "موقوفون")], ["removed", tx("Removed", "تمت إزالتهم")]];
  const ids = [...sel], ending = base.filter((d) => has(d, "expiring")).length;
  const suspend = async () => { let bad = 0; for (const i of ids) { try { await act(`/drivers/${i}/status`, { status: "suspended" }); } catch { bad++; } } await reload(); setSel(new Set()); if (bad) toast.error(tx(`${bad} could not be suspended`, `تعذر إيقاف ${num(bad, lang)}`)); else toast.success(tx("Suspended", "تم الإيقاف")); };
  return (
    <>
      <PageHeader title={tx("Drivers and buses", "السائقون والحافلات")} meta={refs.drivers.length ? driversN(refs.drivers.length, lang) : undefined}
        actions={me.can_edit && <><Menu label={tx("More", "المزيد")} width={230} button={<><span>{tx("More", "المزيد")}</span><Ic n="chevron" size={14} /></>} items={[{ label: tx("Add several at once", "إضافة عدة سائقين"), icon: "people", onClick: () => setPop(refs.sites.length ? "import" : "many") }, !refs.sites.length && { label: tx("Add from Excel", "إضافة من Excel"), icon: "upload", onClick: () => setPop("import") }]} />{refs.raw.drivers.length > 0 && <button className="btn btn-primary" onClick={() => setPop("new")}><Ic n="plus" size={16} />{tx("New driver", "سائق جديد")}</button>}</>} />
      {!refs.raw.drivers.length ? <Empty className="tr-none" title={tx("No drivers yet", "لا يوجد سائقون بعد")} action={me.can_edit && <button className="btn btn-primary" onClick={() => setPop("new")}>{tx("Add a driver", "أضف سائقًا")}</button>}>{tx("A name and a mobile number are enough to start.", "يكفي الاسم ورقم الموبايل للبداية.")}</Empty> : <>
        <div className="tr-bar">
          <SearchBox value={q} onChange={setQ} placeholder={tx("Name, mobile, bus or line", "اسم أو موبايل أو حافلة أو خط")} className="w-full sm:w-[300px]" />
          <Filters n={Number(f !== "all") + Number(!!emp) + Number(sort !== "name")} onClear={() => { setF("all"); setEmp(""); setSort("name"); }}>
            <Pick label={tx("Show", "اعرض")} value={f === "all" ? "" : f} onChange={(v) => setF((v || "all") as F)} all={tx("Every driver", "كل السائقين")} options={tabs.filter(([k]) => k !== "all" && (k === f || base.some((d) => has(d, k)))).map(([k, l]) => ({ id: k, label: `${l} (${num(base.filter((x) => has(x, k)).length, lang)})` }))} />
            <Pick label={tx("Works for", "جهة العمل")} value={emp} onChange={setEmp} all={tx("Company and subcontractors", "الشركة والمتعاقدون")} options={[{ id: "employee", label: tx("Company drivers", "سائقو الشركة") }, { id: "subcontractor", label: tx("Subcontractors", "المتعاقدون") }]} />
            <Pick label={tx("Order", "الترتيب")} value={sort === "name" ? "" : sort} onChange={(v) => setSort((v || "name") as "name" | "score")} all={tx("By name", "حسب الاسم")} options={[{ id: "score", label: tx("Best rating first", "الأعلى تقييمًا أولًا") }]} />
          </Filters>
          {f === "all" && ending > 0 && <button className="link ms-auto text-[13.5px] !text-warn" onClick={() => setF("expiring")}>{tx(`${ending} ${ending === 1 ? "licence" : "licences"} to renew`, `${plural(ending, lang, ["", ""], ["رخصة واحدة تحتاج", "رخصتان تحتاجان", "رخص تحتاج", "رخصة تحتاج"])} إلى تجديد`)}</button>}
        </div>
        <div className="tbl-wrap"><table className="tbl">
          <thead><tr>{me.can_edit && <th className="w-[34px]"><input type="checkbox" aria-label={tx("All", "الكل")} checked={!!list.length && list.every((d) => sel.has(d.id))} onChange={(e) => setSel(e.target.checked ? new Set(list.map((d) => d.id)) : new Set())} /></th>}<th>{tx("Driver", "السائق")}</th><th>{tx("Mobile", "الموبايل")}</th><th>{tx("Bus", "الحافلة")}</th><th>{tx("Today", "اليوم")}</th><th>{tx("Home area", "السكن")}</th><th className="num">{tx("Rating", "التقييم")}</th><th /></tr></thead>
          <tbody>{list.slice(0, n).map((d) => {
            const st = stateOf("driver", d, refs, tx, lang), ls = lines.get(d.id) ?? [], e = expiry(d.licence_expiry, tx, lang);
            return (
              <tr key={d.id} className="cursor-pointer" onClick={() => setOpen(d.id)}>
                {me.can_edit && <td onClick={(ev) => ev.stopPropagation()}><input type="checkbox" aria-label={d.name} checked={sel.has(d.id)} onChange={(ev) => setSel((s) => { const x = new Set(s); if (ev.target.checked) x.add(d.id); else x.delete(d.id); return x; })} /></td>}
                <td className="min-w-[210px]"><span className="flex items-center gap-2.5"><Avatar name={d.name} size={28} /><span className="min-w-0"><bdi className="block truncate font-medium text-fg">{d.name}</bdi>{refs.sites.length > 0 && (noHours(refs, d.id) ? <span className="block truncate text-[13px] text-warn">{tx("No working hours", "بلا ساعات عمل")}</span> : hoursText(d, tx, lang) && <span className="block truncate text-[13px] text-muted">{hoursText(d, tx, lang)}</span>)}</span></span></td>
                <td onClick={(ev) => ev.stopPropagation()}><Inline can={me.can_edit && d.status !== "removed"} value={phoneShow(d.phone)} ltr calm={refs.sites.length > 0} empty={tx("Missing", "غير مسجل")} onSave={async (v) => { await act(`/drivers/${d.id}`, { phone: v }, "PATCH"); await reload(); }} /></td>
                <td onClick={(ev) => ev.stopPropagation()}>{me.can_edit && d.status !== "removed" ? <select className="tr-pick" aria-label={tx("Usual bus", "الحافلة المعتادة")} value={d.usual_vehicle_id ?? ""} onChange={async (ev) => { try { await act(`/drivers/${d.id}`, { usual_vehicle_id: ev.target.value || null }, "PATCH"); await reload(); toast.success(tx("Saved", "تم الحفظ")); } catch (x) { toast.error((x as Error).message); } }}><option value="">{refs.bus.get(ls[0]?.default_vehicle_id ?? "")?.no ?? "–"}</option>{refs.buses.map((b) => <option key={b.id} value={b.id}>{b.no}</option>)}</select> : <Plate n={refs.bus.get(d.usual_vehicle_id ?? ls[0]?.default_vehicle_id ?? "")?.no} />}{refs.driversOf(d.usual_vehicle_id).length > 1 && <span className="block text-[13px] text-muted">{tx("shared with", "مشتركة مع")} {refs.driversOf(d.usual_vehicle_id).filter((x) => x.id !== d.id).map((x) => shortName(x.name)).join(" + ")}</span>}</td>
                <td className="whitespace-nowrap"><Now st={st} />{e && e.tone !== "none" && <span className={cx("block text-[13px]", e.tone === "bad" ? "text-bad" : "text-warn")}>{e.tone === "bad" ? tx("Licence expired", "انتهت رخصته") : tx(`Licence ends ${e.text}`, `تنتهي رخصته ${e.text}`)}</span>}</td>
                <td className="max-w-[190px] truncate">{d.home_name || <span className="text-faint">–</span>}</td>
                <td className="num">{board ? <Score x={rate.get(d.id)} /> : null}</td>
                <td className="!pe-0 text-end" onClick={(ev) => ev.stopPropagation()}><span className="row-act inline-flex">{telHref(d.phone) && <a className="btn btn-icon btn-sm" href={telHref(d.phone)!} aria-label={tx("Call", "اتصال")}><Ic n="phone" size={15} /></a>}</span></td>
              </tr>
            );
          })}</tbody>
        </table></div>
        {!list.length && <p className="py-8 text-muted">{tx("No driver matches.", "لا يوجد سائق مطابق.")}</p>}
        {list.length > n && <button className="btn btn-line mt-4" onClick={() => setN(n + 200)}>{tx(`Show ${list.length - n} more`, `اعرض ${num(list.length - n, lang)} غيرهم`)}</button>}
      </>}
      {sel.size > 0 && <div className="tr-bulk"><span className="font-medium tnum">{driversN(sel.size, lang)}</span><button className="btn btn-line btn-sm" onClick={() => setPop("leave")}>{tx("Leave", "إجازة")}</button><button className="btn btn-line btn-sm" onClick={() => setPop("codes")}>{tx("App codes", "أكواد الدخول")}</button><button className="btn btn-line btn-sm" onClick={() => void suspend()}>{tx("Suspend", "إيقاف")}</button><button className="btn btn-icon btn-sm" onClick={() => setSel(new Set())} aria-label={tx("Clear", "إلغاء التحديد")}><Ic n="close" size={16} /></button></div>}
      {open && <PersonDrawer kind="driver" id={open} onClose={() => setOpen(null)} />}
      {pop === "new" && <DriverForm onClose={() => setPop(null)} />}
      {pop === "many" && <Many onClose={() => setPop(null)} />}
      {pop === "import" && <ImportDialog kind="drivers" onClose={() => setPop(null)} />}
      {pop === "leave" && <LeaveDialog kind="driver" ids={ids} onClose={() => setPop(null)} onDone={() => { setPop(null); setSel(new Set()); }} />}
      {pop === "codes" && <CodeDialog ids={ids} onClose={() => { setPop(null); setSel(new Set()); void reload(); }} />}
    </>
  );
}

/** Here today: plain words. Away or stopped: a mark, because the plan has to change. */
export function Now({ st }: { st: { tone: Tone; text: string } }) {
  if (st.tone === "good") return <span className="text-body">{st.text}</span>;
  return <span className="flex items-center gap-2"><Dot tone={st.tone} /><span className={st.tone === "warn" ? "text-warn" : "text-bad"}>{st.text}</span></span>;
}

/** A value that turns into a field when tapped; Enter saves, Esc puts it back. */
export function Inline({ value, onSave, can, ltr, empty, calm }: { value: string; onSave: (v: string) => Promise<void>; can: boolean; ltr?: boolean; empty: string; calm?: boolean }) {
  const [on, setOn] = useState(false);
  const [v, setV] = useState(value);
  const toast = useToast();
  const { tx } = useT();
  const done = async () => { setOn(false); if (v.trim() === value.trim()) return; try { await onSave(v.trim()); toast.success(tx("Saved", "تم الحفظ")); } catch (e) { toast.error((e as Error).message); setV(value); } };
  if (!on) return <button className={cx("tr-cell -mx-1.5 whitespace-nowrap px-1.5 tnum", !value && (calm ? "text-muted" : "text-warn"))} disabled={!can} onClick={() => { setV(value); setOn(true); }}><bdi dir={ltr ? "ltr" : undefined}>{value || empty}</bdi></button>;
  return <input autoFocus className="field field-sm tnum !w-[136px]" dir={ltr ? "ltr" : undefined} value={v} onChange={(e) => setV(e.target.value)} onBlur={() => void done()} onKeyDown={(e) => { if (e.key === "Enter") (e.target as HTMLInputElement).blur(); if (e.key === "Escape") { setV(value); setOn(false); } }} />;
}

/** Many drivers: type, or paste two columns straight from a sheet. */
function Many({ onClose }: { onClose: () => void }) {
  const { tx, lang } = useT();
  const { reload } = useTransport();
  const [rows, setRows] = useState<{ name: string; phone: string; err?: string; ok?: boolean }[]>(() => Array.from({ length: 6 }, () => ({ name: "", phone: "" })));
  const [codes, setCodes] = useState<string[] | null>(null);
  const [busy, setBusy] = useState(false);
  const set = (i: number, k: "name" | "phone", v: string) => setRows((r) => { const x = r.map((y, j) => (j === i ? { ...y, [k]: v, err: undefined } : y)); if (i >= x.length - 1 && v) x.push({ name: "", phone: "" }); return x; });
  const paste = (i: number, e: React.ClipboardEvent) => {
    const t = e.clipboardData.getData("text");
    if (!/[\n\t]/.test(t)) return;
    e.preventDefault();
    const got = t.split(/\r?\n/).filter((l) => l.trim()).map((l) => { const c = l.split(/\t|،|,|;/).map((x) => x.trim()).filter(Boolean), p = c.find((x) => /[\d٠-٩]{8,}/.test(x.replace(/[\s+-]/g, ""))) ?? "", m = /^(.*?)([+\d٠-٩][\d٠-٩\s-]{8,})$/.exec(l.trim()); return c.length > 1 ? { name: c.find((x) => x !== p) ?? "", phone: p } : m ? { name: m[1].trim(), phone: m[2].trim() } : { name: l.trim(), phone: "" }; });
    setRows((r) => [...r.slice(0, i), ...got, ...r.slice(i + got.length).filter((x) => x.name || x.phone), { name: "", phone: "" }]);
  };
  const full = rows.filter((r) => !r.ok && (r.name.trim() || r.phone.trim()));
  const save = async () => {
    setBusy(true);
    try {
      const got = (await act("/drivers", { items: full.map((r) => ({ name: r.name, phone: r.phone })) })).results as { ok: boolean; id?: string; error?: { ar: string; en: string } | string }[];
      await reload();
      const made = got.filter((g) => g.ok && g.id).map((g) => g.id!);
      if (got.every((g) => g.ok)) { setCodes(made); return; }
      let j = 0;
      setRows((r) => r.map((x) => { if (x.ok || !(x.name.trim() || x.phone.trim())) return x; const g = got[j++]; return g.ok ? { ...x, ok: true } : { ...x, err: typeof g.error === "object" && g.error ? g.error[lang === "ar" ? "ar" : "en"] : String(g.error) }; }));
    } catch (e) { setRows((r) => r.map((x, i) => (i === 0 ? { ...x, err: (e as Error).message } : x))); }
    setBusy(false);
  };
  if (codes) return codes.length ? <CodeDialog ids={codes} onClose={onClose} /> : null;
  return (
    <Dialog open onClose={onClose} title={tx("Add several drivers", "إضافة عدة سائقين")} footer={<div className="flex justify-end gap-2"><button className="btn btn-quiet" onClick={onClose}>{rows.some((r) => r.ok) ? tx("Close", "إغلاق") : tx("Cancel", "إلغاء")}</button><button className="btn btn-primary" disabled={!full.length || busy} onClick={() => void save()}>{tx(`Add ${full.length || ""}`, `إضافة ${full.length ? num(full.length, lang) : ""}`)}</button></div>}>
      <p className="mb-3 text-[13.5px] text-muted">{tx("Type them, or copy the name and mobile columns from any sheet and paste in the first box.", "اكتبهم، أو انسخ عمودي الاسم والموبايل من أي جدول والصقهما في أول خانة.")}</p>
      <ul className="space-y-2">{rows.map((r, i) => <li key={i}><span className="grid grid-cols-[minmax(0,1fr)_150px_20px] items-center gap-2"><input className="field field-sm" value={r.name} disabled={r.ok} placeholder={tx("Name", "الاسم")} aria-label={tx("Name", "الاسم")} onPaste={(e) => paste(i, e)} onChange={(e) => set(i, "name", e.target.value)} /><input className="field field-sm tnum" dir="ltr" inputMode="tel" value={r.phone} disabled={r.ok} placeholder="010" aria-label={tx("Mobile", "الموبايل")} onChange={(e) => set(i, "phone", e.target.value)} />{r.ok && <Ic n="check" size={16} className="text-accent" />}</span>{r.err && <span className="mt-0.5 block text-[13px] text-bad">{r.err}</span>}</li>)}</ul>
    </Dialog>
  );
}
