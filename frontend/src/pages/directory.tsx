import Link from "next/link";
import { useEffect, useState } from "react";
import { useTranslation } from "react-i18next";
import { useLocale } from "../i18n/LocaleProvider";
import { apiClient, SURVEY_API } from "../services/api";

const endpoint = SURVEY_API + "/organization/directory/";
type Person = Record<string, string>;
type Columns = { columns: string[]; fields: string[] };
type Review = { rows: number; changed: number; errors: { row: number; external_id?: string; error: string }[]; sample: Person[] };
type Directory = { total: number; results: Person[] };

export default function DirectoryPage() {
  const { t } = useTranslation("app");
  const { direction } = useLocale();
  const [file, setFile] = useState<File>();
  const [columns, setColumns] = useState<Columns>();
  const [mapping, setMapping] = useState<Record<string, number>>({});
  const [review, setReview] = useState<Review>();
  const [directory, setDirectory] = useState<Directory>();
  const [page, setPage] = useState(1);
  const [busy, setBusy] = useState(false);
  const [error, setError] = useState("");

  async function load(number: number) {
    try {
      setDirectory(await apiClient.get<Directory>(endpoint + "?page=" + number));
      setPage(number);
    } catch (failure) { setError(String(failure)); }
  }

  useEffect(() => { void load(1); }, []);

  async function upload(action: "inspect" | "preview" | "apply", chosen = file) {
    if (!chosen) return;
    setBusy(true);
    setError("");
    const data = new FormData();
    data.append("file", chosen);
    data.append("action", action);
    data.append("mapping", JSON.stringify(mapping));
    try {
      if (action === "inspect") {
        const result = await apiClient.post<Columns>(endpoint, data);
        setColumns(result);
        setMapping(Object.fromEntries(result.fields.flatMap(field => {
          const index = result.columns.indexOf(field);
          return index >= 0 ? [[field, index]] : [];
        })));
      } else {
        setReview(await apiClient.post<Review>(endpoint, data));
        if (action === "apply") await load(1);
      }
    } catch (failure) { setError(String(failure)); }
    finally { setBusy(false); }
  }

  return <main className="mx-auto max-w-5xl p-6 space-y-5" dir={direction}>
    <Link href="/workspace" className="underline">{t("workspace.dashboard")}</Link>
    <h1 className="text-2xl font-bold">{t("directory.title")}</h1>
    <label className="block">{t("directory.file")} <input disabled={busy} type="file" accept=".csv,.xlsx"
      onChange={event => {
        const chosen = event.target.files?.[0];
        setFile(chosen); setColumns(undefined); setReview(undefined);
        if (chosen) void upload("inspect", chosen);
      }} /></label>
    {columns && <fieldset disabled={busy} className="space-y-3">
      <legend>{t("directory.mapping")}</legend>
      <div className="grid gap-2 sm:grid-cols-2">
        {columns.fields.map(field => <label key={field} className="flex justify-between gap-2">
          <span>{t("directory.fields." + field)}</span>
          <select className="rounded-lg border p-1" value={mapping[field] ?? ""} onChange={event => {
            const value = event.target.value;
            const updated = { ...mapping };
            if (value === "") delete updated[field]; else updated[field] = Number(value);
            setMapping(updated);
            setReview(undefined);
          }}>
            <option value="">—</option>
            {columns.columns.map((column, index) => <option key={index} value={index}>{column || index + 1}</option>)}
          </select>
        </label>)}
      </div>
      <button className="pn-button me-3" type="button" onClick={() => void upload("preview")}>{t("directory.preview")}</button>
      <button className="pn-button" type="button" disabled={!review || !!review.errors.length || !review.changed}
        onClick={() => void upload("apply")}>{t("directory.apply")}</button>
    </fieldset>}
    {error && <p role="alert">{error}</p>}
    {review && <section aria-live="polite">
      <p>{t("directory.result", { rows: review.rows, changed: review.changed })}</p>
      <ul>{review.errors.map((item, index) => <li key={index}>{item.row ?? item.external_id} · {item.error}</li>)}</ul>
      <ul>{review.sample.map(person => <li key={person.external_id}>{person.external_id} · {person.name} · {person.unit}</li>)}</ul>
    </section>}
    {directory && <section>
      <h2 className="text-lg font-bold">{t("directory.title")} ({directory.total})</h2>
      <ul className="divide-y">
        {directory.results.map(person => <li key={person.external_id} className="py-3">
          <details><summary>{person.name} · {person.external_id}</summary>
            <dl>{Object.entries(person).filter(([, value]) => value).map(([field, value]) =>
              <div key={field} className="flex gap-2"><dt>{t("directory.fields." + field)}</dt><dd>{value}</dd></div>)}</dl>
          </details>
        </li>)}
      </ul>
      <button className="pn-button me-3" disabled={page <= 1} onClick={() => void load(page - 1)}>{t("directory.previous")}</button>
      <button className="pn-button" disabled={page * 50 >= directory.total} onClick={() => void load(page + 1)}>{t("directory.next")}</button>
    </section>}
  </main>;
}
