"use client";

// One line of the plan: when it goes, who drives it, in which bus, when it
// comes back, and what is wrong with it. A line's trips are changed together
// unless one direction is chosen in the picker.

import { memo, useState, type DragEvent } from "react";
import { Chip, Ic, Menu, Popover, Bus as Plate, cx, num } from "@/components/ui";
import { useT } from "@/lib/i18n";
import { alive, clock, fromInput, toInput, type Change, type Insights, type Issue, type Refs, type Row } from "@/lib/transport";
import { Picker } from "./picker";
import { DirMark, LineName, Told, dirWord, fleet, issueText, issueTone } from "./words";

export type Group = {
  key: string; line: string | null; name: string; code: string | null; client: string; clientId: string | null; ins: Row[]; outs: Row[]; rows: Row[]; live: Row[]; first: number;
  driver: string | null; bus: string | null; splitD: boolean; splitB: boolean; issues: { i: Issue; r: Row }[]; open: { i: Issue; r: Row }[]; empty: boolean; stop: boolean; changed: boolean; unsent: boolean; hay: string;
};

/** Is the row different from the company's usual plan? */
export const changedRow = (r: Row) => {
  const b = r.base ?? {};
  if (r.site_id) return r.status === "cancelled";                // a work site has no usual plan to differ from
  if (r.source === "extra" || !r.run_id) return true;
  return r.status === "cancelled" || (["driver_id", "vehicle_id", "depart_min"] as const).some((k) => k in b && b[k] !== r[k]);
};
/** Is it different from what the driver was told? */
export const unsentRow = (r: Row) => {
  const p = r.pub;
  if (!p) return r.status === "planned";
  if (r.status === "cancelled" && p.status === "cancelled") return false;
  return (["driver_id", "vehicle_id", "depart_min", "duration_min", "route_id", "status"] as const).some((k) => (p[k] ?? null) !== (r[k] ?? null));
};

export function groupsOf(rows: Row[], refs: Refs, issues: Record<string, Issue[]>, foldHay: (s: string) => string): Group[] {
  const by = new Map<string, Row[]>();
  for (const r of rows) {
    const k = r.line_id && r.run_id ? r.line_id : r.id;
    by.set(k, [...(by.get(k) ?? []), r]);
  }
  return [...by].map(([key, rs]) => {
    const line = refs.line.get(rs[0].line_id ?? "");
    const live = rs.filter(alive);
    const on = live.length ? live : rs;
    const ds = new Set(on.map((r) => r.driver_id)), bs = new Set(on.map((r) => r.vehicle_id));
    const all = rs.flatMap((r) => (issues[r.id] ?? []).map((i) => ({ i, r })));
    const seen = new Set<string>();
    const uniq = all.filter(({ i }) => { const k = `${i.code}:${i.usual ?? ""}`; if (["no_driver", "no_bus", "driver_off", "bus_off", "bus_small", "licence_class", "driver_licence", "bus_licence", "pref_avoid", "pref_never"].includes(i.code) && seen.has(k)) return false; seen.add(k); return true; });
    const open = uniq.filter(({ i }) => !i.ok);
    const name = refs.nameOf(rs[0]);
    const client = refs.forOf(rs[0]);
    const dn = [...ds].map((d) => refs.driver.get(d ?? "")?.name ?? "").join(" "), bn = [...bs].map((b) => refs.bus.get(b ?? "")?.no ?? "").join(" ");
    return {
      key, line: rs[0].line_id, name, code: line?.code ?? null, client, clientId: rs[0].client_id, ins: rs.filter((r) => r.direction === "in"), outs: rs.filter((r) => r.direction === "out"), rows: rs, live, first: Math.min(...rs.map((r) => r.depart_min)),
      driver: ds.size === 1 ? on[0].driver_id : null, bus: bs.size === 1 ? on[0].vehicle_id : null, splitD: ds.size > 1, splitB: bs.size > 1,
      issues: uniq, open, empty: open.some(({ i }) => i.sev === "empty"), stop: open.some(({ i }) => i.sev === "stop"), changed: rs.some(changedRow), unsent: rs.some(unsentRow),
      hay: foldHay(`${name} ${line?.code ?? ""} ${client} ${dn} ${bn}`),
    };
  }).sort((a, b) => a.first - b.first || a.name.localeCompare(b.name));
}

export type PlanActions = {
  driver: (take: Row[], id: string | null) => void; bus: (take: Row[], id: string | null) => void; time: (r: Row, min: number) => void; cancel: (rs: Row[]) => void; restore: (rs: Row[]) => void; lock: (rs: Row[], v: boolean) => void; accept: (g: Group) => void;
  note: (g: Group) => void; drop: (from: string, to: string, what: "driver" | "bus") => void; person: (kind: "driver" | "vehicle", id: string) => void; history: (g: Group) => void; save: (c: Change[], say?: string) => void;
};

