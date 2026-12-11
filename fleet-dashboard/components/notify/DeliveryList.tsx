"use client";

// "Who was notified, how and when" in plain words — one line per person, each
// channel with its own outcome (sent / arrived / opened / not sent and why).
// Used in an alert's panel and on the Notifications page.

import { useT } from "@/lib/i18n";
import { fmtTime, fmtDateTime, localizeDigits } from "@/lib/time";
import { fill } from "@/components/alerts/util";
import type { Delivery } from "@/lib/push";

const ROLE_KEY: Record<string, string> = { owner: "role.owner", manager: "users.roleManager", dispatcher: "users.roleDispatcher", viewer: "users.roleViewer", driver: "nt.kind.onboard" };

export function deliveryStatus(d: Delivery, t: (k: string) => string, lang: string): { text: string; tone: "ok" | "wait" | "bad" | "muted" } {
  const tm = (x: string | null) => fmtTime(x, lang);
  const why = (lang === "ar" ? d.reason_ar : d.reason_en) || "";
  if (d.status === "queued") {
    if (d.reason === "wait_for_open" && d.next_try_at) return { text: fill(t("nt.st.wait"), { t: tm(d.next_try_at) }), tone: "wait" };
    if (d.attempts > 0 && d.next_try_at) return { text: fill(t("nt.st.retry"), { t: tm(d.next_try_at) }), tone: "wait" };
    return { text: t("nt.st.queued"), tone: "wait" };
  }
  if (d.status === "sending") return { text: t("nt.st.sending"), tone: "wait" };
  if (d.status === "held") return { text: why || t("nt.st.held"), tone: "muted" };
  if (d.status === "in_digest") return { text: t("nt.st.in_digest"), tone: "muted" };
  if (d.status === "skipped") return { text: why ? `${t("nt.st.skipped")}: ${why}` : t("nt.st.skipped"), tone: "muted" };
  if (d.status === "failed") return { text: `${t("nt.st.failed")}${why ? `: ${why}` : d.error ? `: ${d.error.slice(0, 90)}` : ""}`, tone: "bad" };
  const parts: string[] = [];
  if (d.reason === "shown_in_app") parts.push(why);
  else {
    if (d.sent_at) parts.push(fill(t("nt.st.sent"), { t: tm(d.sent_at) }));
    if (d.delivered_at) parts.push(fill(t("nt.st.delivered"), { t: tm(d.delivered_at) }));
  }
  if (d.opened_at) parts.push(fill(t("nt.st.opened"), { t: tm(d.opened_at) }));
  return { text: parts.join(lang === "ar" ? "، " : ", "), tone: "ok" };
}

const TONE = { ok: "text-accent", wait: "text-warn", bad: "text-bad", muted: "text-muted" };

export default function DeliveryList({ rows, showKind = true, showWhen = false }: { rows: Delivery[]; showKind?: boolean; showWhen?: boolean }) {
  const { t, lang } = useT();
  // one group per person (rows without a person: a note about the alert itself)
  const groups = new Map<string, Delivery[]>();
  for (const r of rows) {
    const k = r.user_id ? `${r.user_id}:${showKind ? r.kind : ""}` : `none:${r.id}`;
    groups.set(k, [...(groups.get(k) ?? []), r]);
  }
  return (
    <ul className="space-y-2">
      {[...groups.values()].map((g) => {
        const first = g[0];
        const role = first.recipient_role ? ROLE_KEY[first.recipient_role] : null;
        const kind = first.kind !== "alert" && showKind ? t(`nt.kind.${first.kind}`) : null;
        return (
          <li key={first.id} className="flex items-start gap-3 text-sm">
            <span className="mt-1.5 h-1.5 w-1.5 shrink-0 rounded-full bg-faint" />
            <div className="min-w-0">
              <div>
                {first.user_id ? (
                  <span className="font-medium text-fg">{first.recipient_name ?? "—"}</span>
                ) : null}
                {role && first.user_id && <span className="text-muted"> · {t(role)}</span>}
                {kind && <span className="ms-1.5 rounded-full bg-hover px-1.5 py-px text-[12px] text-body">{kind}</span>}
                {showWhen && <span className="text-muted"> · {fmtDateTime(first.created_at, lang, { alwaysDate: true })}</span>}
                {showWhen && first.trip_code && <span dir="ltr" className="ms-1.5 tnum text-[12px] text-muted">{first.trip_code}</span>}
              </div>
              {showWhen && first.title && <div className="text-muted">{localizeDigits(first.title, lang)}</div>}
              <ul className="mt-0.5 space-y-0.5">
                {g.map((d) => {
                  const st = deliveryStatus(d, t, lang);
                  const via = d.channel !== "none" ? t(`nt.via.${d.channel}`) : "";
                  return (
                    <li key={d.id} className="text-xs">
                      {via && (
                        <span className="text-muted">
                          {via}
                          {d.target_label && d.channel !== "email" ? ` (${d.target_label})` : ""}
                          {": "}
                        </span>
                      )}
                      <span className={TONE[st.tone]}>{localizeDigits(st.text, lang)}</span>
                    </li>
                  );
                })}
              </ul>
            </div>
          </li>
        );
      })}
    </ul>
  );
}
