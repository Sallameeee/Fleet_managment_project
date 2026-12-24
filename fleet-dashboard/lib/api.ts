// API client for the FastAPI backend.
//
// Token storage: localStorage, shared by every tab and read on every call;
// renewal lives in lib/session.ts (shared with the org-user dashboard).
//
// TRADEOFF: localStorage is readable by any JavaScript on the page, so a
// successful XSS attack could steal the token. It's the simplest thing that
// survives refreshes and is fine for local/dev. SAFER FOR LATER: have the
// backend set an HttpOnly, Secure, SameSite cookie (not reachable from JS) and
// stop storing the token in JS at all — that defeats token theft via XSS.

import {
  API_URL,
  SESSION_KEYS,
  authFetch,
  clearSession,
  fetchMe,
  getSessionToken,
  readKey,
  storeSession,
  writeKey,
} from "./session";

export { SessionError, onSessionState } from "./session";

// The last good /auth/super-admin/me answer: a network blip or a server restart
// keeps the panel on screen instead of bouncing to /login.
const ADMIN_PROFILE_KEY = "fleet_admin_profile";

export function getToken(): string | null {
  return getSessionToken("admin");
}

export function setToken(token: string): void {
  writeKey(SESSION_KEYS.admin.token, token);
}

export function clearToken(): void {
  clearSession("admin");
  writeKey(ADMIN_PROFILE_KEY, null);
}

export function isAuthenticated(): boolean {
  return getToken() !== null;
}

/** Sign out: only the Sign out button (or a deactivated account) calls this. */
export function logout(): void {
  clearToken();
}

export interface SuperAdmin {
  id: string;
  name: string;
  email: string;
  permissions?: Record<string, boolean>;
  is_active?: boolean;
}

/** Platform permission gate (UI). view_all is the root bypass. */
export function canSuper(
  admin: { permissions?: Record<string, boolean> } | null,
  perm: string,
): boolean {
  const p = admin?.permissions ?? {};
  return p.view_all === true || p[perm] === true;
}

export interface LoginResponse {
  access_token: string;
  refresh_token?: string; // renews the panel's session silently (lib/session.ts)
  token_type: string;
  expires_in?: number;
  admin: SuperAdmin;
}

/**
 * Authenticate a PLATFORM super admin by email + password.
 *
 * Calls POST /auth/super-admin/login, which authenticates the email against
 * Supabase Auth and verifies the user is in the super_admins table. Any failure
 * (wrong password OR a valid account that isn't a super admin) returns the SAME
 * generic 401, so the panel never reveals account existence or admin status.
 */
export async function login(email: string, password: string): Promise<LoginResponse> {
  const res = await fetch(`${API_URL}/auth/super-admin/login`, {
    method: "POST",
    headers: { "Content-Type": "application/json" },
    body: JSON.stringify({ email, password }),
  });

  if (!res.ok) {
    let detail = "Invalid email or password.";
    try {
      const data = await res.json();
      if (typeof data?.detail === "string") detail = data.detail;
    } catch {
      /* non-JSON error body; keep default */
    }
    throw new Error(detail);
  }

  const data = (await res.json()) as LoginResponse;
  // Another admin's cached profile must never be shown for this account.
  if (cachedSuperAdmin()?.id !== data.admin?.id) writeKey(ADMIN_PROFILE_KEY, null);
  storeSession("admin", data.access_token, data.refresh_token);
  return data;
}

/** fetch() with the super admin's Bearer token. A 401 renews silently (shared
 *  across tabs, see lib/session.ts) and retries once. Never signs out. */
export function apiFetch(path: string, options: RequestInit = {}): Promise<Response> {
  return authFetch("admin", path, options);
}

/**
 * Server-verified guard. Throws a SessionError whose `reason` says what to do:
 * "forbidden" (not / no longer a super admin) is the only one that signs out;
 * "auth" asks for the password again; "network" / "server" keep the panel and retry.
 */
export async function fetchSuperAdminMe(): Promise<SuperAdmin> {
  const me = await fetchMe<SuperAdmin>("admin", "/auth/super-admin/me");
  writeKey(ADMIN_PROFILE_KEY, JSON.stringify(me));
  return me;
}

/** The last super-admin profile seen in this browser (null if none). */
export function cachedSuperAdmin(): SuperAdmin | null {
  try {
    return JSON.parse(readKey(ADMIN_PROFILE_KEY) || "null") as SuperAdmin | null;
  } catch {
    return null;
  }
}

