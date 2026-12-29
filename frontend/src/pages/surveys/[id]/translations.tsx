import { useEffect, useState } from "react";
import { useTranslation } from "react-i18next";
import { useRouter } from "next/router";
import Link from "next/link";
import { languages, useLocale, Locale } from "../../../i18n/LocaleProvider";
import { apiClient, SURVEY_API } from "../../../services/api";

type Row = { key: string; kind: string; original: string; value: string };
type Sheet = { title: string; version: string; rows: Row[] };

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
  const [missing, setMissing] = useState(false);
  const [busy, setBusy] = useState(false);
  const [error, setError] = useState("");
  const [saved, setSaved] = useState(false);
  const endpoint = SURVEY_API + "/surveys/" + id + "/translations/" + target + "/";
  const dirty = sheet?.rows.some(row => values[row.key] !== row.value);
  const rows = sheet?.rows.filter(row => row.kind !== "secondary_text") || [];
  const completed = rows.filter(row => values[row.key]?.trim()).length;

  function load(data: Sheet) {
    setSheet(data);
    setValues(Object.fromEntries(data.rows.map(row => [row.key, row.value])));
  }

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

  return <main dir={direction} className="min-h-screen bg-[#faf7f1] text-[#432839] p-4 md:p-8">
    <div className="max-w-5xl mx-auto">
      <Link href={"/surveys/"+id+"/edit"} onClick={event => { if (!discard()) event.preventDefault(); }}
        className="underline">{t("back")}</Link>
      <h1 className="text-2xl font-bold my-4">{t("title")} · <bdi>{sheet?.title}</bdi></h1>
      <fieldset disabled={busy} className="min-w-0">
        <div className="sticky top-0 z-10 bg-[#faf7f1] flex flex-wrap items-center gap-3 py-3 border-b">
          <label>{t("target")} <select value={target} className="border rounded-xl bg-white py-2 px-4"
            onChange={event => { if (discard()) setTarget(event.target.value as Locale); }}>
            {languages.map(lang => <option key={lang.code} value={lang.code}>{lang.label}</option>)}
          </select></label>
          <span dir="ltr">{completed} / {rows.length}</span>
          <button type="button" disabled={!dirty} className="ms-auto px-5 py-2 rounded-xl bg-[#623371] text-white hover:bg-[#44204e] disabled:opacity-50"
            onClick={()=>void perform(save)}>{t("save")}</button>
          <span role="status">{busy ? t("loading") : dirty ? t("pending") : saved ? t("saved") : ""}</span>
          {error && <p role="alert" className="w-full text-red-800">{t(error)}</p>}
        </div>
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
            <label className="ms-auto"><input type="checkbox" checked={missing} onChange={e=>setMissing(e.target.checked)}/> {t("missing")}</label>
          </div>
          <p className="mb-4 text-sm leading-7">{t("guide")} {t("fallback")}</p>
          <div className="divide-y rounded-xl border bg-white">
            {sheet.rows.map(row => missing && row.value ? null : <label key={row.key}
              className="grid gap-3 md:grid-cols-2 items-center p-4 focus-within:bg-purple-50">
              <span className="min-w-0">
                <small className="block text-[#775782]">{t(row.kind === "title" ? "titleField" : row.kind)}</small>
                <bdi className="whitespace-pre-wrap break-words">{row.original}</bdi>
              </span>
              <textarea rows={row.kind === "option" ? 1 : 2}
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
