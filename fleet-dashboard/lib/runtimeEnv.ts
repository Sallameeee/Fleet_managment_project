// Settings that come from the container at START time, not from the image build.
//
// One dashboard image runs on our cloud and inside every on-prem customer, so the
// API address, map keys and feature flags cannot be baked in by `next build`.
// At container start, write-env.mjs writes public/env.js (window.__ENV = {...})
// from the container's NEXT_PUBLIC_* variables; app/layout.tsx loads it with
// strategy="beforeInteractive", so it runs before any of our modules evaluate.
//
// Order of precedence:
//   1. window.__ENV (browser, from the running container)
//   2. process.env at runtime (server side, dynamic key so it is not inlined)
//   3. the value inlined at build time (`next dev` with .env.local, Vercel)

export type RuntimeEnvKey =
  | "NEXT_PUBLIC_API_URL"
  | "NEXT_PUBLIC_DASHBOARD_URL"
  | "NEXT_PUBLIC_MAPBOX_TOKEN"
  | "NEXT_PUBLIC_GOOGLE_MAPS_API_KEY"
  | "NEXT_PUBLIC_ALERTS_V2"
  | "NEXT_PUBLIC_DEMO"
  | "NEXT_PUBLIC_DESIGN"
  | "NEXT_PUBLIC_DESIGN_RETURN"
  | "NEXT_PUBLIC_RIDER_SETTINGS"
  | "NEXT_PUBLIC_ROAD_SPEED_LIMITS"
  | "NEXT_PUBLIC_ROUTE_WAYPOINTS"
  | "NEXT_PUBLIC_SCHEDULE_AUTOFILL"
  | "NEXT_PUBLIC_TRIPS";

declare global {
  interface Window {
    __ENV?: Partial<Record<RuntimeEnvKey, string>>;
  }
}

// Literal process.env.X reads: Next inlines these at build time (fallback 3).
const BUILT: Record<RuntimeEnvKey, string | undefined> = {
  NEXT_PUBLIC_API_URL: process.env.NEXT_PUBLIC_API_URL,
  NEXT_PUBLIC_DASHBOARD_URL: process.env.NEXT_PUBLIC_DASHBOARD_URL,
  NEXT_PUBLIC_MAPBOX_TOKEN: process.env.NEXT_PUBLIC_MAPBOX_TOKEN,
  NEXT_PUBLIC_GOOGLE_MAPS_API_KEY: process.env.NEXT_PUBLIC_GOOGLE_MAPS_API_KEY,
  NEXT_PUBLIC_ALERTS_V2: process.env.NEXT_PUBLIC_ALERTS_V2,
  NEXT_PUBLIC_DEMO: process.env.NEXT_PUBLIC_DEMO,
  NEXT_PUBLIC_DESIGN: process.env.NEXT_PUBLIC_DESIGN,
  NEXT_PUBLIC_DESIGN_RETURN: process.env.NEXT_PUBLIC_DESIGN_RETURN,
  NEXT_PUBLIC_RIDER_SETTINGS: process.env.NEXT_PUBLIC_RIDER_SETTINGS,
  NEXT_PUBLIC_ROAD_SPEED_LIMITS: process.env.NEXT_PUBLIC_ROAD_SPEED_LIMITS,
  NEXT_PUBLIC_ROUTE_WAYPOINTS: process.env.NEXT_PUBLIC_ROUTE_WAYPOINTS,
  NEXT_PUBLIC_SCHEDULE_AUTOFILL: process.env.NEXT_PUBLIC_SCHEDULE_AUTOFILL,
  NEXT_PUBLIC_TRIPS: process.env.NEXT_PUBLIC_TRIPS,
};

/** The setting's value, or undefined when it is not set anywhere. */
export function runtimeEnv(key: RuntimeEnvKey): string | undefined {
  if (typeof window !== "undefined") {
    const v = window.__ENV?.[key];
    if (v !== undefined && v !== "") return v;
  } else {
    const env: Record<string, string | undefined> = process.env;
    const v = env[key];
    if (v !== undefined && v !== "") return v;
  }
  const built = BUILT[key];
  return built === "" ? undefined : built;
}
