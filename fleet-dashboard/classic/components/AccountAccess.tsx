"use client";

// Sign-in details + one-click password reset for an account the admin manages.
//
// Shows exactly what the person types on the sign-in screen (organization code +
// username, or email for students/parents), never the password. "Reset password"
// asks once, then the backend generates a new password, signs the person out of
// every device and audits the reset. The new password is shown ONCE on a
// credentials card (kept only in this component's memory) with per-field copy,
// "Copy all" (a ready-to-send formal message) and "Send via WhatsApp".

import { useEffect, useState } from "react";
import Icon from "@/classic/components/Icon";
import { useT } from "@/lib/i18n";
import type { Lang } from "@/lib/dict";
import { getSignInDetails, resetAccountPassword, type ResetResult, type SignInDetails } from "@/lib/manager";
import { adminGetSignInDetails, adminResetAccountPassword } from "@/lib/api";

type Scope = "manager" | "admin";

const AUDIENCE_LABEL: Record<SignInDetails["audience"], { ar: string; en: string }> = {
  driver: { ar: "سائق", en: "Driver" },
  supervisor: { ar: "مشرف", en: "Supervisor" },
  // The app's sign-in screen calls students and parents "Passenger".
  student: { ar: "راكب", en: "Passenger" },
  parent: { ar: "راكب", en: "Passenger" },
  staff: { ar: "لوحة التحكم", en: "Dashboard" },
};

/** The formal message sent to the person (Copy all / WhatsApp). */
export function credentialsMessage(r: ResetResult, lang: Lang): string {
  const org = r.org_name ?? "";
  const ar = lang === "ar";
  const lines: string[] = [];
  if (r.audience === "staff") {
    lines.push(ar ? `بيانات الدخول إلى لوحة التحكم الخاصة بـ ${org}:` : `Sign-in details for the ${org} dashboard:`);
  } else {
    lines.push(ar ? `بيانات الدخول إلى تطبيق ${org}:` : `Sign-in details for the ${org} app:`);
    lines.push(`${ar ? "نوع المستخدم" : "User type"}: ${AUDIENCE_LABEL[r.audience][lang]}`);
  }
  if (r.kind === "email") {
    lines.push(`${ar ? "البريد الإلكتروني" : "Email"}: ${r.email ?? ""}`);
  } else {
    lines.push(`${ar ? "رمز المؤسسة" : "Organization code"}: ${r.org_code ?? ""}`);
    lines.push(`${ar ? "اسم المستخدم" : "Username"}: ${r.username ?? ""}`);
  }
  lines.push(`${ar ? "كلمة المرور" : "Password"}: ${r.password}`);
  return lines.join("\n");
}

/** International digits for wa.me, or null. Local Egyptian mobiles (01x, 11
 *  digits) get the 20 country code; other numbers must already be international. */
export function whatsappNumber(phone: string | null | undefined): string | null {
  if (!phone) return null;
  const raw = phone.trim();
  let d = raw.replace(/\D/g, "");
  if (d.startsWith("00")) d = d.slice(2);
  else if (!raw.startsWith("+") && d.length === 11 && d.startsWith("01")) d = `20${d.slice(1)}`;
  else if (d.startsWith("0")) return null;
  return d.length >= 10 && d.length <= 15 ? d : null;
}

