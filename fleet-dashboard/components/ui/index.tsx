"use client";

// The building blocks of the new design. Pages compose these; none of them
// re-draws a button, a field, a tab or an empty state of its own.

import Link from "next/link";
import { createContext, useCallback, useContext, useEffect, useId, useLayoutEffect, useRef, useState, type ReactNode } from "react";
import { createPortal } from "react-dom";
import { usePathname } from "next/navigation";
import { useT } from "@/lib/i18n";
import { localeFor, localizeDigits } from "@/lib/time";
import { Ic, type IconKey } from "./icons";

export { Ic, Mark, type IconKey } from "./icons";

export const cx = (...c: (string | false | null | undefined)[]) => c.filter(Boolean).join(" ");

/* ------------------------------------------------------------- numbers --- */

const numerals = new Map<string, Intl.NumberFormat>(); // made once per kind: making one is slow
/** "1,204" / "١٬٢٠٤" — one numeral style per language, everywhere. */
export function num(v: number | null | undefined, lang: string, digits = 0): string {
  if (v === null || v === undefined || !Number.isFinite(v)) return "–";
  const k = `${localeFor(lang)}${digits}`;
  let f = numerals.get(k);
  if (!f) numerals.set(k, (f = new Intl.NumberFormat(localeFor(lang), { maximumFractionDigits: digits })));
  return f.format(v);
}

/** English and Arabic counted nouns in one call.
 *  plural(3, lang, ["trip", "trips"], ["رحلة واحدة", "رحلتان", "رحلات", "رحلة"]) */
export function plural(n: number, lang: string, en: [string, string], ar: [string, string, string, string]): string {
  if (lang !== "ar") return `${num(n, lang)} ${n === 1 ? en[0] : en[1]}`;
  if (n === 1) return ar[0];
  if (n === 2) return ar[1];
  const r = n % 100;
  if (n === 0) return `${num(0, lang)} ${ar[3]}`;
  return `${num(n, lang)} ${r >= 3 && r <= 10 ? ar[2] : ar[3]}`;
}
export const trips = (n: number, lang: string) => plural(n, lang, ["trip", "trips"], ["رحلة واحدة", "رحلتان", "رحلات", "رحلة"]);

/* ---------------------------------------------------------- page header --- */

export type SectionTab = { href: string; label: string; badge?: number };
export const SectionTabsCtx = createContext<SectionTab[]>([]);

/** Title, one quiet line of facts (never a slogan), the page's actions, and the
 *  tabs of its section when the section has more than one page. */
export function PageHeader({ title, meta, actions, back, children }: { title: ReactNode; meta?: ReactNode; actions?: ReactNode; back?: { href: string; label: string }; children?: ReactNode }) {
  const tabs = useContext(SectionTabsCtx);
  const path = usePathname();
  const active = tabs.reduce<string | null>((b, x) => ((path === x.href || path.startsWith(x.href + "/")) && x.href.length > (b?.length ?? 0) ? x.href : b), null);
  const { lang } = useT();
  return (
    <header className="mb-6 print:hidden">
      {back && (
        <Link href={back.href} className="link-quiet mb-2 inline-flex items-center gap-1.5 text-[13px]">
          <Ic n="back" size={15} flip /> {back.label}
        </Link>
      )}
      <div className="flex flex-wrap items-start justify-between gap-x-6 gap-y-3">
        <div className="min-w-0">
          <h1 className="t-page">{title}</h1>
          {meta && <p className="mt-1 text-[13.5px] text-muted">{meta}</p>}
        </div>
        {actions && <div className="flex flex-wrap items-center gap-2">{actions}</div>}
      </div>
      {!back && tabs.length > 1 && (
        <nav className="tabs mt-4">
          {tabs.map((x) => (
            <Link key={x.href} href={x.href} aria-current={x.href === active ? "page" : undefined}>
              {x.label}
              {x.badge ? <span className="n">{num(x.badge, lang)}</span> : null}
            </Link>
          ))}
        </nav>
      )}
      {children}
    </header>
  );
}

