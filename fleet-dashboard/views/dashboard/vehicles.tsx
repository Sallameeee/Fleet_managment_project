"use client";

import { useEffect, useState } from "react";
import { listAllVehicles, type AdminVehicle } from "@/lib/api";
import { useT } from "@/lib/i18n";

export default function VehiclesPage() {
  const { t } = useT();
  const [vehicles, setVehicles] = useState<AdminVehicle[]>([]);
  const [loading, setLoading] = useState(true);
  const [error, setError] = useState<string | null>(null);

  useEffect(() => {
    let active = true;
    listAllVehicles()
      .then((v) => {
        if (active) setVehicles(v);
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
      <h1 className="t-page mb-1">{t("nav.vehicles")}</h1>
      <p className="mb-6 text-sm text-muted">
        {loading ? t("common.loading") : `${vehicles.length}`}
      </p>

      {error && (
        <div className="note note-bad mb-4">
          {error}
        </div>
      )}

      <div className="tbl-wrap">
        <table className="tbl min-w-[640px]">
          <thead>
            <tr>
              <th>{t("common.organization")}</th>
              <th>{t("vehicles.busNumber")}</th>
              <th>{t("vehicles.plate")}</th>
              <th>{t("common.active")}</th>
              <th>{t("summary.online")}</th>
            </tr>
          </thead>
          <tbody className="divide-y divide-line">
            {!loading && vehicles.length === 0 && !error && (
              <tr>
                <td colSpan={5} className="text-center text-muted">
                  {t("common.none")}
                </td>
              </tr>
            )}
            {vehicles.map((v) => (
              <tr key={v.id} className="hover:bg-hover">
                <td className="text-fg">{v.org_name ?? "—"}</td>
                <td className="text-fg">{v.bus_number}</td>
                <td className="text-muted">{v.plate_number ?? "—"}</td>
                <td>
                  <span className={v.is_active ? "text-accent" : "text-muted"}>
                    {v.is_active ? t("common.active") : t("common.inactive")}
                  </span>
                </td>
                <td>
                  {v.has_active_trip ? (
                    <span className="inline-flex items-center gap-1.5 text-accent">
                      <span className="h-2 w-2 rounded-full bg-accent" />
                      {t("common.online")}
                    </span>
                  ) : (
                    <span className="text-muted">—</span>
                  )}
                </td>
              </tr>
            ))}
          </tbody>
        </table>
      </div>
    </div>
  );
}
