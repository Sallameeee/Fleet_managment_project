"use client";

import { useRef, useState } from "react";
import {
  createDriverGroup,
  updateDriverGroup,
  deleteDriverGroup,
  addDriverToGroup,
  removeDriverFromGroup,
  type DriverGroup,
  type DriverPosition,
  type ManagerDriver,
} from "@/lib/manager";
import { useT } from "@/lib/i18n";
import { useToast } from "@/lib/toast";
import { Confirm, Dialog, Dot, Field, Ic, Menu, cx, num } from "@/components/ui";

type Drag = { kind: "driver" | "group"; id: string; fromGroupId: string | null } | null;

function collectDriverIds(g: DriverGroup): string[] {
  return [...g.drivers.map((d) => d.driver_id), ...g.children.flatMap(collectDriverIds)];
}
function countDrivers(g: DriverGroup): number {
  return g.drivers.length + g.children.reduce((n, c) => n + countDrivers(c), 0);
}

export default function DriverGroupsPanel({
  groups,
  roster,
  posById,
  selectedIds,
  focusedId,
  onToggleSelect,
  onSelectMany,
  onFocus,
  onReload,
}: {
  groups: DriverGroup[];
  roster: ManagerDriver[];
  posById: Record<string, DriverPosition>;
  selectedIds: string[];
  focusedId: string | null;
  onToggleSelect: (id: string) => void;
  onSelectMany: (ids: string[], on: boolean) => void;
  onFocus: (id: string) => void;
  onReload: () => void;
}) {
  const { t, tx, lang } = useT();
  const toast = useToast();
  const [collapsed, setCollapsed] = useState<Set<string>>(new Set());
  const [dragOver, setDragOver] = useState<string | null>(null);
  const dragRef = useRef<Drag>(null);
  const [naming, setNaming] = useState<{ group?: DriverGroup; parentId: string | null } | null>(null);
  const [name, setName] = useState("");
  const [removing, setRemoving] = useState<DriverGroup | null>(null);

  // driver_id -> its current group id (for drag-out / row source)
  const driverGroupId: Record<string, string> = {};
  const walkMembership = (g: DriverGroup) => {
    g.drivers.forEach((d) => (driverGroupId[d.driver_id] = g.id));
    g.children.forEach(walkMembership);
  };
  groups.forEach(walkMembership);
  const groupedIds = new Set(Object.keys(driverGroupId));
  const ungrouped = roster.filter((d) => !groupedIds.has(d.id));

  function toggleCollapse(id: string) {
    setCollapsed((c) => {
      const n = new Set(c);
      if (n.has(id)) n.delete(id);
      else n.add(id);
      return n;
    });
  }

  const askName = (group: DriverGroup | undefined, parentId: string | null) => {
    setName(group?.name ?? "");
    setNaming({ group, parentId });
  };
  async function saveName() {
    const n = name.trim();
    const x = naming;
    if (!n || !x) return;
    setNaming(null);
    if (x.group && n === x.group.name) return;
    try {
      if (x.group) await updateDriverGroup(x.group.id, { name: n });
      else await createDriverGroup(n, x.parentId);
      toast.success(t(x.group ? "toast.saved" : "toast.created"));
      onReload();
    } catch (e) {
      toast.error(e instanceof Error ? e.message : t("common.failed"));
    }
  }
  async function del() {
    const g = removing;
    if (!g) return;
    setRemoving(null);
    try {
      await deleteDriverGroup(g.id);
      toast.success(t("toast.deleted"));
      onReload();
    } catch (e) {
      toast.error(e instanceof Error ? e.message : t("common.failed"));
    }
  }

  async function handleDrop(targetKind: "group" | "ungrouped", targetId: string | null) {
    const d = dragRef.current;
    dragRef.current = null;
    setDragOver(null);
    if (!d) return;
    try {
      if (d.kind === "driver") {
        if (targetKind === "group") {
          if (d.fromGroupId === targetId) return;
          await addDriverToGroup(targetId!, d.id);
        } else {
          if (!d.fromGroupId) return; // already ungrouped
          await removeDriverFromGroup(d.fromGroupId, d.id);
        }
      } else {
        if (d.id === targetId) return;
        await updateDriverGroup(d.id, { parent_group_id: targetKind === "group" ? targetId : null });
      }
      onReload();
    } catch (e) {
      toast.error(e instanceof Error ? e.message : t("common.failed"));
    }
  }

  // Plain render helpers (not components): the list must not remount mid-drag.
  const driverRow = (d: { driver_id: string; name: string | null }, fromGroupId: string | null, depth: number) => {
    const p = posById[d.driver_id];
    const on = selectedIds.includes(d.driver_id);
    return (
      <div
        key={d.driver_id}
        draggable
        onDragStart={(e) => {
          dragRef.current = { kind: "driver", id: d.driver_id, fromGroupId };
          e.dataTransfer.setData("text/plain", d.driver_id);
          e.dataTransfer.effectAllowed = "move";
        }}
        style={{ paddingInlineStart: 16 + depth * 16 }}
        className={cx("flex h-9 cursor-grab items-center gap-2.5 pe-4 text-[13.5px] active:cursor-grabbing", d.driver_id === focusedId ? "bg-accent-soft" : "hover:bg-sunken")}
      >
        <input type="checkbox" checked={on} onChange={() => onToggleSelect(d.driver_id)} aria-label={d.name ?? ""} />
        <Dot tone={p?.online ? "good" : "none"} hollow={!p} />
        <button onClick={() => onFocus(d.driver_id)} disabled={!p} className="min-w-0 flex-1 truncate text-start text-fg disabled:text-muted"><bdi>{d.name ?? "–"}</bdi></button>
      </div>
    );
  };

  const groupNode = (g: DriverGroup, depth: number): React.ReactNode => {
    const open = !collapsed.has(g.id);
    const ids = collectDriverIds(g);
    const allSelected = ids.length > 0 && ids.every((id) => selectedIds.includes(id));
    return (
      <li key={g.id}>
        <div
          draggable
          onDragStart={(e) => {
            dragRef.current = { kind: "group", id: g.id, fromGroupId: null };
            e.dataTransfer.setData("text/plain", g.id);
            e.dataTransfer.effectAllowed = "move";
          }}
          onDragOver={(e) => { e.preventDefault(); setDragOver(g.id); }}
          onDragLeave={() => setDragOver((o) => (o === g.id ? null : o))}
          onDrop={(e) => { e.preventDefault(); handleDrop("group", g.id); }}
          style={{ paddingInlineStart: 12 + depth * 16 }}
          className={cx("flex h-10 items-center gap-2 border-t border-line pe-2", dragOver === g.id ? "bg-accent-soft shadow-[inset_0_0_0_1.5px_rgb(var(--accent-solid))]" : "bg-sunken")}
        >
          <button onClick={() => toggleCollapse(g.id)} className="text-muted hover:text-fg" aria-expanded={open} aria-label={g.name}>
            <Ic n="chevron" size={15} className={open ? "" : "-rotate-90 rtl:rotate-90"} />
          </button>
          <input type="checkbox" checked={allSelected} onChange={() => onSelectMany(ids, !allSelected)} title={t("full.selectGroup")} aria-label={t("full.selectGroup")} />
          <span className="min-w-0 flex-1 truncate font-medium text-fg"><bdi>{g.name}</bdi> <span className="ms-1 font-normal text-muted tnum">{num(countDrivers(g), lang)}</span></span>
          <Menu
            label={tx("Group options", "خيارات المجموعة")}
            items={[
              { label: t("full.newSubgroup"), icon: "plus", onClick: () => askName(undefined, g.id) },
              { label: t("full.rename"), icon: "edit", onClick: () => askName(g, null) },
              "line",
              { label: t("full.deleteGroup"), icon: "trash", danger: true, onClick: () => setRemoving(g) },
            ]}
          />
        </div>
        {open && (
          <>
            {!g.drivers.length && !g.children.length && <p style={{ paddingInlineStart: 16 + (depth + 1) * 16 }} className="py-2 pe-4 text-[12.5px] text-muted">{t("full.emptyGroup")}</p>}
            {g.drivers.map((d) => driverRow(d, g.id, depth + 1))}
            <ul>{g.children.map((c) => groupNode(c, depth + 1))}</ul>
          </>
        )}
      </li>
    );
  };

  return (
    <div className="pb-4">
      <div className="flex items-center justify-between gap-3 px-4 py-2.5">
        <p className="text-[12.5px] text-muted">{groups.length ? t("full.dragHint") : t("full.noGroups")}</p>
        <button onClick={() => askName(undefined, null)} className="btn btn-line btn-sm shrink-0"><Ic n="plus" size={14} />{t("full.newGroup")}</button>
      </div>
      <ul>{groups.map((g) => groupNode(g, 0))}</ul>
      {/* Dropping here takes a driver out of their group. */}
      <div
        onDragOver={(e) => { e.preventDefault(); setDragOver("ungrouped"); }}
        onDragLeave={() => setDragOver((o) => (o === "ungrouped" ? null : o))}
        onDrop={(e) => { e.preventDefault(); handleDrop("ungrouped", null); }}
        className={cx("border-t border-line", dragOver === "ungrouped" && "bg-accent-soft shadow-[inset_0_0_0_1.5px_rgb(var(--accent-solid))]")}
      >
        <p className="px-4 pb-1 pt-3 text-[12.5px] text-muted">{t("full.ungrouped")} <span className="tnum">{num(ungrouped.length, lang)}</span></p>
        {ungrouped.map((d) => driverRow({ driver_id: d.id, name: d.name }, null, 0))}
      </div>

      <Dialog
        open={!!naming}
        onClose={() => setNaming(null)}
        size="sm"
        title={naming?.group ? t("full.rename") : naming?.parentId ? t("full.newSubgroup") : t("full.newGroup")}
        footer={<div className="flex justify-end gap-2"><button className="btn btn-line" onClick={() => setNaming(null)}>{t("common.cancel")}</button><button className="btn btn-primary" disabled={!name.trim()} onClick={saveName}>{t("common.save")}</button></div>}
      >
        <Field label={tx("Group name", "اسم المجموعة")}><input className="field" value={name} onChange={(e) => setName(e.target.value)} onKeyDown={(e) => e.key === "Enter" && saveName()} /></Field>
      </Dialog>
      <Confirm open={!!removing} onClose={() => setRemoving(null)} onConfirm={del} title={t("full.deleteGroup")} action={t("full.deleteGroup")}>
        <p>{tx("The group goes away; its drivers stay and become ungrouped.", "تُحذف المجموعة فقط، ويبقى سائقوها بدون مجموعة.")} <bdi className="font-medium text-fg">{removing?.name}</bdi></p>
      </Confirm>
    </div>
  );
}