const TEXT = {
  title: { ar: "بيانات الدخول", en: "Sign-in details" },
  userType: { ar: "نوع المستخدم", en: "User type" },
  orgCode: { ar: "رمز المؤسسة", en: "Organization code" },
  username: { ar: "اسم المستخدم", en: "Username" },
  email: { ar: "البريد الإلكتروني", en: "Email" },
  password: { ar: "كلمة المرور", en: "Password" },
  hidden: { ar: "لا تُعرض كلمة المرور. يمكنك إعادة تعيينها عند الحاجة.", en: "The password is never shown. You can reset it when needed." },
  reset: { ar: "إعادة تعيين كلمة المرور", en: "Reset password" },
  confirmTitle: { ar: "تأكيد إعادة تعيين كلمة المرور", en: "Confirm password reset" },
  confirmBody: {
    ar: "سيُنشئ النظام كلمة مرور جديدة لـ {name}، ويُسجَّل خروجه من جميع الأجهزة، ولن تعمل كلمة المرور الحالية بعد ذلك.",
    en: "The system will create a new password for {name} and sign them out of every device. The current password will stop working.",
  },
  confirm: { ar: "تأكيد إعادة التعيين", en: "Confirm reset" },
  cancel: { ar: "إلغاء", en: "Cancel" },
  ready: { ar: "كلمة المرور الجديدة جاهزة", en: "The new password is ready" },
  signedOut: { ar: "سُجِّل خروج الحساب من جميع الأجهزة.", en: "The account was signed out of every device." },
  notSignedOut: {
    ar: "تغيّرت كلمة المرور، لكن تعذّر تأكيد تسجيل الخروج من الأجهزة الأخرى. ستنتهي الجلسات القديمة خلال ساعة على الأكثر.",
    en: "The password changed, but signing out of the other devices could not be confirmed. Old sessions end within an hour at most.",
  },
  once: {
    ar: "لن تظهر كلمة المرور مرة أخرى بعد إغلاق هذه البطاقة. يمكنك إعادة التعيين مرة أخرى عند الحاجة.",
    en: "The password will not be shown again after this card is closed. You can reset it again when needed.",
  },
  copy: { ar: "نسخ", en: "Copy" },
  copied: { ar: "تم النسخ", en: "Copied" },
  copyAll: { ar: "نسخ الكل", en: "Copy all" },
  whatsapp: { ar: "إرسال عبر واتساب", en: "Send via WhatsApp" },
  noPhone: { ar: "لا يوجد رقم هاتف مسجّل؛ اختر جهة الاتصال في واتساب.", en: "No phone number on file; choose the contact in WhatsApp." },
  close: { ar: "إغلاق", en: "Close" },
  loadFailed: { ar: "تعذّر تحميل بيانات الدخول.", en: "Could not load the sign-in details." },
  failed: { ar: "تعذّرت إعادة تعيين كلمة المرور. يُرجى المحاولة مرة أخرى.", en: "The password could not be reset. Please try again." },
  limited: { ar: "تجاوزت الحد المسموح لإعادة التعيين. يُرجى الانتظار بضع دقائق ثم المحاولة مرة أخرى.", en: "Too many resets. Please wait a few minutes and try again." },
} as const;

async function copyText(text: string): Promise<boolean> {
  try {
    await navigator.clipboard.writeText(text);
    return true;
  } catch {
    try {
      const ta = document.createElement("textarea");
      ta.value = text;
      ta.setAttribute("readonly", "");
      ta.style.position = "fixed";
      ta.style.opacity = "0";
      document.body.appendChild(ta);
      ta.select();
      const ok = document.execCommand("copy");
      ta.remove();
      return ok;
    } catch {
      return false;
    }
  }
}

