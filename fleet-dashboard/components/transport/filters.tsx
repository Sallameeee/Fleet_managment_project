"use client";

// One quiet button that holds every filter of a list. It says how many are set,
// and one tap clears them.

import type { ReactNode } from "react";
import { Ic, Popover, cx, num } from "@/components/ui";
import { useT } from "@/lib/i18n";

export function Filters({ n, onClear, children, className = "" }: { n: number; onClear: () => void; children: ReactNode; className?: string }) {
  const { tx, lang } = useT();
  return (
    <Popover align="start" width={300} trigger={({ open, toggle, ref }) => (
      <button ref={ref} type="button" onClick={toggle} aria-expanded={open} className={cx("btn btn-line shrink-0", className)}>
        <Ic n="sliders" size={15} />{tx("Filter", "تصفية")}{n > 0 && <span className="grid h-5 min-w-5 place-items-center rounded-[4px] bg-accent-soft px-1 text-[13px] text-accent tnum">{num(n, lang)}</span>}
      </button>
    )}>
      {(close) => (
        <div className="space-y-4 p-4">
          {children}
          <div className="flex items-center justify-between border-t border-line pt-3.5">
            <button type="button" className="btn btn-quiet btn-sm -ms-2" disabled={!n} onClick={onClear}>{tx("Clear", "مسح")}</button>
            <button type="button" className="btn btn-line btn-sm" onClick={close}>{tx("Done", "تم")}</button>
          </div>
        </div>
      )}
    </Popover>
  );
}

export function Pick({ label, value, onChange, all, options }: { label: string; value: string; onChange: (v: string) => void; all: string; options: { id: string; label: string }[] }) {
  if (!options.length && !value) return null;
  return (
    <label className="block">
      <span className="lbl">{label}</span>
      <select className="field" value={value} onChange={(e) => onChange(e.target.value)}>
        <option value="">{all}</option>
        {options.map((o) => <option key={o.id} value={o.id}>{o.label}</option>)}
      </select>
    </label>
  );
}
