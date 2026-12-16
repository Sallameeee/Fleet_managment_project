"use client";

import { useCallback, useEffect, useRef, useState } from "react";
import { useRouter } from "next/navigation";
import {
  managerMe,
  managerLogout,
  managerGetToken,
  cachedManagerProfile,
  onSessionState,
  SessionError,
  canAccess,
  getManagerSlug,
  getImpersonation,
  type ManagerProfile,
  type Impersonation,
} from "@/lib/manager";
import { useT } from "@/lib/i18n";
import { ModuleProvider } from "@/lib/module";
import Sidebar, { type NavItem } from "@/classic/components/Sidebar";
import ThemeToggle from "@/classic/components/ThemeToggle";
import { NewLookButton } from "@/components/DesignReturn";
import LanguageSwitcher from "@/classic/components/LanguageSwitcher";
import NotificationBell from "@/classic/components/NotificationBell";
import UrgentPulse from "@/classic/components/UrgentPulse";
import PushOptIn from "@/classic/components/PushOptIn";
import ReauthModal, { SessionStrip } from "@/classic/components/ReauthModal";
import TripSearch from "@/classic/components/trips/TripSearch";
import { DEMO_ON } from "@/lib/demo";
import { MANAGER_NAV, TRIPS_ON } from "@/lib/managerNav";

