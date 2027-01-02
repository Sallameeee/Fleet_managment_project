"use client";

// Everything the transport screens share: who is signed in, the company's
// names and settings (kept fresh by version), and one working day that several
// people may be editing at the same time.

import { createContext, useCallback, useContext, useEffect, useMemo, useRef, useState, type ReactNode } from "react";
import { useT } from "@/lib/i18n";
import { useToast } from "@/lib/toast";
import { act, api, ApiError, Refs, type Change, type Counts, type DayOut, type Insights, type Issue, type RefsRaw, type Row, type Scope } from "@/lib/transport";
import { after, tripsN } from "./words";

export type Me = { id: string; name: string | null; role: string; can_edit: boolean; can_admin: boolean };
type Shared = { refs: Refs; own?: Refs; me: Me; reload: () => Promise<void>; seen: (v: string | number | undefined) => void };
const Ctx = createContext<Shared | null>(null);

let cache: { org: string; raw: RefsRaw; me: Me } | null = null;

export function TransportProvider({ org, children, waiting }: { org: string; children: ReactNode; waiting: (error: string | null, retry: () => void) => ReactNode }) {
  const [refs, setRefs] = useState<Refs | null>(() => (cache?.org === org ? new Refs(cache.raw) : null));
  const [me, setMe] = useState<Me | null>(() => (cache?.org === org ? cache.me : null));
  const [error, setError] = useState<string | null>(null);
  const version = useRef<string | number | null>(null);
  const busy = useRef<Promise<void> | null>(null);

  const reload = useCallback(() => {
    if (busy.current) return busy.current;
    const p = (async () => {
      try {
        const [raw, who] = await Promise.all([api<RefsRaw>("/refs"), api<Me>("/me")]);
        cache = { org, raw, me: who };
        version.current = raw.version;
        setRefs(new Refs(raw));
        setMe(who);
        setError(null);
      } catch (e) {
        setError((e as Error).message);
      } finally {
        busy.current = null;
      }
    })();
    busy.current = p;
    return p;
  }, [org]);

  useEffect(() => {
    if (cache && cache.org !== org) cache = null;
    void reload();
  }, [org, reload]);

  /** A plan answer said which version of the names it used; ours may be older. */
  const seen = useCallback((v: string | number | undefined) => {
    if (v !== undefined && version.current !== null && String(v) !== String(version.current)) {
      version.current = v;
      void reload();
    }
  }, [reload]);

  const value = useMemo(() => (refs && me ? { refs, me, reload, seen } : null), [refs, me, reload, seen]);
  if (!value) return <>{waiting(error, () => void reload())}</>;
  return <Ctx.Provider value={value}>{children}</Ctx.Provider>;
}

/** Inside it the drivers have the names of one day: whoever works in another's place is called by both. */
export function NamesOn({ day, children }: { day: string; children: ReactNode }) {
  const c = useTransport(), { tx } = useT(), all = c.own ?? c.refs;
  const refs = useMemo(() => all.on(day, (who, place) => tx(`${who} for ${place}`, `${who} مكان ${place}`)), [all, day, tx]);
  const value = useMemo(() => ({ ...c, refs, own: all }), [c, refs, all]);
  return <Ctx.Provider value={value}>{children}</Ctx.Provider>;
}
/** And inside this one they have their own names again: a person's page is about himself. */
export function OwnNames({ children }: { children: ReactNode }) {
  const c = useTransport();
  const value = useMemo(() => (c.own ? { ...c, refs: c.own, own: undefined } : c), [c]);
  return <Ctx.Provider value={value}>{children}</Ctx.Provider>;
}

export function useTransport(): Shared {
  const c = useContext(Ctx);
  if (!c) throw new Error("useTransport outside its provider");
  return c;
}

/* --------------------------------------------------------- one working day --- */
export type Plan = {
  day: string;
  rows: Row[];
  byId: Map<string, Row>;
  issues: Record<string, Issue[]>;
  counts: Counts | null;
  meta: { revision: number; published_at: string | null; source_date: string | null; chosen: boolean; sim: boolean } | null;
  loading: boolean;
  error: string | null;
  saving: number;
  savedAt: number | null;
  fresh: Set<string>; // rows someone else just changed (shown for a moment)
  canUndo: boolean;
  canRedo: boolean;
  reload: () => Promise<void>;
  /** Saves at once; the screen changes before the answer. Resolves to the batch id, or null when it failed. */
  change: (changes: Change[], o?: { scope?: Scope; until?: string; source?: string; note?: string; say?: string }) => Promise<string | null>;
  undo: () => Promise<void>;
  redo: () => Promise<void>;
  take: (d: DayOut) => void;
  /** A change with its own address (divide a trip, join two): the same queue and the same undo. */
  post: (path: string, body: unknown, say?: string) => Promise<boolean>;
};

type Snap = { rows: Map<string, Row>; issues: Record<string, Issue[]>; counts: Counts | null; meta: Plan["meta"] };

