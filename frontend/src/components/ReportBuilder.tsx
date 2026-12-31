import { useEffect, useState } from "react";
import { useTranslation } from "react-i18next";
import { apiClient } from "../services/api";

type Widget = { id: number; text: string; count: number; average?: number; nps?: number };
type Brand = { name: string; subtitle: string; accent: string };
type BrandSettings = Brand & { can_edit: boolean };
const defaultBrand: Brand = { name: "", subtitle: "", accent: "#5A427A" };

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
  const [brand, setBrand] = useState<Brand>(defaultBrand);
  const [canEditBrand, setCanEditBrand] = useState(false);
  const [brandState, setBrandState] = useState<"loading" | "ready" | "saving" | "saved" | "error">("loading");
  const selected = questions.filter(question => !hidden.includes(question.id));

  useEffect(() => {
    let active = true;
    apiClient.get<BrandSettings>(`${base}/report-brand/`).then(settings => {
      if (!active) return;
      const { can_edit, ...saved } = settings;
      setBrand(saved);
      setCanEditBrand(can_edit);
      setBrandState("ready");
    }).catch(() => { if (active) setBrandState("error"); });
    return () => { active = false; };
  }, [base]);

  async function saveBrand() {
    setBrandState("saving");
    try {
      const { name, subtitle, accent } = await apiClient.patch<BrandSettings>(`${base}/report-brand/`, brand);
      setBrand({ name, subtitle, accent });
      setBrandState("saved");
    } catch { setBrandState("error"); }
  }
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
    {canEditBrand && <fieldset className="grid gap-2 rounded border p-3 sm:grid-cols-2" disabled={brandState === "saving"}>
      <legend>{t("reportBrand.title")}</legend>
      <label className="grid gap-1">{t("reportBrand.name")}
        <input className="rounded border p-2" maxLength={80} value={brand.name}
          onChange={event => { setBrand({ ...brand, name: event.target.value }); setBrandState("ready"); }} />
      </label>
      <label className="grid gap-1">{t("reportBrand.subtitle")}
        <input className="rounded border p-2" maxLength={200} value={brand.subtitle}
          onChange={event => { setBrand({ ...brand, subtitle: event.target.value }); setBrandState("ready"); }} />
      </label>
      <label className="flex items-center gap-2">{t("reportBrand.accent")}
        <input type="color" value={brand.accent}
          onChange={event => { setBrand({ ...brand, accent: event.target.value }); setBrandState("ready"); }} />
      </label>
      <button type="button" className="rounded border p-2" onClick={() => void saveBrand()}>
        {t("reportBrand.save")}
      </button>
    </fieldset>}
    {brandState === "error" && <p role="alert">{t("reportBrand.error")}</p>}
    {brandState === "saved" && <p role="status">{t("reportBrand.saved")}</p>}
    {(brand.name || brand.subtitle) && <header className="rounded border border-s-4 p-3" style={{ borderInlineStartColor: brand.accent }}>
      {brand.name && <h3 className="font-semibold">{brand.name}</h3>}
      {brand.subtitle && <p>{brand.subtitle}</p>}
    </header>}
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
      {selected.map(question => <div className="rounded border border-t-2 p-3" style={{ borderTopColor: brand.accent }} key={question.id}>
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
