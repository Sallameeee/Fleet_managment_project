"use client";

import { useCallback, useEffect, useRef, useState } from "react";
import {
  cancelApkUpload,
  createAppRelease,
  deleteAppRelease,
  inspectApkUpload,
  listAppReleases,
  planApkUpload,
  updateAppRelease,
  uploadApkPart,
  type ApkInspection,
  type AppRelease,
  type ReleasesOverview,
} from "@/lib/api";
import { useT } from "@/lib/i18n";
import { useToast } from "@/lib/toast";
import Button from "@/classic/components/Button";
import { fmt, timeAgo } from "@/classic/components/PhoneReadiness";
import Icon from "@/classic/components/Icon";
import { TZ } from "@/lib/time";

const ANDROID: Record<number, string> = {
  21: "5.0", 22: "5.1", 23: "6", 24: "7.0", 25: "7.1", 26: "8.0", 27: "8.1", 28: "9", 29: "10",
  30: "11", 31: "12", 32: "12L", 33: "13", 34: "14", 35: "15", 36: "16",
};

function mb(bytes: number): string {
  const v = bytes / (1024 * 1024);
  return `${v >= 10 ? Math.round(v) : v.toFixed(1)} MB`;
}

function shortKey(hex: string | null | undefined): string {
  if (!hex) return "—";
  const h = hex.toUpperCase();
  return `${h.slice(0, 4)} ${h.slice(4, 8)} … ${h.slice(-8, -4)} ${h.slice(-4)}`;
}

function when(iso: string | null | undefined, lang: string): string {
  if (!iso) return "—";
  return new Date(iso).toLocaleDateString(lang === "ar" ? "ar-EG" : "en-GB", { day: "numeric", month: "short", year: "numeric", timeZone: TZ });
}

type Phase =
  | { kind: "idle" }
  | { kind: "uploading"; file: File; part: number; parts: number; sent: number; uploadId: string }
  | { kind: "reading"; file: File }
  | { kind: "review"; file: File; facts: ApkInspection; uploadId: string };

export default function AppReleasesPage() {
  const { t, lang } = useT();
  const toast = useToast();
  const [data, setData] = useState<ReleasesOverview | null>(null);
  const [error, setError] = useState<string | null>(null);

  const load = useCallback(async () => {
    try {
      setData(await listAppReleases());
      setError(null);
    } catch (e) {
      setError(e instanceof Error ? e.message : t("common.loadFailed"));
    }
  }, []);

  useEffect(() => {
    load();
  }, [load]);

  const live = data?.releases.find((r) => r.status === "published") ?? null;

  async function act(r: AppRelease, patch: Parameters<typeof updateAppRelease>[1], done: string) {
    try {
      await updateAppRelease(r.id, patch);
      toast.success(done);
      await load();
    } catch (e) {
      toast.error(e instanceof Error ? e.message : t("common.failed"));
    }
  }

  async function remove(r: AppRelease) {
    if (!window.confirm(fmt(t("rel.deleteConfirm"), { b: r.build_number }))) return;
    try {
      await deleteAppRelease(r.id);
      toast.success(t("toast.deleted"));
      await load();
    } catch (e) {
      toast.error(e instanceof Error ? e.message : t("common.failed"));
    }
  }

  return (
    <div className="mx-auto max-w-6xl">
      <header className="mb-6 flex flex-wrap items-end justify-between gap-4">
        <div className="max-w-2xl">
          <h1 className="text-2xl font-semibold text-white">{t("rel.title")}</h1>
          <p className="mt-1 text-sm leading-relaxed text-slate-400">{t("rel.subtitle")}</p>
        </div>
        <div className="rounded-xl border border-ink-800 bg-ink-900/60 px-4 py-2.5">
          <p className="text-xs text-slate-500">{t("rel.live")}</p>
          {live ? (
            <p className="text-lg font-semibold text-white" dir="ltr">
              {live.version} <span className="text-sm font-normal text-slate-400">build {live.build_number}</span>
            </p>
          ) : (
            <p className="text-sm text-slate-400">{t("rel.liveNone")}</p>
          )}
        </div>
      </header>

      {error && (
        <div className="mb-4 rounded-lg border border-red-500/40 bg-red-500/10 px-4 py-3 text-sm text-red-300">
          {error} <button onClick={load} className="underline hover:text-red-200">{t("common.retry")}</button>
        </div>
      )}
      {data && !data.available && (
        <div className="mb-4 rounded-lg border border-amber-500/40 bg-amber-500/10 px-4 py-3 text-sm text-amber-300">{t("rel.notSetUp")}</div>
      )}

      <div className="grid gap-6 lg:grid-cols-[minmax(0,1fr)_340px]">
        <div className="min-w-0 space-y-6">
          <NewRelease live={live} onDone={load} />
          <section aria-labelledby="track">
            <h2 id="track" className="mb-3 text-base font-semibold text-white">{t("rel.track")}</h2>
            {data && data.releases.length === 0 && <p className="rounded-xl border border-dashed border-ink-700 px-4 py-6 text-sm text-slate-400">{t("rel.empty")}</p>}
            <ol className="relative space-y-4 ps-7 before:absolute before:inset-y-2 before:start-[11px] before:w-px before:bg-ink-700">
              {data?.releases.map((r) => (
                <ReleaseNode key={r.id} r={r} live={live?.id === r.id} lang={lang} onAct={act} onDelete={remove} />
              ))}
            </ol>
          </section>
        </div>
        <WhoRunsWhat data={data} lang={lang} />
      </div>
    </div>
  );
}

