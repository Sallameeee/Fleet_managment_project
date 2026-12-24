"use client";

import { useCallback, useEffect, useState } from "react";
import { useRouter } from "next/navigation";
import {
  listOrganizations,
  createOrganization,
  getOrganization,
  deleteOrganization,
  impersonateOrganization,
  type Organization,
  type CreateOrgInput,
  type OrgProfile,
} from "@/lib/api";
import { startImpersonation } from "@/lib/manager";
import { useT } from "@/lib/i18n";
import Button from "@/components/Button";
import Input from "@/components/Input";
import Modal from "@/components/Modal";
import OrgEditForm from "@/components/OrgEditForm";
import { FormSection, ModuleFeaturesSection } from "@/components/OrgFormSections";
import StatusBadge from "@/components/StatusBadge";
import { Ic, Menu, PageHeader } from "@/components/ui";

const EMPTY_FORM = {
  name: "",
  username: "",
  password: "",
  address: "",
  email: "",
  phone: "",
  plan: "basic",
  module: "university",
  enabled_features: [] as string[],
  max_devices: "10",
  monthly_fee: "0",
  subscription_expiry: "",
};

function money(n: number): string {
  return n.toLocaleString(undefined, { minimumFractionDigits: 2, maximumFractionDigits: 2 });
}

