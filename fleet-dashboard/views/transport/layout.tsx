"use client";

// The shell of a transport company: its own short menu, its own words. A user
// of a university or a school never lands here, and nobody from here can open
// their pages (the server refuses too).

import { useCallback, useEffect, useMemo, useRef, useState } from "react";
import { usePathname, useRouter } from "next/navigation";
import { cachedManagerProfile, getImpersonation, getManagerSlug, managerGetToken, managerLogout, managerMe, onSessionState, SessionError, type Impersonation, type ManagerProfile } from "@/lib/manager";
import { useT } from "@/lib/i18n";
import Rail, { MobileBar, ShellSkeleton } from "@/components/shell/Rail";
import { SectionTabsCtx } from "@/components/ui";
import type { IconKey } from "@/components/ui/icons";
import type { NavEntry, NavGroup } from "@/lib/nav";
import ReauthModal, { SessionStrip } from "@/components/ReauthModal";
import { ConfirmHost } from "@/lib/confirm";
import { TransportProvider, useGet, useTransport } from "@/components/transport/store";
import { Finder } from "@/components/transport/finder";
import { useOperatingDay } from "@/components/transport/operating-day";
import type { TodayOut } from "@/lib/transport";

const MENU: { group: [string, string] | null; items: { href: string; icon: IconKey; label: [string, string]; pages?: { href: string; label: [string, string] }[] }[] }[] = [
  { group: null, items: [
    { href: "/transport/today", icon: "today", label: ["Today", "اليوم"] },
    { href: "/transport/plan", icon: "schedule", label: ["Tomorrow's plan", "خطة الغد"] },
    { href: "/transport/map", icon: "map", label: ["Live map", "الخريطة المباشرة"] },
    { href: "/transport/trips", icon: "trips", label: ["Trips", "الرحلات"] },
  ] },
  { group: ["Company", "الشركة"], items: [
    { href: "/transport/lines", icon: "route", label: ["Lines and clients", "الخطوط والعملاء"], pages: [{ href: "/transport/lines", label: ["Lines", "الخطوط"] }, { href: "/transport/clients", label: ["Clients", "العملاء"] }] },
    { href: "/transport/drivers", icon: "person", label: ["Drivers and buses", "السائقون والحافلات"], pages: [{ href: "/transport/drivers", label: ["Drivers", "السائقون"] }, { href: "/transport/buses", label: ["Buses", "الحافلات"] }] },
    { href: "/transport/reports", icon: "report", label: ["Reports", "التقارير"] },
    { href: "/transport/settings", icon: "sliders", label: ["Settings", "الإعدادات"] },
  ] },
];

