import Head from "next/head";
import { useTranslation } from "react-i18next";
import { useLocale } from "../i18n/LocaleProvider";
import { useEffect, useState } from "react";
import Link from "next/link";
import { apiClient, SURVEY_API } from "../services/api";

const PERMISSION_KEYS = [
  "manage_space",
  "manage_members",
  "edit_surveys",
  "publish_surveys",
  "view_invitations",
  "view_analytics",
  "view_responses",
  "view_identity",
  "export",
  "manage_integrations",
] as const;

type Member = {
  id: number;
  user__username: string;
  role: string;
  permissions?: Record<string, boolean>;
  effective_permissions?: string[];
};

type PendingInvite = {
  id: number;
  email: string;
  role: string;
  created_at: string;
  expires_at: string;
  accepted_at: string | null;
  revoked_at: string | null;
};

type IssuedInvite = {
  invite_code: string;
  expires_at: string;
  email: string;
  role: string;
  delivery: "returned" | "emailed";
};

const INVITE_ROLES = ["admin", "editor", "viewer"] as const;
const EXPIRY_CHOICES = [24, 48, 168] as const;

function InviteCard() {
  const { t } = useTranslation("app");
  const [pending, setPending] = useState<PendingInvite[] | null>(null);
  const [issued, setIssued] = useState<IssuedInvite | null>(null);
  const [copied, setCopied] = useState(false);
  const [error, setError] = useState("");
  const [busy, setBusy] = useState(false);

  const load = async () => {
    try {
      setPending(await apiClient.get<PendingInvite[]>(`${SURVEY_API}/members/invites/`));
    } catch {
      // Invites need manage_members; hide the card content without it.
      setPending(null);
    }
  };
  useEffect(() => {
    void load();
  }, []);

  const invite = async (event: React.FormEvent<HTMLFormElement>) => {
    event.preventDefault();
    if (busy) return;
    const form = new FormData(event.currentTarget);
    setBusy(true);
    setError("");
    setCopied(false);
    try {
      const result = await apiClient.post<IssuedInvite>(`${SURVEY_API}/members/invites/`, {
        email: form.get("email"),
        role: form.get("role"),
        expires_hours: Number(form.get("expires_hours")),
      });
      setIssued(result);
      await load();
    } catch (e) {
      setError(t("team.invites.failed"));
    } finally {
      setBusy(false);
    }
  };

  const revoke = async (id: number) => {
    if (busy || !window.confirm(t("team.invites.revokeConfirm"))) return;
    setBusy(true);
    setError("");
    try {
      await apiClient.post(`${SURVEY_API}/members/invites/revoke/`, { id });
      await load();
    } catch (e) {
      setError(t("team.invites.failed"));
    } finally {
      setBusy(false);
    }
  };

  const copy = async () => {
    if (!issued) return;
    try {
      await navigator.clipboard.writeText(issued.invite_code);
      setCopied(true);
    } catch {
      setCopied(false);
    }
  };

  if (pending === null) return null;
  return (
    <section className="bg-white p-6 rounded space-y-3">
      <h2 className="text-xl font-bold">{t("team.invites.title")}</h2>
      <p className="text-sm">{t("team.invites.description")}</p>
      <form className="space-y-2" onSubmit={invite}>
        <label className="block">
          {t("team.invites.email")}
          <input name="email" type="email" required className="border p-2 block" />
        </label>
        <label className="block">
          {t("team.invites.role")}
          <select name="role" className="border p-2 block" defaultValue="editor">
            {INVITE_ROLES.map((role) => (
              <option key={role} value={role}>
                {t(`roles.${role}`, { defaultValue: role })}
              </option>
            ))}
          </select>
        </label>
        <label className="block">
          {t("team.invites.expires")}
          <select name="expires_hours" className="border p-2 block" defaultValue="48">
            {EXPIRY_CHOICES.map((hours) => (
              <option key={hours} value={hours}>
                {t("team.invites.expiresHours", { count: hours })}
              </option>
            ))}
          </select>
        </label>
        <button className="border p-2" disabled={busy}>
          {t("team.invites.create")}
        </button>
      </form>
      {error && <p role="alert">{error}</p>}
      {issued && (
        <div role="status" className="space-y-2 border p-3">
          <p className="font-bold">{t("team.invites.onceWarning")}</p>
          <label className="block">
            {t("team.invites.code")}
            <output className="block break-all border p-2 bg-gray-100 font-mono">
              {issued.invite_code}
            </output>
          </label>
          <button type="button" className="border p-2" onClick={() => void copy()}>
            {t(copied ? "team.invites.copied" : "team.invites.copy")}
          </button>
          <p className="text-sm">
            {issued.delivery === "emailed"
              ? t("team.invites.emailed")
              : t("team.invites.returned")}
          </p>
        </div>
      )}
      <div className="space-y-2">
        <h3 className="font-bold">{t("team.invites.pending")}</h3>
        {pending.length === 0 && <p className="text-sm">{t("team.invites.empty")}</p>}
        <ul className="space-y-2">
          {pending.map((invite) => (
            <li key={invite.id} className="flex justify-between items-center gap-2">
              <span>
                <bdi dir="ltr">{invite.email}</bdi> ·{" "}
                {t(`roles.${invite.role}`, { defaultValue: invite.role })}
                {invite.revoked_at
                  ? ` · ${t("team.invites.revoked")}`
                  : invite.accepted_at
                    ? ` · ${t("team.invites.accepted")}`
                    : ""}
              </span>
              {!invite.revoked_at && !invite.accepted_at && (
                <button
                  type="button"
                  className="text-red-700"
                  disabled={busy}
                  onClick={() => void revoke(invite.id)}
                >
                  {t("team.invites.revoke")}
                </button>
              )}
            </li>
          ))}
        </ul>
      </div>
    </section>
  );
}

