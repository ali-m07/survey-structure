import { useState } from "react";
import { useTranslation } from "react-i18next";
import { apiClient, SURVEY_API } from "../services/api";
import type { Survey } from "../types/survey";

export default function SurveyEmbed({ survey, url, onSaved }: {
  survey: Survey;
  url: string;
  onSaved: () => void;
}) {
  const { t } = useTranslation("survey");
  const [draft, setDraft] = useState<string | null>(null);
  const [saving, setSaving] = useState(false);
  const [message, setMessage] = useState("");
  const origins = survey.settings.embed_origins;
  const saved = Array.isArray(origins) ? origins.join("\n") : "";
  const snippet = `<iframe src="${url}?embed=1" title="${t("inviteEmbedTitle")}" loading="lazy" style="width:100%;min-height:640px;border:0"></iframe>`;

  async function save() {
    setSaving(true);
    setMessage("");
    try {
      const origins = Array.from(new Set((draft ?? saved).split(/\s+/).filter(Boolean)));
      await apiClient.patch(`${SURVEY_API}/surveys/${survey.id}/embed/`, { origins });
      onSaved();
      setMessage(t("embedOriginsSaved"));
    } catch {
      setMessage(t("embedOriginsError"));
    } finally {
      setSaving(false);
    }
  }

  return <details className="space-y-3">
    <summary className="cursor-pointer">{t("inviteEmbed")}</summary>
    <label className="block">
      {t("embedOrigins")}
      <textarea dir="ltr" rows={3} placeholder="https://portal.example.org"
        className="block w-full rounded border p-2" value={draft ?? saved}
        onChange={event => setDraft(event.target.value)} />
    </label>
    <button type="button" className="rounded border p-2" disabled={saving || draft === null}
      onClick={() => void save()}>{t("embedOriginsSave")}</button>
    <label className="block">
      {t("inviteEmbedTitle")}
      <textarea readOnly dir="ltr" rows={3} className="block w-full rounded border p-2"
        value={snippet} onFocus={event => event.currentTarget.select()} />
    </label>
    <button type="button" className="rounded border p-2" onClick={async () => {
      try {
        await navigator.clipboard.writeText(snippet);
        setMessage(t("inviteEmbedCopied"));
      } catch { setMessage(t("inviteEmbedFailed")); }
    }}>{t("inviteEmbed")}</button>
    <p role="status">{message}</p>
  </details>;
}
