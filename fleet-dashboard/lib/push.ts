// Notifications on this device (Web Push) + the /notify API.
//
// How it works: the browser subscribes with the server's public key; the
// backend (alert_delivery.py) pushes urgent alerts to that subscription; the
// service worker (public/sw.js) shows them even when no dashboard tab is open
// and opens the alert's panel when tapped.
//
// iPhone / iPad: Apple only allows web notifications for a dashboard added to
// the Home Screen (iOS 16.4+). `pushSupport()` tells the page which case it is
// in, so the opt-in can show the right steps.

import { API_URL } from "./session";
import { managerFetch, type Severity } from "./manager";

export type PushSupport =
  | "ok" // can subscribe here
  | "ios_install" // iPhone/iPad in Safari: add to Home Screen first
  | "unsupported"; // this browser cannot receive web push

export type PushState = "on" | "off" | "denied" | "unsupported" | "ios_install";

const LOCAL_FLAG = "fleet_push_on";

export function isIOS(): boolean {
  if (typeof navigator === "undefined") return false;
  return /iPad|iPhone|iPod/.test(navigator.userAgent) || (navigator.platform === "MacIntel" && navigator.maxTouchPoints > 1);
}

export function isStandalone(): boolean {
  if (typeof window === "undefined") return false;
  return window.matchMedia?.("(display-mode: standalone)").matches || (navigator as unknown as { standalone?: boolean }).standalone === true;
}

export function pushSupport(): PushSupport {
  if (typeof window === "undefined") return "unsupported";
  const has = "serviceWorker" in navigator && "PushManager" in window && "Notification" in window;
  if (isIOS() && !isStandalone()) return "ios_install";
  return has ? "ok" : "unsupported";
}

/** This browser has an active subscription (the pulse uses it to avoid ringing twice). */
export function pushOnHere(): boolean {
  try {
    return window.localStorage.getItem(LOCAL_FLAG) === "1" && Notification.permission === "granted";
  } catch {
    return false;
  }
}

function setFlag(on: boolean) {
  try {
    if (on) window.localStorage.setItem(LOCAL_FLAG, "1");
    else window.localStorage.removeItem(LOCAL_FLAG);
  } catch {
    /* ignore */
  }
}

function keyBytes(b64url: string): Uint8Array {
  const pad = "=".repeat((4 - (b64url.length % 4)) % 4);
  const raw = atob((b64url + pad).replace(/-/g, "+").replace(/_/g, "/"));
  const out = new Uint8Array(raw.length);
  for (let i = 0; i < raw.length; i++) out[i] = raw.charCodeAt(i);
  return out;
}

export async function registerWorker(): Promise<ServiceWorkerRegistration | null> {
  if (!("serviceWorker" in navigator)) return null;
  try {
    return await navigator.serviceWorker.register(`/sw.js?api=${encodeURIComponent(API_URL)}`, { scope: "/" });
  } catch {
    return null;
  }
}

/** A short name for this device ("Chrome · Windows", "Safari · iPhone"). */
export function deviceLabel(): string {
  const ua = navigator.userAgent;
  const browser = /Edg\//.test(ua) ? "Edge" : /OPR\//.test(ua) ? "Opera" : /Firefox\//.test(ua) ? "Firefox" : /Chrome\//.test(ua) ? "Chrome" : /Safari\//.test(ua) ? "Safari" : "Browser";
  const os = /iPhone/.test(ua) ? "iPhone" : /iPad/.test(ua) || isIOS() ? "iPad" : /Android/.test(ua) ? "Android" : /Windows/.test(ua) ? "Windows" : /Mac OS X/.test(ua) ? "Mac" : /Linux/.test(ua) ? "Linux" : "";
  return [browser, os].filter(Boolean).join(" · ") + (isStandalone() ? " (app)" : "");
}

async function currentSub(): Promise<PushSubscription | null> {
  const reg = (await navigator.serviceWorker.getRegistration("/")) ?? (await registerWorker());
  return reg ? reg.pushManager.getSubscription() : null;
}

