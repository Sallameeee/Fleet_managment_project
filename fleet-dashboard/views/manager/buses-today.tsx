"use client";

import { useCallback, useEffect, useState } from "react";
import { getBusesToday, type BusToday } from "@/lib/manager";
import { useT } from "@/lib/i18n";
import { useIsSchool } from "@/lib/module";
import { Bus, Chip, Empty, PageHeader, Sk, num } from "@/components/ui";

// Poll so a manager watching this page sees approved changes / trip starts appear.
const POLL_MS = 20000;

// Today's date as YYYY-MM-DD in the browser's local time (the manager's zone).
function localToday(): string {
  const d = new Date();
  return `${d.getFullYear()}-${String(d.getMonth() + 1).padStart(2, "0")}-${String(d.getDate()).padStart(2, "0")}`;
}

function StatusPill({ status }: { status: BusToday["trip_status"] }) {
  const { tx } = useT();
  if (status === "active") return <Chip tone="good" live>{tx("On the road", "في الطريق")}</Chip>;
  if (status === "completed") return <Chip>{tx("Finished", "انتهت")}</Chip>;
  return <Chip line>{tx("Not started", "لم تبدأ")}</Chip>;
}

export default function ManagerBusesTodayPage() {
  const { t, lang } = useT();
  const isSchool = useIsSchool();
  const [buses, setBuses] = useState<BusToday[]>([]);
  const [date, setDate] = useState<string>("");
  // The day being viewed (YYYY-MM-DD, browser-local). Default = today; future OK.
  const [selectedDate, setSelectedDate] = useState<string>(localToday());
  const [loading, setLoading] = useState(true);
  const [error, setError] = useState<string | null>(null);
  const isToday = selectedDate === localToday();

  const load = useCallback(async () => {
    setError(null);
    try {
      const d = await getBusesToday(selectedDate);
      setBuses(d.buses);
      setDate(d.date);
    } catch (e) {
      setError(e instanceof Error ? e.message : t("common.loadFailed"));
    } finally {
      setLoading(false);
    }
    // eslint-disable-next-line react-hooks/exhaustive-deps
  }, [selectedDate]);

  useEffect(() => {
    if (!isSchool) return;
    setLoading(true);
    load();
    // Live-poll only when viewing TODAY; other days are static snapshots.
    if (!isToday) return;
    const id = setInterval(load, POLL_MS);
    return () => clearInterval(id);
  }, [isSchool, load, isToday]);

  if (!isSchool) {
    return <div className="text-sm text-muted">This page is only available for school organizations.</div>;
  }

  const totals = buses.reduce(
    (acc, b) => ({ onboard: acc.onboard + b.onboard_count, movedIn: acc.movedIn + b.moved_in_count, movedOut: acc.movedOut + b.moved_out_count }),
    { onboard: 0, movedIn: 0, movedOut: 0 },
  );

  return (
    <div className="max-w-5xl">
      <PageHeader
        title={t("nav.busesToday")}
        meta={t("busesToday.subtitle")}
        actions={
          <>
            {date && !isToday && <Chip tone="warn">{selectedDate > localToday() ? t("busesToday.preview") : t("busesToday.pastDay")}</Chip>}
            {!isToday && (
              <button onClick={() => setSelectedDate(localToday())} className="btn btn-quiet btn-sm">
                {t("busesToday.today")}
              </button>
            )}
            <input
              type="date"
              value={selectedDate}
              onChange={(e) => setSelectedDate(e.target.value || localToday())}
              className={"field field-sm !w-auto" + (isToday ? "" : " is-set")}
              aria-label={t("common.date")}
            />
          </>
        }
      />
      {buses.length > 0 && (
        <div className="mb-8 flex flex-wrap gap-x-10 gap-y-3">
          <div><div className="t-num">{num(totals.onboard, lang)}</div><div className="t-label">{t("busesToday.onboard")}</div></div>
          <div><div className="t-num text-accent">{num(totals.movedIn, lang)}</div><div className="t-label">{t("busesToday.joined")}</div></div>
          <div><div className={"t-num " + (totals.movedOut ? "text-warn" : "")}>{num(totals.movedOut, lang)}</div><div className="t-label">{t("busesToday.left")}</div></div>
        </div>
      )}

      {error && <div className="note note-bad mb-4">{error}</div>}
      {loading ? (
        <div className="space-y-6">{[0, 1, 2].map((k) => <div key={k} className="space-y-2"><Sk w={220} h={16} className="block" /><Sk w="100%" h={44} className="block" /></div>)}</div>
      ) : buses.length === 0 ? (
        <Empty title={t("busesToday.none")} />
      ) : (
        <div className="space-y-8">
          {buses.map((b) => (
            <section key={b.route_id}>
              <div className="flex flex-wrap items-center gap-x-3 gap-y-1.5 border-b border-line-strong pb-2.5">
                {b.vehicle_bus_number && <Bus n={b.vehicle_bus_number} />}
                <bdi className="t-sec">{b.route_name || "–"}</bdi>
                <StatusPill status={b.trip_status} />
                <span className="ms-auto flex items-center gap-4 text-[13px] text-muted">
                  <bdi>{b.supervisor_name || t("busesToday.noSupervisor")}</bdi>
                  <span className="font-medium text-fg tnum">{num(b.onboard_count, lang)} {t("busesToday.onboard")}</span>
                </span>
              </div>

              {b.riding.length === 0 ? (
                <p className="py-3 text-[13px] text-muted">{t("busesToday.empty")}</p>
              ) : (
                <ul className="grid gap-x-8 sm:grid-cols-2 lg:grid-cols-3">
                  {b.riding.map((s) => (
                    <li key={s.student_id} className="min-w-0 border-b border-line py-2">
                      <div className="flex items-center gap-2">
                        <bdi className="truncate text-[13.5px] text-fg">{s.name || "–"}</bdi>
                        {s.moved_in && <Chip tone="good">{t("busesToday.joinedToday")}</Chip>}
                      </div>
                      <div className="truncate text-[12px] text-muted">
                        {[s.class_name, s.grade, s.drop_off_stop].filter(Boolean).join(lang === "ar" ? "، " : " · ")}
                      </div>
                    </li>
                  ))}
                </ul>
              )}

              {b.moved_out.length > 0 && (
                <div className="note note-warn mt-3 block">
                  <span className="font-medium">{t("busesToday.notToday")} ({num(b.moved_out.length, lang)}): </span>
                  {b.moved_out.map((m, k) => (
                    <span key={m.student_id} className="text-body">
                      {k > 0 && (lang === "ar" ? "، " : ", ")}
                      <bdi>{m.name}</bdi>
                      {m.to_route_name && <span className="text-muted"> → <bdi>{m.to_route_name}</bdi></span>}
                    </span>
                  ))}
                </div>
              )}
            </section>
          ))}
        </div>
      )}
    </div>
  );
}
