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