export default function OrganizationsPage() {
  const router = useRouter();
  const { t } = useT();
  const [orgs, setOrgs] = useState<Organization[]>([]);
  const [loading, setLoading] = useState(true);
  const [error, setError] = useState<string | null>(null);

  // Create
  const [modalOpen, setModalOpen] = useState(false);
  const [form, setForm] = useState({ ...EMPTY_FORM });
  const [creating, setCreating] = useState(false);
  const [createError, setCreateError] = useState<string | null>(null);
  const [createdLogin, setCreatedLogin] = useState<string | null>(null);

  // Edit (opens the same sectioned form used on the detail page)
  const [editOrg, setEditOrg] = useState<Organization | null>(null);

  // View drivers/users
  const [viewOrg, setViewOrg] = useState<Organization | null>(null);
  const [viewMode, setViewMode] = useState<"drivers" | "users">("drivers");
  const [viewRows, setViewRows] = useState<OrgProfile[] | null>(null);
  const [viewError, setViewError] = useState<string | null>(null);

  // Delete + impersonate
  const [deleteOrg, setDeleteOrg] = useState<Organization | null>(null);
  const [confirmText, setConfirmText] = useState("");
  const [deleting, setDeleting] = useState(false);
  const [deleteError, setDeleteError] = useState<string | null>(null);
  const [impersonatingId, setImpersonatingId] = useState<string | null>(null);

  const load = useCallback(async () => {
    setLoading(true);
    setError(null);
    try {
      setOrgs(await listOrganizations());
    } catch (e) {
      setError(e instanceof Error ? e.message : t("common.loadFailed"));
    } finally {
      setLoading(false);
    }
  }, []);

  useEffect(() => {
    load();
  }, [load]);

  function openModal() {
    setForm({ ...EMPTY_FORM });
    setCreateError(null);
    setCreatedLogin(null);
    setModalOpen(true);
  }

  function update(field: keyof typeof EMPTY_FORM, value: string) {
    setForm((f) => ({ ...f, [field]: value }));
  }

  async function handleCreate(e: React.FormEvent) {
    e.preventDefault();
    setCreating(true);
    setCreateError(null);
    setCreatedLogin(null);
    try {
      const payload: CreateOrgInput = {
        name: form.name.trim(),
        username: form.username.trim(),
        password: form.password,
        plan: form.plan as CreateOrgInput["plan"],
        module: form.module as CreateOrgInput["module"],
        enabled_features: form.enabled_features,
        max_devices: Number(form.max_devices) || 0,
        monthly_fee: Number(form.monthly_fee) || 0,
      };
      if (form.address.trim()) payload.address = form.address.trim();
      if (form.email.trim()) payload.email = form.email.trim();
      if (form.phone.trim()) payload.phone = form.phone.trim();
      if (form.subscription_expiry) payload.subscription_expiry = form.subscription_expiry;

      const result = await createOrganization(payload);
      setCreatedLogin(result.owner.login);
      await load();
    } catch (e) {
      setCreateError(e instanceof Error ? e.message : t("common.failed"));
    } finally {
      setCreating(false);
    }
  }

  async function openView(org: Organization, mode: "drivers" | "users") {
    setViewOrg(org);
    setViewMode(mode);
    setViewRows(null);
    setViewError(null);
    try {
      const detail = await getOrganization(org.id);
      const rows =
        mode === "drivers"
          ? detail.profiles.filter((p) => p.role === "driver")
          : detail.profiles.filter((p) => p.role !== "driver");
      setViewRows(rows);
    } catch (e) {
      setViewError(e instanceof Error ? e.message : t("common.loadFailed"));
    }
  }

  async function handleImpersonate(org: Organization) {
    setImpersonatingId(org.id);
    try {
      const res = await impersonateOrganization(org.id);
      startImpersonation(res.access_token, res.impersonation);
      // Full navigation so the manager layout reads the new session cleanly.
      window.location.assign(org.module === "transport" ? "/transport/today" : "/manager/today");
    } catch (e) {
      alert(e instanceof Error ? e.message : t("common.failed"));
      setImpersonatingId(null);
    }
  }

  async function handleDelete() {
    if (!deleteOrg) return;
    setDeleting(true);
    setDeleteError(null);
    try {
      await deleteOrganization(deleteOrg.id);
      setDeleteOrg(null);
      setConfirmText("");
      await load();
    } catch (e) {
      setDeleteError(e instanceof Error ? e.message : t("common.failed"));
    } finally {
      setDeleting(false);
    }
  }

  return (
    <div>
      <PageHeader
        title={t("nav.organizations")}
        meta={<>{loading ? t("common.loading") : `${orgs.length} ${t("orgs.total")}`}</>}
      />

      {error && (
        <div className="note note-bad mb-4">
          {error} <button onClick={load} className="underline hover:text-bad">{t("common.retry")}</button>
        </div>
      )}

      <div className="tbl-wrap">
        <table className="tbl min-w-[860px]">
          <thead>
            <tr>
              <th>{t("common.name")}</th>
              <th>{t("common.status")}</th>
              <th>{t("orgs.module")} · {t("orgs.plan")}</th>
              <th className="!text-end">{t("orgs.monthlyFee")} · {t("orgs.expiry")}</th>
              <th className="w-[1%]"><span className="sr-only">{t("common.actions")}</span></th>
            </tr>
          </thead>
          <tbody>
            {loading && (
              <tr><td colSpan={5} className="text-center text-muted">{t("common.loading")}</td></tr>
            )}
            {!loading && orgs.length === 0 && !error && (
              <tr><td colSpan={5} className="text-center text-muted">{t("common.none")}</td></tr>
            )}
            {orgs.map((o) => (
              <tr
                key={o.id}
                onClick={() => router.push(`/dashboard/organizations/${o.id}`)}
                className="cursor-pointer hover:bg-hover"
              >
                <td>
                  <div className="font-medium text-fg">
                    {o.name}
                    {o.is_demo && <span title={t("demo.badgeHelp")} className="chip chip-warn ms-2">{t("demo.badge")}</span>}
                  </div>
                  <div className="text-xs text-muted">{o.slug}</div>
                </td>
                <td><StatusBadge status={o.status} /></td>
                <td>
                  <ModuleBadge module={o.module} />
                  <span className="sub capitalize">{o.plan}</span>
                </td>
                <td className="num">
                  {money(o.monthly_fee)}
                  <span className="sub tnum">{o.subscription_expiry ?? "–"}</span>
                </td>
                <td onClick={(e) => e.stopPropagation()}>
                  <div className="flex items-center justify-end gap-1 whitespace-nowrap">
                    <button onClick={() => handleImpersonate(o)} title={t("orgs.loginAs")} className="btn btn-line btn-sm" disabled={impersonatingId === o.id}>
                      <Ic n="out" size={14} className="rtl:-scale-x-100" />
                      {impersonatingId === o.id ? "…" : t("orgs.login")}
                    </button>
                    <Menu
                      label={t("common.actions")}
                      items={[
                        { label: t("orgs.editOrg"), icon: "edit", onClick: () => setEditOrg(o) },
                        { label: t("orgs.viewDrivers"), icon: "person", onClick: () => openView(o, "drivers") },
                        { label: t("orgs.viewUsers"), icon: "people", onClick: () => openView(o, "users") },
                        "line",
                        { label: t("orgs.deleteOrg"), icon: "trash", danger: true, onClick: () => { setDeleteOrg(o); setConfirmText(""); setDeleteError(null); } },
                      ]}
                    />
                  </div>
                </td>
              </tr>
            ))}
          </tbody>
        </table>
      </div>

      {/* View drivers/users */}
      <Modal
        open={viewOrg !== null}
        onClose={() => setViewOrg(null)}
        title={viewOrg ? `${viewOrg.name} — ${viewMode === "drivers" ? t("nav.drivers") : t("nav.users")}` : ""}
      >
        {viewError && <div className="text-sm text-bad">{viewError}</div>}
        {!viewError && viewRows === null && <div className="text-muted">{t("common.loading")}</div>}
        {viewRows && viewRows.length === 0 && (
          <div className="text-muted">{t("orgs.noneInOrg")}</div>
        )}
        {viewRows && viewRows.length > 0 && (
          <ul className="divide-y divide-line">
            {viewRows.map((p) => (
              <li key={p.id} className="flex items-center justify-between py-2 text-sm">
                <span className="text-fg">{p.name}</span>
                <span className="text-muted">
                  {p.username} · <span className="capitalize">{p.role}</span>
                  {p.is_active ? "" : " · inactive"}
                </span>
              </li>
            ))}
          </ul>
        )}
      </Modal>

      {/* Strong delete confirm */}
      <Modal open={deleteOrg !== null} onClose={() => setDeleteOrg(null)} title={t("orgs.deleteOrgTitle")}>
        {deleteOrg && (
          <div className="space-y-4">
            <div className="note note-bad">
              {t("orgs.deleteWarnPre")} <strong>{deleteOrg.name}</strong> {t("orgs.deleteWarnPost")}
            </div>
            <label className="block text-sm">
              <span className="mb-1.5 block text-body">
                {t("orgs.deleteTypePre")} <span className="tnum text-fg">{deleteOrg.name}</span> {t("orgs.deleteTypePost")}
              </span>
              <input
                value={confirmText}
                onChange={(e) => setConfirmText(e.target.value)}
                className="field"
              />
            </label>
            {deleteError && <div className="text-sm text-bad">{deleteError}</div>}
            <div className="flex justify-end gap-2">
              <button
                onClick={() => setDeleteOrg(null)}
                className="btn btn-line"
              >
                {t("common.cancel")}
              </button>
              <button
                onClick={handleDelete}
                disabled={confirmText !== deleteOrg.name || deleting}
                className="btn btn-danger disabled:cursor-not-allowed disabled:opacity-50"
              >
                {deleting ? t("orgs.deleting") : t("orgs.deletePermanently")}
              </button>
            </div>
          </div>
        )}
      </Modal>

      {/* Edit — same sectioned, scrollable form as the detail page. */}
      {editOrg && (
        <OrgEditForm
          org={editOrg}
          onClose={() => setEditOrg(null)}
          onSaved={() => {
            setEditOrg(null);
            load();
          }}
        />
      )}

      {/* Create — sectioned + scrollable, with a sticky footer. */}
      <Modal
        open={modalOpen}
        onClose={() => setModalOpen(false)}
        size="lg"
        title={t("orgs.newOrg")}
        footer={
          createdLogin ? (
            <div className="flex justify-end gap-2">
              <button onClick={openModal} className="btn btn-line">
                {t("common.createAnother")}
              </button>
              <Button type="button" onClick={() => setModalOpen(false)} className="w-auto px-4">{t("common.done")}</Button>
            </div>
          ) : (
            <div className="flex justify-end gap-2">
              <button type="button" onClick={() => setModalOpen(false)} className="btn btn-line">{t("common.cancel")}</button>
              <Button type="submit" form="create-org-form" loading={creating} className="w-auto px-6">{t("common.create")}</Button>
            </div>
          )
        }
      >
        {createdLogin ? (
          <div className="rounded-lg border border-accent-line bg-accent-soft px-4 py-3 text-sm text-accent">
            {t("orgs.created")}
            <div className="mt-2 select-all tnum text-base text-fg">{createdLogin}</div>
          </div>
        ) : (
          <form id="create-org-form" onSubmit={handleCreate} className="space-y-4">
            <FormSection title={t("orgs.detailsSection")}>
              <div className="grid grid-cols-1 gap-3 sm:grid-cols-2">
                <Input label={`${t("common.name")} *`} value={form.name} onChange={(e) => update("name", e.target.value)} required />
                <Input label={`${t("orgs.ownerUsername")} *`} value={form.username} onChange={(e) => update("username", e.target.value)} required />
              </div>
              <Input label={`${t("orgs.ownerPassword")} *`} type="password" value={form.password} onChange={(e) => update("password", e.target.value)} required minLength={6} />
              <div className="grid grid-cols-1 gap-3 sm:grid-cols-2">
                <Input label={t("common.email")} type="email" value={form.email} onChange={(e) => update("email", e.target.value)} />
                <Input label={t("common.phone")} value={form.phone} onChange={(e) => update("phone", e.target.value)} />
              </div>
              <Input label={t("common.address")} value={form.address} onChange={(e) => update("address", e.target.value)} />
            </FormSection>

            <FormSection title={t("orgs.subscriptionSection")}>
              <div className="grid grid-cols-1 gap-3 sm:grid-cols-3">
                <label className="block">
                  <span className="mb-1.5 block text-sm font-medium text-body">{t("orgs.plan")}</span>
                  <select value={form.plan} onChange={(e) => update("plan", e.target.value)} className="field">
                    <option value="basic">basic</option>
                    <option value="pro">pro</option>
                    <option value="enterprise">enterprise</option>
                  </select>
                </label>
                <Input label={t("common.maxDevices")} type="number" min={0} value={form.max_devices} onChange={(e) => update("max_devices", e.target.value)} />
                <Input label={t("orgs.monthlyFee")} type="number" min={0} step="0.01" value={form.monthly_fee} onChange={(e) => update("monthly_fee", e.target.value)} />
              </div>
              <Input label={t("orgs.subscriptionExpiry")} type="date" value={form.subscription_expiry} onChange={(e) => update("subscription_expiry", e.target.value)} />
            </FormSection>

            <ModuleFeaturesSection
              module={form.module as "university" | "school" | "transport"}
              features={form.enabled_features}
              onModuleChange={(m) => setForm((f) => ({ ...f, module: m, enabled_features: [] }))}
              onFeaturesChange={(keys) => setForm((f) => ({ ...f, enabled_features: keys }))}
            />

            {createError && <div className="note note-bad">{createError}</div>}
          </form>
        )}
      </Modal>
    </div>
  );
}

function ModuleBadge({ module }: { module?: string }) {
  const { t } = useT();
  const isSchool = module === "school";
  const label = module === "transport" ? t("orgs.moduleTransport") : isSchool ? t("orgs.moduleSchool") : t("orgs.moduleUniversity");
  const tone = isSchool
    ? "border-accent-line bg-accent-soft text-accent"
    : "border-line-strong bg-hover text-body";
  return (
    <span className={"chip " + tone}>{label}</span>
  );
}

