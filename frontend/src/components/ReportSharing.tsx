import { useState } from "react";
import { useTranslation } from "react-i18next";
import { apiClient } from "../services/api";

type Link = { id: number; release_at: string; expires_at: string; revoked_at: string | null };
type Page = { results: Link[]; next_before: number | null; as_of: string };
const states = ["all", "active", "scheduled", "expired", "revoked"] as const;
type State = (typeof states)[number];
const labels = {
  fa: { filter: "وضعیت لینک", all: "همه", active: "فعال", scheduled: "زمان‌بندی‌شده", expired: "منقضی", revoked: "لغوشده", more: "لینک‌های قدیمی‌تر", empty: "لینکی با این وضعیت وجود ندارد." },
  en: { filter: "Link status", all: "All", active: "Active", scheduled: "Scheduled", expired: "Expired", revoked: "Revoked", more: "Load older links", empty: "No links with this status." },
  fr: { filter: "État du lien", all: "Tous", active: "Actif", scheduled: "Programmé", expired: "Expiré", revoked: "Révoqué", more: "Liens plus anciens", empty: "Aucun lien dans cet état." },
};

function status(link: Link, asOf: string): State {
  if (link.revoked_at) return "revoked";
  if (Date.parse(link.expires_at) <= Date.parse(asOf)) return "expired";
  return Date.parse(link.release_at) > Date.parse(asOf) ? "scheduled" : "active";
}

export default function ReportSharing({ base }: { base: string }) {
  // Reset token and pagination immediately when navigating to a different survey.
  return <Links key={base} endpoint={`${base}/report-shares/`} />;
}

function Links({ endpoint }: { endpoint: string }) {
  const { t, i18n } = useTranslation("survey");
  const language = i18n.language.split("-")[0];
  const copy = labels[language === "fa" || language === "fr" ? language : "en"];
  const [page, setPage] = useState<Page>();
  const [filter, setFilter] = useState<State>("all");
  const [issued, setIssued] = useState<{ id: number; url: string }>();
  const [busy, setBusy] = useState(false);
  const [failed, setFailed] = useState(false);

  async function load(state: State, before?: number) {
    const cursor = before ? `&before=${before}` : "";
    const next = await apiClient.get<Page>(`${endpoint}?state=${state}&limit=20${cursor}`);
    setPage({ ...next, results: before && page ? [...page.results, ...next.results] : next.results });
    setFilter(state);
  }

  async function run(action: () => Promise<void>) {
    if (busy) return;
    setBusy(true);
    setFailed(false);
    try { await action(); } catch { setFailed(true); }
    finally { setBusy(false); }
  }

  async function revoke(id: number) {
    await apiClient.delete(`${endpoint}${id}/`);
    if (issued?.id === id) setIssued(undefined);
    if (page) {
      const results = filter === "all"
        ? page.results.map(link => link.id === id ? { ...link, revoked_at: new Date().toISOString() } : link)
        : page.results.filter(link => link.id !== id);
      setPage({ ...page, results });
      if (!results.length && page.next_before) await load(filter);
    }
  }

  return <details className="space-y-3 rounded border p-3" onToggle={event => {
    if (event.currentTarget.open) void run(() => load(filter));
  }}>
    <summary className="cursor-pointer">{t("reportShare.title")}</summary>
    <p>{t("reportShare.scope")}</p>
    <form className="flex flex-wrap items-end gap-3" onSubmit={event => {
      event.preventDefault();
      const data = new FormData(event.currentTarget);
      const release = String(data.get("release") || "");
      void run(async () => {
        const row = await apiClient.post<{ id: number; token: string }>(endpoint, {
          ...(release && { release_at: new Date(release).toISOString() }),
          expires_at: new Date(String(data.get("expiry"))).toISOString(),
        });
        setIssued({ id: row.id, url: `${window.location.origin}/${language}/shared-report#${row.token}` });
        await load("all");
      });
    }}>
      <label>{t("reportShare.release")}<input className="block border p-1" name="release" type="datetime-local" /></label>
      <label>{t("reportShare.expiry")}<input className="block border p-1" name="expiry" type="datetime-local" required /></label>
      <button type="submit" disabled={busy} className="rounded border p-2">{t("reportShare.create")}</button>
    </form>
    {issued && <label>{t("reportShare.copy")}<input className="block w-full border p-2" dir="ltr" readOnly value={issued.url}
      onFocus={event => event.currentTarget.select()} /></label>}
    <label className="flex items-center gap-2">{copy.filter}
      <select className="rounded border p-2" disabled={busy} value={filter} onChange={event => {
        const state = event.target.value as State;
        void run(() => load(state));
      }}>
        {states.map(state => <option key={state} value={state}>{copy[state]}</option>)}
      </select>
    </label>
    {page && <ul className="divide-y" aria-busy={busy}>
      {page.results.map(link => {
        const state = status(link, page.as_of);
        return <li key={link.id} className="flex flex-wrap items-center gap-2 py-2">
          <bdi>#{link.id}</bdi>
          <span className="rounded bg-slate-100 px-2 py-1 text-sm text-slate-800">{copy[state]}</span>
          <span>{new Date(link.release_at).toLocaleString(i18n.language)} → {new Date(link.expires_at).toLocaleString(i18n.language)}</span>
          {(state === "active" || state === "scheduled") &&
            <button type="button" className="rounded border p-2" disabled={busy}
              aria-label={`${t("reportShare.revoke")} #${link.id}`}
              onClick={() => void run(() => revoke(link.id))}>{t("reportShare.revoke")}</button>}
        </li>;
      })}
    </ul>}
    {page && !page.results.length && !busy && <p role="status">{copy.empty}</p>}
    {page?.next_before && <button type="button" disabled={busy} className="rounded border px-3 py-2"
      onClick={() => void run(() => load(filter, page.next_before ?? undefined))}>{copy.more}</button>}
    {busy && <p role="status">{t("reportShare.loading")}</p>}
    {failed && <p role="alert">{t("reportShare.failed")}</p>}
  </details>;
}
