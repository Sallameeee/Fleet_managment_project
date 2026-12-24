"use client";

import { useState } from "react";
import { useRouter } from "next/navigation";
import { managerLogin, managerMe } from "@/lib/manager";
import { useT } from "@/lib/i18n";
import Button from "@/components/Button";
import Input from "@/components/Input";
import AuthFrame from "@/components/shell/AuthFrame";

export default function OrgLoginPage() {
  const router = useRouter();
  const { t } = useT();
  const [username, setUsername] = useState("");
  const [slug, setSlug] = useState("");
  const [password, setPassword] = useState("");
  const [error, setError] = useState<string | null>(null);
  const [loading, setLoading] = useState(false);

  async function handleSubmit(e: React.FormEvent) {
    e.preventDefault();
    setError(null);
    setLoading(true);
    try {
      await managerLogin(username, slug, password);
      // Each company opens its own module. Today is the landing page in all of them
      // (in the older ones it falls back to /manager without view_tracking).
      const me = await managerMe().catch(() => null);
      router.push(me?.module === "transport" ? "/transport/today" : "/manager/today");
    } catch (err) {
      setError(err instanceof Error ? err.message : "Login failed.");
    } finally {
      setLoading(false);
    }
  }

  return (
    <AuthFrame title={t("login.managerTitle")} sub={t("login.managerSubtitle")} foot={t("login.orgHint")}>
      <form onSubmit={handleSubmit} className="space-y-4">
          <Input
            id="username"
            label={t("common.username")}
            type="text"
            placeholder="e.g. acme_admins"
            autoComplete="username"
            value={username}
            onChange={(e) => setUsername(e.target.value)}
            required
          />
          <Input
            id="slug"
            label={t("common.organization")}
            type="text"
            placeholder="e.g. acme-bus-co"
            value={slug}
            onChange={(e) => setSlug(e.target.value)}
            required
          />
          <Input
            id="password"
            label={t("common.password")}
            type="password"
            placeholder="••••••••"
            autoComplete="current-password"
            value={password}
            onChange={(e) => setPassword(e.target.value)}
            required
          />

          {error && (
            <div
              role="alert"
              className="note note-bad"
            >
              {error}
            </div>
          )}

          <Button type="submit" loading={loading}>
            {t("login.signIn")}
          </Button>
        </form>
    </AuthFrame>
  );
}
