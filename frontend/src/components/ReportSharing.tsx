import { useState } from "react";
import { useTranslation } from "react-i18next";
import { apiClient } from "../services/api";

type Link = { id: number; release_at: string; expires_at: string; revoked_at: string | null };

export default function ReportSharing({ base }: { base: string }) {
  const { t, i18n } = useTranslation("survey");
  const [links, setLinks] = useState<Link[]>([]);
  const [url, setUrl] = useState("");
  const [busy, setBusy] = useState(false);
  const [failed, setFailed] = useState(false);
  const endpoint = `${base}/report-shares/`;
  const refresh = async () => setLinks(await apiClient.get<Link[]>(endpoint));
  async function run(action: () => Promise<void>) {
    setBusy(true);
    setFailed(false);
    try { await action(); } catch { setFailed(true); }
    finally { setBusy(false); }
  }
  return <details className="space-y-3 rounded border p-3" onToggle={event => {
    if (event.currentTarget.open) void run(refresh);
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
        const locale = i18n.language.split("-")[0];
        setUrl(`${window.location.origin}/${locale}/shared-report#${row.token}`);
        await refresh();
      });
    }}>
      <label>{t("reportShare.release")}<input className="block border p-1" name="release" type="datetime-local" /></label>
      <label>{t("reportShare.expiry")}<input className="block border p-1" name="expiry" type="datetime-local" required /></label>
      <button type="submit" disabled={busy} className="rounded border p-2">{t("reportShare.create")}</button>
    </form>
    {url && <label>{t("reportShare.copy")}<input className="block w-full border p-2" dir="ltr" readOnly value={url}
      onFocus={event => event.currentTarget.select()} /></label>}
    {links.length > 0 && <ul className="space-y-2">
      {links.map(link => <li key={link.id} className="flex flex-wrap items-center gap-2">
        <span>{new Date(link.release_at).toLocaleString(i18n.language)} → {new Date(link.expires_at).toLocaleString(i18n.language)}</span>
        {link.revoked_at ? <span>{t("reportShare.revoked")}</span> :
          <button type="button" className="rounded border p-1" disabled={busy} onClick={() => void run(async () => {
            await apiClient.delete(`${endpoint}${link.id}/`);
            setUrl("");
            await refresh();
          })}>{t("reportShare.revoke")}</button>}
      </li>)}
    </ul>}
    {failed && <p role="alert">{t("reportShare.failed")}</p>}
  </details>;
}
