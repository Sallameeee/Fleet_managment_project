// The new menu. The pages, their permissions and their feature switches stay in
// MANAGER_NAV (lib/managerNav.ts); this only decides how they are grouped:
// four things a manager opens all day at the top, then the records behind them.
// Pages that belong together share one entry and become tabs at the top of the
// page, so a school sees 14 entries instead of 22.

import type { IconKey } from "@/components/ui/icons";
import { canAccess, type ManagerProfile } from "@/lib/manager";
import { MANAGER_NAV, type NavDef } from "@/lib/managerNav";

type L = { en: string; ar: string };
type Entry = { icon: IconKey; label: L; school?: L; pages: string[] };

const GROUPS: { label: L | null; school?: L; entries: Entry[] }[] = [
  {
    label: null,
    entries: [
      { icon: "today", label: { en: "Today", ar: "اليوم" }, pages: ["/manager/today", "/manager/buses-today"] },
      { icon: "map", label: { en: "Live map", ar: "الخريطة المباشرة" }, pages: ["/manager/full-view"] },
      { icon: "trips", label: { en: "Trips", ar: "الرحلات" }, pages: ["/manager/trips", "/manager/history"] },
      { icon: "bell", label: { en: "Alerts", ar: "التنبيهات" }, pages: ["/manager/alerts"] },
    ],
  },
  {
    label: { en: "Transport", ar: "النقل" },
    entries: [
      { icon: "schedule", label: { en: "Schedule", ar: "الجدول" }, pages: ["/manager/assignments"] },
      { icon: "route", label: { en: "Routes", ar: "المسارات" }, pages: ["/manager/routes"] },
      { icon: "bus", label: { en: "Buses", ar: "الحافلات" }, pages: ["/manager/vehicles"] },
      { icon: "person", label: { en: "Drivers", ar: "السائقون" }, school: { en: "Crew", ar: "طاقم الحافلات" }, pages: ["/manager/drivers", "/manager/bus-drivers", "/manager/directory"] },
    ],
  },
  {
    label: { en: "Riders", ar: "الركاب" },
    school: { en: "Students", ar: "الطلاب" },
    entries: [
      { icon: "people", label: { en: "Passengers", ar: "الركاب" }, school: { en: "Students and parents", ar: "الطلاب وأولياء الأمور" }, pages: ["/manager/passengers", "/manager/parents", "/manager/guardians"] },
      { icon: "attendance", label: { en: "Won't ride", ar: "عدم الركوب" }, school: { en: "Attendance", ar: "الحضور" }, pages: ["/manager/attendance", "/manager/absences"] },
      { icon: "inbox", label: { en: "Student reports", ar: "بلاغات الطلاب" }, school: { en: "Requests", ar: "الطلبات" }, pages: ["/manager/change-requests", "/manager/profile-requests", "/manager/parent-reports"] },
    ],
  },
  {
    label: { en: "Performance", ar: "الأداء" },
    entries: [
      { icon: "wheel", label: { en: "Driver evaluation", ar: "تقييم السائقين" }, school: { en: "Evaluation", ar: "التقييم" }, pages: ["/manager/evaluation"] },
      { icon: "report", label: { en: "Reports", ar: "التقارير" }, pages: ["/manager/reports"] },
    ],
  },
  {
    label: { en: "Set up", ar: "الإعداد" },
    entries: [
      { icon: "sliders", label: { en: "Settings", ar: "الإعدادات" }, pages: ["/manager/settings", "/manager/logs/settings", "/manager/notifications"] },
      { icon: "play", label: { en: "Demo trips", ar: "الرحلات التجريبية" }, pages: ["/manager/demo"] },
    ],
  },
];

// What each page is called when it is a tab beside its sisters.
const TAB: Record<string, { en: string; ar: string; school?: L }> = {
  "/manager/today": { en: "Trips", ar: "الرحلات" },
  "/manager/buses-today": { en: "Who rides which bus", ar: "ركاب كل حافلة" },
  "/manager/drivers": { en: "Drivers", ar: "السائقون", school: { en: "Supervisors", ar: "المشرفون" } },
  "/manager/bus-drivers": { en: "Bus drivers", ar: "سائقو الحافلات" },
  "/manager/directory": { en: "Phone list", ar: "أرقام الهواتف" },
  "/manager/passengers": { en: "Passengers", ar: "الركاب", school: { en: "Students", ar: "الطلاب" } },
  "/manager/parents": { en: "Parents", ar: "أولياء الأمور" },
  "/manager/guardians": { en: "Family sharing", ar: "مشاركة العائلة" },
  "/manager/attendance": { en: "Attendance", ar: "الحضور" },
  "/manager/absences": { en: "Won't-ride notices", ar: "إشعارات عدم الركوب" },
  "/manager/change-requests": { en: "Bus changes", ar: "تغيير الحافلة" },
  "/manager/profile-requests": { en: "Detail changes", ar: "تعديل البيانات" },
  "/manager/parent-reports": { en: "Student reports", ar: "بلاغات الطلاب", school: { en: "Parents' reports", ar: "بلاغات أولياء الأمور" } },
  "/manager/settings": { en: "Organisation", ar: "المؤسسة" },
  "/manager/logs/settings": { en: "Alert rules", ar: "قواعد التنبيهات" },
  "/manager/notifications": { en: "Notifications", ar: "الإشعارات" },
};

export interface NavPage { href: string; label: string }
export interface NavEntry { icon: IconKey; label: string; href: string; pages: NavPage[] }
export interface NavGroup { label: string | null; entries: NavEntry[] }

function allowed(p: ManagerProfile, n: NavDef): boolean {
  const school = (p.module ?? "university") === "school";
  const en = p.enabled_features;
  const on = (f?: string) => !f || !en || en.includes(f);
  return (
    (!n.perm || canAccess(p, n.perm)) &&
    (!n.anyPerm || n.anyPerm.some((x) => canAccess(p, x))) &&
    (!n.schoolOnly || school) &&
    (!n.demoOnly || !!p.is_demo) &&
    on(n.feature) &&
    (!n.features || n.features.some((f) => on(f)))
  );
}

export function navFor(p: ManagerProfile, lang: string): NavGroup[] {
  const school = (p.module ?? "university") === "school";
  const say = (l: L) => (lang === "ar" ? l.ar : l.en);
  const open = new Set(MANAGER_NAV.filter((n) => allowed(p, n)).map((n) => n.href));
  return GROUPS.map((g) => ({
    label: g.label ? say(school && g.school ? g.school : g.label) : null,
    entries: g.entries
      .map((e) => {
        const pages = e.pages
          .filter((h) => open.has(h))
          .map((h) => ({ href: h, label: TAB[h] ? say(school && TAB[h].school ? TAB[h].school! : TAB[h]) : say(e.label) }));
        return { icon: e.icon, label: say(school && e.school ? e.school : e.label), href: pages[0]?.href ?? "", pages };
      })
      .filter((e) => e.pages.length > 0),
  })).filter((g) => g.entries.length > 0);
}

/** The menu entry a URL belongs to (deepest match wins). */
export function entryFor(groups: NavGroup[], path: string): NavEntry | null {
  let best: { e: NavEntry; n: number } | null = null;
  for (const g of groups)
    for (const e of g.entries)
      for (const x of e.pages)
        if ((path === x.href || path.startsWith(x.href + "/")) && x.href.length > (best?.n ?? 0)) best = { e, n: x.href.length };
  return best?.e ?? null;
}
