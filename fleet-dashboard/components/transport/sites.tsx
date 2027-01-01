"use client";

// Work sites and their zones: what each is called in a sheet, where it is, and
// which zones share a vehicle. Everything here is used to read the next sheet.

import dynamic from "next/dynamic";
import { useMemo, useState, type ReactElement } from "react";
import { Confirm, Dialog, Empty, Field, Ic, Section, SettingRow, cx, num } from "@/components/ui";
import { useT } from "@/lib/i18n";
import { useToast } from "@/lib/toast";
import { act, type Settings, type SheetRules, type Site, type Zone } from "@/lib/transport";
import type { Fit, MapStop } from "./map";
import { PlaceSearch } from "./places";
import { useTransport } from "./store";
import { fleet } from "./words";

const FleetMap = dynamic(() => import("./map"), { ssr: false });
const sep = (l: string) => (l === "ar" ? "، " : ", ");
const words = (s: string) => [...new Set(s.split(/[\n,،;]+/).map((x) => x.trim()).filter(Boolean))];

/* -------------------------------------------------------- a place on the map --- */
export type Spot = { lat: number; lng: number } | null;
export function PlaceField({ at, onAt, name, others = [], label, near }: { at: Spot; onAt: (p: Spot, address?: string, short?: string) => void; name: string; others?: MapStop[]; label?: string; near?: Spot }) {
  const { tx } = useT();
  const marks: MapStop[] = [...others, ...(at ? [{ id: "me", lat: at.lat, lng: at.lng, label: name || tx("Here", "هنا"), tone: "main" as const, big: true }] : [])];
  const start = useMemo<Fit | null>(() => { const p = at ? [at] : near ? [near] : others.filter((o) => o.lat && o.lng); return p.length ? { pts: p.map((x) => [x.lng, x.lat]), key: "start", max: 13 } : null; }, []); // eslint-disable-line react-hooks/exhaustive-deps
  const [fit, setFit] = useState(start);
  return (
    <div className="sm:col-span-2">
      <span className="lbl">{label ?? tx("Place on the map", "المكان على الخريطة")}</span>
      <PlaceSearch placeholder={tx("Search, or paste a map link", "ابحث، أو الصق رابط الخريطة")} onPick={(r) => { onAt({ lat: r.center[1], lng: r.center[0] }, r.place, r.name); setFit({ pts: [r.center], key: r.center.join(), max: 14 }); }} />
      <div className="relative mt-2 h-[230px] overflow-hidden rounded-[8px] border border-line"><FleetMap buses={[]} lines={[]} stops={marks} fit={fit} onMapClick={(x, y) => onAt({ lat: y, lng: x })} onStopMove={(id, x, y) => { if (id === "me") onAt({ lat: y, lng: x }); }} /></div>
      <p className="mt-1.5 text-[13px] text-muted">{at ? tx("Tap the map or drag the point to move it.", "انقر على الخريطة أو اسحب النقطة لنقلها.") : tx("Tap the map to place it.", "انقر على الخريطة لتحديد المكان.")}</p>
    </div>
  );
}

/** Other zones, chosen one by one and shown as removable names. */
export function ZonePick({ label, hint, value, options, onChange }: { label: string; hint: string; value: string[]; options: Zone[]; onChange: (v: string[]) => void }) {
  const { tx } = useT();
  const by = new Map(options.map((z) => [z.id, z.name]));
  return (
    <div className="sm:col-span-2">
      <span className="lbl">{label}</span>
      <div className="flex flex-wrap items-center gap-2">
        {value.filter((id) => by.has(id)).map((id) => <button key={id} type="button" className="btn btn-line btn-sm" onClick={() => onChange(value.filter((x) => x !== id))} aria-label={tx(`Remove ${by.get(id)}`, `إزالة ${by.get(id)}`)}>{by.get(id)}<Ic n="close" size={13} className="text-faint" /></button>)}
        <select className="field field-sm !w-[150px]" value="" aria-label={label} onChange={(e) => e.target.value && onChange([...value, e.target.value])}><option value="">{tx("Add a zone", "أضف منطقة")}</option>{options.filter((z) => !value.includes(z.id)).map((z) => <option key={z.id} value={z.id}>{z.name}</option>)}</select>
      </div>
      <p className="mt-1.5 text-[13px] text-muted">{hint}</p>
    </div>
  );
}

