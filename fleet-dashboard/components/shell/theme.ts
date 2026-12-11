"use client";

import { useSyncExternalStore } from "react";

function sub(cb: () => void) {
  const o = new MutationObserver(cb);
  o.observe(document.documentElement, { attributes: true, attributeFilter: ["class"] });
  return () => o.disconnect();
}

/** Light or dark, kept in the same key as before (localStorage "fleet_theme"). */
export function useTheme() {
  const light = useSyncExternalStore(sub, () => document.documentElement.classList.contains("light"), () => true);
  return {
    light,
    toggle() {
      const next = !light;
      document.documentElement.classList.toggle("light", next);
      try {
        localStorage.setItem("fleet_theme", next ? "light" : "dark");
      } catch {
        /* storage blocked; the theme still applies to this visit */
      }
    },
  };
}
