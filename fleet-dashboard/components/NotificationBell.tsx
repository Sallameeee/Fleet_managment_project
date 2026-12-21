"use client";

import { useCallback, useEffect, useState } from "react";
import { useRouter } from "next/navigation";
import {
  listNotifications,
  getUnreadNotificationCount,
  markAllNotificationsRead,
  type ManagerNotification,
} from "@/lib/manager";
import { useT } from "@/lib/i18n";
import { fmtDateTime } from "@/lib/time";
import { Ic, Popover, Sk, cx, num } from "@/components/ui";
import {
  reportUnreadCount,
  isNotificationSoundMuted,
  setNotificationSoundMuted,
  playNotificationSound,
  resetNotificationBaseline,
} from "@/lib/notificationSound";

// Auto-refresh cadence for the badge (polling — no push/Firebase).
const POLL_MS = 15000;

/** Manager notification bell for the dashboard header (school orgs only). Polls
 * the unread count every 15s; opening the panel loads the list and marks it read;
 * a request notification navigates to that request. */
export default function NotificationBell() {
  const { t, lang } = useT();
  const router = useRouter();
  const [unread, setUnread] = useState(0);
  const [items, setItems] = useState<ManagerNotification[]>([]);
  const [loading, setLoading] = useState(false);
  // Chime on/off, persisted in localStorage. Read after mount so SSR and the
  // first client render agree (no hydration mismatch).
  const [muted, setMuted] = useState(false);

  useEffect(() => {
    setMuted(isNotificationSoundMuted());
  }, []);

  function toggleMuted() {
    const next = !muted;
    setMuted(next);
    setNotificationSoundMuted(next);
    if (!next) playNotificationSound(); // short preview when switching back on
  }

  const refreshCount = useCallback(() => {
    getUnreadNotificationCount()
      .then((n) => {
        // Chimes only when the count ROSE. The first poll after mount is the
        // silent baseline, so notifications already waiting on page load never
        // make a sound. Best-effort: never let audio break the badge.
        reportUnreadCount(n);
        setUnread(n);
      })
      .catch(() => {});
  }, []);

  // Auto-light-up: poll the unread count so the badge appears on its own.
  useEffect(() => {
    // Fresh baseline for this mount (covers an account switch without a full
    // page reload), so the first poll never chimes for existing notifications.
    resetNotificationBaseline();
    refreshCount();
    const id = setInterval(refreshCount, POLL_MS);
    return () => clearInterval(id);
  }, [refreshCount]);

  const loadList = useCallback(async (markRead: boolean) => {
    setLoading(true);
    try {
      const { notifications } = await listNotifications();
      setItems(notifications);
      if (markRead && notifications.some((n) => !n.is_read)) {
        await markAllNotificationsRead();
        setUnread(0);
      }
    } catch {
      /* keep the panel; count stays */
    } finally {
      setLoading(false);
    }
  }, []);

  // Request notifications jump to the item on the relevant page.
  function targetFor(n: ManagerNotification): string | null {
    if (!n.related_id) return null;
    if (n.type === "change_request_new") return `/manager/change-requests?focus=${n.related_id}`;
    if (n.type === "profile_request_new") return `/manager/profile-requests?focus=${n.related_id}`;
    // A family said "won't ride" after the bus had left (riders app part 2).
    if (n.type === "rider_absence_late") return `/manager/absences?focus=${n.related_id}`;
    if (n.type === "parent_report_new") return `/manager/parent-reports?focus=${n.related_id}`;
    // A supervisor reported a child who boarded despite an approved change —
    // related_id is that change request, so open it.
    if (n.type === "boarding_flag") return `/manager/change-requests?focus=${n.related_id}`;
    return null;
  }

  function openItem(n: ManagerNotification) {
    const href = targetFor(n);
    if (!href) return;
    router.push(href);
  }

  return (
    <Popover
      width={340}
      trigger={({ open, toggle, ref }) => (
        <button ref={ref} onClick={() => { if (!open) loadList(true); toggle(); }} aria-label={t("notif.title")} title={t("notif.title")} className="relative grid h-8 w-8 place-items-center rounded-[6px] text-rail-muted hover:bg-rail-hover hover:text-rail-fg">
          <Ic n="inbox" size={17} />
          {unread > 0 && <span className="absolute -end-0.5 -top-0.5 rounded-[4px] bg-[#d5503f] px-1 text-[11.5px] font-semibold leading-[14px] text-fg-fixed tnum">{unread > 99 ? `${num(99, lang)}+` : num(unread, lang)}</span>}
        </button>
      )}
    >
      {(close) => (
        <>
          <div className="sticky top-0 flex items-center justify-between gap-2 border-b border-line bg-raised px-4 py-2.5">
            <span className="t-sec">{t("notif.title")}</span>
            <span className="-me-2 flex">
              <button onClick={toggleMuted} className="btn btn-icon btn-sm" aria-label={muted ? t("notif.soundOn") : t("notif.soundOff")} title={muted ? t("notif.soundOn") : t("notif.soundOff")}><Ic n={muted ? "mute" : "sound"} size={16} /></button>
              <button onClick={() => loadList(false)} className="btn btn-icon btn-sm" aria-label={t("common.reload")} title={t("common.reload")}><Ic n="refresh" size={16} /></button>
            </span>
          </div>
          {loading ? (
            <div className="space-y-3 p-4"><Sk w="70%" /><Sk w="90%" /><Sk w="50%" /></div>
          ) : !items.length ? (
            <p className="px-4 py-6 text-muted">{t("notif.none")}</p>
          ) : (
            items.map((n) => {
              const go = targetFor(n) !== null;
              return (
                <button key={n.id} disabled={!go} onClick={() => { close(); openItem(n); }} className={cx("block w-full border-b border-line px-4 py-3 text-start last:border-0", go && "hover:bg-hover")}>
                  <span className="flex items-baseline justify-between gap-3">
                    <span className="font-medium text-fg">{n.title}</span>
                    <span className="shrink-0 text-[12px] text-muted">{fmtDateTime(n.created_at, lang)}</span>
                  </span>
                  {n.body && <span className="mt-0.5 block text-[13px] text-muted">{n.body}</span>}
                </button>
              );
            })
          )}
        </>
      )}
    </Popover>
  );
}
