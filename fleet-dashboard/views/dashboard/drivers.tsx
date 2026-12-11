"use client";

import { useEffect, useState } from "react";
import { listAllDrivers, type AdminDriver } from "@/lib/api";
import { useT } from "@/lib/i18n";
import StatusBadge from "@/components/StatusBadge";
import Modal from "@/components/Modal";
import Icon from "@/components/Icon";
import AccountAccess from "@/components/AccountAccess";

export default function DriversPage() {
  const { t } = useT();
  const [drivers, setDrivers] = useState<AdminDriver[]>([]);
  const [loading, setLoading] = useState(true);
  const [error, setError] = useState<string | null>(null);
  const [access, setAccess] = useState<AdminDriver | null>(null);

  useEffect(() => {
    let active = true;
    listAllDrivers()
      .then((d) => {
        if (active) setDrivers(d);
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
      <h1 className="t-page mb-1">{t("nav.drivers")}</h1>
      <p className="mb-6 text-sm text-muted">
        {loading ? t("common.loading") : `${drivers.length}`}
      </p>

      {error && (
        <div className="note note-bad mb-4">
          {error}
        </div>
      )}

      <div className="tbl-wrap">
        <table className="tbl min-w-[760px]">
          <thead>
            <tr>
              <th>{t("common.driver")}</th>
              <th>{t("common.username")}</th>
              <th>{t("common.organization")}</th>
              <th>{t("common.status")}</th>
              <th>{t("summary.online")}</th>
              <th>{t("drivers.currentVehicle")}</th>
              <th className="text-end">{t("common.actions")}</th>
            </tr>
          </thead>
          <tbody className="divide-y divide-line">
            {!loading && drivers.length === 0 && !error && (
              <tr>
                <td colSpan={7} className="text-center text-muted">
                  {t("common.none")}
                </td>
              </tr>
            )}
            {drivers.map((d) => (
              <tr key={d.id} className="hover:bg-hover">
                <td className="text-fg">{d.name}</td>
                <td className="text-muted">{d.username}</td>
                <td className="text-fg">{d.org_name ?? "—"}</td>
                <td>
                  <StatusBadge status={d.is_active ? "active" : "inactive"} />
                </td>
                <td>
                  {d.online ? (
                    <span className="inline-flex items-center gap-1.5 text-accent">
                      <span className="h-2 w-2 rounded-full bg-accent" />
                      {t("common.online")}
                    </span>
                  ) : (
                    <span className="text-muted">—</span>
                  )}
                </td>
                <td className="text-body">{d.current_vehicle ?? "—"}</td>
                <td className="text-end">
                  <button
                    onClick={() => setAccess(d)}
                    title={t("account.signIn")}
                    aria-label={t("account.signIn")}
                    className="rounded-md border border-line-strong p-1.5 text-body hover:border-accent-solid hover:text-fg"
                  >
                    <Icon name="lock" />
                  </button>
                </td>
              </tr>
            ))}
          </tbody>
        </table>
      </div>

      <Modal open={access !== null} onClose={() => setAccess(null)} title={access ? `${t("account.signIn")} · ${access.name}` : ""}>
        {access && <AccountAccess accountId={access.id} name={access.name} scope="admin" />}
      </Modal>
    </div>
  );
}
