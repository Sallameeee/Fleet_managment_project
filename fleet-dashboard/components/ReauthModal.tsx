"use client";

import { useEffect, useState, type FormEvent } from "react";
import Modal from "@/components/Modal";
import Input from "@/components/Input";
import Button from "@/components/Button";
import { useT } from "@/lib/i18n";
import { managerLogin } from "@/lib/manager";
import { login as adminLogin } from "@/lib/api";

type Props = {
  kind: "manager" | "admin";
  open: boolean;
  /** Username (manager) or email (admin) to prefill, when known. */
  identity?: string | null;
  /** The org slug of the manager session. */
  slug?: string | null;
  /** The signed-in user's id: a re-login must be the SAME account. */
  expectedId?: string | null;
  onDone: () => void;
  onLater: () => void;
};

/** Asks for the password when the server no longer knows the session. The page
 *  underneath stays mounted, so nothing on it is lost. */
export default function ReauthModal({ kind, open, identity, slug, expectedId, onDone, onLater }: Props) {
  const { t } = useT();
  const [who, setWho] = useState(identity ?? "");
  const [org, setOrg] = useState(slug ?? "");
  const [password, setPassword] = useState("");
  const [busy, setBusy] = useState(false);
  const [error, setError] = useState<string | null>(null);

  useEffect(() => {
    if (open) {
      setWho(identity ?? "");
      setOrg(slug ?? "");
      setPassword("");
      setError(null);
    }
  }, [open, identity, slug]);

  async function submit(e: FormEvent) {
    e.preventDefault();
    if (!password || busy) return;
    setBusy(true);
    setError(null);
    try {
      const id =
        kind === "manager"
          ? (await managerLogin(who, org, password)).id
          : (await adminLogin(who, password)).admin.id;
      if (expectedId && id && id !== expectedId) {
        setError(t("session.differentAccount"));
        return;
      }
      onDone();
    } catch (err) {
      setError(err instanceof Error ? err.message : String(err));
    } finally {
      setBusy(false);
    }
  }

  return (
    <Modal open={open} onClose={onLater} title={t("session.reauthTitle")}>
      <form onSubmit={submit} className="space-y-4" data-testid="reauth-modal">
        <p className="text-muted">{t("session.reauthBody")}</p>
        <Input
          label={kind === "manager" ? t("common.username") : t("session.email")}
          value={who}
          onChange={(e) => setWho(e.target.value)}
          autoComplete="username"
          required
        />
        {kind === "manager" && (
          <Input label={t("common.organization")} value={org} onChange={(e) => setOrg(e.target.value)} required />
        )}
        <Input
          label={t("common.password")}
          type="password"
          value={password}
          onChange={(e) => setPassword(e.target.value)}
          autoComplete="current-password"
          autoFocus
          required
        />
        {error && <p className="text-[13px] text-bad">{error}</p>}
        <div className="flex gap-3">
          <button
            type="button"
            onClick={onLater}
            className="btn btn-line !h-[38px] w-full"
          >
            {t("session.later")}
          </button>
          <Button type="submit" loading={busy}>
            {t("login.signIn")}
          </Button>
        </div>
      </form>
    </Modal>
  );
}

/** A thin strip under the header: offline (retrying) or "needs your password". */
export function SessionStrip({
  state,
  onRetry,
  onSignIn,
}: {
  state: "offline" | "reauth";
  onRetry?: () => void;
  onSignIn?: () => void;
}) {
  const { t } = useT();
  const offline = state === "offline";
  return (
    <div
      role="status"
      data-testid={offline ? "session-offline" : "session-reauth"}
      className={"flex items-center justify-between gap-3 px-5 py-2 text-[13px] lg:px-9 " + (offline ? "bg-info-soft text-info" : "bg-warn-soft text-warn")}
    >
      <span>{offline ? t("session.offline") : t("session.expiredStrip")}</span>
      <button
        onClick={offline ? onRetry : onSignIn}
        className="shrink-0 font-medium underline underline-offset-2"
      >
        {offline ? t("session.retryNow") : t("login.signIn")}
      </button>
    </div>
  );
}
