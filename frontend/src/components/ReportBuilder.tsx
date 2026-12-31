import { useState } from "react";
import { useTranslation } from "react-i18next";
import { apiClient } from "../services/api";

type Widget = { id: number; text: string; count: number; average?: number; nps?: number };

export default function ReportBuilder({ base, filters, questions, total }: {
  base: string;
  filters: string;
  questions: Widget[];
  total: number;
}) {
  const { t } = useTranslation("survey");
  const [hidden, setHidden] = useState<number[]>([]);
  const [busy, setBusy] = useState(false);
  const [failed, setFailed] = useState(false);
  const selected = questions.filter(question => !hidden.includes(question.id));
  async function download() {
    setFailed(false);
    setBusy(true);
    try {
      const params = new URLSearchParams(filters);
      params.set("format", "summary");
      params.set("widgets", selected.map(question => question.id).join(","));
      await apiClient.download(`${base}/export/?${params}`, "report-summary.json");
    } catch { setFailed(true); }
    finally { setBusy(false); }
  }

  return <details className="space-y-3 rounded border p-3">
    <summary className="cursor-pointer">{t("reportBuilder.title")}</summary>
    <fieldset className="max-h-48 space-y-1 overflow-auto">
      <legend>{t("reportBuilder.select")}</legend>
      {questions.map(question => <label key={question.id} className="block">
        <input type="checkbox" checked={!hidden.includes(question.id)} onChange={event => {
          const show = event.currentTarget.checked;
          setHidden(current => show ? current.filter(id => id !== question.id) : [...current, question.id]);
        }}/> {question.text}
      </label>)}
    </fieldset>
    <p>{t("reportBuilder.total", { count: total })}</p>
    <dl className="grid gap-2 sm:grid-cols-2">
      {selected.map(question => <div className="rounded border p-3" key={question.id}>
        <dt>{question.text}</dt>
        <dd>{t("reportBuilder.total", { count: question.count })}</dd>
        {question.average != null && <dd>{t("reportBuilder.average", { value: question.average.toFixed(2) })}</dd>}
        {question.nps != null && <dd>NPS {question.nps.toFixed(2)}</dd>}
      </div>)}
    </dl>
    <button type="button" disabled={busy} className="rounded border p-2" onClick={() => void download()}>
      {t("reportBuilder.download")}
    </button>
    {failed && <p role="alert">{t("reportBuilder.failed")}</p>}
  </details>;
}