/** A titled stretch of a page: a heading and space, not a box. */
export function Section({ title, count, hint, action, children, className = "", id }: { title?: ReactNode; count?: number; hint?: ReactNode; action?: ReactNode; children: ReactNode; className?: string; id?: string }) {
  const { lang } = useT();
  return (
    <section id={id} className={cx("min-w-0", className)}>
      {(title || action) && (
        <div className="mb-2 flex flex-wrap items-baseline justify-between gap-x-4 gap-y-1">
          <h2 className="t-sec">
            {title}
            {count !== undefined && <span className="ms-2 font-normal text-muted tnum">{num(count, lang)}</span>}
          </h2>
          {action}
        </div>
      )}
      {hint && <p className="-mt-1 mb-3 max-w-[68ch] text-[13px] text-muted">{hint}</p>}
      {children}
    </section>
  );
}

/** Settings layout: what it is on the reading side, the control beside it. */
export function SettingRow({ title, hint, children, stack = false }: { title: ReactNode; hint?: ReactNode; children: ReactNode; stack?: boolean }) {
  return (
    <div className={cx("grid gap-x-10 gap-y-3 border-b border-line py-5 last:border-0", !stack && "md:grid-cols-[minmax(0,5fr)_minmax(0,7fr)]")}>
      <div className="max-w-[46ch]">
        <p className="font-medium text-fg">{title}</p>
        {hint && <p className="mt-0.5 text-[13px] text-muted">{hint}</p>}
      </div>
      <div className="min-w-0">{children}</div>
    </div>
  );
}

/* -------------------------------------------------------------- inputs --- */

export function Field({ label, hint, error, children, className = "" }: { label: ReactNode; hint?: ReactNode; error?: ReactNode; children: ReactNode; className?: string }) {
  return (
    <label className={cx("block", className)}>
      <span className="lbl">{label}</span>
      {children}
      {error ? <span className="hint !text-bad">{error}</span> : hint ? <span className="hint block">{hint}</span> : null}
    </label>
  );
}

export function Switch({ checked, onChange, disabled, label }: { checked: boolean; onChange: (v: boolean) => void; disabled?: boolean; label: string }) {
  return <button type="button" role="switch" aria-checked={checked} aria-label={label} disabled={disabled} onClick={() => onChange(!checked)} className="switch" />;
}

export function Segmented<T extends string>({ value, onChange, options, label }: { value: T | null; onChange: (v: T) => void; options: { value: T; label: ReactNode }[]; label?: string }) {
  return (
    <div className="seg max-w-full overflow-x-auto" role="group" aria-label={label}>
      {options.map((o) => (
        <button key={o.value} type="button" aria-pressed={value === o.value} onClick={() => onChange(o.value)}>
          {o.label}
        </button>
      ))}
    </div>
  );
}

export function Tabs<T extends string>({ value, onChange, tabs, className = "" }: { value: T; onChange: (v: T) => void; tabs: { value: T; label: ReactNode; n?: number }[]; className?: string }) {
  const { lang } = useT();
  return (
    <div className={cx("tabs print:hidden", className)} role="tablist">
      {tabs.map((x) => (
        <button key={x.value} type="button" role="tab" aria-selected={value === x.value} onClick={() => onChange(x.value)}>
          {x.label}
          {x.n ? <span className="n">{num(x.n, lang)}</span> : null}
        </button>
      ))}
    </div>
  );
}

/** A filter that reads as a sentence when it is set ("Route: Maadi"). */
export function FilterSelect({ value, onChange, all, options }: { value: string; onChange: (v: string | null) => void; all: string; options: { id: string; label: string }[] }) {
  if (!options.length && !value) return null;
  return (
    <select value={value} onChange={(e) => onChange(e.target.value || null)} aria-label={all} className={cx("field field-sm !w-auto max-w-[190px]", value && "is-set")}>
      <option value="">{all}</option>
      {options.map((o) => (
        <option key={o.id} value={o.id}>{o.label}</option>
      ))}
    </select>
  );
}

