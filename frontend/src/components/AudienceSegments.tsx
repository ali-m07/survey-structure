import { useEffect, useState } from "react";
import { useTranslation } from "react-i18next";
import { apiClient, SURVEY_API } from "../services/api";

type Segment = { id: number; name: string };
type Preview = { new: number; existing: number };

export default function AudienceSegments({ surveyId, scope, onImport }: {
  surveyId: number; scope: string; onImport: () => void;
}) {
  const { t } = useTranslation("survey");
  const path = `${SURVEY_API}/surveys/${surveyId}/audience-segments/`;
  const [options, setOptions] = useState<Segment[]>([]);
  const [name, setName] = useState("");
  const [selected, setSelected] = useState("");
  const [preview, setPreview] = useState<Preview>();
  const [message, setMessage] = useState("");
  const [busy, setBusy] = useState(false);
  useEffect(() => {
    let current = true;
    apiClient.get<Segment[]>(path).then(rows => {
      if (current) setOptions(rows);
    }).catch(() => {
      if (current) setMessage(t("audienceError"));
    });
    return () => { current = false; };
  }, [path, t]);

  async function run(action: "save" | "preview" | "apply" | "delete") {
    setBusy(true);
    setMessage("");
    try {
      if (action === "save") {
        const segment = await apiClient.post<Segment>(path + scope, { action, name });
        setOptions(current => [...current, segment]);
        setSelected(String(segment.id));
        setPreview(undefined);
        setName("");
      } else {
        const result = await apiClient.post<Preview>(path + scope, { action, id: Number(selected) });
        if (action === "delete") {
          setOptions(current => current.filter(row => String(row.id) !== selected));
          setSelected("");
          setPreview(undefined);
        } else if (action === "preview") {
          setPreview(result);
        } else {
          setPreview(undefined);
          onImport();
          setMessage(t("audienceImported", { count: result.new }));
        }
      }
    } catch { setMessage(t("audienceError")); }
    finally { setBusy(false); }
  }

  return <details className="space-y-2">
    <summary className="cursor-pointer">{t("audienceSegments")}</summary>
    <div className="flex flex-wrap gap-2">
      <input className="rounded border p-2" aria-label={t("audienceName")} placeholder={t("audienceName")}
        maxLength={100} value={name} onChange={event => setName(event.target.value)} />
      <button type="button" disabled={busy || !name.trim()} onClick={() => void run("save")}>{t("audienceSave")}</button>
    </div>
    <div className="flex flex-wrap gap-2">
      <select className="rounded border p-2" aria-label={t("audienceSegments")} value={selected}
        disabled={busy} onChange={event => { setSelected(event.target.value); setPreview(undefined); }}>
        <option value="">{t("audienceSelect")}</option>
        {options.map(row => <option key={row.id} value={row.id}>{row.name}</option>)}
      </select>
      <button type="button" disabled={busy || !selected} onClick={() => void run("preview")}>{t("audiencePreview")}</button>
      <button type="button" disabled={busy || !selected} onClick={() => {
        if (window.confirm(t("audienceConfirmDelete"))) void run("delete");
      }}>{t("audienceDelete")}</button>
    </div>
    {preview && <div className="flex flex-wrap gap-2">
      <p>{t("audienceCounts", preview)}</p>
      <button type="button" disabled={busy || !preview.new} onClick={() => void run("apply")}>{t("audienceApply")}</button>
    </div>}
    <p role="status">{message}</p>
  </details>;
}