/** Pull a human-readable message out of a failed JSON response. */
async function extractError(res: Response, fallback: string): Promise<string> {
  try {
    const data = await res.json();
    if (typeof data?.detail === "string") return data.detail;
  } catch {
    /* non-JSON body */
  }
  return fallback;
}

// --- Organizations -----------------------------------------------------------

export interface OrgCounts {
  profiles: number;
  drivers: number;
  vehicles: number;
}

export interface Organization {
  id: string;
  name: string;
  slug: string;
  status: string;
  plan: string;
  module?: string; // 'university' (default) | 'school'
  enabled_features?: string[] | null; // toggleable keys enabled; null = legacy (all-on)
  max_devices: number;
  monthly_fee: number;
  subscription_expiry: string | null;
  created_at: string;
  is_demo?: boolean; // simulated buses; never counted in finance or platform totals
  counts?: OrgCounts;
}

// Feature toggle catalog for a module (strictly module-scoped: school/uni never mix).
export interface FeatureItem {
  key: string;
  label: string;
}
export interface FeatureCatalog {
  module: string;
  core: FeatureItem[]; // always-on, shown locked
  toggleable: FeatureItem[];
}

export async function getFeatureCatalog(module: "university" | "school" | "transport"): Promise<FeatureCatalog> {
  const res = await apiFetch(`/organizations/feature-catalog/${module}`);
  if (!res.ok) throw new Error(await extractError(res, "Failed to load feature catalog."));
  return (await res.json()) as FeatureCatalog;
}

export async function listOrganizations(): Promise<Organization[]> {
  const res = await apiFetch("/organizations");
  if (!res.ok) throw new Error(await extractError(res, "Failed to load organizations."));
  const data = await res.json();
  return data.organizations as Organization[];
}

export interface CreateOrgInput {
  name: string;
  username: string;
  password: string;
  address?: string;
  email?: string;
  phone?: string;
  plan: "basic" | "pro" | "enterprise";
  module: "university" | "school" | "transport";
  enabled_features?: string[]; // toggleable keys to enable (core is implicit)
  max_devices: number;
  monthly_fee: number;
  subscription_expiry?: string | null;
}

export interface CreateOrgResult {
  status: string;
  message: string;
  organization: Organization;
  owner: {
    id: string;
    username: string;
    login: string; // username@org-slug — hand this to the client
    login_email: string;
    role: string;
  };
}

export async function createOrganization(input: CreateOrgInput): Promise<CreateOrgResult> {
  const res = await apiFetch("/organizations", {
    method: "POST",
    body: JSON.stringify(input),
  });
  if (!res.ok) throw new Error(await extractError(res, "Failed to create organization."));
  return (await res.json()) as CreateOrgResult;
}

export interface OrgProfile {
  id: string;
  name: string;
  username: string;
  role: string;
  is_active: boolean;
}

export interface OrgVehicle {
  id: string;
  bus_number: string;
  plate_number: string | null;
  is_active: boolean;
}

export interface OrganizationDetail extends Organization {
  address?: string | null;
  email?: string | null;
  phone?: string | null;
  profiles: OrgProfile[];
  vehicles: OrgVehicle[];
}

export async function getOrganization(id: string): Promise<OrganizationDetail> {
  const res = await apiFetch(`/organizations/${id}`);
  if (!res.ok) throw new Error(await extractError(res, "Failed to load organization."));
  return (await res.json()) as OrganizationDetail;
}

export interface OrgPatch {
  plan?: "basic" | "pro" | "enterprise";
  module?: "university" | "school" | "transport";
  enabled_features?: string[];
  max_devices?: number;
  monthly_fee?: number;
  subscription_expiry?: string | null;
  address?: string;
  email?: string;
  phone?: string;
}

export async function updateOrganization(id: string, patch: OrgPatch): Promise<Organization> {
  const res = await apiFetch(`/organizations/${id}`, {
    method: "PATCH",
    body: JSON.stringify(patch),
  });
  if (!res.ok) throw new Error(await extractError(res, "Failed to update organization."));
  return (await res.json()) as Organization;
}

export async function setOrganizationStatus(
  id: string,
  status: "active" | "suspended" | "expired",
): Promise<Organization> {
  const res = await apiFetch(`/organizations/${id}/status`, {
    method: "PATCH",
    body: JSON.stringify({ status }),
  });
  if (!res.ok) throw new Error(await extractError(res, "Failed to change status."));
  return (await res.json()) as Organization;
}

// --- Finance -----------------------------------------------------------------

