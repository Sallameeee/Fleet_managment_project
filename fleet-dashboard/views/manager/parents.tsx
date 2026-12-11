"use client";

import { useCallback, useEffect, useMemo, useState } from "react";
import { listParents, type ManagerParent, type ParentChild } from "@/lib/manager";
import { useT } from "@/lib/i18n";
import { useIsSchool } from "@/lib/module";
import AccountAccess from "@/components/AccountAccess";
import { Avatar, Empty, Ic, PageHeader, SearchBox, Sk, plural } from "@/components/ui";

export default function ManagerParentsPage() {
  const { t, tx, lang } = useT();
  const isSchool = useIsSchool();
  const [parents, setParents] = useState<ManagerParent[]>([]);
  const [loading, setLoading] = useState(true);
  const [error, setError] = useState<string | null>(null);
  const [query, setQuery] = useState("");

  const load = useCallback(async () => {
    setLoading(true);
    setError(null);
    try {
      setParents(await listParents());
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

  const filtered = useMemo(() => {
    const q = query.trim().toLowerCase();
    if (!q) return parents;
    return parents.filter(
      (p) =>
        (p.name ?? "").toLowerCase().includes(q) ||
        (p.email ?? "").toLowerCase().includes(q) ||
        p.children.some((c) => (c.name ?? "").toLowerCase().includes(q)),
    );
  }, [parents, query]);

  if (!isSchool) {
    return <div className="text-sm text-muted">This page is only available for school organizations.</div>;
  }

  return (
    <div>
      <PageHeader
        title={t("parents.title")}
        meta={<>{loading ? t("common.loading") : `${plural(parents.length, lang, ["parent", "parents"], ["ولي أمر واحد", "وليا أمر", "أولياء أمور", "ولي أمر"])}${lang === "ar" ? "، " : ". "}${t("parents.subtitle")}`}</>}
        actions={<><SearchBox value={query} onChange={setQuery} placeholder={t("parents.search")} className="w-64 max-w-[60vw]" />
          <button onClick={load} className="btn btn-quiet btn-icon" title={t("common.reload")} aria-label={t("common.reload")}><Ic n="refresh" size={16} /></button></>}
      />

      {error && (
        <div className="note note-bad mb-4">
          {error} <button onClick={load} className="link">{t("common.retry")}</button>
        </div>
      )}

      {!loading && parents.length === 0 && !error && (
        <Empty title={t("parents.none")} />
      )}
      {!loading && parents.length > 0 && filtered.length === 0 && (
        <Empty title={t("parents.noMatch")} action={<button onClick={() => setQuery("")} className="btn btn-line">{tx("Clear the search", "مسح البحث")}</button>} />
      )}

      {loading && parents.length === 0 && <div className="space-y-5 pt-2">{[0, 1, 2, 3].map((k) => <Sk key={k} h={44} className="block" />)}</div>}
      <div className="border-t border-line">
        {filtered.map((p) => (
          <ParentCard key={p.id} p={p} />
        ))}
      </div>
    </div>
  );
}

function ParentCard({ p }: { p: ManagerParent }) {
  const { t } = useT();
  const [access, setAccess] = useState(false);
  return (
    <div className="border-b border-line py-4">
      <div className="grid gap-x-8 gap-y-3 md:grid-cols-[minmax(240px,5fr)_7fr_auto]">
        {/* the parent */}
        <div className="flex min-w-0 items-start gap-3">
          <Avatar name={p.name ?? p.email ?? "?"} />
          <div className="min-w-0">
            <span className="block truncate font-medium text-fg"><bdi>{p.name ?? "–"}</bdi></span>
            <div className="mt-0.5 space-y-0.5 text-[12.5px] text-muted">
              {p.email && <a href={`mailto:${p.email}`} className="link-quiet block truncate" dir="ltr">{p.email}</a>}
              {p.phone && <a href={`tel:${p.phone}`} className="link-quiet block tnum" dir="ltr">{p.phone}</a>}
            </div>
          </div>
        </div>

        {/* their children */}
        <ul className="min-w-0 space-y-2">
          {p.children.length === 0 ? (
            <li className="text-[13px] text-muted">{t("parents.noChildren")}</li>
          ) : (
            p.children.map((c) => <ChildRow key={c.id} c={c} />)
          )}
        </ul>

        <div className="flex items-start md:justify-end">
          <button type="button" onClick={() => setAccess((v) => !v)} aria-expanded={access} className="btn btn-quiet btn-sm">
            <Ic n="key" size={14} />
            {t("account.signIn")}
          </button>
        </div>
      </div>
      {access && (
        <div className="mt-3 md:ms-12">
          <AccountAccess accountId={p.id} name={p.name} />
        </div>
      )}
    </div>
  );
}

function ChildRow({ c }: { c: ParentChild }) {
  const { t, lang } = useT();
  const sep = lang === "ar" ? "، " : " · ";
  const meta = [c.grade, c.class_name].filter(Boolean).join(sep);
  return (
    <li className="min-w-0">
      <div className="flex items-baseline gap-2">
        <bdi className="truncate text-[13.5px] text-fg">{c.name ?? "–"}</bdi>
        {meta && <span className="shrink-0 text-[12px] text-muted">{meta}</span>}
      </div>
      <div className="truncate text-[12px] text-muted">
        <bdi>{c.route_name ?? t("common.notDefined")}</bdi>
        {" → "}
        <bdi>{c.drop_off_stop ?? t("parents.noDropOff")}</bdi>
      </div>
    </li>
  );
}
