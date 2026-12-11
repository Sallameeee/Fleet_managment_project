"use client";

import { useCallback, useEffect, useMemo, useRef, useState, type ReactNode } from "react";
import { useT } from "@/lib/i18n";
import { useToast } from "@/lib/toast";
import { fmtDateTime, localizeDigits } from "@/lib/time";
import { fill } from "@/classic/components/alerts/util";
import DeliveryList, { deliveryStatus } from "@/classic/components/notify/DeliveryList";
import {
  getDeliveries,
  getMyNotify,
  getNotifyLog,
  getOrgNotify,
  isIOS,
  pushState,
  pushSupport,
  saveMyPrefs,
  saveOrgNotify,
  sendTest,
  turnOff,
  turnOn,
  type Delivery,
  type MyNotify,
  type NotifyPolicy,
  type NotifyPrefs,
  type OrgNotify,
  type PushState,
} from "@/lib/push";

/**
 * Notifications (alert delivery): this device (turn on, test), the channels,
 * what reaches me (types, channels, summary, quiet hours) and — for owners —
 * the organization's defaults and who has what. Both modules; the defaults
 * and wording come from the org's module on the server.
 */
export default function NotificationsPage() {
  const { t, lang } = useT();
  const toast = useToast();
  const [me, setMe] = useState<MyNotify | null>(null);
  const [org, setOrg] = useState<OrgNotify | null>(null);
  const [error, setError] = useState<string | null>(null);
  const [dev, setDev] = useState<PushState | null>(null);
  const [busy, setBusy] = useState<string | null>(null);
  const [test, setTest] = useState<Delivery[] | null>(null);
  const [draft, setDraft] = useState<NotifyPrefs | null>(null);
  const [orgDraft, setOrgDraft] = useState<NotifyPolicy | null>(null);
  const [log, setLog] = useState<{ all: boolean; rows: Delivery[] | null }>({ all: false, rows: null });
  const [installable, setInstallable] = useState(false);
  const ar = lang === "ar";

  const load = useCallback(async () => {
    try {
      const m = await getMyNotify();
      setMe(m);
      setDraft(m.prefs);
      const o = await getOrgNotify().catch(() => null);
      setOrg(o);
      if (o) setOrgDraft(o.policy);
    } catch (e) {
      setError(e instanceof Error ? e.message : t("common.loadFailed"));
    }
  }, [t]);

  useEffect(() => {
    load();
    pushState().then(setDev).catch(() => setDev("unsupported"));
    const onInst = () => setInstallable(!!window.__fleetInstall);
    onInst();
    window.addEventListener("fleet:installable", onInst);
    return () => window.removeEventListener("fleet:installable", onInst);
  }, [load]);

  // the test card: follow the outcome until the device confirms (≤ 20 s)
  const polls = useRef(0);
  useEffect(() => {
    if (!test?.length) return;
    const open = test.filter((d) => ["queued", "sending", "sent"].includes(d.status) && d.channel !== "email");
    if (!open.length || polls.current > 10) return;
    const id = window.setTimeout(async () => {
      polls.current += 1;
      const r = await getDeliveries(test.map((d) => d.id)).catch(() => null);
      if (r) setTest(r.rows);
    }, 2000);
    return () => window.clearTimeout(id);
  }, [test]);

  async function on() {
    if (!me?.config.vapid_public_key) return toast.error(t("nt.test.notReady"));
    setBusy("on");
    try {
      setDev(await turnOn(me.config.vapid_public_key, lang));
      await load();
    } catch (e) {
      toast.error(e instanceof Error ? e.message : t("common.failed"));
    } finally {
      setBusy(null);
    }
  }

  async function off() {
    setBusy("off");
    try {
      setDev(await turnOff());
      await load();
    } finally {
      setBusy(null);
    }
  }

  async function runTest() {
    setBusy("test");
    setTest(null);
    polls.current = 0;
    try {
      const r = await sendTest();
      setTest(r.rows);
      if (!r.rows.length) toast.error(t("nt.test.none"));
    } catch (e) {
      toast.error(e instanceof Error ? e.message : t("common.failed"));
    } finally {
      setBusy(null);
    }
  }

  async function savePrefs(reset = false) {
    if (!draft) return;
    setBusy("prefs");
    try {
      const r = await saveMyPrefs(reset ? { reset: true } : draft);
      setDraft(r.prefs);
      toast.success(t("toast.saved"));
      await load();
    } catch (e) {
      toast.error(e instanceof Error ? e.message : t("common.failed"));
    } finally {
      setBusy(null);
    }
  }

  async function saveOrg(reset = false) {
    if (!orgDraft) return;
    setBusy("org");
    try {
      const r = await saveOrgNotify(reset ? { reset: true } : orgDraft);
      setOrgDraft(r.policy);
      toast.success(t("toast.saved"));
      await load();
    } catch (e) {
      toast.error(e instanceof Error ? e.message : t("common.failed"));
    } finally {
      setBusy(null);
    }
  }

  async function showLog(all: boolean) {
    setLog({ all, rows: null });
    if (all) {
      const r = await getNotifyLog().catch(() => ({ rows: [] as Delivery[] }));
      setLog({ all, rows: r.rows });
    }
  }

  async function install() {
    const p = window.__fleetInstall;
    if (!p) return;
    await p.prompt();
    window.__fleetInstall = null;
    setInstallable(false);
  }

  const types = me?.options.types ?? [];
  const label = useCallback((x: { label: string; label_ar: string }) => (ar ? x.label_ar : x.label), [ar]);
  const card = "rounded-xl border border-ink-800 bg-ink-900/40 p-4 md:p-5";
  const h2 = "text-base font-semibold text-white";
  const inputCls = "rounded-lg border border-ink-700 bg-ink-850 px-2 py-1.5 text-sm text-slate-100 focus:border-brand focus:outline-none";
  const btn = "rounded-lg border border-ink-700 px-3 py-1.5 text-sm text-slate-200 transition-colors hover:border-brand hover:text-white disabled:opacity-50";
  const primary = "rounded-lg bg-brand px-3 py-1.5 text-sm font-medium text-white hover:bg-brand-dark disabled:opacity-60";
  const support = typeof window !== "undefined" ? pushSupport() : "unsupported";
  const roles = me?.options.roles ?? [];
  const roleWord = (r: string) => t(r === "owner" ? "role.owner" : `role.${r}`);

  const devState = useMemo(() => {
    switch (dev) {
      case "on":
        return { title: t("nt.dev.on"), hint: t("nt.dev.onHint"), tone: "border-emerald-500/40 bg-emerald-500/10" };
      case "denied":
        return { title: t("nt.dev.denied"), hint: t("nt.dev.deniedHint"), tone: "border-red-500/40 bg-red-500/10" };
      case "ios_install":
        return { title: t("nt.dev.ios"), hint: t("nt.dev.iosSteps"), tone: "border-amber-500/40 bg-amber-500/10" };
      case "unsupported":
        return { title: t("nt.dev.unsupported"), hint: t("nt.dev.unsupportedHint"), tone: "border-ink-700 bg-ink-850" };
      default:
        return { title: t("nt.dev.off"), hint: t("nt.dev.offHint"), tone: "border-amber-500/40 bg-amber-500/10" };
    }
  }, [dev, t]);

  return (
    <div className="mx-auto max-w-4xl space-y-4">
      <div>
        <h1 className="text-2xl font-semibold text-white">{t("nt.title")}</h1>
        <p className="text-sm text-slate-400">{t("nt.subtitle")}</p>
        <div className="mt-3 flex flex-wrap gap-2 text-xs">
          <span className="rounded-full bg-red-500/15 px-2.5 py-1 text-red-200">{t("nt.rule.red")}</span>
          <span className="rounded-full bg-amber-500/15 px-2.5 py-1 text-amber-200">{t("nt.rule.yellow")}</span>
          <span className="rounded-full bg-emerald-500/10 px-2.5 py-1 text-emerald-200">{t("nt.rule.green")}</span>
        </div>
      </div>

      {error && <div className="rounded-lg border border-red-500/40 bg-red-500/10 px-4 py-3 text-sm text-red-300">{error}</div>}
      {!me && !error && <div className="text-slate-500">{t("common.loading")}</div>}

      {me && (
        <>
          {/* this device */}
          <section className={card}>
            <h2 className={h2}>{t("nt.dev.title")}</h2>
            <div className={`mt-3 rounded-lg border px-4 py-3 ${devState.tone}`}>
              <p className="font-medium text-white">{devState.title}</p>
              <p className="mt-0.5 text-sm text-slate-300">{devState.hint}</p>
            </div>
            <div className="mt-3 flex flex-wrap items-center gap-2">
              {dev === "off" && support === "ok" && (
                <button disabled={busy === "on"} onClick={on} className={primary}>
                  {t("nt.on")}
                </button>
              )}
              <button disabled={busy === "test"} onClick={runTest} className={dev === "on" ? primary : btn}>
                {busy === "test" ? t("nt.testing") : t("nt.test")}
              </button>
              {dev === "on" && (
                <button disabled={busy === "off"} onClick={off} className={btn}>
                  {t("nt.off")}
                </button>
              )}
              {installable && (
                <button onClick={install} className={btn}>
                  {t("nt.install")}
                </button>
              )}
            </div>
            {!isIOS() && dev !== "unsupported" && <p className="mt-2 text-xs text-slate-500">{t("nt.dev.androidTip")}</p>}
            {test && test.length > 0 && (
              <ul className="mt-3 space-y-1 rounded-lg border border-ink-800 bg-ink-950/40 p-3 text-sm">
                {test.map((d) => {
                  const st = deliveryStatus(d, t, lang);
                  const waiting = d.status === "sent" && d.channel !== "email";
                  return (
                    <li key={d.id} className="flex flex-wrap gap-x-2">
                      <span className="text-slate-300">
                        {t(`nt.via.${d.channel}`)}
                        {d.target_label ? ` (${d.target_label})` : ""}:
                      </span>
                      <span className={st.tone === "ok" ? "text-emerald-300" : st.tone === "bad" ? "text-red-300" : "text-slate-400"}>
                        {localizeDigits(st.text, lang)}
                      </span>
                      {waiting && <span className="text-xs text-slate-500">{t("nt.test.wait")}</span>}
                    </li>
                  );
                })}
              </ul>
            )}
            {me.devices.filter((d) => !d.disabled_at).length > 0 && (
              <div className="mt-4">
                <p className="text-xs font-medium uppercase tracking-wide text-slate-500">{t("nt.dev.others")}</p>
                <ul className="mt-1 space-y-1 text-sm">
                  {me.devices
                    .filter((d) => !d.disabled_at)
                    .map((d) => (
                      <li key={d.id} className="text-slate-300">
                        {d.label ?? "—"}
                        <span className="text-slate-500">
                          {" · "}
                          {d.last_ok_at ? fill(t("nt.dev.lastOk"), { t: fmtDateTime(d.last_ok_at, lang, { alwaysDate: true }) }) : t("nt.dev.never")}
                        </span>
                      </li>
                    ))}
                </ul>
              </div>
            )}
          </section>

          {/* channels */}
          <section className={card}>
            <h2 className={h2}>{t("nt.ch.title")}</h2>
            <ul className="mt-3 grid gap-2 text-sm sm:grid-cols-2">
              {[
                { k: "web_push", ok: me.config.web_push, note: t("nt.ch.ready") },
                { k: "email", ok: me.config.email, note: me.config.email ? `${t("nt.ch.ready")} (${me.config.email_provider})` : t("nt.ch.emailPending") },
                { k: "mobile_push", ok: me.config.mobile_push, note: me.config.mobile_push ? t("nt.ch.ready") : t("nt.ch.mobilePending") },
                { k: "sms", ok: false, note: t("nt.ch.later") },
              ].map((c) => (
                <li key={c.k} className="flex items-start gap-2 rounded-lg border border-ink-800 px-3 py-2">
                  <span className={`mt-1.5 h-2 w-2 shrink-0 rounded-full ${c.ok ? "bg-emerald-400" : "bg-slate-600"}`} />
                  <span>
                    <span className="text-slate-200">{t(`nt.ch.${c.k}`)}</span>
                    <span className="block text-xs text-slate-500">{c.note}</span>
                  </span>
                </li>
              ))}
            </ul>
          </section>

          {/* what reaches me */}
          {draft && (
            <section className={card}>
              <div className="flex flex-wrap items-baseline justify-between gap-2">
                <h2 className={h2}>{t("nt.me.title")}</h2>
                <span className="text-xs text-slate-500">{me.prefs.custom ? t("nt.me.custom") : t("nt.me.default")}</span>
              </div>
              <label className="mt-3 flex cursor-pointer items-center gap-2">
                <input type="checkbox" className="h-5 w-5 accent-[#3AA76D]" checked={draft.urgent} onChange={(e) => setDraft({ ...draft, urgent: e.target.checked })} />
                <span className="text-sm font-medium text-slate-100">{t("nt.me.urgent")}</span>
              </label>
              {!draft.urgent && <p className="ms-7 text-xs text-slate-500">{t("nt.me.urgentOff")}</p>}

              {draft.urgent && (
                <div className="ms-7 mt-2 space-y-3">
                  <div className="flex flex-wrap gap-4">
                    <label className="flex cursor-pointer items-center gap-2 text-sm text-slate-300">
                      <input type="checkbox" className="h-4 w-4 accent-[#3AA76D]" checked={draft.channels.push} onChange={(e) => setDraft({ ...draft, channels: { ...draft.channels, push: e.target.checked } })} />
                      {t("nt.me.push")}
                    </label>
                    <label className="flex cursor-pointer items-center gap-2 text-sm text-slate-300">
                      <input type="checkbox" className="h-4 w-4 accent-[#3AA76D]" checked={draft.channels.email} disabled={!me.email} onChange={(e) => setDraft({ ...draft, channels: { ...draft.channels, email: e.target.checked } })} />
                      {t("nt.me.email")}
                      {me.email && <span dir="ltr" className="text-xs text-slate-500">{me.email}</span>}
                    </label>
                  </div>
                  <p className="text-xs text-slate-500">{me.email ? localizeDigits(fill(t("nt.me.emailHint"), { n: me.policy.email_wait_min }), lang) : t("nt.me.noEmail")}</p>
                  <div>
                    <p className="text-sm text-slate-300">{t("nt.me.types")}</p>
                    {[
                      { title: t("nt.me.safety"), list: types.filter((x) => x.safety) },
                      { title: t("nt.me.service"), list: types.filter((x) => !x.safety) },
                    ].map((grp) => (
                      <div key={grp.title} className="mt-1.5">
                        <p className="text-xs text-slate-500">{grp.title}</p>
                        <div className="mt-1 flex flex-wrap gap-x-4 gap-y-1">
                          {grp.list.map((x) => (
                            <label key={x.type} className="flex cursor-pointer items-center gap-2 text-sm text-slate-300">
                              <input
                                type="checkbox"
                                className="h-4 w-4 accent-[#3AA76D]"
                                checked={!draft.types_off.includes(x.type)}
                                onChange={(e) =>
                                  setDraft({ ...draft, types_off: e.target.checked ? draft.types_off.filter((y) => y !== x.type) : [...draft.types_off, x.type] })
                                }
                              />
                              {label(x)}
                            </label>
                          ))}
                        </div>
                      </div>
                    ))}
                  </div>
                </div>
              )}

              <div className="mt-4 border-t border-ink-800 pt-4">
                <label className="block text-sm font-medium text-slate-100">{t("nt.me.digest")}</label>
                <select className={`${inputCls} mt-1.5`} value={draft.digest_every} onChange={(e) => setDraft({ ...draft, digest_every: e.target.value as NotifyPrefs["digest_every"] })}>
                  {me.options.digest_every.map((o) => (
                    <option key={o.value} value={o.value}>
                      {label(o)}
                    </option>
                  ))}
                </select>
                <p className="mt-1 text-xs text-slate-500">{t("nt.me.digestHint")}</p>
              </div>

              <div className="mt-4 border-t border-ink-800 pt-4">
                <label className="flex cursor-pointer items-center gap-2">
                  <input type="checkbox" className="h-5 w-5 accent-[#3AA76D]" checked={draft.quiet.enabled} onChange={(e) => setDraft({ ...draft, quiet: { ...draft.quiet, enabled: e.target.checked } })} />
                  <span className="text-sm font-medium text-slate-100">{t("nt.me.quiet")}</span>
                </label>
                {draft.quiet.enabled && (
                  <div className="ms-7 mt-2 space-y-2">
                    <div className="flex flex-wrap items-center gap-2 text-sm text-slate-300">
                      {t("nt.me.from")}
                      <input type="time" dir="ltr" className={inputCls} value={draft.quiet.start} onChange={(e) => setDraft({ ...draft, quiet: { ...draft.quiet, start: e.target.value } })} />
                      {t("nt.me.to")}
                      <input type="time" dir="ltr" className={inputCls} value={draft.quiet.end} onChange={(e) => setDraft({ ...draft, quiet: { ...draft.quiet, end: e.target.value } })} />
                    </div>
                    <select className={inputCls} value={draft.quiet.breakthrough} onChange={(e) => setDraft({ ...draft, quiet: { ...draft.quiet, breakthrough: e.target.value as NotifyPrefs["quiet"]["breakthrough"] } })}>
                      {(["safety", "all", "none"] as const).map((b) => (
                        <option key={b} value={b}>
                          {t(`nt.me.break.${b}`)}
                        </option>
                      ))}
                    </select>
                    <p className="text-xs text-slate-500">{t("nt.me.quietHint")}</p>
                  </div>
                )}
              </div>

              <div className="mt-4 flex flex-wrap gap-2">
                <button disabled={busy === "prefs"} onClick={() => savePrefs(false)} className={primary}>
                  {t("nt.me.save")}
                </button>
                {me.prefs.custom && (
                  <button disabled={busy === "prefs"} onClick={() => savePrefs(true)} className={btn}>
                    {t("nt.me.reset")}
                  </button>
                )}
              </div>
            </section>
          )}

          {/* the organization (owners / settings) */}
          {org?.can_edit && orgDraft && (
            <section className={card}>
              <h2 className={h2}>{t("nt.org.title")}</h2>
              <p className="text-sm text-slate-400">{t("nt.org.hint")}</p>
              <div className="mt-4 grid gap-4 md:grid-cols-2">
                {(["urgent_roles", "digest_roles"] as const).map((k) => (
                  <div key={k}>
                    <p className="text-sm font-medium text-slate-100">{t(k === "urgent_roles" ? "nt.org.urgentRoles" : "nt.org.digestRoles")}</p>
                    <div className="mt-1.5 flex flex-wrap gap-x-4 gap-y-1">
                      {roles.map((r) => (
                        <label key={r} className="flex cursor-pointer items-center gap-2 text-sm text-slate-300">
                          <input
                            type="checkbox"
                            className="h-4 w-4 accent-[#3AA76D]"
                            checked={orgDraft[k].includes(r)}
                            onChange={(e) => setOrgDraft({ ...orgDraft, [k]: e.target.checked ? [...orgDraft[k], r] : orgDraft[k].filter((x) => x !== r) })}
                          />
                          {roleWord(r)}
                        </label>
                      ))}
                    </div>
                  </div>
                ))}
              </div>

              <div className="mt-4 border-t border-ink-800 pt-4">
                <label className="flex cursor-pointer items-center gap-2">
                  <input type="checkbox" className="h-5 w-5 accent-[#3AA76D]" checked={orgDraft.escalation.enabled} onChange={(e) => setOrgDraft({ ...orgDraft, escalation: { ...orgDraft.escalation, enabled: e.target.checked } })} />
                  <span className="text-sm font-medium text-slate-100">{t("nt.org.escalation")}</span>
                </label>
                {orgDraft.escalation.enabled && (
                  <div className="ms-7 mt-2 space-y-1.5">
                    <div className="flex flex-wrap items-center gap-2 text-sm text-slate-300">
                      <Around text={t("nt.org.escAfter")}>
                        <NumberIn value={orgDraft.escalation.after_min} min={2} max={120} onChange={(n) => setOrgDraft({ ...orgDraft, escalation: { ...orgDraft.escalation, after_min: n } })} />
                      </Around>
                      {roles.map((r) => (
                        <label key={r} className="flex cursor-pointer items-center gap-1.5">
                          <input
                            type="checkbox"
                            className="h-4 w-4 accent-[#3AA76D]"
                            checked={orgDraft.escalation.to_roles.includes(r)}
                            onChange={(e) =>
                              setOrgDraft({
                                ...orgDraft,
                                escalation: { ...orgDraft.escalation, to_roles: e.target.checked ? [...orgDraft.escalation.to_roles, r] : orgDraft.escalation.to_roles.filter((x) => x !== r) },
                              })
                            }
                          />
                          {roleWord(r)}
                        </label>
                      ))}
                    </div>
                    <p className="text-xs text-slate-500">{t("nt.org.escHint")}</p>
                  </div>
                )}
              </div>

              <div className="mt-4 grid gap-4 border-t border-ink-800 pt-4 md:grid-cols-2">
                <div>
                  <div className="text-sm text-slate-300">
                    <Around text={t("nt.org.cap")}>
                      <NumberIn value={orgDraft.daily_cap} min={1} max={50} onChange={(n) => setOrgDraft({ ...orgDraft, daily_cap: n })} />
                    </Around>
                  </div>
                  <p className="mt-1 text-xs text-slate-500">{t("nt.org.capHint")}</p>
                </div>
                <div className="text-sm text-slate-300">
                  <Around text={t("nt.org.emailWait")}>
                    <NumberIn value={orgDraft.email_wait_min} min={0} max={60} onChange={(n) => setOrgDraft({ ...orgDraft, email_wait_min: n })} />
                  </Around>
                </div>
                <div>
                  <p className="text-sm text-slate-300">{t("nt.me.digest")}</p>
                  <select className={`${inputCls} mt-1`} value={orgDraft.digest_every} onChange={(e) => setOrgDraft({ ...orgDraft, digest_every: e.target.value as NotifyPolicy["digest_every"] })}>
                    {me.options.digest_every.map((o) => (
                      <option key={o.value} value={o.value}>
                        {label(o)}
                      </option>
                    ))}
                  </select>
                </div>
                <div>
                  <label className="flex cursor-pointer items-center gap-2 text-sm text-slate-300">
                    <input type="checkbox" className="h-4 w-4 accent-[#3AA76D]" checked={orgDraft.quiet.enabled} onChange={(e) => setOrgDraft({ ...orgDraft, quiet: { ...orgDraft.quiet, enabled: e.target.checked } })} />
                    {t("nt.me.quiet")}
                  </label>
                  {orgDraft.quiet.enabled && (
                    <div className="mt-1 flex flex-wrap items-center gap-2 text-sm text-slate-300">
                      <input type="time" dir="ltr" className={inputCls} value={orgDraft.quiet.start} onChange={(e) => setOrgDraft({ ...orgDraft, quiet: { ...orgDraft.quiet, start: e.target.value } })} />
                      {t("nt.me.to")}
                      <input type="time" dir="ltr" className={inputCls} value={orgDraft.quiet.end} onChange={(e) => setOrgDraft({ ...orgDraft, quiet: { ...orgDraft.quiet, end: e.target.value } })} />
                      <select className={inputCls} value={orgDraft.quiet.breakthrough} onChange={(e) => setOrgDraft({ ...orgDraft, quiet: { ...orgDraft.quiet, breakthrough: e.target.value as NotifyPolicy["quiet"]["breakthrough"] } })}>
                        {(["safety", "all", "none"] as const).map((b) => (
                          <option key={b} value={b}>
                            {t(`nt.me.break.${b}`)}
                          </option>
                        ))}
                      </select>
                    </div>
                  )}
                </div>
              </div>

              {org.options.module === "school" && (
                <div className="mt-4 border-t border-ink-800 pt-4">
                  <label className="flex cursor-pointer items-center gap-2">
                    <input type="checkbox" className="h-5 w-5 accent-[#3AA76D]" checked={orgDraft.onboard.enabled} onChange={(e) => setOrgDraft({ ...orgDraft, onboard: { ...orgDraft.onboard, enabled: e.target.checked } })} />
                    <span className="text-sm font-medium text-slate-100">{t("nt.org.onboard")}</span>
                  </label>
                  <p className="ms-7 text-xs text-slate-500">{t("nt.org.onboardHint")}</p>
                  {orgDraft.onboard.enabled && (
                    <div className="ms-7 mt-1.5 flex flex-wrap gap-x-4 gap-y-1">
                      {types
                        .filter((x) => org.options.onboard_types.includes(x.type))
                        .map((x) => (
                          <label key={x.type} className="flex cursor-pointer items-center gap-2 text-sm text-slate-300">
                            <input
                              type="checkbox"
                              className="h-4 w-4 accent-[#3AA76D]"
                              checked={orgDraft.onboard.types.includes(x.type)}
                              onChange={(e) =>
                                setOrgDraft({
                                  ...orgDraft,
                                  onboard: { ...orgDraft.onboard, types: e.target.checked ? [...orgDraft.onboard.types, x.type] : orgDraft.onboard.types.filter((y) => y !== x.type) },
                                })
                              }
                            />
                            {label(x)}
                          </label>
                        ))}
                    </div>
                  )}
                </div>
              )}

              <div className="mt-4 flex flex-wrap gap-2">
                <button disabled={busy === "org"} onClick={() => saveOrg(false)} className={primary}>
                  {t("nt.org.save")}
                </button>
                <button disabled={busy === "org"} onClick={() => saveOrg(true)} className={btn}>
                  {t("nt.org.reset")}
                </button>
              </div>

              <div className="mt-5 border-t border-ink-800 pt-4">
                <p className="text-sm font-medium text-slate-100">{t("nt.org.people")}</p>
                <ul className="mt-2 divide-y divide-ink-800 text-sm">
                  {org.people.map((p) => (
                    <li key={p.id} className="flex flex-wrap items-center gap-x-3 gap-y-1 py-2">
                      <span className="text-slate-200">{p.name ?? "—"}</span>
                      <span className="text-xs text-slate-500">{roleWord(p.role)}</span>
                      <span className={`text-xs ${p.urgent ? "text-emerald-300" : "text-slate-500"}`}>{p.urgent ? t("nt.org.urgentOn") : t("nt.org.urgentOffShort")}</span>
                      <span className={`text-xs ${p.devices ? "text-slate-300" : "text-amber-300"}`}>
                        {p.devices ? localizeDigits(fill(t("nt.org.devices"), { n: p.devices }), lang) : t("nt.org.noDevice")}
                      </span>
                      {p.has_email && p.email_on && <span className="text-xs text-slate-500">{t("nt.org.email")}</span>}
                    </li>
                  ))}
                </ul>
              </div>
            </section>
          )}

          {/* recent */}
          <section className={card}>
            <div className="flex flex-wrap items-center justify-between gap-2">
              <h2 className={h2}>{t("nt.log.title")}</h2>
              {org?.can_edit && (
                <div className="flex gap-1 rounded-lg border border-ink-800 p-0.5 text-xs">
                  {[false, true].map((all) => (
                    <button key={String(all)} onClick={() => showLog(all)} className={`rounded-md px-2.5 py-1 ${log.all === all ? "bg-ink-800 text-white" : "text-slate-400 hover:text-white"}`}>
                      {t(all ? "nt.log.all" : "nt.log.mine")}
                    </button>
                  ))}
                </div>
              )}
            </div>
            <div className="mt-3">
              {(() => {
                const rows = log.all ? log.rows : me.recent;
                if (!rows) return <p className="text-sm text-slate-500">{t("common.loading")}</p>;
                if (!rows.length) return <p className="text-sm text-slate-500">{t("nt.log.empty")}</p>;
                return <DeliveryList rows={rows} showWhen />;
              })()}
            </div>
          </section>
        </>
      )}
    </div>
  );
}

/** A sentence with a {n} slot: the words before, the input, the words after. */
function Around({ text, children }: { text: string; children: ReactNode }) {
  const [before, after = ""] = text.split("{n}");
  return (
    <span className="leading-9">
      {before.trim()} {children} {after.trim()}
    </span>
  );
}

function NumberIn({ value, min, max, onChange }: { value: number; min: number; max: number; onChange: (n: number) => void }) {
  return (
    <input
      type="number"
      dir="ltr"
      min={min}
      max={max}
      value={value}
      onChange={(e) => onChange(Math.max(min, Math.min(max, Number(e.target.value) || min)))}
      className="mx-1 inline-block w-16 rounded-lg border border-ink-700 bg-ink-850 px-2 py-1 text-sm text-slate-100 focus:border-brand focus:outline-none"
    />
  );
}
