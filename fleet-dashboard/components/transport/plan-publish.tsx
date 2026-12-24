"use client";

// Before publishing: what is different from the usual plan (or, after the first
// publish, from what drivers were told), who will hear it, and the exact words
// they will read. Then one button.

import { useMemo, useState } from "react";
import { Bus as Plate, Chip, Dialog, Ic, Segmented, Sk, cx, num } from "@/components/ui";
import { useT } from "@/lib/i18n";
import { api, clock, dayName, shortName, type DayOut, type Refs, type Row } from "@/lib/transport";
import { useGet, useTransport, type Plan } from "./store";
import { changedRow, unsentRow, type Group } from "./plan-row";
import { DirMark, LineName, after, driversN, linesN, tripsN } from "./words";

export type WaDriver = { channel: { active: boolean; reason: string | null }; link: { phone: string | null; text: string; url: string | null }; api_text: string; log: { channel: string; kind: string; status: string; reason: string | null; created_at: string }[]; trips: number };

type D = { r: Row; was: Partial<Row> };
function diffs(rows: Row[], sent: boolean): D[] {
  return rows.filter((r) => (sent ? unsentRow(r) : changedRow(r))).map((r) => ({ r, was: (sent ? r.pub : r.base) ?? {} }));
}

export function DiffList({ items, refs, sent }: { items: D[]; refs: Refs; sent: boolean }) {
  const { tx, lang } = useT();
  const by = new Map<string, D[]>();
  for (const d of items) by.set(d.r.line_id ?? d.r.id, [...(by.get(d.r.line_id ?? d.r.id) ?? []), d]);
  const name = (id?: string | null) => <bdi>{shortName(refs.driver.get(id ?? "")?.name) || tx("nobody", "بلا سائق")}</bdi>;
  return (
    <ul className="divide-y divide-line">
      {[...by.values()].sort((a, b) => a[0].r.depart_min - b[0].r.depart_min).map((ds) => {
        const { r, was } = ds[0], line = refs.line.get(r.line_id ?? "");
        const same = (k: "driver_id" | "vehicle_id") => ds.every((d) => d.r[k] === r[k] && (d.was[k] ?? null) === (was[k] ?? null));
        const out: React.ReactNode[] = [];
        const fresh = sent ? !r.pub : !r.run_id;
        const gone = ds.filter((d) => d.r.status === "cancelled");
        if (gone.length) out.push(<span className="text-bad">{gone.length === ds.length && ds.length > 1 ? tx("Cancelled", "ملغى") : gone.map((d) => (d.r.direction === "in" ? tx("Morning trip cancelled", "أُلغيت رحلة الذهاب") : tx("Return cancelled", "أُلغيت رحلة العودة"))).join(" ")}</span>);
        else if (fresh) out.push(<span className="flex items-center gap-1.5">{sent ? tx("New", "جديدة") : tx("Extra trip", "رحلة إضافية")}: {name(r.driver_id)} <Plate n={refs.bus.get(r.vehicle_id ?? "")?.no} /></span>);
        else {
          for (const d of same("driver_id") ? [ds[0]] : ds) if ((d.was.driver_id ?? null) !== d.r.driver_id) out.push(<span className="flex flex-wrap items-center gap-1.5">{!same("driver_id") && <DirMark d={d.r.direction} />}<span className="text-muted line-through decoration-faint">{name(d.was.driver_id)}</span><Ic n="next" size={13} flip className="text-faint" /><span className="font-medium text-fg">{name(d.r.driver_id)}</span></span>);
          for (const d of same("vehicle_id") ? [ds[0]] : ds) if ((d.was.vehicle_id ?? null) !== d.r.vehicle_id) out.push(<span className="flex items-center gap-1.5"><Plate n={refs.bus.get(d.was.vehicle_id ?? "")?.no ?? "–"} className="opacity-55" /><Ic n="next" size={13} flip className="text-faint" /><Plate n={refs.bus.get(d.r.vehicle_id ?? "")?.no ?? "–"} /></span>);
          for (const d of ds) if (d.was.depart_min !== undefined && d.was.depart_min !== null && d.was.depart_min !== d.r.depart_min) out.push(<span className="flex items-center gap-1.5 tnum"><DirMark d={d.r.direction} /><span className="text-muted line-through decoration-faint">{clock(d.was.depart_min, lang)}</span><Ic n="next" size={13} flip className="text-faint" />{clock(d.r.depart_min, lang)}</span>);
          if (!out.length) out.push(<span className="text-muted">{tx("The stops changed", "تغيّرت المحطات")}</span>);
        }
        return (
          <li key={r.id} className="grid items-start gap-x-5 gap-y-1 py-2.5 sm:grid-cols-[64px_minmax(0,1fr)_minmax(0,1.1fr)]">
            <span className="text-[13px] tnum text-muted">{clock(r.depart_min, lang)}</span>
            <LineName name={r.name ?? line?.name} client={refs.client.get(r.client_id ?? "")?.name} />
            <span className="space-y-1 text-[13px]">{out.map((x, i) => <span key={i} className="block">{x}</span>)}</span>
          </li>
        );
      })}
    </ul>
  );
}

