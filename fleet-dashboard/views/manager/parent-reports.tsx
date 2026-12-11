"use client";

import { useCallback, useEffect, useState } from "react";
import { listParentReports, resolveParentReport, type ManagerReport } from "@/lib/manager";
import { useT } from "@/lib/i18n";
import { useIsSchool } from "@/lib/module";
import { useToast } from "@/lib/toast";
import { useFocusHighlight } from "@/lib/useFocusHighlight";
import Icon from "@/components/Icon";
import { Empty, Ic, PageHeader } from "@/components/ui";

type Filter = "open" | "resolved" | "all";
const FILTERS: Filter[] = ["open", "resolved", "all"];

export default function ManagerParentReportsPage() {
  const { t } = useT();
  const isSchool = useIsSchool();
  const toast = useToast();

  const [filter, setFilter] = useState<Filter>("open");
  const [rows, setRows] = useState<ManagerReport[]>([]);
  const [loading, setLoading] = useState(true);
  const [error, setError] = useState<string | null>(null);
  const [actioningId, setActioningId] = useState<string | null>(null);

  const load = useCallback(async () => {
    setLoading(true);
    setError(null);
    try {
      setRows(await listParentReports(filter === "all" ? undefined : filter));
    } catch (e) {
      setError(e instanceof Error ? e.message : t("common.loadFailed"));
    } finally {
      setLoading(false);
    }
    // eslint-disable-next-line react-hooks/exhaustive-deps
  }, [filter]);

  useEffect(() => {
    load(); // reports exist for both school and university managers
  }, [load]);

  const { focus, highlight } = useFocusHighlight("rep-", !loading);
  useEffect(() => {
    if (focus) setFilter("all");
  }, [focus]);

  async function resolve(r: ManagerReport) {
    setActioningId(r.id);
    try {
      await resolveParentReport(r.id);
      toast.success(t("prep.resolvedToast"));
      await load();
    } catch (e) {
      toast.error(e instanceof Error ? e.message : t("common.failed"));
    } finally {
      setActioningId(null);
    }
  }

  // Reports serve BOTH modules — no school-only guard. Title reflects the module.
  return (
    <div>
      <PageHeader
        title={<>{isSchool ? t("prep.title") : t("prep.titleStudent")}</>}
        meta={loading ? t("common.loading") : t("prep.subtitle")}
        actions={<button onClick={load} className="btn btn-quiet btn-icon" title={t("common.reload")} aria-label={t("common.reload")}><Ic n="refresh" size={16} /></button>}
      />

      <div className="seg mb-5">
        {FILTERS.map((f) => (
          <button key={f} onClick={() => setFilter(f)} aria-pressed={filter === f}>
            {f === "all" ? t("prep.all") : f === "open" ? t("prep.open") : t("prep.resolved")}
          </button>
        ))}
      </div>

      {error && (
        <div className="note note-bad mb-4">
          {error} <button onClick={load} className="link">{t("common.retry")}</button>
        </div>
      )}

      {!loading && rows.length === 0 && !error && (
        <Empty title={t("prep.none")} />
      )}

      <div className="space-y-4">
        {rows.map((r) => {
          const open = r.status === "open";
          return (
            <div
              key={r.id}
              id={"rep-" + r.id}
              className={"rounded-xl border border-line bg-transparent p-5 " + (highlight === r.id ? "ring-2 ring-accent-solid/40 ring-offset-2 ring-offset-ink-950" : "")}
            >
              <div className="flex flex-wrap items-start justify-between gap-3">
                <div className="min-w-0">
                  {/* Complainant — prominent, with contact info beneath. */}
                  <h2 className="t-sec">{r.parent_name ?? "—"}</h2>
                  <div className="mt-0.5 flex flex-wrap items-center gap-x-3 gap-y-0.5 text-sm">
                    {r.parent_phone ? (
                      <a href={`tel:${r.parent_phone}`} className="inline-flex items-center gap-1 font-medium text-accent hover:underline" dir="ltr"><Icon name="phone" />{r.parent_phone}</a>
                    ) : (
                      <span className="inline-flex items-center gap-1 text-faint"><Icon name="phone" />{t("prep.noPhone")}</span>
                    )}
                    {r.parent_email && (
                      <a href={`mailto:${r.parent_email}`} className="inline-flex min-w-0 items-center gap-1 truncate text-muted hover:text-accent"><Icon name="mail" />{r.parent_email}</a>
                    )}
                  </div>
                  {/* About a specific child → child name + the route they ride. */}
                  {r.student_name && (
                    <div className="mt-1.5 inline-flex flex-wrap items-center gap-x-2 gap-y-0.5 rounded-[6px] bg-sunken px-2.5 py-1 text-xs text-body">
                      <span>{t("prep.about")} <span className="font-semibold text-fg">{r.student_name}</span></span>
                      <span className="text-faint">·</span>
                      <span className="inline-flex items-center gap-1"><Icon name="bus" />{t("prep.route")}: <span className="text-fg">{r.student_route_name ?? t("parents.noRoute")}</span></span>
                    </div>
                  )}
                </div>
                <span
                  className={
                    "chip " +
                    (open ? "border-warn-line bg-warn-soft text-warn" : "border-accent-line bg-accent-soft text-accent")
                  }
                >
                  {open ? t("prep.open") : t("prep.resolved")}
                </span>
              </div>

              {/* Subject + message. */}
              <div className="mt-3 text-sm font-semibold text-fg">{r.subject}</div>
              <p className="mt-1 whitespace-pre-wrap rounded-[6px] bg-sunken px-3 py-2.5 text-sm text-fg">{r.message}</p>

              {open && (
                <div className="mt-4 flex justify-end">
                  <button
                    onClick={() => resolve(r)}
                    disabled={actioningId === r.id}
                    className="btn btn-primary disabled:opacity-50"
                  >
                    {t("prep.resolve")}
                  </button>
                </div>
              )}
            </div>
          );
        })}
      </div>
    </div>
  );
}