export interface FinanceRow {
  id: string;
  name: string;
  status: string;
  monthly_fee: number;
  subscription_expiry: string | null;
  expected: number;
  collected: number;
  outstanding: number;
}

export interface FinanceSummary {
  totals: { expected: number; collected: number; outstanding: number };
  organizations: FinanceRow[];
}

export async function getFinance(): Promise<FinanceSummary> {
  const res = await apiFetch("/finance");
  if (!res.ok) throw new Error(await extractError(res, "Failed to load finance summary."));
  return (await res.json()) as FinanceSummary;
}

// --- Platform vehicles -------------------------------------------------------

export interface AdminVehicle {
  id: string;
  org_id: string;
  org_name: string | null;
  bus_number: string;
  plate_number: string | null;
  is_active: boolean;
  has_active_trip: boolean;
}

export async function listAllVehicles(): Promise<AdminVehicle[]> {
  const res = await apiFetch("/admin/vehicles");
  if (!res.ok) throw new Error(await extractError(res, "Failed to load vehicles."));
  const data = await res.json();
  return data.vehicles as AdminVehicle[];
}

export interface AdminDriver {
  id: string;
  name: string;
  username: string;
  org_id: string;
  org_name: string | null;
  is_active: boolean;
  online: boolean;
  current_vehicle: string | null;
}

export async function listAllDrivers(): Promise<AdminDriver[]> {
  const res = await apiFetch("/admin/drivers");
  if (!res.ok) throw new Error(await extractError(res, "Failed to load drivers."));
  const data = await res.json();
  return data.drivers as AdminDriver[];
}

// --- Org destructive / impersonation -----------------------------------------

export interface DeleteOrgResult {
  status: string;
  organization: { id: string; name: string };
  deleted: Record<string, number>;
}

export async function deleteOrganization(id: string): Promise<DeleteOrgResult> {
  const res = await apiFetch(`/organizations/${id}`, { method: "DELETE" });
  if (!res.ok) throw new Error(await extractError(res, "Failed to delete organization."));
  return (await res.json()) as DeleteOrgResult;
}

export interface ImpersonateResult {
  access_token: string;
  token_type: string;
  expires_in: number;
  impersonation: {
    org_id: string;
    org_name: string;
    org_slug: string;
    owner_name: string;
    by: string;
  };
}

export async function impersonateOrganization(id: string): Promise<ImpersonateResult> {
  const res = await apiFetch(`/organizations/${id}/impersonate`, { method: "POST" });
  if (!res.ok) throw new Error(await extractError(res, "Failed to start impersonation."));
  return (await res.json()) as ImpersonateResult;
}

// --- Platform staff (super-admin-panel users) --------------------------------

export const PLATFORM_PERMISSIONS = [
  "manage_orgs",
  "manage_orgs_status",
  "view_finance",
  "manage_platform_users",
  "manage_app_releases",
  "view_all",
] as const;

export interface PlatformUser {
  id: string;
  name: string;
  email: string;
  permissions: Record<string, boolean>;
  is_active: boolean;
  created_at?: string;
}

export async function listPlatformUsers(): Promise<PlatformUser[]> {
  const res = await apiFetch("/admin/users");
  if (!res.ok) throw new Error(await extractError(res, "Failed to load platform users."));
  const data = await res.json();
  return data.users as PlatformUser[];
}

export interface CreatePlatformUserInput {
  name: string;
  email: string;
  password: string;
  permissions: Record<string, boolean>;
}

export async function createPlatformUser(input: CreatePlatformUserInput): Promise<PlatformUser> {
  const res = await apiFetch("/admin/users", { method: "POST", body: JSON.stringify(input) });
  if (!res.ok) throw new Error(await extractError(res, "Failed to create platform user."));
  return (await res.json()) as PlatformUser;
}

export interface UpdatePlatformUserInput {
  name?: string;
  permissions?: Record<string, boolean>;
  is_active?: boolean;
}

export async function updatePlatformUser(
  id: string,
  patch: UpdatePlatformUserInput,
): Promise<PlatformUser> {
  const res = await apiFetch(`/admin/users/${id}`, { method: "PATCH", body: JSON.stringify(patch) });
  if (!res.ok) throw new Error(await extractError(res, "Failed to update platform user."));
  return (await res.json()) as PlatformUser;
}

export async function deletePlatformUser(id: string): Promise<void> {
  const res = await apiFetch(`/admin/users/${id}`, { method: "DELETE" });
  if (!res.ok) throw new Error(await extractError(res, "Failed to delete platform user."));
}