type P = {
  g: Group; refs: Refs; rows: Row[]; byId: Map<string, Row>; day: string; ins: Insights | null; edit: boolean; published: boolean; sel: boolean; onSel: (k: string, range: boolean) => void; at: boolean; onAt: (k: string) => void; flash: boolean;
  act: PlanActions; withBus: boolean; setWithBus: (v: boolean) => void; i: number; intro: boolean;
};

export const PlanRow = memo(function PlanRow({ g, refs, rows, byId, day, ins, edit, published, sel, onSel, at, onAt, flash, act, withBus, setWithBus, i, intro }: P) {
  const { tx, lang } = useT();
  const [over, setOver] = useState<"driver" | "bus" | null>(null);
  const gone = !g.live.length;
  const drag = (what: "driver" | "bus") => ({
    draggable: edit && !gone && !!(what === "driver" ? g.driver : g.bus),
    onDragStart: (e: DragEvent) => { e.dataTransfer.setData("text/tr", JSON.stringify({ g: g.key, what })); e.dataTransfer.setData(`tr/${what}`, "1"); e.dataTransfer.effectAllowed = "move"; },
    onDragOver: (e: DragEvent) => { if (edit && !gone && e.dataTransfer.types.includes(`tr/${what}`)) { e.preventDefault(); setOver(what); } },
    onDragLeave: () => setOver(null),
    onDrop: (e: DragEvent) => { e.preventDefault(); setOver(null); const d = JSON.parse(e.dataTransfer.getData("text/tr") || "{}"); if (d.g && d.g !== g.key) act.drop(d.g, g.key, what); },
  });
  return (
    <tr id={`g-${g.key}`} data-key={g.key} onMouseDown={() => onAt(g.key)} className={cx("tr-row group/row", at && "is-at", g.stop ? "row-bad" : "", flash && "tr-flash", gone && "is-gone", intro && i < 40 && "tr-in")} style={intro && i < 40 ? { animationDelay: `${i * 22}ms` } : undefined}>
      <td className="w-[30px] !pe-0">
        {edit && <input type="checkbox" checked={sel} onChange={() => undefined} onClick={(e) => onSel(g.key, e.shiftKey)} aria-label={g.name} className={cx("mt-1 transition-opacity", sel ? "" : "opacity-0 group-hover/row:opacity-100 [@media(hover:none)]:opacity-100")} />}
      </td>
      <td className="w-[84px] whitespace-nowrap">{g.ins.map((r) => <Time key={r.id} r={r} edit={edit} act={act} />)}{!g.ins.length && <span className="text-faint">–</span>}</td>
      <td className="min-w-[190px]">
        <span className="flex items-start gap-2">
          <LineName name={g.name} client={g.client} code={g.code} className={gone ? "line-through decoration-faint" : ""} />
          {g.rows[0].locked && <Ic n="key" size={13} className="mt-1 text-faint" />}
          {g.rows.some((r) => r.note) && <span title={g.rows.map((r) => r.note).filter(Boolean).join(" ")}><Ic n="info" size={14} className="mt-1 text-info" /></span>}
        </span>
      </td>
      <td className={cx("w-[24%] min-w-[180px]", over === "driver" && "tr-over")} {...drag("driver")}>
        <Slot kind="driver" g={g} {...{ refs, rows, day, ins, edit: edit && !gone, act, withBus, setWithBus, gone }} />
      </td>
      <td className={cx("w-[108px]", over === "bus" && "tr-over")} {...drag("bus")}>
        <Slot kind="bus" g={g} {...{ refs, rows, day, ins, edit: edit && !gone, act, withBus, setWithBus, gone }} />
      </td>
      <td className="w-[84px] whitespace-nowrap">{g.outs.map((r) => <Time key={r.id} r={r} edit={edit} act={act} />)}{!g.outs.length && <span className="text-faint">–</span>}</td>
      <td className="w-[25%] min-w-[190px]">
        {gone ? <Chip>{g.rows.some((r) => r.status === "merged") ? tx("Carried by another line", "ينقلها خط آخر") : tx("Cancelled this day", "ملغى هذا اليوم")}</Chip>
          : g.open.length ? (
            <span className="block space-y-0.5">
              {g.open.slice(0, 2).map(({ i: x, r }, n) => (
                <span key={n} className={cx("flex items-start gap-1.5 text-[13px]", issueTone(x) === "bad" ? "text-bad" : "text-warn")}>
                  <Ic n="warn" size={14} className="mt-[3px]" /><span>{g.live.length > 1 && !["no_driver", "no_bus"].includes(x.code) ? `${dirWord(r.direction, tx)}: ` : ""}{issueText(x, refs, byId, tx, lang)}</span>
                </span>
              ))}
              {g.open.length > 2 && <span className="text-[13px] text-muted">{tx(`and ${g.open.length - 2} more`, `و${num(g.open.length - 2, lang)} غيرها`)}</span>}
              {edit && !g.empty && !g.stop && <button type="button" className="link-quiet text-[13px]" onClick={() => act.accept(g)}>{tx("Accept it as it is", "اقبله كما هو")}</button>}
            </span>
          ) : published ? <span className="block text-[13px]">{g.unsent ? <span className="text-info">{tx("Changed, not sent yet", "تغيّر ولم يُرسل بعد")}</span> : g.live.every((r) => !!r.confirmed_at) ? <Told r={g.live[g.live.length - 1]} /> : <Told r={g.live.find((r) => !r.confirmed_at) ?? g.live[0]} />}</span>
          : <Change g={g} refs={refs} />}
      </td>
      <td className="w-[34px] !pe-0 text-end">
        {edit && (
          <span className="row-act">
            <Menu label={tx("Line actions", "إجراءات الخط")} width={236} items={[
              !!g.driver && { label: tx("Driver's page", "صفحة السائق"), icon: "person", onClick: () => act.person("driver", g.driver!) },
              !!g.bus && { label: tx("Bus page", "صفحة الحافلة"), icon: "bus", onClick: () => act.person("vehicle", g.bus!) },
              { label: tx("Note for the driver", "ملاحظة للسائق"), icon: "edit", onClick: () => act.note(g) },
              { label: tx("Who changed this line", "من غيّر هذا الخط"), icon: "clock", onClick: () => act.history(g) },
              { label: g.rows[0].locked ? tx("Unlock", "إلغاء التثبيت") : tx("Lock this assignment", "تثبيت هذا التعيين"), icon: "key", onClick: () => act.lock(g.rows, !g.rows[0].locked) },
              "line",
              gone ? { label: tx("Run it again", "أعد تشغيله"), icon: "refresh", onClick: () => act.restore(g.rows) } : { label: tx("Cancel for this day", "إلغاء لهذا اليوم"), icon: "close", danger: true, onClick: () => act.cancel(g.live) },
              ...(g.live.length > 1 ? g.live.map((r) => ({ label: `${tx("Cancel only", "إلغاء")} ${dirWord(r.direction, tx)}`, icon: "close" as const, danger: true, onClick: () => act.cancel([r]) })) : []),
            ]} />
          </span>
        )}
      </td>
    </tr>
  );
});