export function SearchBox({ value, onChange, placeholder, className = "", onEnter }: { value: string; onChange: (v: string) => void; placeholder: string; className?: string; onEnter?: () => void }) {
  return (
    <div className={cx("relative", className)}>
      <Ic n="search" size={15} className="pointer-events-none absolute start-2.5 top-1/2 -translate-y-1/2 text-faint" />
      <input
        type="search"
        value={value}
        onChange={(e) => onChange(e.target.value)}
        onKeyDown={(e) => e.key === "Enter" && onEnter?.()}
        placeholder={placeholder}
        aria-label={placeholder}
        className="field field-sm !ps-8"
      />
    </div>
  );
}

/* -------------------------------------------------------------- status --- */

export type Tone = "good" | "warn" | "bad" | "info" | "none";
const CHIP: Record<Tone, string> = { good: "chip-good", warn: "chip-warn", bad: "chip-bad", info: "chip-info", none: "" };
const DOT: Record<Tone, string> = { good: "dot-good", warn: "dot-warn", bad: "dot-bad", info: "dot-info", none: "" };
export const TEXT: Record<Tone, string> = { good: "text-accent", warn: "text-warn", bad: "text-bad", info: "text-info", none: "text-muted" };

export function Chip({ tone = "none", children, live = false, title, line = false }: { tone?: Tone; children: ReactNode; live?: boolean; title?: string; line?: boolean }) {
  return (
    <span className={cx("chip", line ? "chip-line" : CHIP[tone])} title={title}>
      {live && <span className="dot dot-good live-dot" />}
      {children}
    </span>
  );
}
export const Dot = ({ tone = "none", hollow = false, live = false }: { tone?: Tone; hollow?: boolean; live?: boolean }) => (
  <span className={cx("dot", hollow ? "dot-hollow" : DOT[tone], live && "live-dot")} aria-hidden />
);

/** The initials of a person, in a quiet square. */
export function Avatar({ name, size = 30 }: { name?: string | null; size?: number }) {
  const w = (name ?? "").trim().split(/\s+/).filter(Boolean);
  const latin = /^[A-Za-z]/.test(w[0] ?? "");
  const ini = !w.length ? "–" : latin ? (w[0][0] + (w[1]?.[0] ?? "")).toUpperCase() : w[0].replace(/^ال/, "")[0];
  return (
    <span className="inline-grid shrink-0 place-items-center rounded-[6px] bg-hover font-medium text-muted" style={{ width: size, height: size, fontSize: size * 0.42 }} aria-hidden>
      {ini}
    </span>
  );
}

/** A bus, shown the way it is seen on the street: its number on a plate. */
export const Bus = ({ n, className = "" }: { n?: string | null; className?: string }) => (n ? <bdi className={cx("plate", className)}>{n}</bdi> : null);

/** Route name plus the shift, unless the name already says it ("خط المعادي (ذهاب)"). */
export function routeName(route?: string | null, shift?: string | null): string {
  if (!route) return shift ?? "–";
  return shift && !route.includes(shift) ? `${route}, ${shift}`.replace(", ", /[\u0600-\u06FF]/.test(shift) ? "، " : ", ") : route;
}

/** tel: link for a phone number, or null when it is not one. */
export function telHref(phone?: string | null): string | null {
  const c = (phone ?? "").replace(/[^\d+]/g, "");
  return c.length >= 6 ? `tel:${c}` : null;
}

/* ------------------------------------------------ the stop line (signature) */

/** A trip drawn the way a transit map draws it: one line, one mark per stop,
 *  filled up to where the bus is. `missed` marks stops the bus did not serve. */
export function StopLine({ total, done, live = false, missed = [], width, label }: { total: number; done: number; live?: boolean; missed?: number[]; width?: number; label?: string }) {
  if (!total) return null;
  const n = Math.min(total, 24);
  const pct = n > 1 ? (Math.max(0, Math.min(n, done) - 1) / (n - 1)) * 100 : done ? 100 : 0;
  return (
    <span className="relative inline-flex h-3 items-center" style={{ width: width ?? Math.min(220, 12 + n * 18) }} role="img" aria-label={label}>
      <span className="absolute inset-x-[4px] h-[2px] rounded bg-line-strong" />
      <span className="absolute start-[4px] h-[2px] rounded bg-accent-solid transition-[width] duration-500" style={{ width: `calc((100% - 8px) * ${pct / 100})` }} />
      <span className="relative flex w-full justify-between">
        {Array.from({ length: n }).map((_, i) => {
          const miss = missed.includes(i);
          const ok = i < done && !miss;
          const here = live && i === done - 1;
          return (
            <span
              key={i}
              className={cx("block h-2 w-2 rounded-full border-2", miss ? "border-warn-solid bg-canvas" : ok ? "border-accent-solid bg-accent-solid" : "border-line-strong bg-canvas", here && "live-dot")}
            />
          );
        })}
      </span>
    </span>
  );
}