export default function AccountAccess({ accountId, scope = "manager", name }: { accountId: string; scope?: Scope; name?: string | null }) {
  const { lang } = useT();
  const tx = (k: keyof typeof TEXT) => TEXT[k][lang] || TEXT[k].en;

  const [details, setDetails] = useState<SignInDetails | null>(null);
  const [loadError, setLoadError] = useState(false);
  const [confirming, setConfirming] = useState(false);
  const [busy, setBusy] = useState(false);
  const [error, setError] = useState<string | null>(null);
  const [result, setResult] = useState<ResetResult | null>(null);

  useEffect(() => {
    let live = true;
    setDetails(null);
    setLoadError(false);
    setResult(null);
    setConfirming(false);
    setError(null);
    (scope === "admin" ? adminGetSignInDetails(accountId) : getSignInDetails(accountId))
      .then((d) => live && setDetails(d))
      .catch(() => live && setLoadError(true));
    return () => {
      live = false;
    };
  }, [accountId, scope]);

  async function doReset() {
    setBusy(true);
    setError(null);
    try {
      const r = await (scope === "admin" ? adminResetAccountPassword(accountId) : resetAccountPassword(accountId));
      setResult(r);
      setConfirming(false);
    } catch (e) {
      const msg = e instanceof Error ? e.message : "";
      const limited = /Please wait before/i.test(msg);
      setError(lang === "ar" ? (limited ? TEXT.limited.ar : TEXT.failed.ar) : msg || TEXT.failed.en);
    } finally {
      setBusy(false);
    }
  }

  const who = name || details?.name || "";

  if (result) return <CredentialsCard r={result} lang={lang} tx={tx} onClose={() => setResult(null)} />;

  return (
    <section className="rounded-xl border border-ink-800 bg-ink-950/40 p-4" aria-label={tx("title")}>
      <div className="mb-3 flex items-center gap-2 text-sm font-semibold text-white">
        <Icon name="lock" className="text-brand-sage" />
        {tx("title")}
      </div>

      {loadError && <p className="text-sm text-red-300">{tx("loadFailed")}</p>}
      {!details && !loadError && <div className="h-16 animate-pulse rounded-lg bg-ink-800/60" />}

      {details && (
        <>
          <dl className="grid grid-cols-1 gap-2 sm:grid-cols-2">
            {details.audience !== "staff" && <Field label={tx("userType")} value={AUDIENCE_LABEL[details.audience][lang]} />}
            {details.kind === "email" ? (
              <Field label={tx("email")} value={details.email} copyLabel={tx("copy")} copiedLabel={tx("copied")} mono />
            ) : (
              <>
                <Field label={tx("orgCode")} value={details.org_code} copyLabel={tx("copy")} copiedLabel={tx("copied")} mono />
                <Field label={tx("username")} value={details.username} copyLabel={tx("copy")} copiedLabel={tx("copied")} mono />
              </>
            )}
          </dl>
          <p className="mt-2 text-xs text-slate-500">{tx("hidden")}</p>

          {details.can_reset === false ? null : !confirming ? (
            <button
              type="button"
              onClick={() => {
                setConfirming(true);
                setError(null);
              }}
              className="mt-3 inline-flex min-h-[40px] items-center gap-2 rounded-lg border border-amber-500/40 bg-amber-500/10 px-4 py-2 text-sm font-medium text-amber-200 transition-colors hover:bg-amber-500/20"
            >
              <Icon name="lock" />
              {tx("reset")}
            </button>
          ) : (
            <div className="mt-3 rounded-lg border border-amber-500/40 bg-amber-500/10 p-3" role="alertdialog" aria-label={tx("confirmTitle")}>
              <div className="text-sm font-semibold text-amber-200">{tx("confirmTitle")}</div>
              <p className="mt-1 text-sm text-slate-300">{tx("confirmBody").replace("{name}", who)}</p>
              <div className="mt-3 flex flex-wrap gap-2">
                <button
                  type="button"
                  onClick={doReset}
                  disabled={busy}
                  className="inline-flex min-h-[40px] items-center gap-2 rounded-lg bg-brand px-4 py-2 text-sm font-medium text-white transition-colors hover:bg-brand-dark disabled:opacity-60"
                >
                  {busy && <span className="h-4 w-4 animate-spin rounded-full border-2 border-white/40 border-t-white" />}
                  {tx("confirm")}
                </button>
                <button
                  type="button"
                  onClick={() => setConfirming(false)}
                  disabled={busy}
                  className="min-h-[40px] rounded-lg border border-ink-700 px-4 py-2 text-sm text-slate-300 hover:border-brand hover:text-white"
                >
                  {tx("cancel")}
                </button>
              </div>
            </div>
          )}
          {error && <div className="mt-3 rounded-lg border border-red-500/40 bg-red-500/10 px-3 py-2 text-sm text-red-300">{error}</div>}
        </>
      )}
    </section>
  );
}

