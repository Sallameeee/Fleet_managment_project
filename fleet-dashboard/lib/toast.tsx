"use client";

import { useDesign } from "@/lib/design";

// App-wide toast/pop-up notifications.
//
// Usage:
//   const toast = useToast();
//   toast.success("Route saved");
//   toast.error(err.message);
//   toast.info("Copied");
// Mounted once via <ToastProvider> in the root layout, so useToast() works
// anywhere in the tree. Toasts float bottom-center, stack, auto-dismiss after a
// few seconds, and are dismissible. RTL + light/dark safe (uses logical props
// and the shared palette).

import { createContext, useCallback, useContext, useMemo, useRef, useState } from "react";
import Icon from "@/components/Icon";

type Variant = "success" | "error" | "info";
/** One thing to do about it, such as Undo. */
type Action = { label: string; run: () => void };

interface ToastItemData {
  id: number;
  message: string;
  variant: Variant;
  action?: Action;
}

interface ToastApi {
  show: (message: string, variant?: Variant, action?: Action) => void;
  success: (message: string, action?: Action) => void;
  error: (message: string, action?: Action) => void;
  info: (message: string) => void;
}

const ToastCtx = createContext<ToastApi | null>(null);

export function useToast(): ToastApi {
  const ctx = useContext(ToastCtx);
  if (!ctx) throw new Error("useToast must be used within <ToastProvider>");
  return ctx;
}

const AUTO_DISMISS_MS = 4000;

export function ToastProvider({ children }: { children: React.ReactNode }) {
  const [toasts, setToasts] = useState<ToastItemData[]>([]);
  const idRef = useRef(0);

  const remove = useCallback((id: number) => {
    setToasts((ts) => ts.filter((x) => x.id !== id));
  }, []);

  const show = useCallback(
    (message: string, variant: Variant = "info", action?: Action) => {
      if (!message) return;
      const id = ++idRef.current;
      setToasts((ts) => [...ts, { id, message, variant, action }]);
      window.setTimeout(() => remove(id), action ? AUTO_DISMISS_MS * 2 : AUTO_DISMISS_MS);
    },
    [remove],
  );

  const api = useMemo<ToastApi>(
    () => ({
      show,
      success: (m, a) => show(m, "success", a),
      error: (m, a) => show(m, "error", a),
      info: (m) => show(m, "info"),
    }),
    [show],
  );

  return (
    <ToastCtx.Provider value={api}>
      {children}
      <div className="pointer-events-none fixed inset-x-0 bottom-6 z-[100] flex flex-col items-center gap-2 px-4">
        {toasts.map((t) => (
          <ToastCard key={t.id} toast={t} onClose={() => remove(t.id)} />
        ))}
      </div>
    </ToastCtx.Provider>
  );
}

function ToastCard({ toast, onClose }: { toast: ToastItemData; onClose: () => void }) {
  const design = useDesign();
  if (design === "new") {
    // One dark slip in both themes, a coloured mark for what happened.
    const mark: Record<Variant, string> = { success: "bg-[#3AA76D]", error: "bg-[#DE5448]", info: "bg-[#5C92C4]" };
    return (
      <div role="status" className="pointer-events-auto flex w-full max-w-md items-center gap-3 rounded-[8px] bg-[#16201A] px-4 py-3 text-[13.5px] text-[#EAF0EC] shadow-[0_12px_32px_-8px_rgb(0_0_0/0.45)] animate-[toastIn_.18s_ease-out]">
        <span className={"h-2 w-2 shrink-0 rounded-full " + mark[toast.variant]} aria-hidden />
        <span className="min-w-0 flex-1 break-words">{toast.message}</span>
        {toast.action && <button onClick={() => { toast.action!.run(); onClose(); }} className="shrink-0 rounded-[4px] px-2 py-1 font-medium text-[#8FD3AE] hover:bg-white/10">{toast.action.label}</button>}
        <button onClick={onClose} className="grid h-6 w-6 shrink-0 place-items-center rounded-[4px] text-[#92A097] hover:bg-white/10 hover:text-white" aria-label="Dismiss">
          <svg width="12" height="12" viewBox="0 0 12 12" aria-hidden><path d="M2.5 2.5l7 7m0-7l-7 7" stroke="currentColor" strokeWidth="1.6" strokeLinecap="round" /></svg>
        </button>
      </div>
    );
  }
  return <ClassicToastCard toast={toast} onClose={onClose} />;
}

function ClassicToastCard({ toast, onClose }: { toast: ToastItemData; onClose: () => void }) {
  const styles: Record<Variant, string> = {
    success: "border-brand/50 bg-brand/15 text-brand-sage",
    error: "border-red-500/50 bg-red-500/15 text-red-300",
    info: "border-ink-700 bg-ink-900/95 text-slate-200",
  };
  const icon: Record<Variant, "check" | "warning" | "info"> = { success: "check", error: "warning", info: "info" };
  return (
    <div
      role="status"
      className={
        "pointer-events-auto flex w-full max-w-md items-start gap-2.5 rounded-xl border px-4 py-3 text-sm shadow-2xl backdrop-blur " +
        "animate-[toastIn_.18s_ease-out] " +
        styles[toast.variant]
      }
    >
      <Icon name={icon[toast.variant]} className="mt-0.5" />
      <span className="min-w-0 flex-1 break-words">{toast.message}</span>
      <button onClick={onClose} className="shrink-0 text-current opacity-60 hover:opacity-100" aria-label="Dismiss">✕</button>
    </div>
  );
}