/* ----------------------------------------------------------- small data --- */

/** A figure with its context. The delta says what it is compared with. */
export function Stat({ label, value, unit, delta, tone, href }: { label: ReactNode; value: ReactNode; unit?: ReactNode; delta?: ReactNode; tone?: Tone; href?: string }) {
  const body = (
    <>
      <p className="t-label">{label}</p>
      <p className={cx("t-num mt-1", tone && tone !== "none" && "!" + TEXT[tone])}>
        {value}
        {unit && <span className="ms-1 text-[14px] font-normal text-muted">{unit}</span>}
      </p>
      {delta && <p className="mt-1 text-[12.5px] text-muted">{delta}</p>}
    </>
  );
  return href ? <Link href={href} className="group block min-w-0">{body}</Link> : <div className="min-w-0">{body}</div>;
}

/** A row of figures separated by hairlines. */
export function StatRow({ children, cols = 4 }: { children: ReactNode; cols?: 2 | 3 | 4 | 5 | 6 }) {
  const c = { 2: "sm:grid-cols-2", 3: "sm:grid-cols-3", 4: "sm:grid-cols-2 lg:grid-cols-4", 5: "sm:grid-cols-3 lg:grid-cols-5", 6: "sm:grid-cols-3 lg:grid-cols-6" }[cols];
  return <div className={cx("grid grid-cols-2 gap-x-6 gap-y-5 [&>*]:border-s [&>*]:border-line [&>*]:ps-4", c)}>{children}</div>;
}

export function Spark({ values, width = 88, height = 24, tone = "good" }: { values: (number | null)[]; width?: number; height?: number; tone?: Tone }) {
  const v = values.filter((x): x is number => x !== null);
  if (v.length < 2) return null;
  const lo = Math.min(...v), hi = Math.max(...v), r = hi - lo || 1;
  const pts = values.map((x, i) => (x === null ? null : [(i / (values.length - 1)) * (width - 6) + 3, height - 4 - ((x - lo) / r) * (height - 8)])).filter(Boolean) as [number, number][];
  const last = pts[pts.length - 1];
  return (
    <svg width={width} height={height} aria-hidden className={TEXT[tone]}>
      <polyline points={pts.map((p) => p.map((n) => n.toFixed(1)).join(",")).join(" ")} fill="none" stroke="currentColor" strokeWidth="1.5" strokeLinecap="round" strokeLinejoin="round" opacity=".55" />
      <circle cx={last[0]} cy={last[1]} r="2.4" fill="currentColor" />
    </svg>
  );
}

/* ----------------------------------------------------- empty, error, wait --- */

/** Says what is missing, why, and gives the next step. */
export function Empty({ title, children, action, className = "" }: { title: ReactNode; children?: ReactNode; action?: ReactNode; className?: string }) {
  return (
    <div className={cx("border-y border-line py-10", className)}>
      <p className="text-[15px] font-medium text-fg">{title}</p>
      {children && <div className="mt-1 max-w-[56ch] text-muted">{children}</div>}
      {action && <div className="mt-4 flex flex-wrap gap-2">{action}</div>}
    </div>
  );
}

export function ErrorNote({ children, onRetry }: { children: ReactNode; onRetry?: () => void }) {
  const { t } = useT();
  return (
    <div role="alert" className="note note-bad mb-5">
      <Ic n="warn" size={17} className="mt-px" />
      <span className="min-w-0 flex-1">{children}</span>
      {onRetry && <button onClick={onRetry} className="font-medium underline underline-offset-2">{t("common.retry")}</button>}
    </div>
  );
}