function SiteForm({ s, onClose }: { s?: Site; onClose: () => void }) {
  const { tx } = useT();
  const { reload } = useTransport();
  const toast = useToast();
  const [name, setName] = useState(s?.name ?? "");
  const [ws, setWs] = useState((s?.words ?? []).join("، "));
  const [at, setAt] = useState<Spot>(s?.lat != null && s.lng != null ? { lat: s.lat, lng: s.lng } : null);
  const [address, setAddress] = useState(s?.address ?? "");
  const [err, setErr] = useState<string | null>(null);
  const [busy, setBusy] = useState(false);
  const save = async () => {
    setBusy(true); setErr(null);
    try { await act(s ? `/sites/${s.id}` : "/sites", { name: name.trim(), words: words(ws), address: address || null, lat: at?.lat ?? null, lng: at?.lng ?? null }, s ? "PATCH" : "POST"); await reload(); toast.success(tx("Saved", "تم الحفظ")); onClose(); } catch (e) { setErr((e as Error).message); setBusy(false); }
  };
  return (
    <Dialog open onClose={onClose} size="lg" title={s ? s.name : tx("New work site", "موقع عمل جديد")} footer={<div className="flex justify-end gap-2"><button className="btn btn-quiet" onClick={onClose}>{tx("Cancel", "إلغاء")}</button><button className="btn btn-primary" disabled={busy || !name.trim()} onClick={() => void save()}>{tx("Save", "حفظ")}</button></div>}>
      {err && <p className="note note-bad mb-3">{err}</p>}
      <div className="grid gap-4 sm:grid-cols-2">
        <Field label={tx("Name", "الاسم")}><input autoFocus className="field" value={name} maxLength={80} onChange={(e) => setName(e.target.value)} /></Field>
        <Field label={tx("Words in the file name", "كلمات في اسم الملف")} hint={tx("They tell us which site a sheet belongs to.", "بها نعرف أن الشيت يخص هذا الموقع.")}><input className="field" value={ws} onChange={(e) => setWs(e.target.value)} /></Field>
        <PlaceField at={at} name={name} onAt={(p, a) => { setAt(p); if (a) setAddress(a); }} />
      </div>
    </Dialog>
  );
}

function ZoneForm({ z, site, onClose }: { z?: Zone; site: Site; onClose: () => void }) {
  const { tx } = useT();
  const { refs, reload } = useTransport();
  const toast = useToast();
  const [name, setName] = useState(z?.name ?? "");
  const [al, setAl] = useState((z?.aliases ?? []).join("، "));
  const [at, setAt] = useState<Spot>(z?.lat != null && z.lng != null ? { lat: z.lat, lng: z.lng } : null);
  const [moved, setMoved] = useState(false);
  const [always, setAlways] = useState<string[]>(z?.always_with ?? []);
  const [fits, setFits] = useState<string[]>(z?.fits_with ?? []);
  const [held, setHeld] = useState(!!z?.reserved), [who, setWho] = useState(z?.reserved_name ?? "");
  const [err, setErr] = useState<string | null>(null);
  const [busy, setBusy] = useState(false);
  const [ask, setAsk] = useState(false);
  const rest = refs.zonesOf(site.id).filter((x) => x.id !== z?.id);
  const others = useMemo<MapStop[]>(() => (site.lat != null && site.lng != null ? [{ id: "site", lat: site.lat, lng: site.lng, label: site.name, tone: "done", big: true }] : []), [site]);
  const send = async (body: Record<string, unknown>, ok: string) => { setBusy(true); setErr(null); try { await act(z ? `/zones/${z.id}` : "/zones", body, z ? "PATCH" : "POST"); await reload(); toast.success(ok); onClose(); } catch (e) { setErr((e as Error).message); setBusy(false); setAsk(false); } };
  const save = () => send({ ...(z ? {} : { site_id: site.id }), name: name.trim(), aliases: words(al), lat: at?.lat ?? null, lng: at?.lng ?? null, approx: moved ? false : z?.approx ?? !at, always_with: always, fits_with: fits, reserved: held, reserved_name: held ? who.trim() || null : null }, tx("Saved", "تم الحفظ"));
  const seats = refs.raw.settings.sheet?.seats ?? 9;
  return (
    <Dialog open onClose={onClose} size="lg" title={z ? z.name : tx(`New zone, ${site.name}`, `منطقة جديدة، ${site.name}`)} footer={<div className="flex items-center gap-2">{z && <button className="btn btn-quiet !text-bad" onClick={() => setAsk(true)}>{tx("Remove", "إزالة")}</button>}<span className="flex-1" /><button className="btn btn-quiet" onClick={onClose}>{tx("Cancel", "إلغاء")}</button><button className="btn btn-primary" disabled={busy || !name.trim()} onClick={() => void save()}>{tx("Save", "حفظ")}</button></div>}>
      {err && <p className="note note-bad mb-3">{err}</p>}
      <div className="grid gap-4 sm:grid-cols-2">
        <Field label={tx("Name", "الاسم")}><input autoFocus className="field" value={name} maxLength={80} onChange={(e) => setName(e.target.value)} /></Field>
        <Field label={tx("Other spellings", "طرق كتابة أخرى")} hint={tx("As they are met in sheets, with a comma between them.", "كما ترد في الشيتات، وبينها فاصلة.")}><textarea className="field min-h-[40px]" rows={al.length > 60 ? 3 : 1} value={al} onChange={(e) => setAl(e.target.value)} /></Field>
        <PlaceField at={at} name={name} others={others} onAt={(p) => { setAt(p); setMoved(true); }} />
        <ZonePick label={tx("Always in one vehicle with", "تركب دائمًا مع")} hint={tx("Their people leave together, whatever the number.", "ينصرف موظفوها معًا أيًّا كان العدد.")} value={always} options={rest} onChange={(v) => { setAlways(v); setFits(fits.filter((x) => !v.includes(x))); }} />
        <ZonePick label={tx("Shares a vehicle when there is room with", "تركب مع هذه المناطق إذا اتسعت السيارة")} hint={tx(`Joined only when the total is ${seats} or fewer.`, `تُضم فقط إذا كان المجموع ${num(seats, "ar")} أو أقل.`)} value={fits} options={rest} onChange={(v) => { setFits(v); setAlways(always.filter((x) => !v.includes(x))); }} />
        <div className="sm:col-span-2">
          <label className="flex cursor-pointer items-center gap-2.5 text-[14px] text-fg"><input type="checkbox" checked={held} onChange={(e) => setHeld(e.target.checked)} />{tx("Reserved for someone who is not one of the drivers", "محجوزة لشخص ليس من السائقين")}</label>
          <p className="mt-1.5 text-[13px] text-muted">{tx("Its trips are not shared out.", "لا يدخل التوزيع رحلاتها.")}</p>
          {held && <Field className="mt-3 max-w-[280px]" label={tx("Their name", "اسمه")} hint={tx("It is written on these trips in the group list.", "يُكتب على هذه الرحلات في قائمة الجروب.")}><input className="field" value={who} maxLength={60} onChange={(e) => setWho(e.target.value)} /></Field>}
        </div>
      </div>
      <Confirm open={ask} onClose={() => setAsk(false)} busy={busy} title={tx(`Remove ${z?.name}?`, `إزالة ${z?.name}؟`)} action={tx("Remove", "إزالة")} onConfirm={() => void send({ archived: true }, tx("Removed. Past trips keep its name.", "أُزيلت، والرحلات السابقة تحتفظ باسمها."))}>{tx("The next sheet will ask about it if it is met again.", "إذا وردت في شيت قادم فسنسألك عنها.")}</Confirm>
    </Dialog>
  );
}

