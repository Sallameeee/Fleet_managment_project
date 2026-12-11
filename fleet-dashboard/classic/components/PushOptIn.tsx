"use client";

import { useEffect, useState } from "react";
import Link from "next/link";
import { useT } from "@/lib/i18n";
import { useToast } from "@/lib/toast";
import { getMyNotify, pushState, pushSupport, resyncPush, turnOn, type PushState } from "@/lib/push";

const NUDGE_KEY = "fleet_push_nudge";
const NUDGE_DAYS = 7;

type InstallPrompt = Event & { prompt: () => Promise<void>; userChoice: Promise<{ outcome: string }> };
declare global {
  interface Window {
    __fleetInstall?: InstallPrompt | null;
  }
}

/**
 * A quiet strip under the header: "Get urgent alerts on this device" until the
 * person turns notifications on here or says "not now" (asked again in a week).
 * The browser's permission prompt only ever opens from the button (never by
 * itself). On iPhone it explains the Home Screen step first. Also keeps an
 * existing subscription fresh on every load, and keeps the browser's
 * "install app" offer for the Notifications page.
 */
export default function PushOptIn() {
  const { t, lang } = useT();
  const toast = useToast();
  const [state, setState] = useState<PushState | null>(null);
  const [busy, setBusy] = useState(false);
  const [how, setHow] = useState(false);
  const [hidden, setHidden] = useState(true);

  useEffect(() => {
    const onPrompt = (e: Event) => {
      e.preventDefault();
      window.__fleetInstall = e as InstallPrompt;
      window.dispatchEvent(new Event("fleet:installable"));
    };
    window.addEventListener("beforeinstallprompt", onPrompt);
    return () => window.removeEventListener("beforeinstallprompt", onPrompt);
  }, []);

  useEffect(() => {
    let alive = true;
    resyncPush(lang).catch(() => undefined);
    pushState()
      .then((s) => alive && setState(s))
      .catch(() => alive && setState("unsupported"));
    try {
      const last = Number(window.localStorage.getItem(NUDGE_KEY) || 0);
      setHidden(Date.now() - last < NUDGE_DAYS * 86400 * 1000);
    } catch {
      setHidden(false);
    }
    return () => {
      alive = false;
    };
  }, [lang]);

  if (hidden || !state || (state !== "off" && state !== "ios_install")) return null;

  function later() {
    try {
      window.localStorage.setItem(NUDGE_KEY, String(Date.now()));
    } catch {
      /* ignore */
    }
    setHidden(true);
  }

  async function enable() {
    setBusy(true);
    try {
      const me = await getMyNotify();
      if (!me.config.vapid_public_key) throw new Error(t("nt.test.notReady"));
      const s = await turnOn(me.config.vapid_public_key, lang);
      setState(s);
      if (s === "on") toast.success(t("nt.banner.done"));
    } catch (e) {
      toast.error(e instanceof Error ? e.message : t("common.failed"));
    } finally {
      setBusy(false);
    }
  }

  const ios = state === "ios_install" || pushSupport() === "ios_install";
  return (
    <div role="region" aria-label={t("nt.banner.title")} className="mb-4 flex flex-wrap items-start gap-3 rounded-xl border border-brand/40 bg-brand/10 px-4 py-3 text-sm print:hidden">
      <svg aria-hidden width="20" height="20" viewBox="0 0 24 24" fill="none" stroke="currentColor" strokeWidth="2" strokeLinecap="round" strokeLinejoin="round" className="mt-0.5 shrink-0 text-brand-sage">
        <path d="M6 8a6 6 0 0 1 12 0c0 7 3 9 3 9H3s3-2 3-9" />
        <path d="M10.3 21a1.94 1.94 0 0 0 3.4 0" />
      </svg>
      <div className="min-w-[14rem] flex-1">
        <p className="font-medium text-white">{ios ? t("nt.dev.ios") : t("nt.banner.title")}</p>
        <p className="mt-0.5 text-slate-300">{ios ? (how ? t("nt.dev.iosSteps") : t("nt.banner.body")) : t("nt.banner.body")}</p>
      </div>
      <div className="flex shrink-0 items-center gap-2">
        {ios ? (
          !how && (
            <button onClick={() => setHow(true)} className="rounded-lg bg-brand px-3 py-1.5 font-medium text-white hover:bg-brand-dark">
              {t("nt.banner.how")}
            </button>
          )
        ) : (
          <button disabled={busy} onClick={enable} className="rounded-lg bg-brand px-3 py-1.5 font-medium text-white hover:bg-brand-dark disabled:opacity-60">
            {busy ? t("nt.testing") : t("nt.banner.on")}
          </button>
        )}
        <Link href="/manager/notifications" className="rounded-lg px-2 py-1.5 text-slate-300 hover:text-white">
          {t("nt.who.settings")}
        </Link>
        <button onClick={later} className="rounded-lg px-2 py-1.5 text-slate-400 hover:text-white">
          {t("nt.banner.later")}
        </button>
      </div>
    </div>
  );
}
