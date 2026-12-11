"use client";

import { ALERTS_V2 } from "@/lib/alerts";
import { useCallback, useEffect, useRef, useState } from "react";
import { useRouter } from "next/navigation";
import { getEventPulse, type PulseItem } from "@/lib/manager";
import { TRIPS_ON } from "@/lib/managerNav";
import { tripHref } from "@/lib/trips";
import { Ic } from "@/components/ui";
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
    <div className="pointer-events-none fixed end-4 top-4 z-[60] flex w-[360px] max-w-[calc(100vw-2rem)] flex-col gap-2 max-lg:top-16 print:hidden">
      {cards.map((c) => {
        const text = (lang === "ar" ? c.message_ar : c.message_en) || c.message_en || "";
        const close = () => setCards((cs) => cs.filter((x) => x.id !== c.id));
        return (
          <div key={c.id} role="alert" className="pop pointer-events-auto overflow-hidden">
            <div className="flex items-center gap-2 bg-bad-solid px-3.5 py-2 text-[13px] font-medium text-fg-fixed">
              <Ic n="warn" size={16} />
              <span className="min-w-0 flex-1 truncate">{lang === "ar" ? c.type_label_ar : c.type_label}</span>
              {TRIPS_ON && c.trip_code && <span dir="ltr" className="tnum opacity-90">{c.trip_code}</span>}
              <button onClick={close} aria-label={t("pulse.dismiss")} className="-me-1 rounded p-0.5 hover:bg-black/15"><Ic n="close" size={15} /></button>
            </div>
            <div className="px-3.5 py-3">
              <p className="text-[14px] text-fg">{localizeDigits(text, lang)}</p>
              {!c.sound && <p className="mt-1 text-[12.5px] text-muted">{t("pulse.again")}</p>}
              <button
                onClick={() => {
                  close();
                  router.push(ALERTS_V2 ? `/manager/alerts?alert=${encodeURIComponent(c.id)}` : TRIPS_ON && c.trip_id ? tripHref(c.trip_id, c.id) : "/manager/alerts");
                }}
                className="btn btn-line btn-sm mt-3"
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
