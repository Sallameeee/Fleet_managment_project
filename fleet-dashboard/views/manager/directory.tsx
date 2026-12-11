"use client";

import { useCallback, useEffect, useState } from "react";
import { getSchoolDirectory, getDriverLogs, type DirectoryPerson, type LogEvent } from "@/lib/manager";
import { useT } from "@/lib/i18n";
import { useIsSchool } from "@/lib/module";
import EventList from "@/components/EventList";
import { Avatar, Bus, Empty, Ic, PageHeader, num } from "@/components/ui";

export default function ManagerDirectoryPage() {
  const { t } = useT();
  const isSchool = useIsSchool();
  const [supervisors, setSupervisors] = useState<DirectoryPerson[]>([]);
  const [busDrivers, setBusDrivers] = useState<DirectoryPerson[]>([]);
  const [loading, setLoading] = useState(true);
  const [error, setError] = useState<string | null>(null);

  const load = useCallback(async () => {
    setLoading(true);
    setError(null);
    try {
      const d = await getSchoolDirectory();
      setSupervisors(d.supervisors);
      setBusDrivers(d.bus_drivers);
    } catch (e) {
      setError(e instanceof Error ? e.message : t("common.loadFailed"));
    } finally {
      setLoading(false);
    }
    // eslint-disable-next-line react-hooks/exhaustive-deps
  }, []);

  useEffect(() => {
    if (isSchool) load();
  }, [isSchool, load]);

  if (!isSchool) {
    return <div className="text-sm text-muted">This page is only available for school organizations.</div>;
  }

  return (
    <div>
      <PageHeader
        title={<>{t("dir.title")}</>}
        meta={loading ? t("common.loading") : t("dir.subtitle")}
        actions={<button onClick={load} className="btn btn-quiet btn-icon" title={t("common.reload")} aria-label={t("common.reload")}><Ic n="refresh" size={16} /></button>}
      />

      {error && (
        <div className="note note-bad mb-4">
          {error} <button onClick={load} className="link">{t("common.retry")}</button>
        </div>
      )}

      {/* Supervisors are the app drivers that generate events → show per-driver logs. */}
      <Section title={t("dir.supervisors")} people={supervisors} loading={loading} withEvents />
      <div className="h-8" />
      <Section title={t("dir.busDrivers")} people={busDrivers} loading={loading} />
    </div>
  );
}

function Section({ title, people, loading, withEvents = false }: { title: string; people: DirectoryPerson[]; loading: boolean; withEvents?: boolean }) {
  const { t, lang } = useT();
  return (
    <div>
      <h2 className="t-sec mb-1">
        {title} {!loading && <span className="font-normal text-muted tnum">{num(people.length, lang)}</span>}
      </h2>
      {!loading && people.length === 0 ? (
        <Empty title={t("dir.none")} />
      ) : (
        <div className="grid grid-cols-1 gap-x-10 border-t border-line lg:grid-cols-2">
          {people.map((p) => (
            <PersonCard key={p.id} p={p} withEvents={withEvents} />
          ))}
        </div>
      )}
    </div>
  );
}

function PersonCard({ p, withEvents = false }: { p: DirectoryPerson; withEvents?: boolean }) {
  const { t } = useT();
  const route = p.route_name ?? t("dir.noRoute");

  // Per-driver events (lazy-loaded on first expand).
  const [open, setOpen] = useState(false);
  const [events, setEvents] = useState<LogEvent[] | null>(null);
  const [loadingEvents, setLoadingEvents] = useState(false);

  async function toggleEvents() {
    const next = !open;
    setOpen(next);
    if (next && events === null) {
      setLoadingEvents(true);
      try {
        setEvents(await getDriverLogs(p.id));
      } catch {
        setEvents([]);
      } finally {
        setLoadingEvents(false);
      }
    }
  }

  return (
    <div className="border-b border-line py-3">
      <div className="flex items-center gap-3">
        <Avatar name={p.name ?? "?"} />
        <div className="min-w-0 flex-1">
          <span className="block truncate font-medium text-fg"><bdi>{p.name ?? "–"}</bdi></span>
          <div className="mt-0.5 flex min-w-0 items-center gap-2 text-[12.5px] text-muted">
            {p.vehicle_bus_number && <Bus n={p.vehicle_bus_number} />}
            <bdi className="truncate">{route}</bdi>
          </div>
        </div>
        {p.phone ? (
          <a href={`tel:${p.phone}`} className="btn btn-line btn-sm shrink-0 tnum" dir="ltr" title={t("dir.call")}>
            <Ic n="phone" size={14} />
            {p.phone}
          </a>
        ) : (
          <span className="shrink-0 text-[12.5px] text-faint">{t("dir.noPhone")}</span>
        )}
      </div>

      {withEvents && (
        <div className="mt-1.5 ps-12">
          <button onClick={toggleEvents} aria-expanded={open} className="link-quiet inline-flex items-center gap-1 text-[12.5px]">
            {open ? t("logs.hideEvents") : t("logs.driverEvents")}
            <Ic n="chevron" size={13} className={open ? "rotate-180 transition-transform" : "transition-transform"} />
          </button>
          {open && (
            <div className="mt-3">
              {loadingEvents ? (
                <p className="py-2 text-[12.5px] text-muted">{t("common.loading")}</p>
              ) : (
                <EventList events={events ?? []} showDriver={false} emptyText={t("logs.none")} />
              )}
            </div>
          )}
        </div>
      )}
    </div>
  );
}