export async function pushState(): Promise<PushState> {
  const s = pushSupport();
  if (s !== "ok") return s;
  if (Notification.permission === "denied") return "denied";
  const sub = await currentSub().catch(() => null);
  const on = !!sub && Notification.permission === "granted";
  setFlag(on);
  return on ? "on" : "off";
}

async function sendSub(sub: PushSubscription, lang: string): Promise<void> {
  const j = sub.toJSON();
  const res = await managerFetch("/notify/push/subscribe", {
    method: "POST",
    body: JSON.stringify({ endpoint: j.endpoint, keys: j.keys, lang, label: deviceLabel() }),
  });
  if (!res.ok) throw new Error(await errText(res, "Could not save this device."));
}

/** Ask permission (must come from a click), subscribe, tell the backend. */
export async function turnOn(vapidKey: string, lang: string): Promise<PushState> {
  const sup = pushSupport();
  if (sup !== "ok") return sup;
  const perm = await Notification.requestPermission();
  if (perm !== "granted") return perm === "denied" ? "denied" : "off";
  const reg = await registerWorker();
  if (!reg) throw new Error("Service worker failed");
  await navigator.serviceWorker.ready;
  let sub = await reg.pushManager.getSubscription();
  const want = keyBytes(vapidKey);
  if (sub) {
    // subscribed with another server key (e.g. a key change): start over
    const have = sub.options?.applicationServerKey ? new Uint8Array(sub.options.applicationServerKey) : null;
    if (have && (have.length !== want.length || have.some((b, i) => b !== want[i]))) {
      await sub.unsubscribe().catch(() => undefined);
      sub = null;
    }
  }
  if (!sub) sub = await reg.pushManager.subscribe({ userVisibleOnly: true, applicationServerKey: want as BufferSource });
  await sendSub(sub, lang);
  setFlag(true);
  return "on";
}

export async function turnOff(): Promise<PushState> {
  const sub = await currentSub().catch(() => null);
  if (sub) {
    await managerFetch("/notify/push/unsubscribe", { method: "POST", body: JSON.stringify({ endpoint: sub.endpoint }) }).catch(() => undefined);
    await sub.unsubscribe().catch(() => undefined);
  }
  setFlag(false);
  return "off";
}

/** On every dashboard load: keep the backend's copy of this subscription
 *  (and its language) fresh — a rotated subscription is re-sent. */
export async function resyncPush(lang: string): Promise<void> {
  if (pushSupport() !== "ok" || Notification.permission !== "granted") return;
  await registerWorker();
  const sub = await currentSub().catch(() => null);
  setFlag(!!sub);
  if (!sub) return;
  const key = `fleet_push_sync:${sub.endpoint.slice(-24)}:${lang}`;
  try {
    const last = Number(window.localStorage.getItem(key) || 0);
    if (Date.now() - last < 6 * 3600 * 1000) return;
    await sendSub(sub, lang);
    window.localStorage.setItem(key, String(Date.now()));
  } catch {
    /* next load tries again */
  }
}

async function errText(res: Response, fallback: string): Promise<string> {
  try {
    const d = await res.json();
    if (typeof d?.detail === "string") return d.detail;
  } catch {
    /* ignore */
  }
  return fallback;
}