function ReleaseNode({ r, live, lang, onAct, onDelete }: {
  r: AppRelease;
  live: boolean;
  lang: string;
  onAct: (r: AppRelease, patch: Parameters<typeof updateAppRelease>[1], done: string) => void;
  onDelete: (r: AppRelease) => void;
}) {
  const { t } = useT();
  const published = r.status === "published";
  const notes = (lang === "ar" ? r.notes_ar || r.notes_en : r.notes_en || r.notes_ar).split("\n").map((l) => l.replace(/^[-•*]\s*/, "").trim()).filter(Boolean);
  const o = r.outcomes;
  return (
    <li className="relative">
      <span
        aria-hidden
        className={`absolute -start-7 top-4 h-[22px] w-[22px] rounded-full border-2 ${
          live ? "border-brand bg-brand shadow-[0_0_0_4px_rgb(58_167_109/0.18)]" : published ? "border-brand-sage bg-ink-950" : "border-dashed border-slate-500 bg-ink-950"
        }`}
      />
      <article className={`rounded-2xl border px-4 py-4 sm:px-5 ${live ? "border-brand/40 bg-brand/[0.06]" : "border-ink-800 bg-ink-900/40"}`}>
        <div className="flex flex-wrap items-baseline gap-x-3 gap-y-1">
          <h3 className="text-xl font-semibold text-white" dir="ltr">{r.version}</h3>
          <span className="text-sm text-slate-400" dir="ltr">build {r.build_number}</span>
          <span className={`rounded-full px-2.5 py-0.5 text-xs font-semibold ${published ? "bg-brand/15 text-brand-sage" : "bg-ink-800 text-slate-400"}`}>
            {t(published ? "rel.status.published" : "rel.status.draft")}
          </span>
          <span className={`rounded-full px-2.5 py-0.5 text-xs font-semibold ${r.mandatory ? "bg-amber-500/15 text-amber-300" : "bg-ink-800 text-slate-400"}`}>
            {t(r.mandatory ? "rel.mandatory" : "rel.optional")}
          </span>
          <span className="ms-auto text-xs text-slate-500">{when(r.published_at ?? r.created_at, lang)}</span>
        </div>

        {notes.length > 0 && (
          <ul className="mt-3 space-y-1 text-sm text-slate-300" dir={lang === "ar" && r.notes_ar ? "rtl" : "ltr"}>
            {notes.slice(0, 4).map((n, i) => (
              <li key={i} className="flex gap-2"><Icon name="check" className="mt-0.5 text-brand-sage" />{n}</li>
            ))}
          </ul>
        )}

        <dl className="mt-4 grid grid-cols-2 gap-x-4 gap-y-2 text-xs sm:grid-cols-4">
          <div><dt className="text-slate-500">{t("rel.fact.size")}</dt><dd className="text-slate-200" dir="ltr">{mb(r.size_bytes)}</dd></div>
          <div><dt className="text-slate-500">{t("rel.onBuild")}</dt><dd className="text-slate-200">{r.drivers_on_build}</dd></div>
          <div className="col-span-2"><dt className="text-slate-500">{t("rel.fact.signer")}</dt><dd className="truncate font-medium text-slate-200" dir="ltr" title={r.signer_sha256 ?? ""}>{shortKey(r.signer_sha256)}</dd></div>
          {r.min_supported_build > 0 && (
            <div className="col-span-2 sm:col-span-4"><dd className="text-amber-300">{fmt(t("rel.minAllowed"), { b: r.min_supported_build })}</dd></div>
          )}
        </dl>

        {o && (
          <div className="mt-3 flex flex-wrap gap-2 text-xs">
            {(["offered", "downloaded", "installed", "failed"] as const).map((k) => (
              <span key={k} className={`rounded-lg border px-2 py-1 ${k === "failed" && o.failed > 0 ? "border-red-500/40 text-red-300" : k === "installed" && o.installed > 0 ? "border-brand/40 text-brand-sage" : "border-ink-700 text-slate-400"}`}>
                {t(`rel.out.${k}`)} <b className="font-semibold">{o[k]}</b>
              </span>
            ))}
            {o.last_failure && <span className="w-full text-red-300/90">{fmt(t("rel.lastFailure"), { r: o.last_failure })}</span>}
          </div>
        )}

        <div className="mt-4 flex flex-wrap gap-2 border-t border-ink-800 pt-3">
          <button
            onClick={() => onAct(r, { status: published ? "draft" : "published" }, published ? t("toast.updated") : t("rel.publishedToast"))}
            className={`rounded-lg px-3 py-1.5 text-sm font-medium transition-colors ${published ? "border border-ink-700 text-slate-300 hover:border-brand hover:text-white" : "bg-brand text-white hover:bg-brand-dark"}`}
          >
            {t(published ? "rel.act.unpublish" : "rel.act.publish")}
          </button>
          <button
            onClick={() => onAct(r, { mandatory: !r.mandatory }, t("toast.updated"))}
            className="rounded-lg border border-ink-700 px-3 py-1.5 text-sm text-slate-300 hover:border-brand hover:text-white"
          >
            {t(r.mandatory ? "rel.act.optional" : "rel.act.mandatory")}
          </button>
          <button onClick={() => onDelete(r)} className="ms-auto rounded-lg border border-red-500/40 px-3 py-1.5 text-sm text-red-300 hover:bg-red-500/10">
            {t("rel.act.delete")}
          </button>
        </div>
      </article>
    </li>
  );
}