// --- Branding (org logo) — super admin ------------------------------------------
export interface AdminOrgBranding {
  org_name: string | null;
  org_logo_url: string | null;
  org_phone: string | null;
}

async function brandingError(res: Response, fallback: string): Promise<string> {
  try {
    const d = await res.json();
    if (typeof d?.detail === "string") return d.detail;
  } catch {
    /* non-JSON */
  }
  return fallback;
}

export async function adminOrgBranding(orgId: string): Promise<AdminOrgBranding | null> {
  const res = await apiFetch(`/branding/orgs/${orgId}`);
  if (!res.ok) return null; // older backend: no branding endpoints yet
  return (await res.json()) as AdminOrgBranding;
}

export async function adminUploadOrgLogo(orgId: string, dataBase64: string, filename: string): Promise<AdminOrgBranding> {
  const res = await apiFetch(`/branding/orgs/${orgId}/logo`, { method: "PUT", body: JSON.stringify({ data_base64: dataBase64, filename }) });
  if (!res.ok) throw new Error(await brandingError(res, "Could not save the logo."));
  return (await res.json()) as AdminOrgBranding;
}

export async function adminRemoveOrgLogo(orgId: string): Promise<AdminOrgBranding> {
  const res = await apiFetch(`/branding/orgs/${orgId}/logo`, { method: "DELETE" });
  if (!res.ok) throw new Error(await brandingError(res, "Could not remove the logo."));
  return (await res.json()) as AdminOrgBranding;
}

// --- Driver app releases (in-app updates; platform level) ---------------------

export interface ReleaseOutcomes {
  offered: number;
  downloaded: number;
  installed: number;
  failed: number;
  last_failure: string | null;
}

export interface AppRelease {
  id: string;
  platform: string;
  package_name: string;
  version: string;
  build_number: number;
  min_supported_build: number;
  mandatory: boolean;
  notes_ar: string;
  notes_en: string;
  sha256: string;
  size_bytes: number;
  signer_sha256: string | null;
  status: "draft" | "published";
  published_at: string | null;
  created_at: string;
  part_count: number;
  drivers_on_build: number;
  outcomes: ReleaseOutcomes | null;
}

export interface ReleaseDriver {
  driver_id: string;
  name: string | null;
  username: string | null;
  org_name: string | null;
  module: string | null;
  app_version: string | null;
  app_build: number | null;
  phone_model: string | null;
  manufacturer: string | null;
  android_version: string | null;
  checked_at: string | null;
  up_to_date: boolean;
}

export interface ReleasesOverview {
  available: boolean;
  releases: AppRelease[];
  adoption: { app_build: number | null; app_version: string | null; drivers: number }[];
  drivers: ReleaseDriver[];
  latest_build: number | null;
  package_name: string;
}

export interface UploadPlan {
  upload_id: string;
  part_size: number;
  parts: { index: number; path: string; url: string; start: number; end: number }[];
}

export interface ApkInspection {
  sha256: string;
  size_bytes: number;
  package_name: string;
  version_name: string;
  version_code: number;
  min_sdk: number | null;
  signer_sha256: string | null;
  signature_scheme: string | null;
  package_ok: boolean;
  expected_package: string;
  build_exists: boolean;
  previous: { version: string; build_number: number; signer_sha256: string | null } | null;
  signer_status: "first" | "match" | "different" | "unsigned";
  newer_than_previous: boolean;
  inspection_token: string;
  parts: { index: number; size: number; sha256: string }[];
}

export interface NewRelease {
  inspection_token: string;
  notes_ar: string;
  notes_en: string;
  mandatory: boolean;
  min_supported_build: number;
  publish: boolean;
  confirm_signer_change?: boolean;
}

export async function listAppReleases(): Promise<ReleasesOverview> {
  const res = await apiFetch("/admin/app-releases");
  if (!res.ok) throw new Error(await extractError(res, "Failed to load app releases."));
  return (await res.json()) as ReleasesOverview;
}

export async function planApkUpload(size: number, filename: string): Promise<UploadPlan> {
  const res = await apiFetch("/admin/app-releases/upload-urls", { method: "POST", body: JSON.stringify({ size, filename }) });
  if (!res.ok) throw new Error(await extractError(res, "Could not start the upload."));
  return (await res.json()) as UploadPlan;
}

