"use client";

// The frame of the dashboard: one dark green rail with the organisation, the
// search, the menu and the person; everything else on the screen is the work.

import Link from "next/link";
import type { ReactNode } from "react";
import { Ic, Mark, Menu, cx, num, type MenuItem } from "@/components/ui";
import type { NavEntry, NavGroup } from "@/lib/nav";
import { OrgLogoBadge } from "@/components/LogoUploader";
import { useT } from "@/lib/i18n";
import { useTheme } from "./theme";

export default function Rail({ groups, active, badges = {}, org, logoUrl, sub, demo, demoHelp, person, personSub, menu = [], search, bell, notice, open, onClose }: {
  groups: NavGroup[];
  active: NavEntry | null;
  badges?: Record<string, number>;
  org: string;
  logoUrl?: string | null;
  sub: string;
  demo?: string | null;
  demoHelp?: string;
  person: string;
  personSub?: string | null;
  menu?: (MenuItem | false | null)[];
  search?: ReactNode;
  bell?: ReactNode;
  notice?: ReactNode;
  open: boolean;
  onClose: () => void;
}) {
  const { lang, setLang, tx } = useT();
  const { light, toggle } = useTheme();
  return (
    <>
      {open && <div className="scrim fixed inset-0 z-40 lg:hidden" onClick={onClose} aria-hidden />}
      <aside
        className={cx(
          "fixed inset-y-0 start-0 z-50 flex w-[244px] flex-col bg-rail text-rail-fg transition-transform duration-200 ease-out lg:sticky lg:top-0 lg:z-auto lg:h-dvh lg:translate-x-0 print:hidden",
          open ? "translate-x-0" : "-translate-x-full rtl:translate-x-full lg:rtl:translate-x-0",
        )}
      >
        <div className="flex items-center gap-2.5 px-4 pb-3 pt-4">
          {logoUrl ? <OrgLogoBadge url={logoUrl} name={org} size={32} /> : <Mark size={32} />}
          <div className="min-w-0 flex-1">
            <p className="truncate text-[14px] font-semibold leading-tight" title={org}>{org}</p>
            <p className="flex items-center gap-1.5 truncate text-[12px] text-rail-muted">
              {sub}
              {demo && <span className="rounded-[3px] bg-warn-solid/20 px-1 text-[11px] font-medium text-[#ecc27a]" title={demoHelp}>{demo}</span>}
            </p>
          </div>
        </div>
        {search && <div className="px-3 pb-2">{search}</div>}
        <nav className="min-h-0 flex-1 overflow-y-auto px-3 pb-4 [scrollbar-color:rgb(var(--rail-line))_transparent]" aria-label={tx("Main menu", "القائمة الرئيسية")}>
          {groups.map((g, i) => (
            <div key={i} className={i ? "mt-4" : "mt-1"}>
              {g.label && <p className="px-2.5 pb-1 text-[12px] text-rail-muted">{g.label}</p>}
              {g.entries.map((e) => {
                const on = e.href === active?.href;
                const badge = badges[e.href];
                return (
                  <Link
                    key={e.href}
                    href={e.href}
                    onClick={onClose}
                    aria-current={on ? "page" : undefined}
                    className={cx("flex h-[34px] items-center gap-2.5 rounded-[6px] px-2.5 text-[13.5px] transition-colors", on ? "bg-rail-active font-medium text-white-fixed" : "text-rail-fg/85 hover:bg-rail-hover hover:text-rail-fg")}
                  >
                    <Ic n={e.icon} size={17} className={on ? "text-[#8fdcb2]" : "text-rail-muted"} />
                    <span className="min-w-0 flex-1 truncate">{e.label}</span>
                    {badge ? <span className="rounded-[4px] bg-[#d5503f] px-1.5 text-[11.5px] font-semibold leading-[18px] text-white-fixed tnum">{badge > 99 ? `${num(99, lang)}+` : num(badge, lang)}</span> : null}
                  </Link>
                );
              })}
            </div>
          ))}
        </nav>
        {notice}
        <div className="flex items-center gap-1 border-t border-rail-line px-3 py-2.5">
          <div className="min-w-0 flex-1 px-1">
            <p className="truncate text-[13px] font-medium leading-tight"><bdi>{person}</bdi></p>
            {personSub && <p className="truncate text-[11.5px] text-rail-muted" dir="ltr" style={{ textAlign: lang === "ar" ? "right" : "left" }}>{personSub}</p>}
          </div>
          {bell}
          <button onClick={() => setLang(lang === "ar" ? "en" : "ar")} className="grid h-8 min-w-8 place-items-center rounded-[6px] px-1 text-[12.5px] font-medium text-rail-muted hover:bg-rail-hover hover:text-rail-fg" title={lang === "ar" ? "Switch to English" : "التبديل إلى العربية"} lang={lang === "ar" ? "en" : "ar"}>
            {lang === "ar" ? "EN" : "ع"}
          </button>
          <button onClick={toggle} className="grid h-8 w-8 place-items-center rounded-[6px] text-rail-muted hover:bg-rail-hover hover:text-rail-fg" title={light ? tx("Dark mode", "الوضع الداكن") : tx("Light mode", "الوضع الفاتح")} aria-label={light ? tx("Dark mode", "الوضع الداكن") : tx("Light mode", "الوضع الفاتح")}>
            <Ic n={light ? "moon" : "sun"} size={17} />
          </button>
          <div className="[&_.btn]:text-rail-muted [&_.btn:hover]:!bg-rail-hover [&_.btn:hover]:!text-rail-fg">
            <Menu items={menu} label={tx("Account", "الحساب")} width={224} />
          </div>
        </div>
      </aside>
    </>
  );
}

/** Phones and tablets: the menu button, where you are, and the search. */
export function MobileBar({ title, onMenu, badge, right }: { title: string; onMenu: () => void; badge?: number; right?: ReactNode }) {
  const { lang, tx } = useT();
  return (
    <div className="sticky top-0 z-30 flex h-[52px] items-center gap-2 bg-rail px-3 text-rail-fg lg:hidden print:hidden">
      <button onClick={onMenu} className="relative grid h-10 w-10 place-items-center rounded-[6px] hover:bg-rail-hover" aria-label={tx("Open menu", "فتح القائمة")}>
        <Ic n="menu" size={20} />
        {badge ? <span className="absolute end-0.5 top-0.5 rounded-[4px] bg-[#d5503f] px-1 text-[10px] font-semibold leading-[15px] text-white-fixed">{badge > 99 ? `${num(99, lang)}+` : num(badge, lang)}</span> : null}
      </button>
      <p className="min-w-0 flex-1 truncate text-[15px] font-medium">{title}</p>
      {right}
    </div>
  );
}

/** The frame before the first answer: same geometry, no jump when it fills. */
export function ShellSkeleton() {
  return (
    <div className="flex min-h-dvh" aria-busy="true">
      <div className="hidden w-[244px] shrink-0 bg-rail lg:block" />
      <div className="flex-1 space-y-6 p-6 lg:p-8">
        <span className="sk h-6 w-40" />
        <span className="sk h-4 w-72" />
        <div className="space-y-3 pt-4">
          {Array.from({ length: 7 }).map((_, i) => <span key={i} className="sk h-9 w-full" />)}
        </div>
      </div>
    </div>
  );
}
