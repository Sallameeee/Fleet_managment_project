"use client";

import { useCallback, useEffect, useState } from "react";
import { useParams, useRouter } from "next/navigation";
import Link from "next/link";
import {
  getOrganization,
  setOrganizationStatus,
  type OrganizationDetail,
} from "@/lib/api";
import { useT } from "@/lib/i18n";
import OrgEditForm from "@/components/OrgEditForm";
import LogoUploader from "@/components/LogoUploader";
import { adminOrgBranding, adminRemoveOrgLogo, adminUploadOrgLogo, type AdminOrgBranding } from "@/lib/api";
import StatusBadge from "@/components/StatusBadge";
import { PageHeader } from "@/components/ui";
import { ask } from "@/lib/confirm";

function money(n: number): string {
  return n.toLocaleString(undefined, { minimumFractionDigits: 2, maximumFractionDigits: 2 });
}

export default function OrganizationDetailPage() {
  const params = useParams<{ id: string }>();
  const id = params.id;
  const router = useRouter();
  const { t } = useT();

  const [org, setOrg] = useState<OrganizationDetail | null>(null);
  const [loading, setLoading] = useState(true);
  const [error, setError] = useState<string | null>(null);

  const [editOpen, setEditOpen] = useState(false);
  const [busyStatus, setBusyStatus] = useState(false);

  const load = useCallback(async () => {
    setLoading(true);
    setError(null);
    try {
      setOrg(await getOrganization(id));
    } catch (e) {
      setError(e instanceof Error ? e.message : t("common.loadFailed"));
    } finally {
      setLoading(false);
    }
  }, [id]);

  useEffect(() => {
    load();
  }, [load]);

  async function toggleStatus() {
    if (!org) return;
    const next = org.status === "active" ? "suspended" : "active";
    const verb = next === "suspended" ? t("orgs.suspend") : t("orgs.activate");
    if (!(await ask(`${verb} "${org.name}"? ${next === "suspended" ? t("orgsd.usersFrozen") : ""}`))) {
      return;
    }
    setBusyStatus(true);
    try {
      await setOrganizationStatus(id, next);
      await load();
    } catch (e) {
      alert(e instanceof Error ? e.message : t("common.failed"));
    } finally {
      setBusyStatus(false);
    }
  }

  if (loading) return <div className="text-muted">{t("common.loading")}</div>;
  if (error)
    return (
      <div>
        <Link href="/dashboard/organizations" className="text-sm text-muted hover:text-fg">
          ← {t("nav.organizations")}
        </Link>
        <div className="note note-bad mt-4">
          {error}
        </div>
      </div>
    );
  if (!org) return null;

  const suspended = org.status === "suspended" || org.status === "expired";

  return (
    <div className="space-y-6">
      <Link href="/dashboard/organizations" className="text-sm text-muted hover:text-fg">
        ← {t("nav.organizations")}
      </Link>

      {suspended && (
        <div className="note note-bad">
          {t("orgsd.bannerPre")} <strong><StatusBadge status={org.status} /></strong> {t("orgsd.bannerPost")}
        </div>
      )}

      <PageHeader
        title={org.name}
        meta={org.slug}
        actions={<><button
            onClick={() => setEditOpen(true)}
            className="btn btn-line"
          >
            {t("orgsd.editSubscription")}
          </button>
          <button
            onClick={toggleStatus}
            disabled={busyStatus}
            className={
              "rounded-lg px-4 py-2 text-sm font-medium text-fg disabled:opacity-60 " +
              (org.status === "active" ? "bg-bad-solid hover:bg-bad-solid/90" : "bg-accent-solid hover:bg-accent-solid/90")
            }
          >
            {org.status === "active" ? t("orgs.suspend") : t("orgs.activate")}
          </button></>}
      />

      {/* Info grid */}
      <div className="border-t border-line pt-4 grid grid-cols-2 gap-4 text-sm sm:p-5 md:grid-cols-4">
        <Info label={t("orgs.plan")} value={org.plan} />
        <Info label={t("orgs.module")} value={org.module === "transport" ? t("orgs.moduleTransport") : org.module === "school" ? t("orgs.moduleSchool") : t("orgs.moduleUniversity")} />
        <Info label={t("orgs.monthlyFee")} value={money(org.monthly_fee)} />
        <Info label={t("common.maxDevices")} value={String(org.max_devices)} />
        <Info label={t("orgs.expiry")} value={org.subscription_expiry ?? "—"} />
        <Info label={t("common.email")} value={org.email ?? "—"} />
        <Info label={t("common.phone")} value={org.phone ?? "—"} />
        <Info label={t("common.address")} value={org.address ?? "—"} />
        <Info label={t("orgsd.driversVehicles")} value={`${org.counts?.drivers ?? 0} / ${org.counts?.vehicles ?? 0}`} />
      </div>

      {/* Users */}
      <section>
        <h2 className="mb-2 t-sec">{t("nav.users")} ({org.profiles.length})</h2>
        <div className="tbl-wrap">
          <table className="tbl min-w-[520px]">
            <thead>
              <tr>
                <th>{t("common.name")}</th>
                <th>{t("common.username")}</th>
                <th>{t("common.role")}</th>
                <th>{t("common.activeHdr")}</th>
              </tr>
            </thead>
            <tbody className="divide-y divide-line">
              {org.profiles.map((p) => (
                <tr key={p.id}>
                  <td className="text-fg">{p.name}</td>
                  <td className="text-muted">{p.username}</td>
                  <td className="capitalize text-body">{p.role}</td>
                  <td>
                    <span className={p.is_active ? "text-accent" : "text-muted"}>
                      {p.is_active ? t("common.yes") : t("common.no")}
                    </span>
                  </td>
                </tr>
              ))}
              {org.profiles.length === 0 && (
                <tr>
                  <td colSpan={4} className="text-center text-muted">{t("common.none")}</td>
                </tr>
              )}
            </tbody>
          </table>
        </div>
      </section>

      {/* Vehicles */}
      <section>
        <h2 className="mb-2 t-sec">{t("nav.vehicles")} ({org.vehicles.length})</h2>
        <div className="tbl-wrap">
          <table className="tbl min-w-[520px]">
            <thead>
              <tr>
                <th>{t("vehicles.busNumber")}</th>
                <th>{t("vehicles.plate")}</th>
                <th>{t("common.activeHdr")}</th>
              </tr>
            </thead>
            <tbody className="divide-y divide-line">
              {org.vehicles.map((v) => (
                <tr key={v.id}>
                  <td className="text-fg">{v.bus_number}</td>
                  <td className="text-muted">{v.plate_number ?? "—"}</td>
                  <td>
                    <span className={v.is_active ? "text-accent" : "text-muted"}>
                      {v.is_active ? t("common.yes") : t("common.no")}
                    </span>
                  </td>
                </tr>
              ))}
              {org.vehicles.length === 0 && (
                <tr>
                  <td colSpan={3} className="text-center text-muted">{t("common.none")}</td>
                </tr>
              )}
            </tbody>
          </table>
        </div>
      </section>

      {/* Branding — the org logo (apps, dashboard, public page, PDFs). */}
      <AdminBranding orgId={id} />

      {/* Edit — shared sectioned, scrollable form (same as the list page). */}
      {editOpen && (
        <OrgEditForm
          org={org}
          onClose={() => setEditOpen(false)}
          onSaved={() => {
            setEditOpen(false);
            load();
          }}
        />
      )}
    </div>
  );
}

function Info({ label, value }: { label: string; value: string }) {
  return (
    <div>
      <div className="text-xs uppercase tracking-wide text-muted">{label}</div>
      <div className="mt-0.5 break-words capitalize text-fg">{value}</div>
    </div>
  );
}


function AdminBranding({ orgId }: { orgId: string }) {
  const { t } = useT();
  const [b, setB] = useState<AdminOrgBranding | null | undefined>(undefined);
  useEffect(() => {
    adminOrgBranding(orgId).then(setB).catch(() => setB(null));
  }, [orgId]);
  if (!b) return null; // loading, or an older backend without branding
  return (
    <section className="border-t border-line pt-4 space-y-3">
      <div>
        <h2 className="t-sec">{t("brand.title")}</h2>
        <p className="mt-1 text-sm text-muted">{t("brand.subtitle")}</p>
      </div>
      <LogoUploader
        currentUrl={b.org_logo_url}
        orgName={b.org_name}
        upload={(data, name) => adminUploadOrgLogo(orgId, data, name)}
        remove={() => adminRemoveOrgLogo(orgId)}
      />
    </section>
  );
}
