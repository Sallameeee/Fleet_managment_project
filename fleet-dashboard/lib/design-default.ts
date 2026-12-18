import { runtimeEnv } from "@/lib/runtimeEnv";
export type Design = "new" | "classic";
/** The look everybody gets unless their browser says otherwise (see lib/design.tsx). */
export const DEFAULT_DESIGN: Design = runtimeEnv("NEXT_PUBLIC_DESIGN") === "classic" ? "classic" : "new";
