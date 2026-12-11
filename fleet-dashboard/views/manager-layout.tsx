"use client";

import { useCallback, useEffect, useMemo, useRef, useState } from "react";
import { usePathname, useRouter } from "next/navigation";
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
import Rail, { MobileBar, ShellSkeleton } from "@/components/shell/Rail";
import Palette from "@/components/shell/Palette";
import { SectionTabsCtx } from "@/components/ui";
import { setDesign } from "@/lib/design";
import { entryFor, navFor } from "@/lib/nav";
import NotificationBell from "@/components/NotificationBell";
import UrgentPulse from "@/components/UrgentPulse";
import PushOptIn from "@/components/PushOptIn";
import ReauthModal, { SessionStrip } from "@/components/ReauthModal";
import { DEMO_ON } from "@/lib/demo";
import { ConfirmHost } from "@/lib/confirm";

export default function ManagerLayout({ children }: { children: React.ReactNode }) {
  const router = useRouter();
  const { t, lang, tx } = useT();
  const pathname = usePathname();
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

  const groups = useMemo(() => (profile ? navFor(profile, lang) : []), [profile, lang]);
  const active = entryFor(groups, pathname);
  const tabs = useMemo(() => active?.pages ?? [], [active]);

  if (!profile) {
    // Nothing cached yet (first visit in this browser): still never a sign-out.
    if (reauth && impersonation)
      return (
        <div className="flex min-h-screen items-start justify-center pt-24">
          <div className="note note-warn w-full max-w-lg space-y-3">
            <p>{t("session.impEnded")}</p>
            <button
              onClick={() => {
                managerLogout();
                router.replace("/dashboard");
              }}
              className="rounded-md border border-warn-line px-3 py-1 font-medium hover:bg-warn-soft"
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
    return <ShellSkeleton />;
  }

  const module = profile.module ?? "university";
  const isSchool = module === "school";
  // undefined (an older backend) means everything is on.
  const featureOn = (f: string) => !profile.enabled_features || profile.enabled_features.includes(f);
  const canAlerts = featureOn("alerts") && (canAccess(profile, "manage_trips") || canAccess(profile, "view_tracking"));
  const slug = getManagerSlug();

  function handleLogout() {
    managerLogout();
    router.replace("/org-login");
  }

  function exitImpersonation() {
    managerLogout();
    router.replace("/dashboard");
  }

  // The live map owns the whole window; every other page sits in a measured column.
  const bleed = pathname === "/manager/full-view";

  return (
    <div className="min-h-dvh lg:flex">
      <Rail
        groups={groups}
        active={active}
        badges={{ "/manager/alerts": unread }}
        org={profile.org_name ?? t("login.managerTitle")}
        logoUrl={profile.org_logo_url ?? null}
        sub={isSchool ? tx("School transport", "النقل المدرسي") : tx("University transport", "النقل الجامعي")}
        demo={DEMO_ON && profile.is_demo ? tx("Demo", "تجريبي") : null}
        demoHelp={t("demo.badgeHelp")}
        person={profile.name}
        personSub={profile.username && slug ? `${profile.username}@${slug}` : slug}
        search={<Palette groups={groups} profile={profile} />}
        bell={isSchool ? <NotificationBell /> : undefined}
        notice={canAlerts && !impersonation ? <PushOptIn /> : undefined}
        menu={[
          canAlerts && { label: tx("Notifications on my devices", "الإشعارات على أجهزتي"), icon: "bell", href: "/manager/notifications" },
          { label: tx("Back to the classic look", "العودة إلى الشكل السابق"), icon: "refresh", onClick: () => setDesign("classic") },
          "line",
          { label: t("header.signOut"), icon: "out", onClick: handleLogout },
        ]}
        open={navOpen}
        onClose={() => setNavOpen(false)}
      />
      <div className="flex min-w-0 flex-1 flex-col">
        <MobileBar title={active?.label ?? profile.org_name ?? ""} badge={unread} onMenu={() => setNavOpen(true)} />
        {conn === "offline" && <SessionStrip state="offline" onRetry={() => reload.current()} />}
        {reauth && !impersonation && !reauthOpen && <SessionStrip state="reauth" onSignIn={() => setReauthOpen(true)} />}
        {impersonation && (
          <div role="status" className="flex items-center justify-between gap-3 bg-warn-soft px-5 py-2 text-[13px] text-warn lg:px-9 print:hidden">
            <span>
              {reauth ? (
                t("session.impEnded")
              ) : (
                <>
                  {t("header.viewingAs")} <strong className="font-semibold"><bdi>{impersonation.org_name}</bdi></strong>{tx(", as the platform", "، من المنصة")}
                </>
              )}
            </span>
            <button onClick={exitImpersonation} className="font-medium underline underline-offset-2">
              {reauth ? t("session.backToPlatform") : t("header.exitImpersonation")}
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
        {/* Both modules: urgent (red) events as cards + the Alerts count. */}
        <UrgentPulse onUnread={onUnread} />
        <main className={bleed ? "relative min-h-0 flex-1" : "mx-auto w-full max-w-[1360px] flex-1 px-4 pb-16 pt-6 sm:px-6 lg:px-9 lg:pt-8 print:max-w-none print:p-0"}>
          <SectionTabsCtx.Provider value={tabs}>
            <ModuleProvider module={module}>{children}</ModuleProvider>
          </SectionTabsCtx.Provider>
        </main>
        <ConfirmHost />
      </div>
    </div>
  );
}
