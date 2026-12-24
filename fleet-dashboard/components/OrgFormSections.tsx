"use client";

import type { ReactNode } from "react";
import { useT } from "@/lib/i18n";
import FeatureToggles from "@/components/FeatureToggles";
import Icon from "@/components/Icon";

/** A titled card that visually separates one section of the org form. */
export function FormSection({ title, hint, children }: { title: string; hint?: string; children: ReactNode }) {
  return (
    <section className="border-t border-line pt-4">
      <h3 className="text-xs font-semibold uppercase tracking-wide text-muted">{title}</h3>
      {hint && <p className="mt-0.5 text-xs text-muted">{hint}</p>}
      <div className="mt-3 space-y-3">{children}</div>
    </section>
  );
}

/**
 * The MODULE selector + the FEATURES toggles, shared by the create and edit
 * forms. Kept together because the feature catalog is strictly module-scoped —
 * changing the module resets the feature selection to that module's core-only
 * default (as designed), which we make VISIBLE here so it isn't surprising.
 *
 * `features` is null for a LEGACY org (enabled_features unset) → FeatureToggles
 * renders it as all-on and only materializes on a real edit, so opening/saving
 * without touching toggles never wipes a legacy org.
 */
export function ModuleFeaturesSection({
  module,
  features,
  originalModule,
  onModuleChange,
  onFeaturesChange,
}: {
  module: "university" | "school" | "transport";
  features: string[] | null;
  /** The module the org had before editing — used to warn when it's being changed. */
  originalModule?: "university" | "school" | "transport";
  onModuleChange: (module: "university" | "school" | "transport") => void;
  onFeaturesChange: (keys: string[]) => void;
}) {
  const { t } = useT();
  const moduleChanged = originalModule != null && module !== originalModule;
  const selectCls =
    "w-full rounded-[6px] bg-sunken px-3 py-2.5 text-fg focus:border-accent-solid focus:outline-none focus:ring-2 focus:ring-accent-solid/40";

  return (
    <>
      <FormSection title={t("orgs.module")}>
        <label className="block">
          <select
            value={module}
            // Switching the module RESETS the feature selection (core-only for the
            // new module). onModuleChange handles that in the parent.
            onChange={(e) => onModuleChange(e.target.value as "university" | "school" | "transport")}
            className={selectCls}
          >
            <option value="university">{t("orgs.moduleUniversity")}</option>
            <option value="school">{t("orgs.moduleSchool")}</option>
            <option value="transport">{t("orgs.moduleTransport")}</option>
          </select>
        </label>
        {moduleChanged ? (
          <div className="note note-warn">
            <Icon name="warning" className="me-1" />{t("orgs.moduleChangedReset")}
          </div>
        ) : (
          <p className="text-xs text-muted">{t("orgs.moduleResetHint")}</p>
        )}
      </FormSection>

      <FormSection title={t("orgs.features")} hint={t("orgs.featuresHint")}>
        <FeatureToggles module={module} value={features} onChange={onFeaturesChange} />
      </FormSection>
    </>
  );
}
