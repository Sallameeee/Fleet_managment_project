"use client";

import { useEffect, useState } from "react";
import { getFeatureCatalog, type FeatureCatalog } from "@/lib/api";
import Icon from "@/components/Icon";

/** Super-admin feature toggles for an org, strictly scoped to the chosen module
 * (school/university feature sets never mix). Core features are shown LOCKED ON;
 * toggleable ones are checkboxes. `value` is the enabled toggleable-key array. */
export default function FeatureToggles({
  module,
  value,
  onChange,
}: {
  module: "university" | "school" | "transport";
  // null = LEGACY org (enabled_features unset) → treat as ALL toggleable on, so
  // opening an existing org's editor never shows features as off / disables them.
  value: string[] | null;
  onChange: (keys: string[]) => void;
}) {
  const [cat, setCat] = useState<FeatureCatalog | null>(null);
  const [err, setErr] = useState<string | null>(null);

  useEffect(() => {
    let active = true;
    setCat(null);
    setErr(null);
    getFeatureCatalog(module)
      .then((c) => active && setCat(c))
      .catch((e) => active && setErr(e instanceof Error ? e.message : "Failed to load features."));
    return () => {
      active = false;
    };
  }, [module]);

  if (err) return <div className="text-sm text-bad">{err}</div>;
  if (!cat) return <div className="text-sm text-muted">Loading features…</div>;

  const allKeys = cat.toggleable.map((f) => f.key);
  const effective = value ?? allKeys; // legacy (null) → everything on

  function toggle(key: string, on: boolean) {
    const set = new Set(value ?? allKeys); // materialize legacy all-on on first edit
    if (on) set.add(key);
    else set.delete(key);
    onChange([...set]);
  }

  return (
    <div className="space-y-3 rounded-lg border border-line bg-transparent p-3">
      <div>
        <div className="mb-1.5 text-[12px] font-semibold uppercase tracking-wide text-muted">Core — always on</div>
        <div className="flex flex-wrap gap-1.5">
          {cat.core.map((f) => (
            <span key={f.key} className="inline-flex items-center gap-1 rounded-full border border-line-strong bg-canvas px-2.5 py-1 text-xs text-muted">
              <Icon name="lock" /> {f.label}
            </span>
          ))}
        </div>
      </div>
      <div>
        <div className="mb-1.5 text-[12px] font-semibold uppercase tracking-wide text-muted">Enabled features</div>
        {cat.toggleable.length === 0 ? (
          <div className="text-xs text-muted">No optional features for this module.</div>
        ) : (
          <div className="grid grid-cols-1 gap-1.5 sm:grid-cols-2">
            {cat.toggleable.map((f) => {
              const on = effective.includes(f.key);
              return (
                <label
                  key={f.key}
                  className={
                    "flex cursor-pointer items-center gap-2 rounded-lg border px-3 py-2 text-sm transition-colors " +
                    (on ? "border-accent-line bg-accent-soft text-fg" : "border-line-strong text-body hover:border-faint")
                  }
                >
                  <input type="checkbox" checked={on} onChange={(e) => toggle(f.key, e.target.checked)} className="h-4 w-4 " />
                  {f.label}
                </label>
              );
            })}
          </div>
        )}
      </div>
    </div>
  );
}
