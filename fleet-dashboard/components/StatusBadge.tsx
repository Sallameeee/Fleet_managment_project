"use client";

import { Dot, type Tone } from "@/components/ui";
import { useT } from "@/lib/i18n";

const TONE: Record<string, Tone> = { active: "good", suspended: "warn", expired: "bad" };
const LABEL: Record<string, string> = { active: "common.active", inactive: "common.inactive", suspended: "common.suspended", expired: "common.expired" };

/** An account or organisation state: a dot and the word. */
export default function StatusBadge({ status }: { status: string }) {
  const { t } = useT();
  const s = LABEL[status] ? t(LABEL[status]) : status;
  return (
    <span className="inline-flex items-center gap-2 whitespace-nowrap text-body">
      <Dot tone={TONE[status] ?? "none"} hollow={!TONE[status]} />
      {s.charAt(0).toUpperCase() + s.slice(1)}
    </span>
  );
}