function Change({ g, refs }: { g: Group; refs: Refs }) {
  const { tx, lang } = useT();
  if (!g.changed) return <span className="text-[13px] text-faint">{tx("As usual", "كالمعتاد")}</span>;
  const r = g.live[0], b = r?.base ?? {};
  const bits: string[] = [];
  if (!r?.run_id) bits.push(tx("Extra trip", "رحلة إضافية"));
  if (b.driver_id && b.driver_id !== r.driver_id) bits.push(tx(`Instead of ${refs.driver.get(b.driver_id)?.name ?? ""}`, `بدلًا من ${refs.driver.get(b.driver_id)?.name ?? ""}`));
  else if (b.vehicle_id && b.vehicle_id !== r.vehicle_id) bits.push(tx(`Instead of bus ${refs.bus.get(b.vehicle_id)?.no ?? ""}`, `بدلًا من ${fleet(refs).the} ${refs.bus.get(b.vehicle_id)?.no ?? ""}`));
  for (const x of g.live) if (x.base?.depart_min !== undefined && x.base.depart_min !== null && x.base.depart_min !== x.depart_min) bits.push(tx(`Usually ${clock(x.base.depart_min, "en")}`, `المعتاد ${clock(x.base.depart_min, "ar")}`));
  const part = g.rows.filter((x) => x.status === "cancelled");
  if (part.length) bits.push(`${dirWord(part[0].direction, tx)}: ${tx("cancelled", "ملغى")}`);
  return <span className="block truncate text-[13px] text-info" title={bits.join(lang === "ar" ? "، " : ", ")}>{bits.join(lang === "ar" ? "، " : ", ")}</span>;
}

function Time({ r, edit, act }: { r: Row; edit: boolean; act: PlanActions }) {
  const { tx, lang } = useT();
  const text = <span className={cx("tnum", r.status === "cancelled" ? "text-faint line-through" : "font-medium text-fg")}>{clock(r.depart_min, lang)}</span>;
  if (!edit || r.status !== "planned" || r.trip_id) return <span className="block">{text}</span>;
  return (
    <span className="block">
      <Popover align="start" width={236} className="p-3" trigger={({ toggle, ref }) => <button ref={ref} type="button" onClick={toggle} className="tr-cell -mx-1.5 px-1.5">{text}</button>}>
        {(close) => <TimeForm r={r} onSave={(m) => { act.time(r, m); close(); }} label={`${dirWord(r.direction, tx)}: ${tx("departure", "موعد التحرك")}`} />}
      </Popover>
    </span>
  );
}