type MfaStatus = { confirmed: boolean; recovery_codes_remaining: number };

function MfaCard() {
  const { t } = useTranslation("app");
  const [status, setStatus] = useState<MfaStatus | null>(null);
  const [secret, setSecret] = useState("");
  const [otpauth, setOtpauth] = useState("");
  const [confirmCode, setConfirmCode] = useState("");
  const [recoveryCodes, setRecoveryCodes] = useState<string[]>([]);
  const [removeCode, setRemoveCode] = useState("");
  const [error, setError] = useState("");

  const loadStatus = async () => {
    try {
      setStatus(await apiClient.get<MfaStatus>(`${SURVEY_API}/auth/mfa/`));
    } catch {
      setError(t("mfa.error"));
    }
  };
  useEffect(() => {
    void loadStatus();
  }, []);

  const enroll = async () => {
    try {
      const data = await apiClient.post<{ secret: string; otpauth_url: string }>(
        `${SURVEY_API}/auth/mfa/enroll/`,
        {},
      );
      setSecret(data.secret);
      setOtpauth(data.otpauth_url);
      setError("");
    } catch {
      setError(t("mfa.error"));
    }
  };

  const confirmMfa = async () => {
    try {
      const data = await apiClient.post<{ recovery_codes: string[] }>(
        `${SURVEY_API}/auth/mfa/confirm/`,
        { code: confirmCode },
      );
      setRecoveryCodes(data.recovery_codes);
      setSecret("");
      setOtpauth("");
      setConfirmCode("");
      await loadStatus();
    } catch {
      setError(t("mfa.error"));
    }
  };

  const remove = async () => {
    if (!removeCode) {
      setError(t("mfa.codeRequired"));
      return;
    }
    if (!confirm(t("mfa.removeConfirm"))) return;
    try {
      await apiClient.request(`${SURVEY_API}/auth/mfa/`, "DELETE", {
        code: removeCode,
      });
      setRemoveCode("");
      setError("");
      await loadStatus();
    } catch {
      setError(t("mfa.error"));
    }
  };

  return (
    <section className="bg-white p-6 rounded space-y-3">
      <h2 className="text-xl font-bold">{t("mfa.title")}</h2>
      <p className="text-sm">{t("mfa.description")}</p>
      {error && <p role="alert">{error}</p>}
      {status && !recoveryCodes.length && (
        <p role="status">
          {status.confirmed
            ? t("mfa.enabled")
            : t("mfa.disabled")}
          {status.confirmed &&
            ` · ${t("mfa.remaining", { count: status.recovery_codes_remaining })}`}
        </p>
      )}
      {!secret && !status?.confirmed && (
        <div>
          <button className="border p-2" onClick={() => void enroll()}>
            {t("mfa.enroll")}
          </button>
          {status?.confirmed && (
            <form
              className="space-y-2"
              onSubmit={(e) => {
                e.preventDefault();
                void remove();
              }}
            >
              <label className="block">
                {t("mfa.confirmCode")}
                <input
                  name="mfa-remove-code"
                  className="border p-2 block"
                  value={removeCode}
                  onChange={(e) => setRemoveCode(e.target.value)}
                  required
                />
              </label>
              <button className="border p-2 text-red-700">
                {t("mfa.remove")}
              </button>
            </form>
          )}
        </div>
      )}
      {secret && (
        <form
          className="space-y-2"
          onSubmit={(e) => {
            e.preventDefault();
            void confirmMfa();
          }}
        >
          <label className="block">
            {t("mfa.secret")}
            <code className="block break-all border p-2 bg-gray-100">
              {secret}
            </code>
          </label>
          <label className="block">
            {t("mfa.otpauth")}
            <code className="block break-all border p-2 bg-gray-100">
              {otpauth}
            </code>
          </label>
          <label className="block">
            {t("mfa.confirmCode")}
            <input
              name="mfa-confirm-code"
              className="border p-2 block"
              value={confirmCode}
              onChange={(e) => setConfirmCode(e.target.value)}
              required
            />
          </label>
          <button className="border p-2">{t("mfa.confirm")}</button>
        </form>
      )}
      {recoveryCodes.length > 0 && (
        <div className="space-y-1">
          <h3 className="font-bold">{t("mfa.recoveryCodes")}</h3>
          <p className="text-sm">{t("mfa.recoveryHint")}</p>
          <ul>
            {recoveryCodes.map((code) => (
              <li key={code}>
                <code>{code}</code>
              </li>
            ))}
          </ul>
        </div>
      )}
      {status?.confirmed && (
        <p className="text-sm">{t("mfa.loginHint")}</p>
      )}
    </section>
  );
}