export function usePlan(day: string, { poll = 7000 }: { poll?: number } = {}): Plan {
  const { seen } = useTransport();
  const { tx, lang } = useT();
  const toast = useToast();
  const [snap, setSnap] = useState<Snap | null>(null);
  const [error, setError] = useState<string | null>(null);
  const [saving, setSaving] = useState(0);
  const [savedAt, setSavedAt] = useState<number | null>(null);
  const [fresh, setFresh] = useState<Set<string>>(new Set());
  const [stacks, setShown] = useState<{ undo: string[]; redo: string[] }>({ undo: [], redo: [] });
  const hist = useRef(stacks);
  const setStacks = useCallback((x: typeof stacks | ((s: typeof stacks) => typeof stacks)) => { hist.current = typeof x === "function" ? x(hist.current) : x; setShown(hist.current); }, []);
  const at = useRef<Snap | null>(null);
  const dayRef = useRef(day);
  const queue = useRef<Promise<unknown>>(Promise.resolve());
  const pending = useRef(0);

  const put = useCallback((s: Snap) => {
    at.current = s;
    setSnap(s);
  }, []);

  const merge = useCallback((d: DayOut, whole: boolean, mine = false) => {
    if (d.date !== dayRef.current) return;
    seen(d.refs);
    const old = at.current;
    const rows = whole || !old ? new Map(d.rows.map((r) => [r.id, r])) : new Map(old.rows);
    if (!whole && old) {
      const other: string[] = [];
      for (const r of d.rows) {
        if (!mine && old.rows.has(r.id)) other.push(r.id);
        rows.set(r.id, r);
      }
      for (const i of d.removed ?? []) rows.delete(i);
      if (d.ids) {
        const keep = new Set(d.ids);
        for (const i of [...rows.keys()]) if (!keep.has(i)) rows.delete(i);
      }
      if (other.length) {
        setFresh(new Set(other));
        setTimeout(() => setFresh(new Set()), 2600);
      }
    }
    put({ rows, issues: d.issues, counts: d.counts, meta: { revision: d.revision, published_at: d.published_at, source_date: d.source_date, chosen: d.chosen, sim: d.sim } });
  }, [put, seen]);

  const reload = useCallback(async () => {
    try {
      merge(await api<DayOut>(`/plan/${day}`), true);
      setError(null);
    } catch (e) {
      setError((e as Error).message);
    }
  }, [day, merge]);

  useEffect(() => {
    dayRef.current = day;
    at.current = null;
    setSnap(null);
    setStacks({ undo: [], redo: [] });
    void reload();
  }, [day, reload]);

  useEffect(() => {
    let stop = false;
    let h: ReturnType<typeof setTimeout>;
    const tick = async () => {
      if (stop) return;
      if (!document.hidden && !pending.current && at.current?.meta) {
        try {
          const d = await api<DayOut>(`/plan/${day}?since=${at.current.meta.revision}`);
          if (!stop && !pending.current) {
            if (!d.same) merge(d, !d.ids);
            else seen(d.refs);
            setError(null);
          }
        } catch (e) {
          if ((e as ApiError).status === 0) setError((e as Error).message);
        }
      }
      h = setTimeout(tick, poll);
    };
    h = setTimeout(tick, poll);
    const wake = () => {
      if (!document.hidden) {
        clearTimeout(h);
        void tick();
      }
    };
    document.addEventListener("visibilitychange", wake);
    return () => {
      stop = true;
      clearTimeout(h);
      document.removeEventListener("visibilitychange", wake);
    };
  }, [day, poll, merge, seen]);

  // one save at a time, in the order they were made
  const run = useCallback(<T,>(fn: () => Promise<T>): Promise<T> => {
    pending.current++;
    setSaving((n) => n + 1);
    const p = queue.current.then(fn, fn);
    queue.current = p.catch(() => undefined);
    return p.finally(() => {
      pending.current--;
      setSaving((n) => n - 1);
    });
  }, []);

  const back = useRef<() => void>(() => undefined);                   // Undo from the message itself
  const change = useCallback<Plan["change"]>((changes, o = {}) => {
    const s = at.current;
    if (!s || !changes.length) return Promise.resolve(null);
    // what each field was, so a colleague's change is never silently overwritten
    const send = changes.map((c) => {
      if (!c.id || !c.set) return c;
      const r = s.rows.get(c.id);
      const was: Record<string, unknown> = {};
      for (const k of Object.keys(c.set)) was[k] = r ? (r as unknown as Record<string, unknown>)[k] ?? null : null;
      return { ...c, was: c.was ?? (was as Partial<Row>) };
    });
    const rows = new Map(s.rows);
    for (const c of changes) if (c.id && c.set && rows.has(c.id)) rows.set(c.id, { ...rows.get(c.id)!, ...c.set });
    put({ ...s, rows });
    return run(async () => {
      try {
        const d = await api<DayOut>(`/plan/${day}/ops`, { method: "POST", body: { changes: send, scope: o.scope ?? "on", until: o.until, source: o.source ?? "manual", note: o.note } });
        const clash = (m: DayOut["issues"]) => Object.values(m).filter((l) => l.some((i) => i.sev === "stop")).length;
        const before = clash(s.issues);
        merge(d, false, true);
        const more = clash(d.issues) - before;
        setSavedAt(Date.now());
        if (d.batch) setStacks((x) => ({ undo: [...x.undo, d.batch!].slice(-60), redo: [] }));
        if (o.say && more > 0) toast.error(tx(`${o.say}, but it causes a clash on ${tripsN(more, "en")}. Choose someone else, or undo.`, `${o.say}، لكن ظهر تعارض في ${after(tripsN(more, lang))}. اختر غيره أو تراجع.`), { label: tx("Undo", "تراجع"), run: () => back.current() });
        else if (o.say) toast.success(o.say, d.batch ? { label: tx("Undo", "تراجع"), run: () => back.current() } : undefined);
        return d.batch ?? null;
      } catch (e) {
        toast.error((e as Error).message);
        await reload();
        return null;
      }
    });
  }, [day, lang, merge, put, reload, run, setStacks, toast, tx]);

  const post = useCallback<Plan["post"]>((path, body, say) => run(async () => {
    try {
      const d = await api<DayOut>(`/plan/${day}${path}`, { method: "POST", body });
      merge(d, false, true);
      setSavedAt(Date.now());
      if (d.batch) setStacks((x) => ({ undo: [...x.undo, d.batch!].slice(-60), redo: [] }));
      if (say) toast.success(say, d.batch ? { label: tx("Undo", "تراجع"), run: () => back.current() } : undefined);
      return true;
    } catch (e) {
      toast.error((e as Error).message);
      await reload();
      return false;
    }
  }), [day, merge, reload, run, setStacks, toast, tx]);

  // waits its turn behind the changes still being saved, so it always takes back the latest one
  const step = useCallback(async (from: "undo" | "redo") => {
    await run(async () => {
      const id = hist.current[from][hist.current[from].length - 1];
      if (!id) return;
      setStacks((x) => ({ ...x, [from]: x[from].slice(0, -1) }));
      try {
        const d = await api<DayOut>(`/plan/${day}/revert`, { method: "POST", body: { batch: id } });
        merge(d, false, true);
        setSavedAt(Date.now());
        const other = from === "undo" ? "redo" : "undo";
        if (d.batch) setStacks((x) => ({ ...x, [other]: [...x[other], d.batch!] }));
        toast.success(from === "undo" ? tx("Undone", "تم التراجع") : tx("Done again", "تمت الإعادة"));
      } catch (e) {
        toast.error((e as Error).message);
        await reload();
      }
    });
  }, [day, merge, reload, run, setStacks, toast, tx]);

  useEffect(() => { back.current = () => void step("undo"); }, [step]);

  const rows = useMemo(() => (snap ? [...snap.rows.values()].sort((a, b) => a.depart_min - b.depart_min) : []), [snap]);
  return {
    day, rows, byId: snap?.rows ?? new Map(), issues: snap?.issues ?? {}, counts: snap?.counts ?? null, meta: snap?.meta ?? null, loading: !snap && !error, error, saving, savedAt, fresh,
    canUndo: stacks.undo.length > 0 || saving > 0, canRedo: stacks.redo.length > 0, reload, change, undo: () => step("undo"), redo: () => step("redo"), take: (d) => merge(d, true, true), post,
  };
}

