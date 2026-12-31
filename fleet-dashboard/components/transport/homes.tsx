"use client";

// Where each bus sleeps, placed on the map one driver after the other. A plan can
// only start a day near that place, and end it there, once it is on the map.

import { useEffect, useState } from "react";
import { Bus as Plate, Dialog, Field, num } from "@/components/ui";
import { useT } from "@/lib/i18n";
import { useToast } from "@/lib/toast";
import { act, type Driver, type Refs } from "@/lib/transport";
import { findPlaces } from "./places";
import { PlaceField, type Spot } from "./sites";
import { useTransport } from "./store";
import { driversN, fleet } from "./words";

export const homeless = (refs: Refs): Driver[] => refs.drivers.filter((d) => d.status === "active" && d.home_lat == null);

export function PlaceHomes({ ids: given, onClose }: { ids: string[]; onClose: (placed: number) => void }) {
  const [ids] = useState(given);                                            // the list stays as it was opened, while some of it is being placed
  const { tx, lang } = useT();
  const { refs, reload } = useTransport();
  const toast = useToast();
  const [i, setI] = useState(0);
  const [n, setN] = useState(0);
  const d = refs.driver.get(ids[i]);
  const end = async (k: number) => { if (k) { await reload(); toast.success(tx(`Placed for ${driversN(k, "en")}`, `حُدد المكان ${k === 1 ? "لسائق واحد" : k === 2 ? "لسائقين" : `لعدد ${driversN(k, lang)}`}`)); } onClose(k); };
  const step = (k: number) => { setN(k); if (i + 1 < ids.length) setI(i + 1); else void end(k); };
  return (
    <Dialog open onClose={() => void end(n)} size="lg" title={<><span className="flex items-center gap-2.5"><bdi className="truncate">{d?.name}</bdi><Plate n={refs.bus.get(d?.usual_vehicle_id ?? "")?.no} /></span>{ids.length > 1 && <span className="block text-[13.5px] font-normal tnum text-muted">{tx(`${num(i + 1, "en")} of ${num(ids.length, "en")}`, `${num(i + 1, lang)} من ${num(ids.length, lang)}`)}</span>}</>}>
      {d && <One key={d.id} d={d} last={i + 1 === ids.length} onDone={(ok) => step(n + (ok ? 1 : 0))} />}
    </Dialog>
  );
}

function One({ d, last, onDone }: { d: Driver; last: boolean; onDone: (saved: boolean) => void }) {
  const { tx, lang } = useT();
  const { refs } = useTransport();
  const [at, setAt] = useState<Spot>(null);
  const [near, setNear] = useState<Spot>(null);                             // the map opens where the written area seems to be; the person sets the point
  const [ready, setReady] = useState(!d.home_name);
  const [name, setName] = useState(d.home_name ?? "");
  const [err, setErr] = useState<string | null>(null);
  const [busy, setBusy] = useState(false);
  useEffect(() => {
    if (!d.home_name) return;
    let on = true;
    void findPlaces(d.home_name, lang).then((r) => { if (on) { if (r[0]) setNear({ lat: r[0].center[1], lng: r[0].center[0] }); setReady(true); } });
    return () => { on = false; };
  }, [d.home_name, lang]);
  const save = async () => {
    setBusy(true); setErr(null);
    try { await act(`/drivers/${d.id}`, { home_lat: at!.lat, home_lng: at!.lng, home_name: name.trim() || null, home_approx: false }, "PATCH"); onDone(true); } catch (e) { setErr((e as Error).message); setBusy(false); }
  };
  return (
    <>
      {err && <p className="note note-bad mb-3">{err}</p>}
      <div className="grid gap-4">
        <Field label={tx("The bus sleeps at", fleet(refs).sleeps)}><input className="field" value={name} maxLength={120} onChange={(e) => setName(e.target.value)} /></Field>
        {ready ? <PlaceField at={at} near={near} name={name || d.name} onAt={(p, _a, s) => { setAt(p); if (s && !name.trim()) setName(s); }} /> : <div className="h-[330px]" />}
      </div>
      <div className="mt-5 flex justify-end gap-2">
        <button className="btn btn-quiet" disabled={busy} onClick={() => onDone(false)}>{last ? tx("Leave this one", "اترك هذا") : tx("Skip", "تخطَّ")}</button>
        <button className="btn btn-primary" disabled={!at || busy} onClick={() => void save()}>{last ? tx("Save", "حفظ") : tx("Save, then the next", "احفظ ثم التالي")}</button>
      </div>
    </>
  );
}
