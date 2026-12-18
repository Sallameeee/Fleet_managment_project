import type { Metadata, Viewport } from "next";
import Script from "next/script";
import { IBM_Plex_Sans, IBM_Plex_Sans_Arabic } from "next/font/google";
import "./globals.css";
import "../styles/v3.css";
import { LangProvider } from "@/lib/i18n";
import { DEFAULT_DESIGN } from "@/lib/design-default";
import { ToastProvider } from "@/lib/toast";
import { ClassicReturnPill } from "@/components/DesignReturn";

// One family for both scripts: Arabic and Latin drawn together, so a bus number or
// an English name inside an Arabic sentence keeps the same weight and colour.
const plex = IBM_Plex_Sans_Arabic({
  subsets: ["arabic"],
  weight: ["400", "500", "600"],
  variable: "--font-plex",
  display: "swap",
});
// The same family's Latin cut comes first: its line box has no Arabic descent, so
// English labels and figures sit centred in buttons and rows.
const latin = IBM_Plex_Sans({ subsets: ["latin"], weight: ["400", "500", "600"], variable: "--font-latin", display: "swap", adjustFontFallback: false });

// Installable (manifest + icons): on iPhone, web notifications only work for a
// dashboard added to the Home Screen, so the app needs to be installable.
export const metadata: Metadata = {
  title: "RouteMind Fleet",
  description: "University and school transport: live buses, trips, alerts and reports",
  manifest: "/manifest.webmanifest",
  icons: {
    icon: [{ url: "/icons/icon-192.png", sizes: "192x192", type: "image/png" }],
    apple: [{ url: "/icons/apple-touch-icon.png", sizes: "180x180" }],
  },
  appleWebApp: { capable: true, title: "Fleet", statusBarStyle: "black-translucent" },
};

export const viewport: Viewport = {
  themeColor: "#0a0f1a",
};

export default function RootLayout({
  children,
}: Readonly<{ children: React.ReactNode }>) {
  return (
    // The inline script below sets lang/dir/theme on <html> BEFORE React
    // hydrates (from localStorage), so the server's `lang="en"` + no-theme-class
    // deliberately differ from the hydrated DOM. suppressHydrationWarning is the
    // documented Next.js pattern for this — it applies only to THIS element's own
    // attributes/class (one level deep), never its children.
    <html lang="en" className={`${plex.variable} ${latin.variable}`} suppressHydrationWarning>
      <head>
        {/* Container start-up settings (API address, map keys, feature flags):
            written by write-env.mjs, loaded before any app code. See lib/runtimeEnv.ts. */}
        <Script src="/env.js" strategy="beforeInteractive" />
        {/* Apply the saved language + theme before paint, so there is no flash of
            the wrong direction/theme and the attributes are correct pre-hydration. */}
        <script
          dangerouslySetInnerHTML={{
            __html:
              "try{var e=document.documentElement,q=new URLSearchParams(location.search).get('design');if(localStorage.getItem('fleet_design_v')!=='2'){localStorage.removeItem('fleet_design');localStorage.setItem('fleet_design_v','2');}if(q==='new'||q==='classic')localStorage.setItem('fleet_design',q);if((localStorage.getItem('fleet_design')||" + JSON.stringify(DEFAULT_DESIGN) + ")!=='classic')e.classList.add('v3');}catch(e){}try{var e=document.documentElement,th=localStorage.getItem('fleet_theme');if(e.classList.contains('v3')?th!=='dark':th==='light')e.classList.add('light');var l=localStorage.getItem('fleet_lang');if(l==='ar'){e.lang='ar';e.dir='rtl';}}catch(e){}",
          }}
        />
      </head>
      <body className="min-h-screen bg-ink-950 text-slate-100 antialiased">
        <LangProvider>
          <ToastProvider>
            {children}
            <ClassicReturnPill />
          </ToastProvider>
        </LangProvider>
      </body>
    </html>
  );
}
