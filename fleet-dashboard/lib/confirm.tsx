"use client";

// "Are you sure?" in the design's own dialog instead of the browser's grey box.
//   if (!(await ask(t("x.deleteConfirm")))) return;
// <ConfirmHost /> sits once in each layout. Where it is not mounted (the classic
// design), ask() falls back to window.confirm, so behaviour never changes.

import { useEffect, useState } from "react";
import { Confirm } from "@/components/ui";
import { useT } from "@/lib/i18n";

type Req = { message: string; action?: string; danger?: boolean; resolve: (ok: boolean) => void };
let push: ((r: Req) => void) | null = null;

export function ask(message: string, opts: { action?: string; danger?: boolean } = {}): Promise<boolean> {
  if (!push) return Promise.resolve(window.confirm(message));
  return new Promise((resolve) => push!({ message, ...opts, resolve }));
}

export function ConfirmHost() {
  const { t, tx } = useT();
  const [req, setReq] = useState<Req | null>(null);
  useEffect(() => {
    push = (r) => setReq(r);
    return () => {
      push = null;
    };
  }, []);
  const done = (ok: boolean) => {
    req?.resolve(ok);
    setReq(null);
  };
  // A question ends with "?"; the dialog's title is the question, its button the answer.
  const danger = req?.danger ?? /delete|remove|حذف|إزالة|stop|إيقاف|suspend|تعليق/i.test(req?.message ?? "");
  return (
    <Confirm
      open={!!req}
      onClose={() => done(false)}
      onConfirm={() => done(true)}
      title={req?.message ?? ""}
      danger={danger}
      action={req?.action ?? (/delete|remove|حذف|إزالة/i.test(req?.message ?? "") ? t("common.delete") : danger ? tx("Yes, go ahead", "نعم، تابع") : tx("Confirm", "تأكيد"))}
    />
  );
}
