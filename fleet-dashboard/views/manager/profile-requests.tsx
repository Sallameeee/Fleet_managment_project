"use client";

import { useCallback, useEffect, useState } from "react";
import {
  listProfileRequests,
  decideProfileRequest,
  type ManagerProfileRequest,
  type ProfileFields,
} from "@/lib/manager";
import { useT } from "@/lib/i18n";
import { useIsSchool } from "@/lib/module";
import { useToast } from "@/lib/toast";
import { useFocusHighlight } from "@/lib/useFocusHighlight";
import { Empty, Ic, PageHeader } from "@/components/ui";

type Filter = "pending" | "approved" | "rejected" | "all";
const FILTERS: Filter[] = ["pending", "approved", "rejected", "all"];

export default function ManagerProfileRequestsPage() {
  const { t } = useT();
  const isSchool = useIsSchool();
  const toast = useToast();

  const [filter, setFilter] = useState<Filter>("pending");
  const [rows, setRows] = useState<ManagerProfileRequest[]>([]);
  const [loading, setLoading] = useState(true);
  const [error, setError] = useState<string | null>(null);
  const [actioningId, setActioningId] = useState<string | null>(null);

  const load = useCallback(async () => {
    setLoading(true);
    setError(null);
    try {
      setRows(await listProfileRequests(filter === "all" ? undefined : filter));
    } catch (e) {
      setError(e instanceof Error ? e.message : t("common.loadFailed"));
    } finally {
      setLoading(false);
    }
    // eslint-disable-next-line react-hooks/exhaustive-deps
  }, [filter]);

  useEffect(() => {
    if (isSchool) load();
  }, [isSchool, load]);

  // Jump to a specific request when arriving from a notification (?focus=<id>).
  const { focus, highlight } = useFocusHighlight("pr-", !loading);
  useEffect(() => {
    if (focus) setFilter("all");
  }, [focus]);

  async function decide(r: ManagerProfileRequest, action: "approve" | "reject") {
    setActioningId(r.id);
    try {
      await decideProfileRequest(r.id, action);
      toast.success(action === "approve" ? t("pr.approved") : t("pr.rejected"));
      await load();
    } catch (e) {
      toast.error(e instanceof Error ? e.message : t("common.failed"));
    } finally {
      setActioningId(null);
    }
  }

  if (!isSchool) {
    return <div className="text-sm text-muted">This page is only available for school organizations.</div>;
  }

  return (
    <div>
      <PageHeader
        title={<>{t("pr.title")}</>}
        meta={loading ? t("common.loading") : t("pr.subtitle")}
        actions={<button onClick={load} className="btn btn-quiet btn-icon" title={t("common.reload")} aria-label={t("common.reload")}><Ic n="refresh" size={16} /></button>}
      />

      <div className="seg mb-5">
        {FILTERS.map((f) => (
          <button key={f} onClick={() => setFilter(f)} aria-pressed={filter === f}>
            {f === "all" ? t("cr.filterAll") : f === "pending" ? t("cr.statusPending") : f === "approved" ? t("cr.statusApproved") : t("cr.statusRejected")}
          </button>
        ))}
      </div>

      {error && (
        <div className="note note-bad mb-4">
          {error} <button onClick={load} className="link">{t("common.retry")}</button>
        </div>
      )}

      {!loading && rows.length === 0 && !error && (
        <Empty title={t("pr.none")} />
      )}

      <div className="space-y-4">
        {rows.map((r) => (
          <div key={r.id} id={"pr-" + r.id} className={highlight === r.id ? "rounded-xl ring-2 ring-accent-solid/40 ring-offset-2 ring-offset-ink-950" : ""}>
            <ProfileRequestCard r={r} actioning={actioningId === r.id} onApprove={() => decide(r, "approve")} onReject={() => decide(r, "reject")} />
          </div>
        ))}
      </div>
    </div>
  );
}

function ProfileRequestCard({
  r,
  actioning,
  onApprove,
  onReject,
}: {
  r: ManagerProfileRequest;
  actioning: boolean;
  onApprove: () => void;
  onReject: () => void;
}) {
  const { t } = useT();
  const pending = r.status === "pending";

  const statusChip = {
    approved: { cls: "border-accent-line bg-accent-soft text-accent", label: t("cr.statusApproved") },
    rejected: { cls: "border-bad-line bg-bad-soft text-bad", label: t("cr.statusRejected") },
    pending: { cls: "border-warn-line bg-warn-soft text-warn", label: t("cr.statusPending") },
  }[r.status];

  // Only the fields the parent actually asked to change (proposed != null).
  const changes = (
    [
      { key: "name", label: t("pr.field.name") },
      { key: "phone", label: t("pr.field.phone") },
      { key: "email", label: t("pr.field.email") },
    ] as { key: keyof ProfileFields; label: string }[]
  ).filter((f) => r.proposed[f.key] != null && r.proposed[f.key] !== "");

  return (
    <div className="border-t border-line pt-4">
      <div className="flex flex-wrap items-start justify-between gap-3">
        <h2 className="t-sec">{r.current.name ?? r.current.email ?? "—"}</h2>
        <span className={"chip " + statusChip.cls}>{statusChip.label}</span>
      </div>

      <div className="mt-3 space-y-2">
        {changes.map((f) => (
          <div key={f.key} className="rounded-[6px] bg-sunken px-3 py-2 text-sm">
            <div className="text-xs uppercase tracking-wide text-muted">{f.label}</div>
            <div className="mt-1 flex flex-wrap items-center gap-2">
              <span className="text-muted line-through">{r.current[f.key] ?? "—"}</span>
              <span className="text-accent">→</span>
              <span className="font-semibold text-fg">{r.proposed[f.key]}</span>
            </div>
          </div>
        ))}
      </div>

      {pending && (
        <div className="mt-4 flex justify-end gap-2">
          <button
            onClick={onReject}
            disabled={actioning}
            className="btn btn-danger-line disabled:opacity-50"
          >
            {t("cr.reject")}
          </button>
          <button
            onClick={onApprove}
            disabled={actioning}
            className="btn btn-primary disabled:opacity-50"
          >
            {t("cr.approve")}
          </button>
        </div>
      )}
    </div>
  );
}
