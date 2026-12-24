"use client";

// Companies made for showing the product can start a whole working day at any
// hour, and put everything back. A real company never sees this (the server
// answers "not available" and refuses the calls).

import { useCallback, useEffect, useRef, useState } from "react";
import { useRouter } from "next/navigation";
import { Dialog, Ic } from "@/components/ui";
import type { MenuItem } from "@/components/ui";
import { useT } from "@/lib/i18n";
import { fmtTime } from "@/lib/time";
import { act, api } from "@/lib/transport";
import { useTransport } from "./store";

type State = { available: boolean; status?: "idle" | "starting" | "running"; started_at?: string | null };

export function useOperatingDay(): { items: (MenuItem | false)[]; node: React.ReactNode } {
  const { tx, lang } = useT();
  const { refs, me } = useTransport();
  const router = useRouter();
  const [s, setS] = useState<State | null>(null);
  const [open, setOpen] = useState(false);
  const [busy, setBusy] = useState<"start" | "reset" | null>(null);
  const [err, setErr] = useState<string | null>(null);
  const mine = refs.raw.org.is_demo && me.can_edit;
  const load = useCallback(() => api<State>("/operating-day").then(setS).catch(() => undefined), []);
  useEffect(() => { if (mine) void load(); }, [mine, load]);
  useEffect(() => { if (!open) return; void load(); const h = setInterval(load, 2500); return () => clearInterval(h); }, [open, load]);
  const was = useRef(s?.status);
  useEffect(() => { if (was.current === "starting" && s?.status === "running" && open) { setOpen(false); router.push("/transport/today"); } was.current = s?.status; }, [s?.status, open, router]);
  if (!mine || (s && !s.available)) return { items: [], node: null };
  const go = async (what: "start" | "reset") => {
    setBusy(what); setErr(null);
    try { setS((await act(`/operating-day/${what}`)) as unknown as State); if (what === "reset") window.dispatchEvent(new Event("transport:day")); } catch (e) { setErr((e as Error).message); }
    setBusy(null);
  };
  const running = s?.status === "running", starting = s?.status === "starting";
  return {
    items: [{ label: tx("Operating day", "يوم التشغيل"), icon: "play", onClick: () => setOpen(true) }],
    node: (
      <Dialog open={open} onClose={() => setOpen(false)} size="sm" title={tx("Operating day", "يوم التشغيل")} footer={
        <div className="flex justify-end gap-2">
          {!starting && <button className="btn btn-line" disabled={!!busy} onClick={() => go("reset")}><Ic n="refresh" size={15} />{busy === "reset" ? tx("Putting it back…", "جارٍ الإرجاع…") : tx("Reset", "إرجاع كما كان")}</button>}
          <button className="btn btn-primary" disabled={!!busy || starting} onClick={() => go("start")}><Ic n="play" size={15} />{busy === "start" || starting ? tx("Starting…", "جارٍ البدء…") : running ? tx("Start again", "ابدأ من جديد") : tx("Start now", "ابدأ الآن")}</button>
        </div>}>
        {err && <p className="note note-bad mb-3">{err}</p>}
        <p>{starting ? tx("Getting the day ready. This takes about half a minute.", "جارٍ تجهيز اليوم. يستغرق ذلك نحو نصف دقيقة.") : running ? tx(`Running since ${fmtTime(s?.started_at, "en")}. Reset clears it, and everything tried since then, tomorrow's plan included.`, `يعمل منذ ${fmtTime(s?.started_at, lang)}. الإرجاع يزيله ويعيد كل ما غيّرته منذ بدئه كما كان، ومنه خطة الغد.`) : tx("Runs the morning wave as if it were happening now: buses on the road, some late, a driver missing. It starts at any hour and touches this company only.", "يشغّل موجة الصباح وكأنها الآن: حافلات على الطريق، وبعضها متأخر، وسائق غائب. يبدأ في أي ساعة، ولا يمس غير هذه الشركة.")}</p>
      </Dialog>
    ),
  };
}
