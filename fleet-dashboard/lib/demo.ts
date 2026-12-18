// Demo organisations: the control page's data (backend: /demo, demo_runner.py).
// Two callers share it: a demo organisation's own admin and the platform admin.

import { apiFetch } from "@/lib/api";
import { managerFetch } from "@/lib/manager";
import { runtimeEnv } from "@/lib/runtimeEnv";

/** Feature flag (default ON): NEXT_PUBLIC_DEMO=0 hides the demo pages and badge. */
export const DEMO_ON = runtimeEnv("NEXT_PUBLIC_DEMO") !== "0";

export type DemoCaller = "manager" | "admin";

export type DemoRun = {
  id: string;
  org_id: string;
  scenario: string;
  source: "manual" | "fleet" | "schedule";
  status: "queued" | "running" | "done" | "stopped" | "failed";
  route_id: string | null;
  route_name: string | null;
  driver_name: string | null;
  bus_number: string | null;
  trip_id: string | null;
  trip_number: string | null;
  scheduled_start: string | null;
  due_at: string | null;
  started_at: string | null;
  ended_at: string | null;
  stop_requested: boolean;
  created_by: string | null;
  error: string | null;
  phone: { at_s: number | null; fixes: number | null; late_fixes: number | null; waiting: number | null; heartbeats: number | null; end_reason: string | null };
};

export type DemoRoute = {
  id: string;
  name: string;
  color: string | null;
  total_km: number | null;
  est_minutes: number | null;
  start_time: string | null;
  rank: number;
  direction: "in" | "out" | null;
  scenarios: string[];
};

export type DemoOrg = {
  id: string;
  name: string;
  slug: string;
  module: "university" | "school";
  schedule_enabled: boolean;
  routes: DemoRoute[];
  running: DemoRun[];
  next: DemoRun[];
  recent: DemoRun[];
};

export type DemoOverview = {
  now: string;
  platform: boolean;
  worker: { running: boolean; last_tick: string | null; error: string | null; active: number; enabled: boolean; schedule: boolean };
  scenarios: string[];
  max_per_org: number;
  organizations: DemoOrg[];
};

export class DemoError extends Error {
  code: string | null;
  constructor(message: string, code: string | null) {
    super(message);
    this.code = code;
  }
}

async function call<T>(who: DemoCaller, path: string, method = "GET", body?: unknown): Promise<T> {
  const f = who === "admin" ? apiFetch : managerFetch;
  const res = await f(path, {
    method,
    ...(body === undefined ? {} : { headers: { "Content-Type": "application/json" }, body: JSON.stringify(body) }),
  });
  if (res.ok) return (await res.json()) as T;
  let code: string | null = null;
  let message = `HTTP ${res.status}`;
  try {
    const d = (await res.json())?.detail;
    if (typeof d === "string") message = d;
    else if (d && typeof d === "object") {
      code = d.code ?? null;
      message = d.message ?? message;
    }
  } catch {
    /* not JSON */
  }
  throw new DemoError(message, code);
}

export const getDemo = (who: DemoCaller) => call<DemoOverview>(who, "/demo");
export const startDemoRun = (who: DemoCaller, org_id: string, scenario: string, route_id: string | null) =>
  call<{ id: string }>(who, "/demo/runs", "POST", { org_id, scenario, route_id });
export const startDemoFleet = (who: DemoCaller, org_id: string) => call<{ started: number }>(who, "/demo/fleet", "POST", { org_id });
export const stopDemoRun = (who: DemoCaller, id: string) => call<{ status: string }>(who, `/demo/runs/${id}/stop`, "POST");
export const setDemoSchedule = (who: DemoCaller, org_id: string, enabled: boolean) =>
  call<{ schedule_enabled: boolean }>(who, "/demo/schedule", "PUT", { org_id, enabled });
