"use client";

import { useCallback, useEffect, useState } from "react";
import { listRoutes, type ManagerRoute } from "@/lib/manager";
import { routeColor } from "@/lib/mapbox";
import { useT } from "@/lib/i18n";
import { useToast } from "@/lib/toast";
import StatusBadge from "@/components/StatusBadge";
import RouteEditor from "@/components/RouteEditor";
import RouteDetail from "@/components/RouteDetail";
import RoutesOverview from "@/components/RoutesOverview";
import { Empty, Ic, PageHeader, SkRows, num, plural } from "@/components/ui";

export default function ManagerRoutesPage() {
  const { t, tx, lang } = useT();
  const toast = useToast();
  const [routes, setRoutes] = useState<ManagerRoute[]>([]);
  const [loading, setLoading] = useState(true);
  const [error, setError] = useState<string | null>(null);
  const [viewRoute, setViewRoute] = useState<ManagerRoute | null>(null);
  const [editorOpen, setEditorOpen] = useState(false);
  const [editRoute, setEditRoute] = useState<ManagerRoute | null>(null);
  const [overviewOpen, setOverviewOpen] = useState(false);

  const load = useCallback(async () => {
    setLoading(true);
    setError(null);
    try {
      setRoutes(await listRoutes());
    } catch (e) {
      setError(e instanceof Error ? e.message : t("common.loadFailed"));
    } finally {
      setLoading(false);
    }
    // eslint-disable-next-line react-hooks/exhaustive-deps
  }, []);

  useEffect(() => {
    load();
  }, [load]);

  return (
    <div>
      <PageHeader
        title={t("nav.routes")}
        meta={<>{loading ? t("common.loading") : plural(routes.length, lang, ["route", "routes"], ["خط واحد", "خطان", "خطوط", "خطًا"])}</>}
        actions={<><button
            onClick={() => setOverviewOpen(true)}
            disabled={routes.length === 0}
            className="btn btn-line disabled:opacity-40"
          >
            {t("routes.viewAll")}
          </button>
          <button
            onClick={() => setEditorOpen(true)}
            className="btn btn-primary"
          >
            <Ic n="plus" size={15} />{t("routes.newRoute")}
          </button></>}
      />

      {error && (
        <div className="note note-bad mb-4">
          {error} <button onClick={load} className="underline hover:text-bad">{t("common.retry")}</button>
        </div>
      )}

      {!loading && routes.length === 0 && !error ? (
        <Empty
          title={tx("No routes yet", "لا توجد مسارات بعد")}
          action={<button onClick={() => setEditorOpen(true)} className="btn btn-primary"><Ic n="plus" size={15} />{t("routes.newRoute")}</button>}
        >
          {tx("Draw a route on the map and place its stops; trips and arrival times follow from it.", "ارسم المسار على الخريطة وضع محطاته؛ الرحلات ومواعيد الوصول تُبنى عليه.")}
        </Empty>
      ) : (
      <div className="tbl-wrap">
        <table className="tbl tbl-link min-w-[560px]">
          <thead>
            <tr>
              <th>{t("common.route")}</th>
              <th className="!text-end">{t("routes.stops")}</th>
              <th className="!text-end">{tx("Length", "الطول")}</th>
              <th className="!text-end">{tx("Planned time", "الزمن المخطط")}</th>
            </tr>
          </thead>
          <tbody>
            {loading && routes.length === 0 && <SkRows rows={6} cols={[260, 40, 70, 70]} />}
            {routes.map((r, i) => (
              <tr key={r.id} onClick={() => setViewRoute(r)} tabIndex={0} onKeyDown={(e) => e.key === "Enter" && setViewRoute(r)}>
                <td>
                  <span className="flex items-center gap-2.5">
                    <span className="h-3 w-[3px] shrink-0 rounded-full" style={{ background: routeColor(r.color, i) }} />
                    <bdi className="main">{r.name}</bdi>
                    {!r.is_active && <StatusBadge status="inactive" />}
                  </span>
                </td>
                <td className="num">{num(r.stops?.length ?? 0, lang)}</td>
                <td className="num">{r.total_km != null ? `${num(r.total_km, lang, 1)} ${tx("km", "كم")}` : "–"}</td>
                <td className="num">{r.est_minutes != null ? `${num(r.est_minutes, lang)} ${tx("min", "د")}` : "–"}</td>
              </tr>
            ))}
          </tbody>
        </table>
      </div>
      )}

      {/* Route detail (read-only map + timed stops, with Edit / Delete) */}
      {viewRoute && (
        <RouteDetail
          route={viewRoute}
          onClose={() => setViewRoute(null)}
          onEdit={() => {
            setEditRoute(viewRoute);
            setViewRoute(null);
          }}
          onDeleted={() => {
            setViewRoute(null);
            toast.success(t("toast.deleted"));
            load();
          }}
        />
      )}

      {/* All-routes overview (read-only, each route in its color) */}
      {overviewOpen && <RoutesOverview routes={routes} onClose={() => setOverviewOpen(false)} />}

      {/* Map-based route editor (create or edit) */}
      {(editorOpen || editRoute) && (
        <RouteEditor
          route={editRoute ?? undefined}
          onClose={() => {
            setEditorOpen(false);
            setEditRoute(null);
          }}
          onSaved={(_saved) => {
            const editing = !!editRoute;
            setEditorOpen(false);
            setEditRoute(null);
            toast.success(editing ? t("toast.saved") : t("toast.created"));
            load();
          }}
        />
      )}
    </div>
  );
}