export const Sk = ({ w = "100%", h = 12, className = "" }: { w?: number | string; h?: number; className?: string }) => <span className={cx("sk", className)} style={{ width: w, height: h }} aria-hidden />;

/** Table rows that are still loading: the same height and columns as the real ones. */
export function SkRows({ rows = 8, cols }: { rows?: number; cols: (number | string)[] }) {
  return (
    <>
      {Array.from({ length: rows }).map((_, i) => (
        <tr key={i} aria-hidden>
          {cols.map((w, j) => (
            <td key={j}>
              <Sk w={w} h={12} className="my-1" />
              {j < 2 && <Sk w={typeof w === "number" ? w * 0.6 : "40%"} h={10} className="mt-2" />}
            </td>
          ))}
        </tr>
      ))}
    </>
  );
}

/* ---------------------------------------------------------------- menus --- */

/** A floating panel tied to its button: fixed to the viewport, flips when it
 *  would leave the screen, closes on Escape, outside click and scroll. */
export function Popover({ trigger, children, align = "end", width, className = "" }: { trigger: (p: { open: boolean; toggle: () => void; ref: React.RefObject<HTMLButtonElement | null> }) => ReactNode; children: (close: () => void) => ReactNode; align?: "start" | "end"; width?: number; className?: string }) {
  const btn = useRef<HTMLButtonElement>(null);
  const box = useRef<HTMLDivElement>(null);
  const [open, setOpen] = useState(false);
  const [pos, setPos] = useState<{ top: number; left: number; maxH: number } | null>(null);
  const close = useCallback(() => setOpen(false), []);

  const place = useCallback(() => {
    const r = btn.current?.getBoundingClientRect();
    const b = box.current?.getBoundingClientRect();
    if (!r || !b) return;
    const rtl = document.documentElement.dir === "rtl";
    const toLeft = (align === "end") !== rtl; // the panel grows towards the left edge
    let left = toLeft ? r.right - b.width : r.left;
    left = Math.max(8, Math.min(left, window.innerWidth - b.width - 8));
    const h = box.current?.scrollHeight ?? b.height;
    const below = window.innerHeight - r.bottom - 14;
    const up = below < Math.min(h, 260) && r.top > below;
    const maxH = Math.min(h, up ? r.top - 14 : below);
    setPos({ left, top: up ? r.top - 6 - maxH : r.bottom + 6, maxH: up ? r.top - 14 : below });
  }, [align]);

  useLayoutEffect(() => {
    if (open) place();
    else setPos(null);
  }, [open, place]);
  // the panel is hidden until it is placed, and a hidden field cannot take the cursor: hand it over now
  const shown = !!pos;
  useEffect(() => {
    if (shown) box.current?.querySelector<HTMLElement>("[data-focus]")?.focus({ preventScroll: true });
  }, [shown]);
  useEffect(() => {
    if (!open) return;
    const out = (e: Event) => !btn.current?.contains(e.target as Node) && !box.current?.contains(e.target as Node) && close();
    const key = (e: KeyboardEvent) => {
      if (e.key === "Escape") {
        close();
        btn.current?.focus();
      }
    };
    const ro = new ResizeObserver(place);
    if (box.current) ro.observe(box.current);
    document.addEventListener("mousedown", out);
    document.addEventListener("keydown", key);
    window.addEventListener("resize", close);
    return () => {
      ro.disconnect();
      document.removeEventListener("mousedown", out);
      document.removeEventListener("keydown", key);
      window.removeEventListener("resize", close);
    };
  }, [open, close, place]);

  return (
    <>
      {trigger({ open, toggle: () => setOpen((o) => !o), ref: btn })}
      {open &&
        createPortal(
          <div ref={box} className={cx("pop fixed z-[80] overflow-y-auto", className)} style={{ width, top: pos?.top ?? 0, left: pos?.left ?? 0, maxHeight: pos?.maxH, visibility: pos ? "visible" : "hidden" }}>
            {children(close)}
          </div>,
          document.body,
        )}
    </>
  );
}