/** PUT one slice straight to Storage (signed URL), reporting bytes sent. */
export function uploadApkPart(url: string, blob: Blob, onProgress: (sent: number) => void): Promise<void> {
  return new Promise((resolve, reject) => {
    const xhr = new XMLHttpRequest();
    xhr.open("PUT", url);
    xhr.setRequestHeader("Content-Type", "application/octet-stream");
    xhr.setRequestHeader("x-upsert", "true");
    xhr.upload.onprogress = (e) => onProgress(e.loaded);
    xhr.onload = () => (xhr.status >= 200 && xhr.status < 300 ? resolve() : reject(new Error(`Upload failed (HTTP ${xhr.status}).`)));
    xhr.onerror = () => reject(new Error("Upload failed — check the connection and try again."));
    xhr.send(blob);
  });
}

export async function inspectApkUpload(uploadId: string, partCount: number): Promise<ApkInspection> {
  const res = await apiFetch("/admin/app-releases/inspect", { method: "POST", body: JSON.stringify({ upload_id: uploadId, part_count: partCount }) });
  if (!res.ok) throw new Error(await extractError(res, "Could not read the APK."));
  return (await res.json()) as ApkInspection;
}

export async function cancelApkUpload(uploadId: string, partCount: number): Promise<void> {
  await apiFetch(`/admin/app-releases/uploads/${uploadId}?part_count=${partCount}`, { method: "DELETE" }).catch(() => undefined);
}

export async function createAppRelease(body: NewRelease): Promise<AppRelease> {
  const res = await apiFetch("/admin/app-releases", { method: "POST", body: JSON.stringify(body) });
  if (!res.ok) throw new Error(await extractError(res, "Could not save the release."));
  return (await res.json()) as AppRelease;
}

export async function updateAppRelease(
  id: string,
  patch: Partial<Pick<AppRelease, "notes_ar" | "notes_en" | "mandatory" | "min_supported_build" | "status">>,
): Promise<AppRelease> {
  const res = await apiFetch(`/admin/app-releases/${id}`, { method: "PATCH", body: JSON.stringify(patch) });
  if (!res.ok) throw new Error(await extractError(res, "Could not update the release."));
  return (await res.json()) as AppRelease;
}

export async function deleteAppRelease(id: string): Promise<void> {
  const res = await apiFetch(`/admin/app-releases/${id}`, { method: "DELETE" });
  if (!res.ok) throw new Error(await extractError(res, "Could not delete the release."));
}


// --- ETA accuracy (super admins; routers/eta.py) -------------------------------

export interface EtaStat {
  n: number;
  within_2min_pct: number | null;
  mae_s: number | null;
  bias_s: number | null;
}

export type EtaSources = Record<"mapbox" | "history" | "live" | "blended", EtaStat>;

export interface EtaRouteRow {
  route_id: string;
  route_name: string | null;
  org_id: string | null;
  org_name: string | null;
  module: "school" | "university" | null;
  h10: EtaSources;
  all: EtaSources;
  stops: ({ stop_id: string; name: string | null; stop_order: number | null } & EtaSources)[];
  learning: { trips_learned: number; samples: number; model_at: string | null; trips_seen: number; trips_excluded: number;
    excluded_reasons: Record<string, number> };
}

export interface EtaAccuracy {
  days: number;
  generated_at: string;
  within_s: number;
  h10: EtaSources;
  horizons: Record<string, EtaSources>;
  weekly: ({ week: string } & EtaSources)[];
  routes: EtaRouteRow[];
  learning: { trips_learned: number; trips_excluded: number; excluded_reasons: Record<string, number>;
    reason_text: Record<string, { en: string; ar: string }> };
  orgs: { id: string; name: string; module: string | null }[];
}

export async function getEtaAccuracy(days = 56, orgId?: string): Promise<EtaAccuracy> {
  const p = new URLSearchParams({ days: String(days) });
  if (orgId) p.set("org_id", orgId);
  const res = await apiFetch(`/eta/accuracy?${p.toString()}`);
  if (!res.ok) throw new Error(await extractError(res, "Failed to load the ETA accuracy."));
  return (await res.json()) as EtaAccuracy;
}

// --- Account sign-in details + password reset (any organization) -------------

export async function adminGetSignInDetails(accountId: string): Promise<import("./manager").SignInDetails> {
  const res = await apiFetch(`/admin/accounts/${accountId}/sign-in`);
  if (!res.ok) throw new Error(await extractError(res, "Could not load the sign-in details."));
  return await res.json();
}

export async function adminResetAccountPassword(accountId: string): Promise<import("./manager").ResetResult> {
  const res = await apiFetch(`/admin/accounts/${accountId}/reset-password`, { method: "POST" });
  if (!res.ok) throw new Error(await extractError(res, "The password could not be reset."));
  return await res.json();
}