export function PublishDialog({ plan, groups, open, onClose, onDone, only }: { plan: Plan; groups: Group[]; open: boolean; onClose: () => void; onDone: (d: DayOut) => void; only?: string[] | null }) {
  const { tx, lang } = useT();
  const { refs } = useTransport();
  const [tab, setTab] = useState<"diff" | "words">("diff");
  const [busy, setBusy] = useState(false);
  const [error, setError] = useState<string | null>(null);
  const sent = !!plan.meta?.published_at;
  const pick = useMemo(() => (only ? new Set(only) : null), [only]);
  const rows = useMemo(() => plan.rows.filter((r) => !pick || pick.has(r.id)), [plan.rows, pick]);
  const items = useMemo(() => diffs(rows, sent), [rows, sent]);
  const goes = rows.filter((r) => unsentRow(r));
  const left = groups.filter((g) => g.live.length && (g.empty || g.stop) && (!pick || g.rows.some((r) => pick.has(r.id))));
  const blocked = new Set(left.flatMap((g) => g.live.filter((r) => (plan.issues[r.id] ?? []).some((i) => i.sev !== "warn")).map((r) => r.id)));
  const drivers = new Set(goes.filter((r) => !blocked.has(r.id)).flatMap((r) => [r.status === "planned" ? r.driver_id : null, r.pub?.status === "planned" && r.pub.driver_id !== r.driver_id ? r.pub.driver_id! : r.status === "cancelled" ? r.pub?.driver_id ?? null : null]).filter(Boolean));
  const sample = goes.find((r) => r.status === "planned" && r.driver_id && !blocked.has(r.id))?.driver_id ?? null;
  const words = useGet<WaDriver>(open && sample ? `/plan/${plan.day}/whatsapp/${sample}?kind=${sent ? "change" : "publish"}` : null);
  const cfg = refs.raw.settings.whatsapp;
  const wa = words.data?.channel;
  if (!open) return null;

  const go = async () => {
    setBusy(true);
    setError(null);
    try {
      const d = await api<DayOut>(`/plan/${plan.day}/publish`, { method: "POST", body: { ids: only ?? null } });
      plan.take(d);
      onDone(d);
      onClose();
    } catch (e) {
      setError((e as Error).message);
    } finally {
      setBusy(false);
    }
  };
  const changed = new Set(items.map((d) => d.r.line_id ?? d.r.id)).size;
  return (
    <Dialog open onClose={onClose} size="lg" title={sent ? tx("Send the changes", "إرسال التعديلات") : tx(`Publish ${dayName(plan.day, "en")}`, `نشر خطة ${dayName(plan.day, "ar")}`)}
      footer={
        <div className="flex flex-wrap items-center justify-between gap-3">
          <p className="max-w-[46ch] text-[12.5px] text-muted">
            {sent ? tx("Only the drivers whose trips changed are told, and they confirm again.", "يصل الإشعار إلى السائقين الذين تغيّرت رحلاتهم فقط، ويؤكدون من جديد.") : tx("Every driver gets their own schedule in the app and confirms it.", "يصل إلى كل سائق جدوله في التطبيق ويؤكده.")}
          </p>
          <div className="flex gap-2">
            <button className="btn btn-quiet" onClick={onClose}>{tx("Not yet", "ليس الآن")}</button>
            <button className="btn btn-primary btn-lg !h-[38px]" disabled={busy || !drivers.size} onClick={go}>
              {busy ? tx("Sending…", "جارٍ الإرسال…") : sent ? tx(`Send to ${driversN(drivers.size, "en")}`, `أرسل إلى ${after(driversN(drivers.size, lang))}`) : tx(`Publish to ${driversN(drivers.size, "en")}`, `انشر إلى ${after(driversN(drivers.size, lang))}`)}
            </button>
          </div>
        </div>
      }>
      {error && <p className="note note-bad mb-3">{error}</p>}
      {!!left.length && (
        <div className="note note-warn mb-4"><Ic n="warn" size={17} className="mt-px" />
          <span className="min-w-0">
            {([[left.filter((g) => g.empty), tx("Not published yet, no driver or bus", "لن تُنشر الآن، بلا سائق أو حافلة")], [left.filter((g) => !g.empty), tx("Not published yet, the driver or bus is taken at that time", "لن تُنشر الآن، السائق أو الحافلة على رحلة أخرى في الوقت نفسه")]] as const).map(([gs, t]) => gs.length > 0 && (
              <span key={t} className="block">{t} ({num(gs.length, lang)}): <span className="font-medium">{gs.slice(0, 4).map((g) => g.name).join(lang === "ar" ? "، " : ", ")}{gs.length > 4 ? "…" : ""}</span></span>
            ))}
          </span>
        </div>
      )}
      <Segmented value={tab} onChange={setTab} options={[{ value: "diff", label: sent ? tx("What changed since the last send", "ما تغيّر منذ آخر إرسال") : tx("Different from usual", "المختلف عن المعتاد") }, { value: "words", label: tx("What a driver reads", "ما يقرؤه السائق") }]} />
      <div className="mt-3">
        {tab === "diff" ? (
          items.length ? <><p className="mb-1 text-[13px] text-muted">{tx(`${linesN(changed, "en")} changed, everything else is as usual (${tripsN(rows.filter((r) => r.status === "planned").length, "en")} in all).`, `تغيّر ${linesN(changed, lang)}، والباقي كالمعتاد (إجمالي ${tripsN(rows.filter((r) => r.status === "planned").length, lang)}).`)}</p><DiffList items={items} refs={refs} sent={sent} /></>
            : <p className="py-8 text-muted">{sent ? tx("Nothing changed since the last send.", "لم يتغير شيء منذ آخر إرسال.") : tx("Exactly the usual plan. Nothing was changed.", "الخطة هي المعتادة تمامًا، ولم يتغير شيء.")}</p>
        ) : (
          <div className="grid gap-5 sm:grid-cols-[minmax(0,1fr)_minmax(0,1fr)]">
            <div>
              <p className="mb-2 text-[13px] text-muted">{tx("On WhatsApp", "على واتساب")}{sample ? <>{lang === "ar" ? "، " : ", "}<bdi>{shortName(refs.driver.get(sample)?.name)}</bdi></> : null}</p>
              {words.data ? <WaBubble text={words.data.api_text} /> : <div className="space-y-2"><Sk w="80%" /><Sk w="60%" /><Sk w="70%" /></div>}
            </div>
            <div className="space-y-3 text-[13px]">
              <Way ok title={tx("Driver app", "تطبيق السائق")} text={tx("Sent at once, and it stays on the screen until they confirm.", "يصل فورًا ويبقى على شاشته حتى يؤكد.")} />
              <Way ok={!!wa?.active && cfg.on_publish} title={tx("WhatsApp", "واتساب")}
                text={!cfg.on_publish ? tx("Turned off in Settings.", "متوقف من الإعدادات.") : cfg.only_unconfirmed ? tx("Only to drivers who have not confirmed.", "للسائقين الذين لم يؤكدوا فقط.") : wa?.active ? tx("The same schedule is sent automatically.", "يُرسل الجدول نفسه تلقائيًا.") : tx("Ready, and starts once the company's WhatsApp number is connected. Until then you can send this text yourself from each driver's row.", "جاهز، ويبدأ عند ربط رقم واتساب الشركة. وحتى ذلك الوقت يمكنك إرسال هذا النص بنفسك من صف كل سائق.")} />
            </div>
          </div>
        )}
      </div>
    </Dialog>
  );
}

function Way({ ok, title, text }: { ok: boolean; title: string; text: string }) {
  const { tx } = useT();
  return (
    <div className="border-b border-line pb-3 last:border-0">
      <p className="flex items-center gap-2 font-medium text-fg">{title}<Chip tone={ok ? "good" : "none"}>{ok ? tx("On", "يعمل") : tx("Not active", "غير مفعّل")}</Chip></p>
      <p className="mt-0.5 text-muted">{text}</p>
    </div>
  );
}

/** The message exactly as it is sent, in a message's own shape. */
export function WaBubble({ text, className = "" }: { text: string; className?: string }) {
  return (
    <div className={cx("rounded-[10px] bg-[#efeae2] p-3 dark-wa", className)} dir="rtl" lang="ar">
      <div className="ms-0 w-fit max-w-full whitespace-pre-wrap rounded-[8px] rounded-ss-[2px] bg-[#fff] px-3 py-2 text-[13.5px] leading-[1.75] text-[#111b21] shadow-[0_1px_.5px_rgb(11_20_26/.13)]">{text}</div>
    </div>
  );
}

export { num };