export type MenuItem = { label: ReactNode; icon?: IconKey; onClick?: () => void; href?: string; danger?: boolean; disabled?: boolean } | "line";
export function Menu({ items, label, button, align = "end", width = 208 }: { items: (MenuItem | false | null | undefined)[]; label: string; button?: ReactNode; align?: "start" | "end"; width?: number }) {
  return (
    <Popover
      align={align}
      width={width}
      className="py-1.5"
      trigger={({ open, toggle, ref }) => (
        <button ref={ref} type="button" onClick={(e) => { e.stopPropagation(); toggle(); }} aria-haspopup="menu" aria-expanded={open} aria-label={label} title={button ? undefined : label} className={button ? "btn btn-line" : "btn btn-icon btn-sm"}>
          {button ?? <Ic n="more" />}
        </button>
      )}
    >
      {(close) => (
        <div role="menu">
          {items.filter(Boolean).map((it, i) => {
            if (it === "line") return <div key={i} className="my-1.5 border-t border-line" />;
            const m = it as Exclude<MenuItem, "line">;
            const cls = cx("pop-item", m.danger && "!text-bad", m.disabled && "opacity-50");
            const inner = <>{m.icon && <Ic n={m.icon} size={16} className={m.danger ? "" : "text-muted"} />}{m.label}</>;
            return m.href ? (
              <Link key={i} role="menuitem" href={m.href} className={cls} onClick={close}>{inner}</Link>
            ) : (
              <button key={i} type="button" role="menuitem" disabled={m.disabled} className={cls} onClick={(e) => { e.stopPropagation(); close(); m.onClick?.(); }}>{inner}</button>
            );
          })}
        </div>
      )}
    </Popover>
  );
}

/* -------------------------------------------------------------- dialogs --- */

let locks = 0;
function useDialog(open: boolean, onClose: () => void, ref: React.RefObject<HTMLElement | null>) {
  const cb = useRef(onClose);
  cb.current = onClose;
  useEffect(() => {
    if (!open) return;
    const before = document.activeElement as HTMLElement | null;
    locks++;
    document.documentElement.style.overflow = "hidden";
    const el = ref.current;
    const first = el?.querySelector<HTMLElement>("[autofocus], input:not([type=hidden]):not(:disabled), select, textarea") ?? el;
    if (!el?.contains(document.activeElement)) first?.focus({ preventScroll: true });
    const key = (e: KeyboardEvent) => {
      if (e.key === "Escape" && !e.defaultPrevented) {
        cb.current();
        return;
      }
      if (e.key !== "Tab" || !el) return;
      const f = [...el.querySelectorAll<HTMLElement>("a[href], button:not(:disabled), input:not(:disabled), select:not(:disabled), textarea:not(:disabled), [tabindex='0']")].filter((x) => x.offsetParent !== null);
      if (!f.length) return;
      if (e.shiftKey && document.activeElement === f[0]) {
        e.preventDefault();
        f[f.length - 1].focus();
      } else if (!e.shiftKey && document.activeElement === f[f.length - 1]) {
        e.preventDefault();
        f[0].focus();
      }
    };
    document.addEventListener("keydown", key);
    return () => {
      document.removeEventListener("keydown", key);
      if (--locks <= 0) {
        locks = 0;
        document.documentElement.style.overflow = "";
      }
      before?.focus?.({ preventScroll: true });
    };
  }, [open, ref]);
}