function Field({ label, value, copyLabel, copiedLabel, mono, big }: { label: string; value: string | null | undefined; copyLabel?: string; copiedLabel?: string; mono?: boolean; big?: boolean }) {
  const [copied, setCopied] = useState(false);
  return (
    <div className="flex min-w-0 items-center justify-between gap-2 rounded-lg border border-ink-800 bg-ink-900 px-3 py-2">
      <div className="min-w-0">
        <dt className="text-xs text-slate-400">{label}</dt>
        <dd dir="auto" className={`truncate ${mono ? "font-mono" : ""} ${big ? "text-lg font-semibold tracking-wider" : "text-sm"} text-white`}>
          {value || "—"}
        </dd>
      </div>
      {copyLabel && value && (
        <button
          type="button"
          onClick={async () => {
            if (await copyText(value)) {
              setCopied(true);
              window.setTimeout(() => setCopied(false), 1500);
            }
          }}
          aria-label={`${copyLabel} ${label}`}
          title={copyLabel}
          className={`inline-flex min-h-[36px] shrink-0 items-center gap-1 rounded-md border px-2.5 py-1 text-xs transition-colors ${copied ? "border-brand/40 text-brand-sage" : "border-ink-700 text-slate-300 hover:border-brand hover:text-white"}`}
        >
          <Icon name={copied ? "check" : "copy"} />
          {copied ? copiedLabel : copyLabel}
        </button>
      )}
    </div>
  );
}

function CredentialsCard({ r, lang, tx, onClose }: { r: ResetResult; lang: Lang; tx: (k: keyof typeof TEXT) => string; onClose: () => void }) {
  const [allCopied, setAllCopied] = useState(false);
  const message = credentialsMessage(r, lang);
  const wa = whatsappNumber(r.phone);
  const waUrl = `https://wa.me/${wa ?? ""}?text=${encodeURIComponent(message)}`;
  const c = { copyLabel: tx("copy"), copiedLabel: tx("copied") };

  return (
    <section className="rounded-xl border border-brand/40 bg-brand/10 p-4" aria-live="polite">
      <div className="flex items-start gap-2">
        <span className="mt-0.5 flex h-6 w-6 shrink-0 items-center justify-center rounded-full bg-brand text-white"><Icon name="check" size={14} /></span>
        <div className="min-w-0">
          <div className="text-sm font-semibold text-white">{tx("ready")}</div>
          <p className="text-xs text-slate-300">{r.signed_out ? tx("signedOut") : tx("notSignedOut")}</p>
        </div>
      </div>

      <dl className="mt-3 grid grid-cols-1 gap-2">
        {r.audience !== "staff" && <Field label={tx("userType")} value={AUDIENCE_LABEL[r.audience][lang]} />}
        {r.kind === "email" ? (
          <Field label={tx("email")} value={r.email} mono {...c} />
        ) : (
          <>
            <Field label={tx("orgCode")} value={r.org_code} mono {...c} />
            <Field label={tx("username")} value={r.username} mono {...c} />
          </>
        )}
        <Field label={tx("password")} value={r.password} mono big {...c} />
      </dl>

      <div className="mt-3 flex items-start gap-2 rounded-lg border border-amber-500/40 bg-amber-500/10 px-3 py-2 text-xs text-amber-200">
        <Icon name="warning" className="mt-0.5" />
        <span>{tx("once")}</span>
      </div>

      <div className="mt-3 grid grid-cols-1 gap-2 sm:grid-cols-2">
        <button
          type="button"
          onClick={async () => {
            if (await copyText(message)) {
              setAllCopied(true);
              window.setTimeout(() => setAllCopied(false), 1500);
            }
          }}
          className="inline-flex min-h-[44px] items-center justify-center gap-2 rounded-lg bg-brand px-4 py-2 text-sm font-medium text-white transition-colors hover:bg-brand-dark"
        >
          <Icon name={allCopied ? "check" : "copy"} />
          {allCopied ? tx("copied") : tx("copyAll")}
        </button>
        <a
          href={waUrl}
          target="_blank"
          rel="noopener noreferrer"
          className="inline-flex min-h-[44px] items-center justify-center gap-2 rounded-lg border border-brand/40 px-4 py-2 text-sm font-medium text-brand-sage transition-colors hover:bg-brand/10"
        >
          <Icon name="chat" />
          {tx("whatsapp")}
        </a>
      </div>
      {!wa && <p className="mt-2 text-xs text-slate-400">{tx("noPhone")}</p>}

      <div className="mt-3 flex justify-end">
        <button type="button" onClick={onClose} className="min-h-[40px] rounded-lg border border-ink-700 px-4 py-2 text-sm text-slate-300 hover:border-brand hover:text-white">
          {tx("close")}
        </button>
      </div>
    </section>
  );
}