// ── API types ───────────────────────────────────────────────────────────────
export type DigestEvery = "1h" | "2h" | "4h" | "daily" | "off";
export type Breakthrough = "safety" | "all" | "none";
export interface Quiet {
  enabled: boolean;
  start: string;
  end: string;
  breakthrough: Breakthrough;
}
export interface NotifyPrefs {
  urgent: boolean;
  channels: { push: boolean; email: boolean };
  types_off: string[];
  digest_every: DigestEvery;
  quiet: Quiet;
  custom?: boolean;
}
export interface NotifyPolicy {
  module: "school" | "university";
  urgent_roles: string[];
  digest_roles: string[];
  escalation: { enabled: boolean; after_min: number; to_roles: string[] };
  daily_cap: number;
  quiet: Quiet;
  digest_every: DigestEvery;
  email_wait_min: number;
  onboard: { enabled: boolean; types: string[] };
}
export interface NotifyConfig {
  web_push: boolean;
  vapid_public_key: string | null;
  email: boolean;
  email_provider: string | null;
  mobile_push: boolean;
  sms: boolean;
  whatsapp: boolean;
  delivery: boolean;
}
export interface NotifyOptions {
  types: { type: string; label: string; label_ar: string; safety: boolean }[];
  digest_every: { value: DigestEvery; label: string; label_ar: string }[];
  roles: string[];
  module: "school" | "university";
  onboard_types: string[];
}
export interface Delivery {
  id: string;
  event_id: string | null;
  kind: "alert" | "escalation" | "reminder" | "digest" | "test" | "onboard" | "rider";
  user_id: string | null;
  recipient_name: string | null;
  recipient_role: string | null;
  channel: "web_push" | "email" | "mobile_push" | "sms" | "whatsapp" | "digest" | "none";
  target_label: string | null;
  status: "queued" | "sending" | "sent" | "delivered" | "failed" | "skipped" | "held" | "in_digest";
  reason: string | null;
  reason_en: string | null;
  reason_ar: string | null;
  attempts: number;
  sent_at: string | null;
  delivered_at: string | null;
  opened_at: string | null;
  acted_at: string | null;
  action: string | null;
  error: string | null;
  created_at: string;
  next_try_at: string | null;
  title: string | null;
  body: string | null;
  trip_code?: string | null;
  event_type?: string | null;
}
export interface DeviceRow {
  id: string;
  label: string | null;
  lang: string;
  created_at: string;
  last_seen_at: string | null;
  last_ok_at: string | null;
  last_error: string | null;
  disabled_at: string | null;
  disabled_reason: string | null;
}
export interface MyNotify {
  config: NotifyConfig;
  prefs: NotifyPrefs;
  defaults: NotifyPrefs;
  last_digest_at: string | null;
  email: string | null;
  role: string;
  policy: NotifyPolicy;
  options: NotifyOptions;
  devices: DeviceRow[];
  phones: { id: string; platform: string; created_at: string; last_ok_at: string | null; disabled_at: string | null }[];
  recent: Delivery[];
}
export interface OrgNotify {
  policy: NotifyPolicy;
  saved: Partial<NotifyPolicy>;
  defaults: NotifyPolicy;
  people: { id: string; name: string | null; role: string; has_email: boolean; urgent: boolean; digest_every: DigestEvery; push: boolean; email_on: boolean; devices: number; custom: boolean }[];
  options: NotifyOptions;
  config: NotifyConfig;
  can_edit: boolean;
}
export interface EventDelivery {
  rows: Delivery[];
  acked_at: string | null;
  acked_by_name: string | null;
  acked_via: string | null;
  escalated_at: string | null;
  planned_at: string | null;
  channels: Record<string, boolean>;
}
export type { Severity };

async function getJson<T>(path: string, init?: RequestInit): Promise<T> {
  const res = await managerFetch(path, init);
  if (!res.ok) throw new Error(await errText(res, "Request failed."));
  return (await res.json()) as T;
}

export const getMyNotify = () => getJson<MyNotify>("/notify/me");
export const saveMyPrefs = (body: Partial<NotifyPrefs> & { reset?: boolean }) =>
  getJson<{ prefs: NotifyPrefs }>("/notify/me/prefs", { method: "PUT", body: JSON.stringify(body) });
export const sendTest = () => getJson<{ rows: Delivery[]; config: NotifyConfig }>("/notify/test", { method: "POST", body: "{}" });
export const getDeliveries = (ids: string[]) => getJson<{ rows: Delivery[] }>(`/notify/deliveries?ids=${encodeURIComponent(ids.join(","))}`);
export const getOrgNotify = () => getJson<OrgNotify>("/notify/org");
export const saveOrgNotify = (body: Partial<NotifyPolicy> & { reset?: boolean }) =>
  getJson<{ policy: NotifyPolicy }>("/notify/org", { method: "PUT", body: JSON.stringify(body) });
export const getNotifyLog = () => getJson<{ rows: Delivery[] }>("/notify/log");
export const markSeen = (eventId: string) =>
  managerFetch(`/notify/seen/${encodeURIComponent(eventId)}`, { method: "POST" }).catch(() => undefined);
