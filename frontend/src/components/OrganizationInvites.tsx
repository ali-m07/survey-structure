import { useEffect, useState } from "react";
import { useTranslation } from "react-i18next";
import { apiClient, SURVEY_API } from "../services/api";
import css from "./InvitationPanel.module.css";

type Provider = "ad" | "entra";
type Status = {
  admin: boolean;
  providers: Record<Provider, { directory: boolean; mail: boolean }>;
  delivery: Record<string, number>;
  eligible: number;
};

export default function OrganizationInvites({surveyId, active, refresh, scope, revision}: {
  scope: string;
  revision: number;
  surveyId: number;
  active: boolean;
  refresh: () => void;
}) {
  const { t } = useTranslation("survey");
  const endpoint = SURVEY_API + "/surveys/" + surveyId + "/invitations/" + scope;
  const [provider, setProvider] = useState<Provider>("ad");
  const [status, setStatus] = useState<Status>();
  const [addresses, setAddresses] = useState<string[]>();
  const [query, setQuery] = useState("");
  const [html, setHtml] = useState("<p>" + t("mailGreeting") + "</p>");
  const [preview, setPreview] = useState("");
  const [busy, setBusy] = useState(false);
  const [error, setError] = useState(false);
  const [note, setNote] = useState("");
  const [reload, setReload] = useState(0);
  const [schedule, setSchedule] = useState({timezone:"UTC", start_hour:0, end_hour:24, weekdays_only:false, contact_cap:0});
  const matches = addresses?.filter(email => email.toLowerCase().includes(query.trim().toLowerCase()));
  const config = status?.providers[provider];
  useEffect(() => {
    let current = true;
    apiClient.get<Status>(endpoint).then(result => {
      if (current) setStatus(result);
    }).catch(() => { if (current) setError(true); });
    return () => { current = false; };
  }, [endpoint, reload, revision]);

  async function submit(action: "list" | "import" | "preview" | "send" | "retry") {
    if (busy || !status) return;
    if (action === "send" && !window.confirm(t("mailConfirm", {count: status.eligible}))) return;
    if (action === "retry" && !window.confirm(t("mailRetryConfirm"))) return;
    setBusy(true);
    setError(false);
    setNote("");
    try {
      const result = await apiClient.post<{addresses:string[]; html:string; created:number; queued:number}>(endpoint, {
        provider, action, html, defer_links: true, addresses:action === "import" ? matches : undefined,
        count:status.eligible, confirm:action === "send" || action === "retry", schedule,
      });
      if (action === "list") setAddresses(result.addresses);
      if (action === "preview") setPreview(result.html);
      if (action === "import" || action === "send" || action === "retry") {
        setNote(action === "import" ? t("directoryImported", {count:result.created}) : t("mailQueued", {count:result.queued}));
        setAddresses(undefined);
        setPreview("");
        setReload(n => n + 1);
        refresh();
      }
    } catch { setError(true); }
    finally { setBusy(false); }
  }

  return <details className={css.directory} onToggle={event => {
    if (event.currentTarget.open) setReload(n => n + 1);
  }}>
    <summary>{t("directoryTitle")}</summary>
    <fieldset disabled={busy} className={css.fields}>
      <label>{t("mailProvider")}
        <select value={provider} onChange={event => {
          setProvider(event.target.value as Provider);
          setAddresses(undefined);
          setPreview("");
          setNote("");
          setError(false);
        }}>
          <option value="ad">Active Directory · LDAPS + Exchange SMTP</option>
          <option value="entra">Microsoft 365 · Entra ID + Graph</option>
        </select>
      </label>
      {status?.admin && (config?.directory ?
        <button type="button" onClick={()=>submit("list")}>{t("directoryFetch")}</button> :
        <p>{t("directoryConfig")}</p>)}
      {matches && <>
        <input type="search" aria-label={t("inviteSearch")} placeholder={t("inviteSearch")} value={query} onChange={e=>setQuery(e.target.value)} />
        <textarea readOnly dir="ltr" rows={5} aria-label={t("directoryFetch")} value={matches.join("\n")} />
        <button type="button" disabled={!matches.length} onClick={()=>submit("import")}>{t("directoryImport",{count:matches.length})}</button>
      </>}
      <label>{t("mailBody")}
        <textarea dir="auto" rows={5} maxLength={50000} value={html} onChange={e=>{setHtml(e.target.value); setPreview("");}} />
      </label>
      <button type="button" disabled={!html.trim()} onClick={()=>submit("preview")}>{t("mailPreview")}</button>
      {preview && <iframe sandbox="" title={t("mailPreview")} srcDoc={preview} />}
      <details>
        <summary>{t("mailSchedule")}</summary>
        <label>{t("mailTimezone")} <input value={schedule.timezone} maxLength={80} placeholder="Asia/Tehran"
          onChange={event => setSchedule({...schedule, timezone:event.target.value})}/></label>
        <label>{t("mailHourStart")} <input type="number" min={0} max={23} value={schedule.start_hour}
          onChange={event => setSchedule({...schedule, start_hour:Number(event.target.value)})}/></label>
        <label>{t("mailHourEnd")} <input type="number" min={1} max={24} value={schedule.end_hour}
          onChange={event => setSchedule({...schedule, end_hour:Number(event.target.value)})}/></label>
        <label><input type="checkbox" checked={schedule.weekdays_only}
          onChange={event => setSchedule({...schedule, weekdays_only:event.target.checked})}/> {t("mailWeekdays")}</label>
        <label>{t("mailCap")} <input type="number" min={0} max={100} value={schedule.contact_cap}
          onChange={event => setSchedule({...schedule, contact_cap:Number(event.target.value)})}/></label>
      </details>
      {!!status?.delivery.failed && config?.mail &&
        <button type="button" onClick={() => void submit("retry")}>{t("mailRetry")}</button>}
      {config && !config.mail && <p>{t("mailConfig")}</p>}
      {status && <>
        <div className={css.row}>
          <button type="button" disabled={!active || !preview || !config?.mail || !status.eligible}
            className={css.action} onClick={()=>submit("send")}>{t("mailSend",{count:status.eligible})}</button>
          <button type="button" onClick={()=>setReload(n=>n+1)}>{t("inviteRefresh")}</button>
        </div>
        <p>{t("mailTotals", {queued:(status.delivery.queued || 0)+(status.delivery.sending || 0),
          accepted:status.delivery.sent || 0, failed:status.delivery.failed || 0, skipped:status.delivery.skipped || 0})}</p>
      </>}
      {busy && <p role="status">{t("loading")}</p>}
      {note && <p role="status">{note}</p>}
      {error && <p role="alert">{t("mailFailure")}</p>}
    </fieldset>
  </details>;
}
