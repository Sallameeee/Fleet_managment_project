// One rule for "is this bus on time?", used by Today, the live map, a trip's
// page, the trips list, the reports and a driver's page.
//
//   no signal   nothing has arrived from the bus lately            grey
//   late        later than the company's own limit (Settings)      amber
//   not moving  the trip was started and the bus stands still      amber
//   on time     everything else, a few minutes either way included green
//
// The server decides `late` with the same setting (late_min), so a bus is never
// called late beside a green mark, and never green beside the word "late".

import type { Tone } from "@/components/ui";
import type { LiveState } from "@/lib/transport";
import { num } from "@/components/ui";
import { minutes } from "./words";

type Tx = (en: string, ar: string) => string;
export type Pace = "on_time" | "late" | "no_signal" | "still";
export const PACE_TONE: Record<Pace, Tone> = { on_time: "good", late: "warn", still: "warn", no_signal: "none" };

/** A bus on the road now. */
export const paceOf = (s: Pick<LiveState, "lost" | "late" | "not_moving">): Pace => (s.lost ? "no_signal" : s.not_moving ? "still" : s.late ? "late" : "on_time");
/** A trip that is over: what was recorded then stands, even if the limit changed since. */
export const paceOfTrip = (outcome: string | null | undefined): Pace => (outcome === "late" ? "late" : "on_time");
/** One stop, or a departure: the same limit. */
export const paceOfDelay = (delay_s: number | null | undefined, lateMin: number): Pace => ((delay_s ?? 0) > lateMin * 60 ? "late" : "on_time");

export function paceText(p: Pace, delay_s: number | null | undefined, tx: Tx, lang: string): string {
  if (p === "no_signal") return tx("No signal", "بلا إشارة");
  if (p === "still") return tx("Not moving", "لا تتحرك");
  if (p === "on_time") return tx("On time", "في الموعد");
  return delay_s && delay_s >= 60 ? tx(`${minutes(delay_s / 60, "en")} late`, `متأخرة ${minutes(delay_s / 60, lang)}`) : tx("Late", "متأخرة");
}

/** The exact difference, for a table of times: "+3 min", "−2 min". A figure, not a verdict. */
export function gapText(delay_s: number, tx: Tx, lang: string): string {
  const m = Math.round(delay_s / 60);
  return m === 0 ? tx("0 min", "٠ د") : `\u200e${m > 0 ? "+" : "−"}${num(Math.abs(m), lang)}\u200f${tx(" min", " د")}`.replace(lang === "ar" ? "" : "\u200f", "");
}