function TimeForm({ r, onSave, label }: { r: Row; onSave: (m: number) => void; label: string }) {
  const { tx, lang } = useT();
  const [v, setV] = useState(toInput(r.depart_min));
  const go = () => { const m = fromInput(v, r.depart_min); if (m !== null) onSave(m); };
  return (
    <form onSubmit={(e) => { e.preventDefault(); go(); }}>
      <p className="mb-1.5 text-[13px] text-muted">{label}</p>
      <div className="flex gap-2"><input autoFocus data-focus type="time" value={v} onChange={(e) => setV(e.target.value)} className="field field-sm !h-[34px] flex-1" /><button className="btn btn-primary">{tx("Save", "حفظ")}</button></div>
      <div className="mt-2 flex gap-1.5">{[-15, -5, 5, 15].map((n) => <button key={n} type="button" className="btn btn-line btn-sm flex-1 !px-0 tnum" dir="ltr" onClick={() => { const m = fromInput(v, r.depart_min); if (m !== null) setV(toInput(m + n)); }}>{n > 0 ? "+" : "−"}{num(Math.abs(n), lang)}</button>)}</div>
    </form>
  );
}

type SlotP = { kind: "driver" | "bus"; g: Group; refs: Refs; rows: Row[]; day: string; ins: Insights | null; edit: boolean; act: PlanActions; withBus: boolean; setWithBus: (v: boolean) => void; gone?: boolean };
function Slot({ kind, g, refs, rows, day, ins, edit, act, withBus, setWithBus, gone }: SlotP) {
  const { tx } = useT();
  const split = kind === "driver" ? g.splitD : g.splitB;
  const list = split ? g.live : [g.live[0] ?? g.rows[0]];
  const label = (r: Row) => {
    const id = kind === "driver" ? r.driver_id : r.vehicle_id;
    if (!id) return <span className={cx("inline-flex items-center gap-1.5 font-medium", gone ? "text-faint" : "text-bad")}>{!gone && <Ic n="plus" size={14} />}{kind === "driver" ? tx("Choose a driver", "اختر سائقًا") : tx("Bus", fleet(refs).bus)}</span>;
    if (kind === "driver") return <bdi className={cx("truncate", gone ? "text-faint" : "text-fg")} title={refs.driver.get(id)?.name}>{refs.driver.get(id)?.name}</bdi>;
    return <Plate n={refs.bus.get(id)?.no} className={gone ? "opacity-50" : ""} />;
  };
  return (
    <span className="block min-w-0">
      {list.map((r) => {
        const inner = <>{split && <DirMark d={r.direction} />}{label(r)}</>;
        if (!edit) return <span key={r.id} className="flex min-w-0 items-center gap-1.5">{inner}</span>;
        return <SlotButton key={r.id} {...{ kind, refs, rows, day, ins, act, withBus, setWithBus }} all={g.live} start={split ? [r] : g.live}>{inner}</SlotButton>;
      })}
    </span>
  );
}

export function SlotButton({ kind, refs, rows, day, ins, act, withBus, setWithBus, all, start, children, className = "tr-cell -mx-1.5 px-1.5", id }: Omit<SlotP, "g" | "edit" | "gone"> & { all: Row[]; start: Row[]; children: React.ReactNode; className?: string; id?: string }) {
  const { tx } = useT();
  const [which, setWhich] = useState<string>("");
  const take = which === "all" ? all : which ? all.filter((r) => r.id === which) : start;
  return (
    <Popover align="start" trigger={({ toggle, ref }) => <button ref={ref} type="button" data-slot={id ?? kind} onClick={() => { setWhich(""); toggle(); }} className={className}>{children}</button>}>
      {(close) => (
        <Picker {...{ kind, refs, rows, day, ins, withBus, setWithBus }} take={take} onClose={close} onPick={(id) => { (kind === "driver" ? act.driver : act.bus)(take, id); close(); }}
          top={all.length > 1 ? (
            <div className="seg mb-2 flex w-full [&>button]:flex-1 [&>button]:justify-center">
              <button type="button" aria-pressed={take.length === all.length} onClick={() => setWhich("all")}>{tx("Whole line", "الخط كله")}</button>
              {all.map((r) => <button key={r.id} type="button" aria-pressed={take.length === 1 && take[0].id === r.id} onClick={() => setWhich(r.id)}>{dirWord(r.direction, tx)}</button>)}
            </div>
          ) : null} />
      )}
    </Popover>
  );
}
