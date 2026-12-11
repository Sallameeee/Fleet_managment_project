"use client";

import { useEffect, useRef, useState } from "react";
import { usePathname, useRouter } from "next/navigation";
import {
  fetchSuperAdminMe,
  logout,
  canSuper,
  cachedSuperAdmin,
  getToken,
  onSessionState,
  SessionError,
  type SuperAdmin,
} from "@/lib/api";
import { DEMO_ON } from "@/lib/demo";
import { useT } from "@/lib/i18n";
import Rail, { MobileBar } from "@/components/shell/Rail";
import type { NavGroup } from "@/lib/nav";
import type { IconKey } from "@/components/ui";
import { setDesign } from "@/lib/design";
import ReauthModal, { SessionStrip } from "@/components/ReauthModal";
import { ConfirmHost } from "@/lib/confirm";

// Each nav item: href, label translation key, the platform permission needed.
const ADMIN_NAV: { href: string; key: string; perm: string; icon: IconKey }[] = [
  { href: "/dashboard/organizations", key: "nav.organizations", perm: "manage_orgs", icon: "building" },
  { href: "/dashboard/finance", key: "nav.finance", perm: "view_finance", icon: "wallet" },
  { href: "/dashboard/vehicles", key: "nav.vehicles", perm: "manage_orgs", icon: "bus" },
  { href: "/dashboard/drivers", key: "nav.drivers", perm: "manage_orgs", icon: "person" },
  { href: "/dashboard/users", key: "nav.users", perm: "manage_platform_users", icon: "key" },
  { href: "/dashboard/app-releases", key: "nav.appReleases", perm: "manage_app_releases", icon: "device" },
  // Every platform admin may read it (the API checks super admin only).
  { href: "/dashboard/eta-accuracy", key: "nav.etaAccuracy", perm: "", icon: "target" },
  ...(DEMO_ON ? [{ href: "/dashboard/demo", key: "nav.demo", perm: "", icon: "play" as IconKey }] : []),
];

export default function DashboardLayout({
  children,
}: {
  children: React.ReactNode;
}) {
  const router = useRouter();
  const { t, tx } = useT();
  const pathname = usePathname() ?? "";
  const [admin, setAdmin] = useState<SuperAdmin | null>(null);
  // Phones: the nav becomes an off-canvas drawer opened by a hamburger. At md+
  // the Sidebar renders exactly as before (static, always visible).
  const [navOpen, setNavOpen] = useState(false);

  // Server-verified guard for the whole /dashboard area. It never signs out by
  // itself: offline / 5xx keep the (cached) panel and retry, a session the
  // server no longer knows asks for the password, only "not a super admin
  // (any more)" signs out.
  const [conn, setConn] = useState<"ok" | "offline">("ok");
  const [reauth, setReauth] = useState(false);
  const [reauthOpen, setReauthOpen] = useState(false);
  const reload = useRef<() => void>(() => {});

  useEffect(() => {
    if (!getToken()) {
      router.replace("/login"); // never signed in in this browser
      return;
    }
    let active = true;
    let needsReload = false;
    let timer: ReturnType<typeof setTimeout> | null = null;
    let delay = 2000;
    const cached = cachedSuperAdmin();
    if (cached) setAdmin(cached);
    const signOut = () => {
      logout();
      router.replace("/login");
    };
    const askPassword = () => {
      needsReload = true;
      setReauth(true);
      setReauthOpen(true);
    };
    const load = () => {
      if (timer) clearTimeout(timer);
      fetchSuperAdminMe()
        .then((me) => {
          if (!active) return;
          setAdmin(me);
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
      if (kind !== "admin" || !active) return;
      if (state === "reauth") askPassword();
      else if (state === "forbidden") signOut();
      else if (state === "signedOut") router.replace("/login"); // Sign out pressed in another tab
      else if (state === "ok") {
        setReauth(false);
        setReauthOpen(false);
        if (needsReload) load();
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

  if (!admin) {
    if (reauth)
      return (
        <div className="min-h-screen">
          <ReauthModal kind="admin" open onDone={() => reload.current()} onLater={() => reload.current()} />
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

  function handleLogout() {
    logout();
    router.replace("/login");
  }

  // Before migration 006 runs, super admins have no permissions object — fall
  // back to showing everything (legacy full access). After migration, the
  // backfilled `view_all` keeps existing admins full; limited staff get gated.
  const hasPerms = !!admin.permissions && Object.keys(admin.permissions).length > 0;
  const groups: NavGroup[] = [
    {
      label: null,
      entries: ADMIN_NAV.filter((n) => !hasPerms || !n.perm || canSuper(admin, n.perm)).map((n) => ({ icon: n.icon, label: t(n.key), href: n.href, pages: [{ href: n.href, label: t(n.key) }] })),
    },
  ];
  const active = groups[0].entries.find((e) => pathname === e.href || pathname.startsWith(e.href + "/")) ?? null;

  return (
    <div className="flex min-h-screen">
      <Rail
        groups={groups}
        active={active}
        org="RouteMind Fleet"
        sub={tx("Platform administration", "إدارة المنصة")}
        person={admin.name}
        personSub={admin.email}
        menu={[
          { label: tx("Back to the classic look", "العودة إلى الشكل السابق"), icon: "refresh", onClick: () => setDesign("classic") },
          "line",
          { label: t("header.signOut"), icon: "out", onClick: handleLogout },
        ]}
        open={navOpen}
        onClose={() => setNavOpen(false)}
      />
      {/* min-w-0 lets wide tables scroll inside the page instead of stretching it */}
      <div className="flex min-w-0 flex-1 flex-col">
        {conn === "offline" && <SessionStrip state="offline" onRetry={() => reload.current()} />}
        {reauth && !reauthOpen && <SessionStrip state="reauth" onSignIn={() => setReauthOpen(true)} />}
        <ReauthModal
          kind="admin"
          open={reauth && reauthOpen}
          identity={admin.email}
          expectedId={admin.id}
          onDone={() => reload.current()}
          onLater={() => setReauthOpen(false)}
        />
        <MobileBar title={active?.label ?? t("login.adminTitle")} onMenu={() => setNavOpen(true)} />
        <main className="mx-auto w-full max-w-[1360px] flex-1 px-4 pb-16 pt-6 sm:px-6 lg:px-9 lg:pt-8">{children}</main>
        <ConfirmHost />
      </div>
    </div>
  );
}
