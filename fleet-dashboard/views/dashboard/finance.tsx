"use client";

import { useEffect, useState } from "react";
import { getFinance, type FinanceSummary } from "@/lib/api";
import { useT } from "@/lib/i18n";
import StatusBadge from "@/components/StatusBadge";

function money(n: number): string {
  return n.toLocaleString(undefined, { minimumFractionDigits: 2, maximumFractionDigits: 2 });
}

function Card({ label, value, accent }: { label: string; value: number; accent?: string }) {
  return (
    <div className="border-t border-line pt-4">
      <div className="text-sm text-muted">{label}</div>
      <div className={`mt-1 text-2xl font-semibold ${accent ?? "text-fg"}`}>{money(value)}</div>
    </div>
  );
}

export default function FinancePage() {
  const { t } = useT();
  const [data, setData] = useState<FinanceSummary | null>(null);
  const [loading, setLoading] = useState(true);
  const [error, setError] = useState<string | null>(null);

  useEffect(() => {
    let active = true;
    getFinance()
      .then((d) => {
        if (active) setData(d);
      })
      .catch((e) => {
        if (active) setError(e instanceof Error ? e.message : t("common.loadFailed"));
      })
      .finally(() => {
        if (active) setLoading(false);
      });
    return () => {
      active = false;
    };
  }, []);

  return (
    <div>
      <h1 className="t-page mb-1">{t("nav.finance")}</h1>
      <p className="mb-6 text-sm text-muted">{t("finance.subtitle")}</p>

      {error && (
        <div className="note note-bad mb-4">
          {error}
        </div>
      )}
      {loading && <div className="text-muted">{t("common.loading")}</div>}

      {data && (
        <>
          <div className="mb-6 grid grid-cols-1 gap-4 sm:grid-cols-3">
            <Card label={t("finance.totalExpected")} value={data.totals.expected} />
            <Card label={t("finance.totalCollected")} value={data.totals.collected} accent="text-accent" />
            <Card
              label={t("finance.totalOutstanding")}
              value={data.totals.outstanding}
              accent={data.totals.outstanding > 0 ? "text-warn" : "text-fg"}
            />
          </div>

          <div className="tbl-wrap">
            <table className="tbl min-w-[720px]">
              <thead>
                <tr>
                  <th>{t("common.organization")}</th>
                  <th>{t("common.status")}</th>
                  <th>{t("orgs.monthlyFee")}</th>
                  <th>{t("finance.expected")}</th>
                  <th>{t("finance.collected")}</th>
                  <th>{t("finance.outstanding")}</th>
                </tr>
              </thead>
              <tbody className="divide-y divide-line">
                {data.organizations.map((r) => (
                  <tr key={r.id} className="hover:bg-hover">
                    <td className="text-fg">{r.name}</td>
                    <td>
                      <StatusBadge status={r.status} />
                    </td>
                    <td className="text-body">{money(r.monthly_fee)}</td>
                    <td className="text-body">{money(r.expected)}</td>
                    <td className="text-accent">{money(r.collected)}</td>
                    <td
                      className={`px-4 py-3 font-medium ${
                        r.outstanding > 0 ? "text-warn" : "text-muted"
                      }`}
                    >
                      {money(r.outstanding)}
                    </td>
                  </tr>
                ))}
              </tbody>
            </table>
          </div>
        </>
      )}
    </div>
  );
}