export function useInsights(day: string, stamp: number): Insights | null {
  const [v, setV] = useState<Insights | null>(null);
  useEffect(() => {
    let on = true;
    api<Insights>(`/plan/${day}/insights`).then((x) => on && setV(x)).catch(() => undefined);
    return () => { on = false; };
  }, [day, stamp]);
  return v;
}

/** GET with refresh; keeps the last answer on screen while the next one loads. */
export function useGet<T>(path: string | null, every = 0): { data: T | null; error: string | null; loading: boolean; reload: () => Promise<void>; put: (d: T) => void } {
  const [data, setData] = useState<T | null>(null);
  const [error, setError] = useState<string | null>(null);
  const [loading, setLoading] = useState(true);
  const cur = useRef(path);
  const load = useCallback(async () => {
    if (!path) return;
    try {
      const d = await api<T>(path);
      if (cur.current === path) {
        setData(d);
        setError(null);
      }
    } catch (e) {
      if (cur.current === path) setError((e as Error).message);
    } finally {
      if (cur.current === path) setLoading(false);
    }
  }, [path]);
  useEffect(() => {
    cur.current = path;
    setLoading(true);
    void load();
    if (!every) return;
    const h = setInterval(() => !document.hidden && void load(), every);
    const wake = () => !document.hidden && void load();
    document.addEventListener("visibilitychange", wake);
    return () => {
      clearInterval(h);
      document.removeEventListener("visibilitychange", wake);
    };
  }, [path, every, load]);
  return { data, error, loading, reload: load, put: setData };
}

export { act };