export default function TransportLayout({ children }: { children: React.ReactNode }) {
  const router = useRouter();
  const { t, tx } = useT();
  const path = usePathname();
  const [profile, setProfile] = useState<ManagerProfile | null>(null);
  const [imp, setImp] = useState<Impersonation | null>(null);
  const [open, setOpen] = useState(false);
  const [conn, setConn] = useState<"ok" | "offline">("ok");
  const [reauth, setReauth] = useState(false);
  const [ask, setAsk] = useState(false);
  const reload = useRef<() => void>(() => {});

  useEffect(() => setImp(getImpersonation()), []);
  useEffect(() => setOpen(false), [path]);
  useEffect(() => { const c = document.documentElement.classList; c.add("tr"); return () => c.remove("tr"); }, []);
  useEffect(() => {
    const brand = (e: Event) => setProfile((p) => (p ? { ...p, org_logo_url: (e as CustomEvent<string | null>).detail ?? null } : p));
    window.addEventListener("routemind:branding", brand);
    return () => window.removeEventListener("routemind:branding", brand);
  }, []);

  // Same promise as the other modules: the session never ends by itself.
  useEffect(() => {
    if (!managerGetToken()) { router.replace("/org-login"); return; }
    let active = true, again = false, delay = 2000;
    let timer: ReturnType<typeof setTimeout> | null = null;
    const place = (p: ManagerProfile) => {
      if (p.module !== "transport") { router.replace("/manager/today"); return false; }
      setProfile(p);
      return true;
    };
    const cached = cachedManagerProfile();
    if (cached) place(cached);
    const out = () => { managerLogout(); router.replace("/org-login"); };
    const password = () => { again = true; setReauth(true); setAsk(true); };
    const load = () => {
      if (timer) clearTimeout(timer);
      managerMe().then((p) => {
        if (!active || !place(p)) return;
        setConn("ok"); setReauth(false); setAsk(false); again = false; delay = 2000;
      }).catch((e: unknown) => {
        if (!active) return;
        const why = e instanceof SessionError ? e.reason : "network";
        if (why === "forbidden") return out();
        if (why === "auth") return password();
        setConn("offline");
        timer = setTimeout(load, delay);
        delay = Math.min(delay * 2, 60000);
      });
    };
    reload.current = () => { delay = 2000; load(); };
    load();
    const off = onSessionState((kind, state) => {
      if (kind !== "manager" || !active) return;
      if (state === "reauth") password();
      else if (state === "forbidden") out();
      else if (state === "signedOut") router.replace("/org-login");
      else if (state === "ok") { setReauth(false); setAsk(false); if (again) load(); }
    });
    const online = () => reload.current();
    window.addEventListener("online", online);
    return () => { active = false; off(); if (timer) clearTimeout(timer); window.removeEventListener("online", online); };
  }, [router]);

  const groups: NavGroup[] = useMemo(() => MENU.map((g) => ({ label: g.group ? tx(...g.group) : null, entries: g.items.map((i) => ({ icon: i.icon, label: tx(...i.label), href: i.href, pages: (i.pages ?? [{ href: i.href, label: i.label }]).map((p) => ({ href: p.href, label: tx(...p.label) })) })) })), [tx]);
  const entry: NavEntry | null = useMemo(() => groups.flatMap((g) => g.entries).find((e) => e.pages.some((p) => path === p.href || path.startsWith(p.href + "/"))) ?? null, [groups, path]);
  const tabs = useMemo(() => (entry && entry.pages.length > 1 && entry.pages.some((p) => p.href === path) ? entry.pages : []), [entry, path]);
  const slug = getManagerSlug();
  const leave = useCallback(() => { managerLogout(); router.replace(getImpersonation() ? "/dashboard" : "/org-login"); }, [router]);

  if (!profile) {
    if (reauth) return <div className="min-h-screen"><ReauthModal kind="manager" open slug={slug} onDone={() => reload.current()} onLater={() => reload.current()} /></div>;
    if (conn === "offline") return <div className="flex min-h-screen items-start justify-center pt-24"><div className="w-full max-w-lg"><SessionStrip state="offline" onRetry={() => reload.current()} /></div></div>;
    return <ShellSkeleton />;
  }
  // The live map owns the whole window; every other page sits in a measured column.
  const bleed = path === "/transport/map";
  return (
    <TransportProvider org={profile.org_id ?? slug ?? ""} waiting={(error, retry) => (error ? <div className="flex min-h-screen items-start justify-center pt-24"><div className="w-full max-w-lg px-4"><div className="note note-bad"><span className="flex-1">{error}</span><button className="font-medium underline" onClick={retry}>{t("common.retry")}</button></div></div></div> : <ShellSkeleton />)}>
      <div className="min-h-dvh lg:flex">
        <Side {...{ groups, entry, profile, open }} onClose={() => setOpen(false)} onLeave={leave} />
        <div className="flex min-w-0 flex-1 flex-col">
          <MobileBar title={entry?.label ?? profile.org_name ?? ""} badge={0} onMenu={() => setOpen(true)} />
          {conn === "offline" && <SessionStrip state="offline" onRetry={() => reload.current()} />}
          {reauth && !imp && !ask && <SessionStrip state="reauth" onSignIn={() => setAsk(true)} />}
          {imp && (
            <div role="status" className="flex items-center justify-between gap-3 bg-warn-soft px-5 py-2 text-[13px] text-warn lg:px-9 print:hidden">
              <span>{reauth ? t("session.impEnded") : <>{t("header.viewingAs")} <strong className="font-semibold"><bdi>{imp.org_name}</bdi></strong>{tx(", as the platform", "، من المنصة")}</>}</span>
              <button onClick={leave} className="font-medium underline underline-offset-2">{reauth ? t("session.backToPlatform") : t("header.exitImpersonation")}</button>
            </div>
          )}
          <ReauthModal kind="manager" open={reauth && ask && !imp} identity={profile.username ?? null} slug={slug} expectedId={profile.id} onDone={() => reload.current()} onLater={() => setAsk(false)} />
          <main className={bleed ? "relative min-h-0 flex-1" : "mx-auto w-full max-w-[1360px] flex-1 px-4 pb-16 pt-6 sm:px-6 lg:px-9 lg:pt-8 print:max-w-none print:p-0"}>
            <SectionTabsCtx.Provider value={tabs}>{children}</SectionTabsCtx.Provider>
          </main>
          <ConfirmHost />
        </div>
      </div>
    </TransportProvider>
  );
}

/** The menu, with the number of lines that need someone right now beside "Today". */
function Side({ groups, entry, profile, open, onClose, onLeave }: { groups: NavGroup[]; entry: NavEntry | null; profile: ManagerProfile; open: boolean; onClose: () => void; onLeave: () => void }) {
  const { t, tx } = useT();
  const { me } = useTransport();
  const path = usePathname();
  const own = path === "/transport/today" || path === "/transport/map"; // these pages ask every few seconds themselves
  const { data } = useGet<TodayOut>(own ? null : "/today", 30000);
  const red = own ? undefined : data?.sum.uncovered;
  const day = useOperatingDay();
  const role = me.role === "dispatcher" ? tx("Operations", "مسؤول التشغيل") : me.role === "viewer" ? tx("View only", "اطلاع فقط") : tx("Management", "الإدارة");
  return (
    <>
      <Rail groups={groups} active={entry} badges={red ? { "/transport/today": red } : {}} org={profile.org_name ?? ""} logoUrl={profile.org_logo_url ?? null} sub={tx("Employee transport", "نقل الموظفين")} person={profile.name} personSub={role}
        search={<Finder />} menu={[...day.items, day.items.length > 0 && "line", { label: t("header.signOut"), icon: "out", onClick: onLeave }]} open={open} onClose={onClose} />
      {day.node}
    </>
  );
}