function NewRelease({ live, onDone }: { live: AppRelease | null; onDone: () => void }) {
  const { t } = useT();
  const toast = useToast();
  const [phase, setPhase] = useState<Phase>({ kind: "idle" });
  const [err, setErr] = useState<string | null>(null);
  const [notesAr, setNotesAr] = useState("");
  const [notesEn, setNotesEn] = useState("");
  const [mandatory, setMandatory] = useState(false);
  const [minBuild, setMinBuild] = useState(0);
  const [confirmKey, setConfirmKey] = useState(false);
  const [saving, setSaving] = useState(false);
  const [drag, setDrag] = useState(false);
  const input = useRef<HTMLInputElement>(null);
  const cancelled = useRef(false);

  function reset() {
    setPhase({ kind: "idle" });
    setNotesAr("");
    setNotesEn("");
    setMandatory(false);
    setMinBuild(live?.min_supported_build ?? 0);
    setConfirmKey(false);
    setErr(null);
    if (input.current) input.current.value = "";
  }

  async function start(file: File) {
    setErr(null);
    if (!file.name.toLowerCase().endsWith(".apk")) {
      setErr(t("rel.notApk"));
      return;
    }
    cancelled.current = false;
    let uploadId = "";
    let partsTotal = 0;
    try {
      const plan = await planApkUpload(file.size, file.name);
      uploadId = plan.upload_id;
      partsTotal = plan.parts.length;
      let done = 0;
      for (const p of plan.parts) {
        if (cancelled.current) return;
        setPhase({ kind: "uploading", file, part: p.index + 1, parts: plan.parts.length, sent: done, uploadId });
        await uploadApkPart(p.url, file.slice(p.start, p.end), (sent) =>
          setPhase({ kind: "uploading", file, part: p.index + 1, parts: plan.parts.length, sent: done + sent, uploadId }),
        );
        done += p.end - p.start;
      }
      setPhase({ kind: "reading", file });
      const facts = await inspectApkUpload(plan.upload_id, plan.parts.length);
      setMinBuild(live?.min_supported_build ?? 0);
      setPhase({ kind: "review", file, facts, uploadId });
    } catch (e) {
      if (uploadId) cancelApkUpload(uploadId, partsTotal || 1);
      setPhase({ kind: "idle" });
      setErr(e instanceof Error ? e.message : t("common.failed"));
    }
  }

  async function cancel() {
    cancelled.current = true;
    if (phase.kind === "uploading" || phase.kind === "review") {
      const parts = phase.kind === "uploading" ? phase.parts : phase.facts.parts.length;
      await cancelApkUpload(phase.uploadId, parts);
    }
    reset();
  }

  async function save(publish: boolean) {
    if (phase.kind !== "review") return;
    setSaving(true);
    setErr(null);
    try {
      await createAppRelease({
        inspection_token: phase.facts.inspection_token,
        notes_ar: notesAr,
        notes_en: notesEn,
        mandatory,
        min_supported_build: minBuild,
        publish,
        confirm_signer_change: confirmKey,
      });
      toast.success(publish ? t("rel.publishedToast") : t("rel.draftToast"));
      reset();
      onDone();
    } catch (e) {
      setErr(e instanceof Error ? e.message : t("common.failed"));
    } finally {
      setSaving(false);
    }
  }

  const f = phase.kind === "review" ? phase.facts : null;
  const blockers: string[] = [];
  if (f) {
    if (!f.package_ok) blockers.push(fmt(t("rel.warn.package"), { pkg: f.package_name }));
    if (f.build_exists) blockers.push(fmt(t("rel.warn.exists"), { b: f.version_code }));
    if (f.signer_status === "unsigned") blockers.push(t("rel.signer.unsigned"));
  }
  const canSave = !!f && blockers.length === 0 && (f.signer_status !== "different" || confirmKey);

  return (
    <section aria-labelledby="new-release" className="rounded-2xl border border-ink-800 bg-ink-900/50 p-4 sm:p-5">
      <h2 id="new-release" className="text-base font-semibold text-white">{t("rel.new")}</h2>

      {phase.kind === "idle" && (
        <label
          onDragOver={(e) => {
            e.preventDefault();
            setDrag(true);
          }}
          onDragLeave={() => setDrag(false)}
          onDrop={(e) => {
            e.preventDefault();
            setDrag(false);
            const file = e.dataTransfer.files?.[0];
            if (file) start(file);
          }}
          className={`mt-3 flex cursor-pointer flex-col items-center justify-center gap-2 rounded-xl border-2 border-dashed px-4 py-8 text-center transition-colors focus-within:ring-2 focus-within:ring-brand ${drag ? "border-brand bg-brand/10" : "border-ink-700 hover:border-brand/60"}`}
        >
          <svg width="34" height="34" viewBox="0 0 24 24" fill="none" stroke="currentColor" strokeWidth="1.8" strokeLinecap="round" strokeLinejoin="round" className="text-brand-sage" aria-hidden>
            <rect x="6" y="2" width="12" height="20" rx="3" /><path d="M12 7v8m-3-3 3 3 3-3" />
          </svg>
          <span className="rounded-lg bg-brand px-4 py-2 text-sm font-medium text-white">{t("rel.pick")}</span>
          <span className="text-xs text-slate-500">{t("rel.drop")}</span>
          <span className="max-w-sm text-xs text-slate-400">{t("rel.pickHint")}</span>
          <input ref={input} type="file" accept=".apk,application/vnd.android.package-archive" className="sr-only" onChange={(e) => e.target.files?.[0] && start(e.target.files[0])} />
        </label>
      )}

      {phase.kind === "uploading" && (
        <div className="mt-4" aria-live="polite">
          <div className="flex items-baseline justify-between gap-3 text-sm">
            <span className="truncate text-slate-300" dir="ltr">{phase.file.name}</span>
            <span className="shrink-0 font-semibold text-white">{Math.floor((phase.sent / phase.file.size) * 100)}%</span>
          </div>
          <div className="mt-2 h-2.5 overflow-hidden rounded-full bg-ink-800" role="progressbar" aria-valuenow={Math.floor((phase.sent / phase.file.size) * 100)} aria-valuemin={0} aria-valuemax={100}>
            <div className="h-full rounded-full bg-brand transition-[width] duration-200" style={{ width: `${(phase.sent / phase.file.size) * 100}%` }} />
          </div>
          <div className="mt-2 flex items-center justify-between text-xs text-slate-400">
            <span>{fmt(t("rel.uploading"), { i: phase.part, n: phase.parts })}</span>
            <span dir="ltr">{mb(phase.sent)} / {mb(phase.file.size)}</span>
          </div>
          <button onClick={cancel} className="mt-2 text-xs text-slate-400 underline hover:text-white">{t("rel.cancelUpload")}</button>
        </div>
      )}

      {phase.kind === "reading" && (
        <p className="mt-4 flex items-center gap-2 text-sm text-slate-300" aria-live="polite">
          <span className="h-4 w-4 animate-spin rounded-full border-2 border-brand border-t-transparent motion-reduce:animate-none" />
          {t("rel.reading")}
        </p>
      )}

      {f && (
        <div className="mt-4 space-y-5">
          <dl className="grid grid-cols-2 gap-x-4 gap-y-3 rounded-xl border border-ink-800 bg-ink-950/40 p-4 text-sm sm:grid-cols-4">
            <div><dt className="text-xs text-slate-500">{t("rel.fact.version")}</dt><dd className="text-lg font-semibold text-white" dir="ltr">{f.version_name}</dd></div>
            <div><dt className="text-xs text-slate-500">{t("rel.fact.build")}</dt><dd className="text-lg font-semibold text-white" dir="ltr">{f.version_code}</dd></div>
            <div><dt className="text-xs text-slate-500">{t("rel.fact.size")}</dt><dd className="text-slate-200" dir="ltr">{mb(f.size_bytes)}</dd></div>
            <div><dt className="text-xs text-slate-500">{t("rel.fact.android")}</dt><dd className="text-slate-200">{f.min_sdk ? fmt(t("rel.fact.androidValue"), { v: ANDROID[f.min_sdk] ?? `API ${f.min_sdk}` }) : "—"}</dd></div>
            <div className="col-span-2 sm:col-span-4"><dt className="text-xs text-slate-500">{t("rel.fact.sha")}</dt><dd className="break-all text-xs text-slate-300" dir="ltr">{f.sha256}</dd></div>
            <div className="col-span-2 sm:col-span-4">
              <dt className="text-xs text-slate-500">{t("rel.fact.signer")}</dt>
              <dd className="text-xs text-slate-300" dir="ltr">{shortKey(f.signer_sha256)}</dd>
              <dd className={`mt-1 text-sm ${f.signer_status === "match" || f.signer_status === "first" ? "text-brand-sage" : "text-red-300"}`}>
                {fmt(t(`rel.signer.${f.signer_status}`), { b: f.previous?.build_number ?? "" })}
              </dd>
            </div>
          </dl>

          {(blockers.length > 0 || !f.newer_than_previous) && (
            <ul className="space-y-1.5 text-sm">
              {blockers.map((b) => <li key={b} className="rounded-lg border border-red-500/40 bg-red-500/10 px-3 py-2 text-red-300">{b}</li>)}
              {!f.newer_than_previous && f.previous && !f.build_exists && (
                <li className="rounded-lg border border-amber-500/40 bg-amber-500/10 px-3 py-2 text-amber-300">{fmt(t("rel.warn.older"), { b: f.version_code, p: f.previous.build_number })}</li>
              )}
            </ul>
          )}
          {f.signer_status === "different" && (
            <label className="flex items-start gap-2 text-sm text-red-300">
              <input type="checkbox" checked={confirmKey} onChange={(e) => setConfirmKey(e.target.checked)} className="mt-0.5 h-4 w-4 accent-[#EF4444]" />
              {t("rel.signer.confirm")}
            </label>
          )}

          <div className="grid gap-4 md:grid-cols-2">
            <label className="block">
              <span className="text-sm font-medium text-slate-200">{t("rel.notesAr")}</span>
              <textarea dir="rtl" lang="ar" rows={4} maxLength={2000} value={notesAr} onChange={(e) => setNotesAr(e.target.value)} placeholder={t("rel.notesArPh")}
                className="mt-1.5 w-full rounded-lg border border-ink-700 bg-ink-950 px-3 py-2 text-sm text-white placeholder:text-slate-600 focus:border-brand focus:outline-none" />
            </label>
            <label className="block">
              <span className="text-sm font-medium text-slate-200">{t("rel.notesEn")}</span>
              <textarea dir="ltr" lang="en" rows={4} maxLength={2000} value={notesEn} onChange={(e) => setNotesEn(e.target.value)} placeholder={t("rel.notesEnPh")}
                className="mt-1.5 w-full rounded-lg border border-ink-700 bg-ink-950 px-3 py-2 text-sm text-white placeholder:text-slate-600 focus:border-brand focus:outline-none" />
            </label>
            <p className="-mt-2 text-xs text-slate-500 md:col-span-2">{t("rel.notesHint")}</p>
          </div>

          <fieldset>
            <legend className="text-sm font-medium text-slate-200">{t("rel.kind")}</legend>
            <div className="mt-2 grid gap-2 sm:grid-cols-2">
              {[false, true].map((m) => (
                <label key={String(m)} className={`flex cursor-pointer gap-3 rounded-xl border px-3 py-3 transition-colors ${mandatory === m ? (m ? "border-amber-500/60 bg-amber-500/10" : "border-brand/60 bg-brand/10") : "border-ink-700 hover:border-ink-700/80"}`}>
                  <input type="radio" name="kind" checked={mandatory === m} onChange={() => setMandatory(m)} className={`mt-1 h-4 w-4 ${m ? "accent-[#F59E0B]" : "accent-[#3AA76D]"}`} />
                  <span>
                    <span className="block text-sm font-semibold text-white">{t(m ? "rel.mandatory" : "rel.optional")}</span>
                    <span className="block text-xs leading-relaxed text-slate-400">{t(m ? "rel.mandatoryHint" : "rel.optionalHint")}</span>
                  </span>
                </label>
              ))}
            </div>
          </fieldset>

          <label className="block max-w-xs">
            <span className="text-sm font-medium text-slate-200">{t("rel.minBuild")}</span>
            <input type="number" min={0} max={f.version_code} value={minBuild} onChange={(e) => setMinBuild(Math.max(0, Math.min(f.version_code, Number(e.target.value) || 0)))}
              className="mt-1.5 w-28 rounded-lg border border-ink-700 bg-ink-950 px-3 py-2 text-sm text-white focus:border-brand focus:outline-none" dir="ltr" />
            <span className="mt-1 block text-xs text-slate-500">{t("rel.minBuildHint")}</span>
          </label>

          <div className="flex flex-wrap items-center gap-2 border-t border-ink-800 pt-4">
            <Button type="button" onClick={() => save(true)} loading={saving} disabled={!canSave} className="w-auto px-6">{t("rel.publish")}</Button>
            <button type="button" onClick={() => save(false)} disabled={!canSave || saving} className="rounded-lg border border-ink-700 px-4 py-2 text-sm text-slate-300 hover:border-brand hover:text-white disabled:opacity-50">{t("rel.saveDraft")}</button>
            <button type="button" onClick={cancel} className="ms-auto text-sm text-slate-400 underline hover:text-white">{t("rel.startOver")}</button>
          </div>
        </div>
      )}

      {err && <p className="mt-3 rounded-lg border border-red-500/40 bg-red-500/10 px-3 py-2 text-sm text-red-300" role="alert">{err}</p>}
    </section>
  );
}

