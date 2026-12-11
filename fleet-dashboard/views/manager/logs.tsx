"use client";

import { useRouter } from "next/navigation";
import { TRIPS_ON } from "@/lib/managerNav";
import { useCallback, useEffect, useRef, useState } from "react";
import Link from "next/link";
import { getTodayLogs, getAllLogs, type LogEvent } from "@/lib/manager";
import { useT } from "@/lib/i18n";
import { useIsSchool } from "@/lib/module";
import EventList from "@/components/EventList";
import { PageHeader } from "@/components/ui";

const POLL_MS = 15000; // live feed refresh cadence

type Mode = "today" | "all";

function ManagerLogsPage() {
  const { t } = useT();
  const isSchool = useIsSchool();
  const [mode, setMode] = useState<Mode>("today");
  const [events, setEvents] = useState<LogEvent[]>([]);
  const [loading, setLoading] = useState(true);
  const [error, setError] = useState<string | null>(null);
  const modeRef = useRef(mode);
  modeRef.current = mode;

  const load = useCallback(async (m: Mode, spinner: boolean) => {
    if (spinner) setLoading(true);
    setError(null);
    try {
      const data = m === "today" ? await getTodayLogs() : await getAllLogs();
      // Ignore a response that arrived after the user switched modes.
      if (modeRef.current === m) setEvents(data);
    } catch (e) {
      if (modeRef.current === m) setError(e instanceof Error ? e.message : t("common.loadFailed"));
    } finally {
      if (spinner) setLoading(false);
    }
    // eslint-disable-next-line react-hooks/exhaustive-deps
  }, []);

  useEffect(() => {
    if (!isSchool) return;
    load(mode, true);
    // Live auto-append only in "today" mode (polling — no push).
    if (mode !== "today") return;
    const id = setInterval(() => load("today", false), POLL_MS);
    return () => clearInterval(id);
  }, [isSchool, mode, load]);

  if (!isSchool) {
    return <div className="text-sm text-muted">This page is only available for school organizations.</div>;
  }

  return (
    <div>
      <PageHeader
        title={t("logs.title")}
        meta={loading ? t("common.loading") : mode === "today" ? t("logs.subtitleToday") : t("logs.subtitleAll")}
        actions={<><Link href="/manager/logs/settings" className="rounded-lg border border-accent-line px-3 py-2 text-sm text-accent transition-colors hover:bg-accent-soft">
            {t("nav.editLogs")}
          </Link>
          {mode === "today" && !loading && (
            <span className="inline-flex items-center gap-1.5 text-xs text-accent">
              <span className="relative flex h-2 w-2">
                <span className="absolute inline-flex h-full w-full animate-ping rounded-full bg-accent-solid opacity-75" />
                <span className="relative inline-flex h-2 w-2 rounded-full bg-accent-solid" />
              </span>
              {t("logs.live")}
            </span>
          )}
          <button onClick={() => load(mode, true)} className="btn btn-line">
            ↻ {t("common.reload")}
          </button></>}
      />

      {/* Mode toggle: today (live) ↔ full logs */}
      <div className="mb-5 inline-flex rounded-lg border border-line-strong p-0.5">
        {(["today", "all"] as Mode[]).map((m) => (
          <button
            key={m}
            onClick={() => setMode(m)}
            className={"rounded-md px-4 py-1.5 text-sm font-medium transition-colors " + (mode === m ? "bg-accent-solid text-on-accent" : "text-muted hover:text-fg")}
          >
            {m === "today" ? t("logs.today") : t("logs.all")}
          </button>
        ))}
      </div>

      {error && (
        <div className="note note-bad mb-4">
          {error} <button onClick={() => load(mode, true)} className="underline hover:text-bad">{t("common.retry")}</button>
        </div>
      )}

      {loading ? (
        <div className="rounded-lg border border-line px-4 py-10 text-center text-sm text-muted">{t("common.loading")}</div>
      ) : (
        <EventList events={events} emptyText={mode === "today" ? t("logs.noneToday") : t("logs.none")} />
      )}
    </div>
  );
}

// Logs and Alerts showed the same events; they are one page now (Alerts). The
// alert settings stay at /manager/logs/settings (flag off: the old page).
export default function LogsRedirect() {
  const router = useRouter();
  useEffect(() => {
    if (TRIPS_ON) router.replace("/manager/alerts");
  }, [router]);
  return TRIPS_ON ? null : <ManagerLogsPage />;
}
