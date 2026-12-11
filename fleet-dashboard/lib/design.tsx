"use client";

// Which look the dashboard wears. The new design is the default; the classic
// one (frozen in /classic) comes back whole, with nothing half-mixed:
//   * for everybody: NEXT_PUBLIC_DESIGN=classic on Vercel (one redeploy);
//   * for one browser, at once: ?design=classic on any URL, or Settings →
//     Appearance (?design=new goes back). Kept in localStorage "fleet_design".
// The inline script in app/layout.tsx reads the same choice before first paint
// and puts `v3` on <html>; every new style in globals.css is scoped to it.

import dynamic from "next/dynamic";
import { useSyncExternalStore, type ComponentType, type ReactNode } from "react";
import { DEFAULT_DESIGN, type Design } from "./design-default";

export type { Design };
export const DESIGN_KEY = "fleet_design";

function current(): Design {
  return document.documentElement.classList.contains("v3") ? "new" : "classic";
}

export function useDesign(): Design {
  return useSyncExternalStore(() => () => {}, current, () => DEFAULT_DESIGN);
}

/** Switch the look in this browser. A full reload: the two designs never mix. */
export function setDesign(d: Design): void {
  try {
    localStorage.setItem(DESIGN_KEY, d);
  } catch {
    /* storage blocked: nothing to remember */
  }
  const u = new URL(window.location.href);
  u.searchParams.delete("design");
  window.location.replace(u.toString());
}

type Loader<P> = () => Promise<{ default: ComponentType<P> }>;

/** The new page in the main bundle; the classic one is only downloaded when asked for. */
export function withClassic(View: ComponentType, classic: Loader<object>): ComponentType {
  const Classic = dynamic(classic, { ssr: false }) as ComponentType;
  return function DesignPage() {
    return useDesign() === "classic" ? <Classic /> : <View />;
  };
}

export function withClassicLayout(
  View: ComponentType<{ children: ReactNode }>,
  classic: Loader<{ children: ReactNode }>,
): (props: { children: ReactNode }) => ReactNode {
  const Classic = dynamic(classic, { ssr: false }) as ComponentType<{ children: ReactNode }>;
  return function DesignLayout({ children }) {
    return useDesign() === "classic" ? <Classic>{children}</Classic> : <View>{children}</View>;
  };
}
