"use client";

import { useEffect, useState } from "react";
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
 * A quiet note at the foot of the menu: "Get urgent alerts on this device" until the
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
  const quiet = "rounded-[5px] px-2 py-1 text-[12.5px] text-rail-muted hover:bg-rail-hover hover:text-rail-fg";
  return (
    <div role="region" aria-label={t("nt.banner.title")} className="mx-3 mb-3 rounded-[8px] border border-rail-line p-3 text-[12.5px] print:hidden">
      <p className="font-medium text-rail-fg">{ios ? t("nt.dev.ios") : t("nt.banner.title")}</p>
      <p className="mt-1 leading-snug text-rail-muted">{ios && how ? t("nt.dev.iosSteps") : t("nt.banner.body")}</p>
      <div className="-ms-2 mt-2 flex flex-wrap items-center">
        {ios ? (
          !how && <button onClick={() => setHow(true)} className={quiet + " font-medium !text-[#8fdcb2]"}>{t("nt.banner.how")}</button>
        ) : (
          <button disabled={busy} onClick={enable} className={quiet + " font-medium !text-[#8fdcb2] disabled:opacity-60"}>{busy ? t("nt.testing") : t("nt.banner.on")}</button>
        )}
        <button onClick={later} className={quiet}>{t("nt.banner.later")}</button>
      </div>
    </div>
  );
}