export function Dialog({ open, onClose, title, children, footer, size = "md" }: { open: boolean; onClose: () => void; title: ReactNode; children: ReactNode; footer?: ReactNode; size?: "sm" | "md" | "lg" | "xl" }) {
  const ref = useRef<HTMLDivElement>(null);
  const id = useId();
  const { tx } = useT();
  useDialog(open, onClose, ref);
  if (!open) return null;
  const w = { sm: "max-w-[420px]", md: "max-w-[540px]", lg: "max-w-[720px]", xl: "max-w-[1000px]" }[size];
  return (
    <div className="fixed inset-0 z-[70] flex items-end justify-center sm:items-center sm:p-6">
      <div className="scrim absolute inset-0" onClick={onClose} aria-hidden />
      <div ref={ref} role="dialog" aria-modal="true" aria-labelledby={id} tabIndex={-1} className={cx("sheet relative z-10 flex max-h-[92dvh] w-full flex-col rounded-t-[12px] outline-none sm:max-h-[calc(100dvh-48px)] sm:rounded-[10px]", w)}>
        <div className="flex shrink-0 items-center justify-between gap-3 px-5 pb-3 pt-4">
          <h2 id={id} className="min-w-0 truncate text-[17px] font-semibold text-fg">{title}</h2>
          <button onClick={onClose} className="btn btn-icon btn-sm -me-1.5" aria-label={tx("Close", "إغلاق")}><Ic n="close" size={16} /></button>
        </div>
        <div className="min-h-0 flex-1 overflow-y-auto px-5 pb-5">{children}</div>
        {footer && <div className="shrink-0 border-t border-line px-5 py-3.5">{footer}</div>}
      </div>
    </div>
  );
}

/** Asks before something that cannot be undone; the button names the action. */
export function Confirm({ open, onClose, onConfirm, title, children, action, busy, danger = true }: { open: boolean; onClose: () => void; onConfirm: () => void; title: ReactNode; children?: ReactNode; action: ReactNode; busy?: boolean; danger?: boolean }) {
  const { t } = useT();
  return (
    <Dialog
      open={open}
      onClose={onClose}
      title={title}
      size="sm"
      footer={
        <div className="flex justify-end gap-2">
          <button className="btn btn-line" onClick={onClose}>{t("common.cancel")}</button>
          <button className={cx("btn", danger ? "btn-danger" : "btn-primary")} disabled={busy} onClick={onConfirm}>{action}</button>
        </div>
      }
    >
      {children}
    </Dialog>
  );
}

/** A panel from the side for one record, keeping the list in view. */
export function Drawer({ open, onClose, title, children, footer, width = 460 }: { open: boolean; onClose: () => void; title: ReactNode; children: ReactNode; footer?: ReactNode; width?: number }) {
  const ref = useRef<HTMLDivElement>(null);
  const { tx } = useT();
  useDialog(open, onClose, ref);
  if (!open) return null;
  return (
    <div className="fixed inset-0 z-[70] flex justify-end">
      <div className="scrim absolute inset-0" onClick={onClose} aria-hidden />
      <div ref={ref} role="dialog" aria-modal="true" tabIndex={-1} className="sheet relative z-10 flex h-full w-full flex-col outline-none" style={{ maxWidth: width }}>
        <div className="flex shrink-0 items-start justify-between gap-3 border-b border-line px-5 py-4">
          <div className="min-w-0 flex-1 text-[17px] font-semibold text-fg">{title}</div>
          <button onClick={onClose} className="btn btn-icon btn-sm -me-1.5" aria-label={tx("Close", "إغلاق")}><Ic n="close" size={16} /></button>
        </div>
        <div className="min-h-0 flex-1 overflow-y-auto px-5 py-5">{children}</div>
        {footer && <div className="shrink-0 border-t border-line px-5 py-3.5">{footer}</div>}
      </div>
    </div>
  );
}

/** "Showing 1–25 of 171" with previous / next. */
export function Pager({ page, size, total, onPage }: { page: number; size: number; total: number; onPage: (p: number) => void }) {
  const { lang, tx } = useT();
  if (total <= size) return null;
  const pages = Math.ceil(total / size);
  return (
    <div className="mt-4 flex items-center justify-between text-[13px] text-muted print:hidden">
      <span className="tnum">{localizeDigits(`${(page - 1) * size + 1}–${Math.min(page * size, total)}`, lang)} {tx("of", "من")} {num(total, lang)}</span>
      <div className="flex gap-1.5">
        <button className="btn btn-line btn-sm" disabled={page <= 1} onClick={() => onPage(page - 1)}><Ic n="back" size={14} flip />{tx("Previous", "السابق")}</button>
        <button className="btn btn-line btn-sm" disabled={page >= pages} onClick={() => onPage(page + 1)}>{tx("Next", "التالي")}<Ic n="next" size={14} flip /></button>
      </div>
    </div>
  );
}
