"use client";

// A company's first days: four things to do, in order, each with one button.
// Every tick comes from the company's own data, nothing is marked by hand, and
// the guide is gone once the four are done.

import Link from "next/link";
import { Ic, Sk, cx, num } from "@/components/ui";
import { useT } from "@/lib/i18n";
import { useGet, useTransport } from "./store";
import { agree, busesN, driversN, linesN } from "./words";

type Step = { key: "drivers" | "buses" | "gps" | "plan"; done: boolean; title: string; text: string; button: string; href: string };
export type Setup = { loading: boolean; steps: Step[]; left: Step[] };

/** null when there is nothing left to set up (or the company is only for showing the product). */
export function useSetup(): Setup | null {
  const { tx, lang } = useT();
  const { refs } = useTransport();
  const skip = refs.raw.org.is_demo;
  const { data: dev } = useGet<{ feeds: { last_used_at: string | null }[]; devices: { vehicle_id: string | null; last_seen_at: string | null }[] }>(skip ? null : "/devices");
  const { data: days } = useGet<{ days: unknown[] }>(skip ? null : "/plan-days");
  if (skip) return null;
  const d = refs.drivers.length, b = refs.buses.length, l = refs.lines.length, site = refs.sites.length > 0;
  const heard = (dev?.devices ?? []).filter((x) => x.last_seen_at && x.vehicle_id).length;
  const steps: Step[] = [
    { key: "drivers", done: d > 0, title: tx("Add the drivers", "أضف السائقين"), text: d ? tx(`${driversN(d, "en")} added`, `أُضيف ${driversN(d, lang)}`) : tx("A name and a mobile number are enough to start.", "يكفي الاسم ورقم الموبايل للبداية."), button: tx("Add drivers", "أضف السائقين"), href: "/transport/drivers?new=1" },
    { key: "buses", done: b > 0, title: tx("Add the buses", "أضف الحافلات"), text: b ? tx(`${busesN(b, "en")} added`, `أُضيفت ${busesN(b, lang)}`) : tx("The bus number, its plate and its seats.", "رقم الحافلة ولوحتها وعدد مقاعدها."), button: tx("Add buses", "أضف الحافلات"), href: "/transport/buses?new=1" },
    { key: "gps", done: heard > 0, title: tx("Connect the GPS", "اربط أجهزة التتبع"), text: heard ? tx(`${busesN(heard, "en")} sending their position`, `${busesN(heard, lang)} ${agree(heard, "ترسل موقعها", "ترسلان موقعهما", "ترسل مواقعها", "ترسل مواقعها")}`) : tx("So every bus appears on the map by itself.", "لتظهر كل حافلة على الخريطة تلقائيًا."), button: tx("Connect GPS", "اربط الأجهزة"), href: "/transport/settings?tab=tracking" },
    site ? { key: "plan", done: !!days?.days.length, title: tx("Upload the first sheet", "ارفع أول شيت"), text: tx("The site's Excel sheet becomes the day's trips.", "شيت Excel القادم من الموقع يتحول إلى رحلات اليوم."), button: tx("Upload the sheet", "ارفع الشيت"), href: "/transport/plan?upload=1" }
      : { key: "plan", done: !!days?.days.length, title: tx("Prepare the first plan", "جهّز أول خطة"), text: l ? tx(`${linesN(l, "en")} ready. Give each one a driver and a bus, then publish.`, `لديك ${linesN(l, lang)}. حدد سائقًا وحافلة لكل خط، ثم انشر الخطة.`) : tx("Start with the lines: their stops and times.", "ابدأ بالخطوط: محطاتها ومواعيدها."), button: l ? tx("Open the plan", "افتح الخطة") : tx("Add a line", "أضف خطًا"), href: l ? "/transport/plan" : "/transport/lines?new=1" },
  ];
  const left = steps.filter((x) => !x.done);
  if (dev && days && !left.length) return null;
  return { loading: !dev || !days, steps, left };
}

/** The whole guide: what Today shows before there is a day to follow. */
export function SetupGuide({ s }: { s: Setup }) {
  const { tx, lang } = useT();
  const { me } = useTransport();
  const next = s.left[0]?.key;
  if (s.loading) return <div className="max-w-[720px] space-y-6 pt-2">{[1, 2, 3, 4].map((i) => <Sk key={i} w={`${72 - i * 8}%`} h={16} />)}</div>;
  const done = s.steps.length - s.left.length;
  return (
    <section className="max-w-[760px]" aria-label={tx("Setting up", "تجهيز الشركة")}>
      <p className="t-lead">{done ? tx(`${s.left.length} ${s.left.length === 1 ? "step" : "steps"} left before the first day`, `${agree(s.left.length, "بقيت خطوة واحدة", "بقيت خطوتان", `بقيت ${num(s.left.length, lang)} خطوات`, "")} قبل أول يوم عمل`) : tx("Four steps to your first day", "أربع خطوات قبل أول يوم عمل")}</p>
      <p className="mt-1.5 text-muted">{tx("Each step is marked by itself once it is done. This page then shows the working day.", "تُعلَّم كل خطوة تلقائيًا عند اكتمالها، ثم تعرض هذه الصفحة يوم العمل.")}</p>
      <ol className="mt-7 border-t border-line">
        {s.steps.map((x, i) => (
          <li key={x.key} className="flex flex-wrap items-center gap-x-4 gap-y-3 border-b border-line py-5">
            <span className={cx("grid h-7 w-7 shrink-0 place-items-center rounded-full text-[14px] font-medium tnum", x.done ? "bg-accent-soft text-accent" : x.key === next ? "bg-accent-solid text-on-accent" : "bg-hover text-muted")}>{x.done ? <Ic n="check" size={16} /> : num(i + 1, lang)}</span>
            <span className="min-w-[200px] flex-1">
              <span className={cx("block text-[15px] font-medium", x.done ? "text-muted" : "text-fg")}>{x.title}</span>
              <span className="mt-0.5 block text-[13.5px] text-muted">{x.text}</span>
            </span>
            {!x.done && x.key === "gps" && !me.can_admin ? <span className="text-[13.5px] text-muted">{tx("The company's owner connects these.", "يربطها مدير الشركة.")}</span> : !x.done && me.can_edit && <Link className={cx("btn", x.key === next ? "btn-primary" : "btn-line")} href={x.href}>{x.button}</Link>}
          </li>
        ))}
      </ol>
    </section>
  );
}

/** Once the days run, what is still missing is one quiet line, not a guide. */
export function SetupLine({ s }: { s: Setup }) {
  const { tx } = useT();
  const { me } = useTransport();
  const x = s.left.find((k) => k.key !== "gps" || me.can_admin);
  if (s.loading || !x || !me.can_edit) return null;
  return <p className="mb-6 flex flex-wrap items-center gap-x-3 gap-y-1 text-[13.5px] text-muted">{tx("Still to set up: ", "بقي من التجهيز: ")}<Link className="link" href={x.href}>{x.title}</Link></p>;
}