export default function Team() {
  const { t } = useTranslation("app");
  const { locale, direction } = useLocale();
  const [members, setMembers] = useState<Member[]>([]);
  const [error, setError] = useState("");
  const [loading, setLoading] = useState(true);
  const [openId, setOpenId] = useState<number | null>(null);
  const [savedId, setSavedId] = useState<number | null>(null);
  const [draft, setDraft] = useState<Record<string, boolean>>({});
  const load = async () => {
    setLoading(true);
    try {
      setMembers(await apiClient.get(`${SURVEY_API}/members/`));
      setError("");
    } catch (e) {
      setError(t("common.error"));
    } finally {
      setLoading(false);
    }
  };
  useEffect(() => {
    load();
  }, []);
  const toggle = (member: Member) => {
    if (openId === member.id) {
      setOpenId(null);
      return;
    }
    setOpenId(member.id);
    setSavedId(null);
    const effective = member.effective_permissions ?? [];
    setDraft(
      Object.fromEntries(
        PERMISSION_KEYS.map((key) => [key, effective.includes(key)]),
      ),
    );
  };
  const savePermissions = async (member: Member) => {
    try {
      const permissions = Object.fromEntries(
        PERMISSION_KEYS.map((key) => [key, Boolean(draft[key])]),
      );
      await apiClient.post(
        `${SURVEY_API}/members/${member.id}/permissions/`,
        { permissions },
      );
      setOpenId(null);
      setSavedId(member.id);
      load();
    } catch (e) {
      setError(t("common.error"));
    }
  };
  return (
    <main dir={direction} lang={locale} className="min-h-screen bg-blue-50 p-8">
      <Head>
        <title>
          {t("surveys.members")} | {t("brand")}
        </title>
      </Head>
      <div className="max-w-4xl mx-auto space-y-4">
        <Link href="/surveys">{t("nav.surveys")}</Link>
        <h1 className="text-3xl font-bold">{t("surveys.members")}</h1>
        {error && <p role="alert">{t("common.error")}</p>}
        <MfaCard />
        <InviteCard />
        <form
          className="bg-white p-6 rounded space-y-3"
          onSubmit={async (e) => {
            e.preventDefault();
            const form = new FormData(e.currentTarget);
            try {
              await apiClient.post(`${SURVEY_API}/members/`, {
                username: form.get("username"),
                role: form.get("role"),
              });
              load();
            } catch (e) {
              setError(t("common.error"));
            }
          }}
        >
          <label className="block">
            {t("team.username")}
            <input name="username" className="border p-2 block" required />
          </label>
          <label className="block">
            {t("team.role")}
            <select name="role" className="border p-2 block">
              <option value="viewer">{t("roles.viewer")}</option>
              <option value="editor">{t("roles.editor")}</option>
              <option value="admin">{t("team.admin")}</option>
            </select>
          </label>
          <button className="border p-2">{t("team.add")}</button>
        </form>
        {loading && <p role="status">{t("common.loading")}</p>}
        {!loading && !members.length && !error && <p>{t("team.empty")}</p>}
        {members.map((m) => (
          <article key={m.id} className="bg-white p-4 rounded space-y-2">
            <div className="flex justify-between">
              <p>
                {m.user__username} ·{" "}
                {t(`roles.${m.role}`, { defaultValue: m.role })}
              </p>
              <div className="flex gap-3">
                <button
                  type="button"
                  aria-expanded={openId === m.id}
                  onClick={() => toggle(m)}
                >
                  {t("team.permissions.title")}
                </button>
                <button
                  className="text-red-700"
                  onClick={async () => {
                    if (!confirm(t("team.removeConfirm"))) return;
                    try {
                      await apiClient.delete(`${SURVEY_API}/members/${m.id}/`);
                      load();
                    } catch (e) {
                      setError(t("common.error"));
                    }
                  }}
                >
                  {t("team.remove")}
                </button>
              </div>
            </div>
            {savedId === m.id && (
              <p role="status">{t("team.permissions.saved")}</p>
            )}
            {openId === m.id && (
              <form
                className="border-t pt-2 space-y-2"
                onSubmit={(e) => {
                  e.preventDefault();
                  void savePermissions(m);
                }}
              >
                <fieldset className="grid grid-cols-2 gap-1">
                  <legend>{t("team.permissions.title")}</legend>
                  {PERMISSION_KEYS.map((key) => (
                    <label key={key} className="flex gap-2">
                      <input
                        type="checkbox"
                        checked={Boolean(draft[key])}
                        onChange={(e) =>
                          setDraft((prev) => ({
                            ...prev,
                            [key]: e.target.checked,
                          }))
                        }
                      />
                      {t(`team.permissions.key.${key}`)}
                    </label>
                  ))}
                </fieldset>
                <p className="text-sm">{t("team.permissions.hint")}</p>
                <button className="border p-2">
                  {t("team.permissions.save")}
                </button>
              </form>
            )}
          </article>
        ))}
      </div>
    </main>
  );
}
