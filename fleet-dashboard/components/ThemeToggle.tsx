"use client";

import { useEffect, useState } from "react";
import Icon from "@/components/Icon";
import { useT } from "@/lib/i18n";

// Global theme toggle: flips the `light` class on <html>, persisted in
// localStorage. Default is dark. Applies to the WHOLE app (manager + super-admin).
export default function ThemeToggle() {
  const { t } = useT();
  const [light, setLight] = useState(false);

  useEffect(() => {
    setLight(document.documentElement.classList.contains("light"));
  }, []);

  function toggle() {
    const next = !light;
    setLight(next);
    document.documentElement.classList.toggle("light", next);
    try {
      localStorage.setItem("fleet_theme", next ? "light" : "dark");
    } catch {
      /* storage blocked; theme still applies for this session */
    }
  }

  return (
    <button
      onClick={toggle}
      title={t("theme.toggle")}
      className="btn btn-line btn-sm"
    >
      <span className="inline-flex items-center gap-1.5"><Icon name={light ? "sun" : "moon"} />{t(light ? "theme.light" : "theme.dark")}</span>
    </button>
  );
}