/* --------------------------------------------------------------- the page --- */
export function SitesTab({ settings, save, Num }: { settings?: Settings; save: (p: Partial<Settings>) => Promise<void>; Num: (p: { value: number; onSave: (n: number) => void; unit: string; min: number; max: number; disabled: boolean; label: string }) => ReactElement }) {
  const { tx, lang } = useT();
  const { refs, me } = useTransport();
  const [pop, setPop] = useState<null | { site: Site | null } | { zone: Zone | null; of: Site }>(null);
  const can = me.can_edit, s = settings?.sheet, off = !me.can_admin;
  const put = (k: keyof SheetRules) => (n: number) => void save({ sheet: { ...s!, [k]: n } });
  const min = tx("minutes", "دقيقة"), ppl = tx("people", "موظفين");
  return (
    <div>
      {!refs.sites.length && <Empty className="tr-none" title={tx("No work sites yet", "لا توجد مواقع عمل بعد")} action={can && <button className="btn btn-primary" onClick={() => setPop({ site: null })}>{tx("Add a site", "أضف موقعًا")}</button>}>{tx("Add a site when a workplace sends you a daily Excel sheet of its people.", "أضف موقعًا إذا كان مقر العمل يرسل لك شيت Excel يوميًا بموظفيه.")}</Empty>}
      {refs.sites.map((site, i) => {
        const zs = refs.zonesOf(site.id);
        return (
          <Section key={site.id} className={cx(i > 0 && "mt-11")} title={site.name} action={can && <span className="flex gap-1"><button className="btn btn-quiet btn-sm" onClick={() => setPop({ site })}>{tx("Edit the site", "تعديل الموقع")}</button><button className="btn btn-line btn-sm" onClick={() => setPop({ zone: null, of: site })}>{tx("Add a zone", "أضف منطقة")}</button></span>}>
            {site.lat == null && <p className="py-2 text-[13.5px] text-warn">{tx("Its place is not set, so trip times cannot be estimated well.", "مكانه غير محدد، فلا يمكن تقدير مدة الرحلات جيدًا.")}</p>}
            {zs.length ? <ul className="border-b border-line">{zs.map((z) => {
              const w = z.always_with.map((x) => refs.zone.get(x)?.name).filter(Boolean), f = z.fits_with.map((x) => refs.zone.get(x)?.name).filter(Boolean);
              const note = [z.aliases.length ? tx(`${z.aliases.length} other ${z.aliases.length === 1 ? "spelling" : "spellings"}`, `تُكتب أيضًا: ${z.aliases.slice(0, 2).join(sep(lang))}${z.aliases.length > 2 ? "…" : ""}`) : "", w.length ? tx(`always with ${w.join(", ")}`, `دائمًا مع ${w.join("، ")}`) : "", f.length ? tx(`with ${f.join(", ")} when there is room`, `مع ${f.join("، ")} إذا اتسعت`) : "", z.reserved ? (z.reserved_name ? tx(`reserved for \u2068${z.reserved_name}\u2069`, `محجوزة لـ\u2068${z.reserved_name}\u2069`) : tx("reserved, no name written", "محجوزة، والاسم غير مكتوب")) : ""].filter(Boolean).join(sep(lang));
              return <li key={z.id}><button type="button" className="flex min-h-[52px] w-full items-center gap-4 border-t border-line py-2 text-start hover:bg-hover" onClick={() => can && setPop({ zone: z, of: site })}><span className="min-w-0 flex-1"><span className="block text-[14.5px] text-fg">{z.name}</span>{note && <span className="block truncate text-[13px] text-muted">{note}</span>}</span><span className="shrink-0 text-[13px] text-muted">{z.lat == null ? <span className="text-warn">{tx("no place", "بلا مكان")}</span> : z.approx ? tx("approximate place", "مكان تقريبي") : ""}</span>{can && <Ic n="next" size={15} flip className="shrink-0 text-faint" />}</button></li>;
            })}</ul> : <p className="py-3 text-muted">{tx("No zones yet.", "لا توجد مناطق بعد.")}</p>}
          </Section>);
      })}
      {refs.sites.length > 0 && can && <button className="btn btn-quiet -ms-2 mt-6" onClick={() => setPop({ site: null })}><Ic n="plus" size={15} />{tx("Another site", "موقع آخر")}</button>}

      {refs.sites.length > 0 && s && <details className="tr-more mt-10"><summary><span className="t-sec">{tx("How people become trips", "كيف يتحول الموظفون إلى رحلات")}</span><Ic n="chevron" size={16} className="chev" /></summary><div className="in">
        {off && <p className="note mb-2">{tx("Only the owner or a manager can change these.", "يغيّرها صاحب الشركة أو المدير فقط.")}</p>}
        <SettingRow title={tx("Most people in one vehicle", "أقصى عدد في السيارة")}><Num label={ppl} value={s.seats} min={1} max={60} unit={ppl} disabled={off} onSave={put("seats")} /></SettingRow>
        <SettingRow title={tx("A bus from", `${fleet(refs).bus} ابتداءً من`)} hint={tx("Fewer than this ride in a private car.", `الأقل من ذلك ${fleet(refs).byCar}.`)}><Num label={ppl} value={s.bus_from} min={1} max={20} unit={ppl} disabled={off} onSave={put("bus_from")} /></SettingRow>
        <SettingRow title={tx("Arrive before the shift by", "الوصول قبل الوردية بـ")}><Num label={min} value={s.before_min} min={0} max={120} unit={min} disabled={off} onSave={put("before_min")} /></SettingRow>
        <SettingRow title={tx("Leave after the shift within", "التحرك بعد الوردية خلال")}><Num label={min} value={s.leave_within_min} min={0} max={120} unit={min} disabled={off} onSave={put("leave_within_min")} /></SettingRow>
        <SettingRow title={tx("Time at each pickup point", "وقت التوقف عند كل نقطة")} hint={tx("Used to estimate how long a trip takes.", "يُستخدم لتقدير مدة الرحلة.")}><Num label={min} value={s.stop_min} min={0} max={30} unit={min} disabled={off} onSave={put("stop_min")} /></SettingRow>
        <SettingRow title={tx("The night ends at", "تنتهي ليلة العمل الساعة")} hint={tx("A departure from this hour on is in the next day's plan.", "الانصراف من هذه الساعة فصاعدًا يدخل في خطة اليوم التالي.")}><Num label={tx("Hour", "الساعة")} value={s.cutoff_min / 60} min={0} max={6} unit={tx("in the morning", "صباحًا")} disabled={off} onSave={(n) => put("cutoff_min")(Math.round(n * 60))} /></SettingRow>
      </div></details>}

      {pop && "site" in pop && <SiteForm s={pop.site ?? undefined} onClose={() => setPop(null)} />}
      {pop && "zone" in pop && <ZoneForm z={pop.zone ?? undefined} site={pop.of} onClose={() => setPop(null)} />}
    </div>
  );
}