function WhoRunsWhat({ data, lang }: { data: ReleasesOverview | null; lang: string }) {
  const { t } = useT();
  const total = data?.adoption.reduce((a, b) => a + b.drivers, 0) ?? 0;
  const latest = data?.latest_build ?? null;
  const behind = data?.drivers.filter((d) => !d.up_to_date) ?? [];
  return (
    <aside aria-labelledby="who" className="h-fit rounded-2xl border border-ink-800 bg-ink-900/50 p-4 sm:p-5 lg:sticky lg:top-6">
      <h2 id="who" className="text-base font-semibold text-white">{t("rel.who")}</h2>
      <p className="mt-0.5 text-xs text-slate-500">{t("rel.whoHint")}</p>
      {data && total === 0 && <p className="mt-4 text-sm leading-relaxed text-slate-400">{t("rel.noDrivers")}</p>}
      {total > 0 && (
        <ul className="mt-4 space-y-3">
          {data!.adoption.map((a) => {
            const current = latest === null || (a.app_build !== null && a.app_build >= latest);
            return (
              <li key={`${a.app_build}`}>
                <div className="flex items-baseline justify-between text-sm">
                  <span className="text-slate-200" dir="ltr">{a.app_build === null ? t("rel.unknownBuild") : `${a.app_version ?? "?"} (${a.app_build})`}</span>
                  <span className="text-slate-400">{a.drivers}</span>
                </div>
                <div className="mt-1 h-2 overflow-hidden rounded-full bg-ink-800">
                  <div className={`h-full rounded-full ${current ? "bg-brand" : "bg-amber-400/80"}`} style={{ width: `${Math.max(4, (a.drivers / total) * 100)}%` }} />
                </div>
              </li>
            );
          })}
        </ul>
      )}
      {behind.length > 0 && (
        <div className="mt-5 border-t border-ink-800 pt-4">
          <h3 className="text-sm font-semibold text-amber-300">{t("rel.outdated")} <span className="font-normal text-slate-400">({behind.length})</span></h3>
          <ul className="mt-2 space-y-2.5">
            {behind.slice(0, 12).map((d) => (
              <li key={d.driver_id} className="text-sm">
                <div className="flex items-baseline justify-between gap-2">
                  <span className="truncate text-white">{d.name ?? d.username}</span>
                  <span className="shrink-0 text-xs text-amber-300" dir="ltr">{d.app_version ?? "?"}</span>
                </div>
                <div className="flex items-baseline justify-between gap-2 text-xs text-slate-500">
                  <span className="truncate">{d.org_name}</span>
                  <span className="shrink-0">{timeAgo(d.checked_at, lang)}</span>
                </div>
              </li>
            ))}
          </ul>
        </div>
      )}
    </aside>
  );
}
