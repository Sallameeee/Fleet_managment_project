"use client";

import { useT } from "@/lib/i18n";

// EN / العربية toggle. Persisted + RTL handled by the provider.
export default function LanguageSwitcher() {
  const { lang, setLang } = useT();
  return (
    <button
      onClick={() => setLang(lang === "ar" ? "en" : "ar")}
      title="Language / اللغة"
      className="btn btn-line btn-sm"
    >
      {lang === "ar" ? "EN" : "ع"}
    </button>
  );
}
