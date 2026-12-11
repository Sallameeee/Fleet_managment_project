"use client";

import { ALERTS_V2 } from "@/lib/alerts";
import { useCallback, useEffect, useRef, useState } from "react";
import { useRouter } from "next/navigation";
import { getEventPulse, type PulseItem } from "@/lib/manager";
import { TRIPS_ON } from "@/lib/managerNav";
import { tripHref } from "@/lib/trips";
import { useT } from "@/lib/i18n";
import { localizeDigits } from "@/lib/time";
import { playNotificationSound } from "@/lib/notificationSound";
import { pushOnHere } from "@/lib/push";

const POLL_MS = 15000;
const SHOW_MS = 2 * 60 * 1000;

/**
 * The calm notification policy, in the dashboard header (both modules, same
 * code). Polls /events/pulse every 15 s:
 *   * reports the attention count (yellow + red, unread) for the Alerts badge;
 *   * a RED event notified since the last poll appears as a card that stays
 *     until dismissed (2 min max), and rings the existing chime once — unless
 *     the backend says the org's manager bell already rings for it (`chime`),
 *     or this tab is hidden on a device whose system notification rang;
 *   * a push received by this browser's service worker polls at once.
 * The first poll is a silent baseline: what was already there never rings.
 */
export default function UrgentPulse({ onUnread }: { onUnread?: (n: number) => void }) {
  const { t, lang } = useT();
  const router = useRouter();
  const [cards, setCards] = useState<(PulseItem & { shownAt: number })[]>([]);
  const since = useRef<string | null>(null);
  const seen = useRef<Set<string>>(new Set());

  const poll = useCallback(async () => {
    const p = await getEventPulse(since.current ?? undefined).catch(() => null);
    if (!p) return;
    onUnread?.(p.unread);
    const baseline = since.current === null;
    since.current = p.server_now;
    if (baseline || !p.policy) return;
    const fresh = p.latest.filter((x) => !seen.current.has(x.id));
    if (!fresh.length) return;
    fresh.forEach((x) => seen.current.add(x.id));
    setCards((cs) => [...fresh.map((x) => ({ ...x, shownAt: Date.now() })), ...cs].slice(0, 3));
    // Never twice for one alert: a hidden tab on a device with notifications on
    // stays silent (the system notification rang); in front, the service
    // worker showed nothing and this chime is the one ring.
    const pushedHere = document.visibilityState === "hidden" && pushOnHere();
    if (p.chime && !pushedHere && fresh.some((x) => x.sound)) playNotificationSound();
  }, [onUnread]);

  useEffect(() => {
    poll();
    const id = setInterval(poll, POLL_MS);
    const onChange = () => poll();
    window.addEventListener("fleet:alerts-changed", onChange);
    // A push reached this browser: show its card now, not at the next poll.
    const onSw = (e: MessageEvent) => {
      if (e.data?.type === "fleet-push") poll();
    };
    navigator.serviceWorker?.addEventListener("message", onSw);
    return () => {
      clearInterval(id);
      window.removeEventListener("fleet:alerts-changed", onChange);
      navigator.serviceWorker?.removeEventListener("message", onSw);
    };
  }, [poll]);

  useEffect(() => {
    if (!cards.length) return;
    const id = setInterval(() => setCards((cs) => cs.filter((c) => Date.now() - c.shownAt < SHOW_MS)), 5000);
    return () => clearInterval(id);
  }, [cards.length]);

  if (!cards.length) return null;
  return (
    <div className="pointer-events-none fixed end-4 top-16 z-[90] flex w-[22rem] max-w-[calc(100vw-2rem)] flex-col gap-2">
      {cards.map((c) => {
        const text = (lang === "ar" ? c.message_ar : c.message_en) || c.message_en || "";
        return (
          <div key={c.id} role="alert" className="pointer-events-auto rounded-xl border border-red-500/60 bg-ink-900 p-3 shadow-xl">
            <div className="flex items-center gap-2 text-sm font-semibold text-red-300">
              <span className="h-2 w-2 shrink-0 animate-pulse rounded-full bg-red-500" />
              {t("pulse.urgent")} · {lang === "ar" ? c.type_label_ar : c.type_label}
              {TRIPS_ON && c.trip_code && <span dir="ltr" className="font-mono text-[11px] font-semibold text-red-200/80">{c.trip_code}</span>}
              {c.status === "ongoing" && <span className="ms-auto rounded-full bg-red-500/15 px-2 py-0.5 text-[11px] font-medium text-red-200">{t("ev.ongoing")}</span>}
            </div>
            <p className="mt-1 text-sm text-slate-200">{localizeDigits(text, lang)}</p>
            {!c.sound && <p className="mt-1 text-[11px] text-slate-500">{t("pulse.again")}</p>}
            <div className="mt-2 flex justify-end gap-2">
              <button onClick={() => setCards((cs) => cs.filter((x) => x.id !== c.id))} className="rounded-md px-2.5 py-1 text-xs text-slate-400 hover:text-white">
                {t("pulse.dismiss")}
              </button>
              <button
                onClick={() => {
                  setCards((cs) => cs.filter((x) => x.id !== c.id));
                  router.push(ALERTS_V2 ? `/manager/alerts?alert=${encodeURIComponent(c.id)}` : TRIPS_ON && c.trip_id ? tripHref(c.trip_id, c.id) : "/manager/alerts");
                }}
                className="rounded-md border border-red-500/50 px-2.5 py-1 text-xs text-red-200 hover:bg-red-500/10"
              >
                {t("pulse.view")}
              </button>
            </div>
          </div>
        );
      })}
    </div>
  );
}
