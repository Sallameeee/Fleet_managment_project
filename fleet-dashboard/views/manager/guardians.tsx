"use client";

// Family sharing (School, riders app part 2): who else follows each child.
// A parent invites a second parent or another family member from the app with
// a one-time code tied to that person's e-mail; the parent stays in charge and
// can change what they may do or end it. The office sees every link here and
// can end one (for example when custody changes).

import { useCallback, useEffect, useMemo, useState } from "react";
import { useT } from "@/lib/i18n";
import { useIsSchool } from "@/lib/module";
import { useToast } from "@/lib/toast";
import { ask } from "@/lib/confirm";
import { fmtDate } from "@/lib/time";
import { listGuardians, removeGuardian, type OfficeGuardian } from "@/lib/riderOffice";
import { Empty, Ic, PageHeader } from "@/components/ui";

export default function ManagerGuardiansPage() {
  const { t, lang } = useT();
  const isSchool = useIsSchool();
  const toast = useToast();
  const [rows, setRows] = useState<OfficeGuardian[]>([]);
  const [ready, setReady] = useState(true);
  const [loading, setLoading] = useState(true);
  const [error, setError] = useState<string | null>(null);
  const [busy, setBusy] = useState<string | null>(null);
  const [q, setQ] = useState("");

  const load = useCallback(async () => {
    setLoading(true);
    setError(null);
    try {
      const res = await listGuardians();
      setRows(res.links ?? []);
      setReady(res.ready !== false);
    } catch (e) {
      setError(e instanceof Error ? e.message : t("common.loadFailed"));
    } finally {
      setLoading(false);
    }
    // eslint-disable-next-line react-hooks/exhaustive-deps
  }, []);

  useEffect(() => {
    if (isSchool) load();
  }, [isSchool, load]);

  const shown = useMemo(() => {
    const n = q.trim().toLowerCase();
    if (!n) return rows;
    return rows.filter((r) => `${r.student ?? ""} ${r.guardian ?? ""} ${r.guardian_email ?? ""} ${r.invited_by ?? ""} ${r.class_name ?? ""}`.toLowerCase().includes(n));
  }, [rows, q]);

  async function remove(r: OfficeGuardian) {
    const ok = await ask(t("gd.removeAsk").replace("{who}", r.guardian ?? r.guardian_email ?? "—").replace("{child}", r.student ?? "—"), { action: t("gd.remove"), danger: true });
    if (!ok) return;
    setBusy(r.id);
    try {
      await removeGuardian(r.id);
      toast.success(t("gd.removed"));
      await load();
    } catch (e) {
      toast.error(e instanceof Error ? e.message : t("common.failed"));
    } finally {
      setBusy(null);
    }
  }

  if (!isSchool) {
    return <div className="text-sm text-muted">{t("gd.schoolOnly")}</div>;
  }

  return (
    <div>
      <PageHeader
        title={<>{t("gd.title")}</>}
        meta={loading ? t("common.loading") : t("gd.subtitle")}
        actions={<button onClick={load} className="btn btn-quiet btn-icon" title={t("common.reload")} aria-label={t("common.reload")}><Ic n="refresh" size={16} /></button>}
      />

      {!ready && <div className="note note-warn mb-4">{t("ab.notReady")}</div>}

      {rows.length > 6 && (
        <div className="mb-4 max-w-sm">
          <input value={q} onChange={(e) => setQ(e.target.value)} placeholder={t("gd.search")} className="input w-full" aria-label={t("gd.search")} />
        </div>
      )}

      {error && (
        <div className="note note-bad mb-4">
          {error} <button onClick={load} className="link">{t("common.retry")}</button>
        </div>
      )}

      {!loading && !error && shown.length === 0 && <Empty title={t("gd.none")}>{t("gd.noneHelp")}</Empty>}

      {shown.length > 0 && (
        <div className="tbl-wrap">
          <table className="tbl min-w-[760px]">
            <thead>
              <tr>
                <th>{t("gd.col.child")}</th>
                <th>{t("gd.col.member")}</th>
                <th>{t("gd.col.can")}</th>
                <th>{t("gd.col.invitedBy")}</th>
                <th />
              </tr>
            </thead>
            <tbody>
              {shown.map((r) => (
                <tr key={r.id}>
                  <td>
                    <span className="main block"><bdi>{r.student ?? "—"}</bdi></span>
                    {(r.grade || r.class_name) && <span className="sub">{[r.grade, r.class_name].filter(Boolean).join(" · ")}</span>}
                  </td>
                  <td>
                    <span className="main block"><bdi>{r.guardian ?? "—"}</bdi>{r.relation && <span className="ms-2 text-xs font-normal text-muted">{t(`gd.rel.${r.relation}`)}</span>}</span>
                    {r.guardian_email && <span className="sub" dir="ltr">{r.guardian_email}</span>}
                  </td>
                  <td>
                    <span className="flex flex-wrap gap-1">
                      <span className="chip border-line text-body">{t("gd.can.follow")}</span>
                      {r.permissions?.absences && <span className="chip border-accent-line bg-accent-soft text-accent">{t("gd.can.absences")}</span>}
                      {r.permissions?.requests && <span className="chip border-accent-line bg-accent-soft text-accent">{t("gd.can.requests")}</span>}
                    </span>
                  </td>
                  <td>
                    <span className="block text-body"><bdi>{r.invited_by ?? "—"}</bdi></span>
                    {r.since && <span className="sub">{fmtDate(r.since, lang)}</span>}
                  </td>
                  <td>
                    <div className="flex justify-end">
                      <button onClick={() => remove(r)} disabled={busy === r.id} className="btn btn-danger-line btn-sm disabled:opacity-50">{t("gd.remove")}</button>
                    </div>
                  </td>
                </tr>
              ))}
            </tbody>
          </table>
        </div>
      )}

      <p className="mt-8 max-w-[70ch] text-xs leading-relaxed text-muted">{t("gd.footer")}</p>
    </div>
  );
}