export default function ManagerLayout({ children }: { children: React.ReactNode }) {
  const router = useRouter();
  const { t } = useT();
  const [profile, setProfile] = useState<ManagerProfile | null>(null);
  const [impersonation, setImpersonation] = useState<Impersonation | null>(null);
  const [unread, setUnread] = useState(0);
  const [navOpen, setNavOpen] = useState(false); // mobile off-canvas nav

  // Settings → logo upload announces the new logo so the sidebar updates at once.
  useEffect(() => {
    function onBrand(e: Event) {
      const url = (e as CustomEvent<string | null>).detail ?? null;
      setProfile((p) => (p ? { ...p, org_logo_url: url } : p));
    }
    window.addEventListener("routemind:branding", onBrand);
    return () => window.removeEventListener("routemind:branding", onBrand);
  }, []);

  useEffect(() => {
    setImpersonation(getImpersonation());
  }, []);

  // The session never ends by itself. Network errors and server restarts keep the
  // (cached) dashboard on screen and retry; a session the server no longer knows
  // asks for the password in a modal; only a deactivated account signs out.
  const [conn, setConn] = useState<"ok" | "offline">("ok");
  const [reauth, setReauth] = useState(false);
  const [reauthOpen, setReauthOpen] = useState(false);
  const reload = useRef<() => void>(() => {});

  useEffect(() => {
    if (!managerGetToken()) {
      router.replace("/org-login"); // never signed in in this browser
      return;
    }
    let active = true;
    let needsReload = false;
    let timer: ReturnType<typeof setTimeout> | null = null;
    let delay = 2000;
    const cached = cachedManagerProfile();
    if (cached) setProfile(cached);
    const signOut = () => {
      managerLogout();
      router.replace("/org-login");
    };
    const askPassword = () => {
      needsReload = true;
      setReauth(true);
      setReauthOpen(true);
    };
    const load = () => {
      if (timer) clearTimeout(timer);
      managerMe()
        .then((p) => {
          if (!active) return;
          setProfile(p);
          setConn("ok");
          setReauth(false);
          setReauthOpen(false);
          needsReload = false;
          delay = 2000;
        })
        .catch((e: unknown) => {
          if (!active) return;
          const reason = e instanceof SessionError ? e.reason : "network";
          if (reason === "forbidden") return signOut();
          if (reason === "auth") return askPassword();
          setConn("offline");
          timer = setTimeout(load, delay);
          delay = Math.min(delay * 2, 60000);
        });
    };
    reload.current = () => {
      delay = 2000;
      load();
    };
    load();
    const off = onSessionState((kind, state) => {
      if (kind !== "manager" || !active) return;
      if (state === "reauth") askPassword();
      else if (state === "forbidden") signOut();
      else if (state === "signedOut") router.replace("/org-login"); // Sign out pressed in another tab
      else if (state === "ok") {
        setReauth(false);
        setReauthOpen(false);
        if (needsReload) load(); // signed in again (here or in another tab)
      }
    });
    const onOnline = () => reload.current();
    window.addEventListener("online", onOnline);
    return () => {
      active = false;
      off();
      if (timer) clearTimeout(timer);
      window.removeEventListener("online", onOnline);
    };
  }, [router]);

  // The Alerts badge (yellow + red unread) and urgent (red) cards come from one
  // light poll: <UrgentPulse> below (/events/pulse every 15 s, and right away
  // when the alerts page marks something read).
  const onUnread = useCallback((n: number) => setUnread(n), []);

  if (!profile) {
    // Nothing cached yet (first visit in this browser): still never a sign-out.
    if (reauth && impersonation)
      return (
        <div className="flex min-h-screen items-start justify-center pt-24">
          <div className="w-full max-w-lg space-y-3 rounded-xl border border-amber-500/40 bg-amber-500/10 p-4 text-sm text-amber-100">
            <p>{t("session.impEnded")}</p>
            <button
              onClick={() => {
                managerLogout();
                router.replace("/dashboard");
              }}
              className="rounded-md border border-amber-500/50 px-3 py-1 font-medium hover:bg-amber-500/20"
            >
              {t("session.backToPlatform")}
            </button>
          </div>
        </div>
      );
    if (reauth)
      return (
        <div className="min-h-screen">
          <ReauthModal
            kind="manager"
            open
            slug={getManagerSlug()}
            onDone={() => reload.current()}
            onLater={() => reload.current()}
          />
        </div>
      );
    if (conn === "offline")
      return (
        <div className="flex min-h-screen items-start justify-center pt-24">
          <div className="w-full max-w-lg">
            <SessionStrip state="offline" onRetry={() => reload.current()} />
          </div>
        </div>
      );
    return null;
  }

  const module = profile.module ?? "university";
  const isSchool = module === "school";

  // Enabled feature gate. undefined (old backend / not yet deployed) → all-on, so
  // the nav never silently loses items before the flags feature is live.
  const enabled = profile.enabled_features;
  const featureOn = (f?: string) => !f || !enabled || enabled.includes(f);

  const items: NavItem[] = MANAGER_NAV.filter(
    (n) =>
      (!n.perm || canAccess(profile, n.perm)) &&
      (!n.anyPerm || n.anyPerm.some((x) => canAccess(profile, x))) &&
      (!n.schoolOnly || isSchool) &&
      (!n.demoOnly || !!profile.is_demo) &&
      featureOn(n.feature) &&
      (!n.features || n.features.some((f) => featureOn(f))),
  ).map((n) => ({
    href: n.href,
    // School orgs reuse the SAME systems, just relabelled.
    label: isSchool && n.key === "nav.drivers" ? t("nav.supervisors")
      : isSchool && n.key === "nav.passengers" ? t("nav.students")
      : !isSchool && n.key === "nav.parentReports" ? t("nav.studentReports")
      : t(n.key),
    badge: n.href === "/manager/alerts" ? unread : undefined,
    group: isSchool && n.group === "nav.grpRiders" ? t("nav.grpStudents") : t(n.group),
  }));

  const slug = getManagerSlug();

  function handleLogout() {
    managerLogout();
    router.replace("/org-login");
  }

  function exitImpersonation() {
    managerLogout();
    router.replace("/dashboard");
  }

  return (
    <div className="flex min-h-screen">
      <Sidebar
        title={t("login.managerTitle")}
        items={items}
        open={navOpen}
        onClose={() => setNavOpen(false)}
        orgName={profile?.org_name ?? null}
        logoUrl={profile?.org_logo_url ?? null}
      />
      <div className="flex min-w-0 flex-1 flex-col">
        {conn === "offline" && <SessionStrip state="offline" onRetry={() => reload.current()} />}
        {reauth && !impersonation && !reauthOpen && (
          <SessionStrip state="reauth" onSignIn={() => setReauthOpen(true)} />
        )}
        {reauth && impersonation && (
          <div
            role="status"
            className="flex items-center justify-between gap-3 border-b border-amber-500/40 bg-amber-500/10 px-4 py-2 text-sm text-amber-100 md:px-6"
          >
            <span>{t("session.impEnded")}</span>
            <button
              onClick={exitImpersonation}
              className="shrink-0 rounded-md border border-amber-500/50 px-3 py-1 font-medium hover:bg-amber-500/20"
            >
              {t("session.backToPlatform")}
            </button>
          </div>
        )}
        <ReauthModal
          kind="manager"
          open={reauth && reauthOpen && !impersonation}
          identity={profile.username ?? null}
          slug={slug}
          expectedId={profile.id}
          onDone={() => reload.current()}
          onLater={() => setReauthOpen(false)}
        />
        {impersonation && (
          <div className="flex items-center justify-between gap-3 border-b border-amber-500/40 bg-amber-500/10 px-6 py-2 text-sm text-amber-200">
            <span>
              {t("header.viewingAs")} <strong>{impersonation.org_name}</strong> ({t("header.impersonation")})
            </span>
            <button
              onClick={exitImpersonation}
              className="rounded-md border border-amber-500/50 px-3 py-1 font-medium text-amber-100 hover:bg-amber-500/20"
            >
              {t("header.exitImpersonation")}
            </button>
          </div>
        )}
        <header className="flex items-center gap-3 border-b border-ink-800 px-4 py-3 text-sm md:px-6 print:hidden">
          {/* Mobile: hamburger to open the off-canvas nav. Hidden at md+. */}
          <button
            onClick={() => setNavOpen(true)}
            aria-label="Open menu"
            className="rounded-lg border border-ink-700 p-1.5 text-slate-300 hover:border-brand hover:text-white md:hidden"
          >
            <svg width="18" height="18" viewBox="0 0 24 24" fill="none" stroke="currentColor" strokeWidth="2" strokeLinecap="round"><line x1="3" y1="6" x2="21" y2="6" /><line x1="3" y1="12" x2="21" y2="12" /><line x1="3" y1="18" x2="21" y2="18" /></svg>
          </button>
          <div className="flex flex-1 flex-wrap items-center justify-end gap-x-3 gap-y-2">
            {DEMO_ON && profile.is_demo && (
              <span title={t("demo.badgeHelp")} className="me-auto rounded-md border border-amber-500/50 bg-amber-500/10 px-2 py-1 text-xs font-medium text-amber-200">
                {t("demo.badge")}
              </span>
            )}
            {/* School-only: manager notification bell, next to the language toggle. */}
            {isSchool && <NotificationBell />}
            {/* Both modules: urgent (red) events + the Alerts badge count. */}
            {TRIPS_ON && canAccess(profile, "view_tracking") && <TripSearch />}
            <UrgentPulse onUnread={onUnread} />
            <LanguageSwitcher />
            <ThemeToggle />
            <NewLookButton />
            <span className="hidden text-slate-400 sm:inline">
              {t("header.signedInAs")} <span className="text-white">{profile.name}</span>
              {slug ? (
                <>
                  {" · "}
                  <span className="text-brand-sage">{slug}</span>
                </>
              ) : null}
            </span>
            <button
              onClick={handleLogout}
              className="rounded-lg border border-ink-700 px-3 py-1.5 text-slate-300 transition-colors hover:border-brand hover:text-white"
            >
              {t("header.signOut")}
            </button>
          </div>
        </header>
        <main className="flex-1 p-4 md:p-6 print:p-0">
          {/* Urgent alerts on this device, with the dashboard closed (alert delivery). */}
          {featureOn("alerts") && (canAccess(profile, "manage_trips") || canAccess(profile, "view_tracking")) && !impersonation && <PushOptIn />}
          <ModuleProvider module={module}>{children}</ModuleProvider>
        </main>
      </div>
    </div>
  );
}
