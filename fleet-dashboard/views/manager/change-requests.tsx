"use client";

import { useCallback, useEffect, useState } from "react";
import {
  listChangeRequests,
  decideChangeRequest,
  CapacityExceededError,
  type ManagerChangeRequest,
  type ChangeRequestBus,
} from "@/lib/manager";
import { useT } from "@/lib/i18n";
import { useIsSchool } from "@/lib/module";
import { useToast } from "@/lib/toast";
import { useFocusHighlight } from "@/lib/useFocusHighlight";
import Modal from "@/components/Modal";
import Icon from "@/components/Icon";
import { TZ } from "@/lib/time";
import { Empty, Ic, PageHeader } from "@/components/ui";

type Filter = "pending" | "approved" | "rejected" | "all";
const FILTERS: Filter[] = ["pending", "approved", "rejected", "all"];

export default function ManagerChangeRequestsPage() {
  const { t } = useT();
  const isSchool = useIsSchool();
  const toast = useToast();

  const [filter, setFilter] = useState<Filter>("pending"); // pending first by default
  const [rows, setRows] = useState<ManagerChangeRequest[]>([]);
  const [loading, setLoading] = useState(true);
  const [error, setError] = useState<string | null>(null);
  const [actioningId, setActioningId] = useState<string | null>(null);
  // The would-exceed confirmation (force override).
  const [forcing, setForcing] = useState<{ req: ManagerChangeRequest; message: string } | null>(null);

  const load = useCallback(async () => {
    setLoading(true);
    setError(null);
    try {
      setRows(await listChangeRequests(filter === "all" ? undefined : filter));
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
  const { focus, highlight } = useFocusHighlight("cr-", !loading);
  useEffect(() => {
    if (focus) setFilter("all"); // ensure the item is in view regardless of status
  }, [focus]);

  async function decide(req: ManagerChangeRequest, action: "approve" | "reject", force = false) {
    setActioningId(req.id);
    try {
      await decideChangeRequest(req.id, action, force);
      toast.success(action === "approve" ? t("cr.approved") : t("cr.rejected"));
      setForcing(null);
      await load();
    } catch (e) {
      if (e instanceof CapacityExceededError) {
        // Soft block: let the manager override with the numbers in hand.
        setForcing({ req, message: e.message });
      } else {
        toast.error(e instanceof Error ? e.message : t("common.failed"));
      }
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
        title={<>{t("cr.title")}</>}
        meta={loading ? t("common.loading") : t("cr.subtitle")}
        actions={<button onClick={load} className="btn btn-quiet btn-icon" title={t("common.reload")} aria-label={t("common.reload")}><Ic n="refresh" size={16} /></button>}
      />

      {/* Status filter */}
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
        <Empty title={t("cr.none")} />
      )}

      <div className="space-y-4">
        {rows.map((r) => (
          <div key={r.id} id={"cr-" + r.id} className={highlight === r.id ? "rounded-xl ring-2 ring-accent-solid/40 ring-offset-2 ring-offset-ink-950" : ""}>
            <RequestCard r={r} actioning={actioningId === r.id} onApprove={() => decide(r, "approve")} onReject={() => decide(r, "reject")} />
          </div>
        ))}
      </div>

      {/* Force-override confirmation when the requested bus would exceed capacity. */}
      <Modal open={forcing !== null} onClose={() => setForcing(null)} title={t("cr.forceTitle")}>
        {forcing && (
          <div className="space-y-4">
            <div className="note note-warn">
              {forcing.message}
            </div>
            <p className="text-sm text-body">
              {forcing.req.student_name ?? "—"} · {forcing.req.requested_bus?.route_name ?? "—"}
              {forcing.req.requested_bus?.vehicle_bus_number ? ` · ${forcing.req.requested_bus.vehicle_bus_number}` : ""}
            </p>
            <div className="flex justify-end gap-2">
              <button
                onClick={() => setForcing(null)}
                className="btn btn-line"
              >
                {t("cr.forceCancel")}
              </button>
              <button
                type="button"
                disabled={actioningId === forcing.req.id}
                onClick={() => decide(forcing.req, "approve", true)}
                className="rounded-lg bg-warn-solid px-5 py-2 text-sm font-medium text-on-accent transition-colors hover:bg-warn-solid/90 disabled:opacity-50"
              >
                {t("cr.forceConfirm")}
              </button>
            </div>
          </div>
        )}
      </Modal>
    </div>
  );
}

function RequestCard({
  r,
  actioning,
  onApprove,
  onReject,
}: {
  r: ManagerChangeRequest;
  actioning: boolean;
  onApprove: () => void;
  onReject: () => void;
}) {
  const { t } = useT();
  const pending = r.status === "pending";

  const dateLabel = (() => {
    const d = new Date(r.request_date);
    return Number.isNaN(d.getTime()) ? r.request_date : d.toLocaleDateString(undefined, { weekday: "short", month: "short", day: "numeric", timeZone: TZ });
  })();

  const statusChip = {
    approved: { cls: "border-accent-line bg-accent-soft text-accent", label: t("cr.statusApproved") },
    rejected: { cls: "border-bad-line bg-bad-soft text-bad", label: t("cr.statusRejected") },
    pending: { cls: "border-warn-line bg-warn-soft text-warn", label: t("cr.statusPending") },
  }[r.status];

  return (
    <div className="border-t border-line pt-4">
      <div className="flex flex-wrap items-start justify-between gap-3">
        <div>
          <h2 className="t-sec">{r.student_name ?? "—"}</h2>
          <p className="text-sm text-muted">
            {t("cr.requestedBy")} <span className="text-body">{r.parent_email ?? "—"}</span>
          </p>
          <p className="mt-1 text-sm text-muted">
            {t("cr.forDate")} <span className="text-fg">{dateLabel}</span>
            {r.requested_stop ? (
              <>
                {" · "}
                {t("cr.dropOff")}: <span className="text-fg">{r.requested_stop}</span>
              </>
            ) : null}
          </p>
        </div>
        <span className={"chip " + statusChip.cls}>{statusChip.label}</span>
      </div>

      {/* Before/after capacity on both buses */}
      <div className="mt-4 grid gap-3 sm:grid-cols-2">
        <BusPanel title={t("cr.currentBus")} bus={r.current_bus} tone="leaving" />
        <BusPanel title={t("cr.requestedBus")} bus={r.requested_bus} tone="joining" />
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

function BusPanel({ title, bus, tone }: { title: string; bus: ChangeRequestBus | null; tone: "leaving" | "joining" }) {
  const { t } = useT();
  if (!bus) return null;
  const arrowColor = tone === "joining" ? "text-accent" : "text-muted";
  return (
    <div className="rounded-[6px] bg-sunken p-3">
      <div className="flex items-center justify-between">
        <span className="text-sm font-semibold text-fg">{bus.route_name ?? "—"}</span>
        {bus.vehicle_bus_number ? <span className="inline-flex items-center gap-1 text-xs text-muted"><Icon name="bus" />{bus.vehicle_bus_number}</span> : null}
      </div>
      <p className="mt-0.5 text-xs uppercase tracking-wide text-muted">{title}</p>

      <div className="mt-2 flex items-baseline gap-2">
        <span className="text-2xl font-bold text-fg">{bus.count_now}</span>
        <span className={"text-sm " + arrowColor}>→</span>
        <span className="text-2xl font-bold text-fg">{bus.count_after}</span>
        <span className="text-xs text-muted">
          {t("cr.now")} → {t("cr.after")}
        </span>
      </div>

      <div className="mt-1.5 text-xs">
        {bus.capacity === null ? (
          <span className="text-muted">{t("cr.noCapacity")}</span>
        ) : bus.would_exceed ? (
          <span className="inline-flex items-center gap-1 rounded-md border border-bad-line bg-bad-soft px-2 py-0.5 font-semibold text-bad">
            <Icon name="warning" className="me-1" />{t("cr.full")} ({bus.count_after}/{bus.capacity})
          </span>
        ) : (
          <span className="text-muted">
            {bus.capacity} {t("cr.capacity")} ·{" "}
            <span className={bus.seats_free_after !== null && bus.seats_free_after <= 2 ? "text-warn" : "text-accent"}>
              {bus.seats_free_after} {t("cr.seatsFree")}
            </span>
          </span>
        )}
      </div>
    </div>
  );
}
