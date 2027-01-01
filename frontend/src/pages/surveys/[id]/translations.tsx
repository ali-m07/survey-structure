import { useEffect, useState } from "react";
import { useTranslation } from "react-i18next";
import { useRouter } from "next/router";
import Link from "next/link";
import { languages, useLocale, Locale } from "../../../i18n/LocaleProvider";
import { apiClient, SURVEY_API } from "../../../services/api";
import type { Survey } from "../../../types/survey";

type Row = { key: string; kind: string; original: string; value: string };
type Sheet = { title: string; version: string; rows: Row[] };
type Count = { done: number; total: number };

function countSheet(data: Sheet): Count {
  const rows = data.rows.filter(row => row.kind !== "secondary_text");
  return { done: rows.filter(row => row.value.trim()).length, total: rows.length };
}

function requiredFrom(survey: Survey | undefined): Locale[] {
  const value = survey?.settings?.required_languages;
  if (!Array.isArray(value)) return [];
  return languages.map(lang => lang.code).filter(code => value.includes(code));
}

export default function Translations() {
  const { query } = useRouter();
  return typeof query.id === "string" ? <Workspace key={query.id} id={query.id} /> : null;
}

function Workspace({ id }: { id: string }) {
  const { t } = useTranslation("translations");
  const { direction, locale } = useLocale();
  const [target, setTarget] = useState<Locale>(locale === "en" ? "fa" : "en");
  const [sheet, setSheet] = useState<Sheet>();
  const [values, setValues] = useState<Record<string, string>>({});
  const [survey, setSurvey] = useState<Survey>();
  const [required, setRequired] = useState<Locale[]>([]);
  const [counts, setCounts] = useState<Partial<Record<Locale, Count>>>({});
  const [missing, setMissing] = useState(false);
  const [busy, setBusy] = useState(false);
  const [error, setError] = useState("");
  const [saved, setSaved] = useState(false);
  const surveyEndpoint = SURVEY_API + "/surveys/" + id + "/";
  const endpoint = surveyEndpoint + "translations/" + target + "/";
  const dirty = sheet?.rows.some(row => values[row.key] !== row.value);
  const rows = sheet?.rows.filter(row => row.kind !== "secondary_text") || [];
  const completed = rows.filter(row => values[row.key]?.trim()).length;
  const missingRows = rows.filter(row => !(values[row.key] ?? "").trim());
  const targetRequired = required.includes(target);
  const text = (fa: string, en: string, fr: string) => ({ fa, en, fr })[locale];
  const source = survey?.settings?.language || "fa";
  const [filterKeys, setFilterKeys] = useState<Set<string>>();
  const [questionOnly, setQuestionOnly] = useState(false);
  const shownRows = (sheet?.rows || []).filter(row =>
    (!missing || filterKeys?.has(row.key)) &&
    (!questionOnly || row.kind === "question_text" || row.kind === "option")
  );

  function load(data: Sheet) {
    setSheet(data);
    setMissing(false);
    setFilterKeys(undefined);
    setValues(Object.fromEntries(data.rows.map(row => [row.key, row.value])));
  }

  useEffect(() => {
    let active = true;
    apiClient.get<Survey>(surveyEndpoint)
      .then(data => {
        if (!active) return;
        setSurvey(data);
        setRequired(requiredFrom(data));
        const base = data.settings?.language || "fa";
        setTarget(current => current === base ? base === "en" ? "fa" : "en" : current);
      })
      .catch(() => { if (active) setRequired([]); });
    return () => { active = false; };
  }, [surveyEndpoint]);

  useEffect(() => {
    let active = true;
    setSheet(undefined);
    setSaved(false);
    setError("");
    apiClient.get<Sheet>(endpoint)
      .then(data => { if (active) load(data); })
      .catch(() => { if (active) setError("loadError"); });
    return () => { active = false; };
  }, [endpoint]);

  useEffect(() => {
    let active = true;
    Promise.all(languages.filter(lang => lang.code !== target).map(lang =>
      apiClient.get<Sheet>(surveyEndpoint + "translations/" + lang.code + "/")
        .then(data => [lang.code, countSheet(data)] as const)
        .catch(() => null)
    )).then(entries => {
      if (!active) return;
      setCounts(current => {
        const next = { ...current };
        for (const entry of entries) if (entry) next[entry[0]] = entry[1];
        return next;
      });
    });
    return () => { active = false; };
  }, [surveyEndpoint, target]);

  useEffect(() => {
    if (!dirty) return;
    const warn = (event: BeforeUnloadEvent) => {
      event.preventDefault();
      event.returnValue = "";
    };
    window.addEventListener("beforeunload", warn);
    return () => window.removeEventListener("beforeunload", warn);
  }, [dirty]);

  const discard = () => !dirty || window.confirm(t("discard"));
  async function perform(task: () => Promise<void>) {
    setBusy(true);
    setSaved(false);
    setError("");
    try { await task(); }
    catch { setError("error"); }
    finally { setBusy(false); }
  }

  async function review(file: File) {
    const form = new FormData();
    form.set("file", file);
    const imported = await apiClient.post<Sheet>(endpoint, form);
    if (sheet?.version !== imported.version) throw Error("version");
    setValues(Object.fromEntries(imported.rows.map(row => [row.key, row.value])));
    setMissing(false);
  }

  async function save() {
    load(await apiClient.post<Sheet>(endpoint, {version:sheet?.version, values}));
    setSaved(true);
  }

  function toggleRequired(code: Locale, checked: boolean) {
    if (!survey) return;
    const next = languages
      .map(lang => lang.code)
      .filter(item => (item === code ? checked : required.includes(item)));
    void perform(async () => {
      const updated = await apiClient.patch<Survey>(surveyEndpoint, {
        settings: { ...survey.settings, required_languages: next },
      });
      setSurvey(updated);
      setRequired(requiredFrom(updated));
    });
  }

  const countFor = (code: Locale): string => {
    if (code === target && sheet) return `${completed}/${rows.length}`;
    const count = counts[code];
    return count ? `${count.done}/${count.total}` : "…";
  };

  return <main dir={direction} className="min-h-screen bg-[#f7f5f2] text-[#34223a] p-4 md:p-8">
    <div className="max-w-5xl mx-auto">
      <Link href={"/surveys/"+id+"/edit"} onClick={event => { if (!discard()) event.preventDefault(); }}
        className="underline">{t("back")}</Link>
      <h1 className="text-2xl font-bold my-4">{t("title")} · <bdi>{sheet?.title}</bdi></h1>
      <fieldset disabled={busy} className="min-w-0">
        <div className="sticky top-0 z-10 flex flex-wrap items-center gap-3 rounded-2xl border border-[#e3dce5] bg-white p-4">
          <span className="text-sm">{languages.find(lang => lang.code === source)?.label} <span aria-hidden="true">·</span></span>
          <label>{t("target")} <select value={target} className="border rounded-xl bg-white py-2 px-4"
            onChange={event => {
              if (discard()) {
                setMissing(false);
                setSheet(undefined);
                setTarget(event.target.value as Locale);
              }
            }}>
            {languages.map(lang => <option key={lang.code} value={lang.code}>{lang.label}</option>)}
          </select></label>
          <span dir="ltr">{completed} / {rows.length}</span>
          <progress className="h-2 w-24 accent-[#663877]" aria-label={t("completeness")}
            value={completed} max={Math.max(1, rows.length)} />
          <button type="button" disabled={!dirty} className="ms-auto px-5 py-2 rounded-xl bg-[#623371] text-white hover:bg-[#44204e] disabled:opacity-50"
            onClick={()=>void perform(save)}>{t("save")}</button>
          <span role="status">{busy ? t("loading") : dirty ? t("pending") : saved ? t("saved") : ""}</span>
          {error && <p role="alert" className="w-full text-red-800">{t(error)}</p>}
        </div>
        <details className="my-3 rounded-xl border bg-white p-4">
          <summary className="cursor-pointer font-semibold">
            {text("تنظیمات انتشار و فایل اکسل", "Publishing and Excel", "Publication et Excel")}
          </summary>
        <div className="flex flex-wrap gap-4 items-center py-3 text-sm">
          <span className="font-semibold">{t("completeness")}:</span>
          {languages.map(lang => <span key={lang.code}>
            {lang.label} <span dir="ltr">{countFor(lang.code)}</span>
          </span>)}
        </div>
        <fieldset className="mb-3 rounded-xl border bg-white p-4 text-sm">
          <legend className="px-2 font-semibold">{t("requiredLanguages")}</legend>
          <div className="flex flex-wrap gap-4">
            {languages.map(lang => <label key={lang.code} className="inline-flex items-center gap-2">
              <input type="checkbox" checked={required.includes(lang.code)} disabled={!survey}
                onChange={event => toggleRequired(lang.code, event.target.checked)}/>
              {lang.label}
            </label>)}
          </div>
          <p className="mt-2 text-[#775782]">{t("requiredHint")}</p>
        </fieldset>
        {sheet && <>
          <div className="flex flex-wrap gap-3 my-4 items-center">
            <button type="button" className="border rounded-xl bg-white px-4 py-2 hover:bg-purple-50"
              onClick={()=>void perform(()=>apiClient.download(endpoint+"?xlsx=1", "translations-"+id+"-"+target+".xlsx"))}>
              {t("download")}
            </button>
            <label className="relative cursor-pointer border rounded-xl bg-white px-4 py-2 hover:bg-purple-50 focus-within:ring">
              {t("upload")}
              <input type="file" accept=".xlsx" className="sr-only" onChange={event=>{
                const file = event.target.files?.[0];
                event.target.value = "";
                if (file && discard()) void perform(()=>review(file));
              }}/>
            </label>

          </div>
          <p className="mb-4 text-sm leading-7">{t("guide")} {t("fallback")}</p>
          <div className="mb-4 rounded-xl border bg-white p-4 text-sm leading-7" aria-live="polite">
            <strong>{t("publishCheck")}:</strong>{" "}
            {required.length === 0
              ? t("publishNoRequired")
              : targetRequired
                ? missingRows.length === 0
                  ? t("publishReady", { locale: target })
                  : t("publishMissing", { missing: missingRows.length, locale: target })
                : t("publishOptional", { locale: target })}
            {targetRequired && missingRows.length > 0 && <ul className="mt-2 list-disc ps-6">
              {missingRows.slice(0, 10).map(row => <li key={row.key}>
                {t(row.kind === "title" ? "titleField" : row.kind)}: <bdi>{row.original}</bdi>
              </li>)}
              {missingRows.length > 10 && <li>{t("publishMore", { more: missingRows.length - 10 })}</li>}
            </ul>}
          </div>
        </>}
        </details>
        {sheet && <>
          <div className="my-4 flex flex-wrap items-center gap-4">
            <label className="inline-flex items-center gap-2">
              <input type="checkbox" checked={missing} onChange={event => {
                setMissing(event.target.checked);
                setFilterKeys(new Set(sheet.rows.filter(row => !values[row.key]?.trim()).map(row => row.key)));
              }} /> {t("missing")} ({missingRows.length.toLocaleString(locale)})
            </label>
            <label className="inline-flex items-center gap-2">
              <input type="checkbox" checked={questionOnly} onChange={event => setQuestionOnly(event.target.checked)} />
              {text("فقط سؤال‌ها و گزینه‌ها", "Questions and choices only", "Questions et choix uniquement")}
            </label>
          </div>
          <p className="mb-3 text-sm">{t("fallback")}</p>
          {!shownRows.length && <p className="rounded-xl bg-white p-4" role="status">
            {text("موردی برای این فیلتر باقی نمانده است.", "No matching fields.", "Aucun champ correspondant.")}
          </p>}
          <div className="divide-y rounded-xl border bg-white">
            {shownRows.map(row => <label key={row.key}
              className="grid gap-3 md:grid-cols-2 items-center p-4 focus-within:bg-purple-50">
              <span className="min-w-0">
                <small className="block text-[#775782]">{t(row.kind === "title" ? "titleField" : row.kind)}</small>
                <bdi className="whitespace-pre-wrap break-words">{row.original}</bdi>
              </span>
              <textarea lang={target} rows={row.kind === "option" ? 1 : 2}
                placeholder={languages.find(lang => lang.code === target)?.label}
                dir={row.kind === "secondary_text" ? "auto" : target === "fa" ? "rtl" : "ltr"}
                className="min-w-0 w-full border p-3 rounded-lg focus:ring-2 focus:ring-purple-500"
                value={values[row.key] ?? ""} onChange={event=>{
                  setSaved(false);
                  setValues({...values, [row.key]:event.target.value});
                }}/>
            </label>)}
          </div>
        </>}
      </fieldset>
    </div>
  </main>;
}
