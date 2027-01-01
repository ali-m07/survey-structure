import { useEffect, useRef, useState } from "react";
import { useTranslation } from "react-i18next";
import { useLocale } from "../i18n/LocaleProvider";
import { apiClient, SURVEY_API } from "../services/api";
import css from "./InvitationPanel.module.css";
import OrganizationInvites from "./OrganizationInvites";
import AudienceSegments from "./AudienceSegments";

const filters = ["all", "invited", "opened", "in_progress", "completed", "declined", "not_delivered", "expired", "revoked"] as const;
type Status = Exclude<typeof filters[number], "all">;
type Person = {
  id: number;
  email: string;
  token?: string;
  state: Status;
  delivery_status: string;
  started_at: string | null;
  received_at: string | null;
  first_saved_at: string | null;
  declined_at: string | null;
  completed_at: string | null;
};
type Campaign = { id: number; name: string };
type Tracking = { campaigns: Campaign[]; unlinked: number; states: Record<Status, number>; completion_rate: number | null; denominator: number; excluded: number; total: number; count: number; results: Person[] };
type DeliveryEvents = { count: number; counts: Record<"sent" | "bounced" | "complained" | "dropped", number>; results: { id: number; kind: string }[] };
type Summary = { created: number; existing: number; duplicates: number; invalid: number; invalid_rows: number[] };
type Preview = Omit<Summary, "created"> & {
  new: number;
  total_rows: number;
  sample: { row: number; email: string | null; status: "new" | "duplicate" | "existing" | "invalid" }[];
};

export default function InvitationPanel({ surveyId, onRefresh, active, revision: sourceRevision }: { surveyId: number; active: boolean; revision: number; onRefresh: () => void }) {
  const { t } = useTranslation("survey");
  const { locale } = useLocale();
  const endpoint = SURVEY_API + "/surveys/" + surveyId + "/participants/";
  const [tracking, setTracking] = useState<Tracking>();
  const [status, setStatus] = useState<typeof filters[number]>("all");
  const [search, setSearch] = useState("");
  const [page, setPage] = useState(1);
  const [revision, setRevision] = useState(0);
  const [busy, setBusy] = useState<"upload" | "preview" | "export" | "campaign" | "generate" | null>(null);
  const [campaign, setCampaign] = useState("");
  const [campaigns, setCampaigns] = useState<Campaign[]>([]);
  const [name, setName] = useState("");
  const scope = campaign ? "?campaign=" + campaign : "";
  const [loading, setLoading] = useState(true);
  const [failed, setFailed] = useState(false);
  const [error, setError] = useState("");
  const [preview, setPreview] = useState<Preview>();
  const [summary, setSummary] = useState<Summary>();
  const [selected, setSelected] = useState<File>();
  const [addresses, setAddresses] = useState("");
  const [paste, setPaste] = useState(false);
  const text = (fa: string, en: string, fr: string) => ({fa, en, fr})[locale];
  const [sending, setSending] = useState<number>();
  const [delivery, setDelivery] = useState<{id:number; message:string}>();
  const [copied, setCopied] = useState<number>();
  const [manual, setManual] = useState<number>();
  const [feedback, setFeedback] = useState<DeliveryEvents>();
  const fileInput = useRef<HTMLInputElement>(null);
  const pages = Math.ceil((tracking?.count || 0) / 50);
  const format = new Intl.NumberFormat(locale).format;
  const date = new Intl.DateTimeFormat(locale, { dateStyle: "short", timeStyle: "short" });

  useEffect(() => {
    let current = true;
    setLoading(true);
    setFailed(false);
    setCopied(undefined);
    setManual(undefined);
    const timer = window.setTimeout(async () => {
      const query = new URLSearchParams({ page: String(page), state: status, search: search.trim() });
      if (campaign) query.set("campaign", campaign);
      try {
        const data = await apiClient.get<Tracking>(endpoint + "tracking/?" + query);
        if (current) {
          setTracking(data);
          setCampaigns(data.campaigns);
        }
      } catch {
        if (current) {
          setFailed(true);
          setTracking(undefined);
        }
      } finally {
        if (current) setLoading(false);
      }
    }, search ? 300 : 0);
    return () => { current = false; window.clearTimeout(timer); };
  }, [endpoint, status, search, page, revision, sourceRevision, campaign]);

  useEffect(() => {
    let current = true;
    // Delivery feedback (bounces, complaints) for this survey's recipients.
    apiClient.get<DeliveryEvents>(SURVEY_API + "/surveys/" + surveyId + "/participants/delivery-events/")
      .then(data => { if (current) setFeedback(data); })
      .catch(() => { /* the endpoint needs view_invitations; hide the note without it */ });
    return () => { current = false; };
  }, [surveyId, revision, sourceRevision]);

  function chooseCampaign(id: string) {
    setCampaign(id);
    setPage(1);
    setSearch("");
    setStatus("all");
    setTracking(undefined);
    setPreview(undefined);
    setSelected(undefined);
    setSummary(undefined);
    setError("");
    if (fileInput.current) fileInput.current.value = "";
  }

  async function createCampaign() {
    if (busy || !name.trim()) return;
    setBusy("campaign");
    try {
      const created = await apiClient.post<Campaign>(endpoint + "campaigns/", {name:name.trim()});
      setCampaigns(previous => [...previous, created]);
      chooseCampaign(String(created.id));
      setName("");
    } catch { setError("campaignFailed"); }
    finally { setBusy(null); }
  }

  async function generate() {
    if (busy || !tracking?.unlinked) return;
    setBusy("generate");
    setError("");
    try {
      await apiClient.post(endpoint + "generate-links/" + scope, {});
      setTracking(undefined);
      setRevision(value => value + 1);
    } catch { setError("generateFailed"); }
    finally { setBusy(null); }
  }

  function clearSelection() {
    setSelected(undefined);
    setPreview(undefined);
    setSummary(undefined);
    setError("");
    if (fileInput.current) fileInput.current.value = "";
  }

  async function previewFile(file: File) {
    setBusy("preview");
    setError("");
    setSummary(undefined);
    setPreview(undefined);
    const form = new FormData();
    form.set("file", file);
    try {
      setPreview(await apiClient.request<Preview>(endpoint + "import/preview/" + scope, "POST", form));
    } catch { setError("invitePreviewFailed"); }
    finally { setBusy(null); }
  }

  async function upload() {
    if (!selected || !preview || busy) return;
    setBusy("upload");
    setError("");
    setSummary(undefined);
    const form = new FormData();
    form.set("file", selected);
    try {
      form.set("defer_links", "1");
      const result = await apiClient.request<Summary>(endpoint + "import/" + scope, "POST", form);
      setSummary(result);
      setAddresses("");
      setPreview(undefined);
      if (fileInput.current) fileInput.current.value = "";
      setSelected(undefined);
      setPage(1);
      setSearch("");
      setStatus("all");
      setRevision(value => value + 1);
      onRefresh();
    } catch { setError("inviteUploadFailed"); }
    finally { setBusy(null); }
  }

  async function download() {
    if (busy) return;
    setBusy("export");
    setError("");
    try {
      const csv = await apiClient.get<Blob>(endpoint + "export/" + scope);
      const url = URL.createObjectURL(csv);
      const element = document.createElement("a");
      element.href = url;
      element.download = "invitations-" + surveyId + (campaign ? "-" + campaign : "") + ".csv";
      element.click();
      window.setTimeout(() => URL.revokeObjectURL(url), 10000);
    } catch { setError("inviteExportFailed"); }
    finally { setBusy(null); }
  }

  async function send(person: Person) {
    if (!active || sending || !window.confirm(t("inviteConfirm", { email: person.email }))) return;
    setSending(person.id);
    setDelivery(undefined);
    try {
      const result = await apiClient.post<{ status: string }>(SURVEY_API + "/participants/" + person.id + "/send_invitation/", {});
      setRevision(value => value + 1);
      setDelivery({id: person.id, message: result.status === "sent" ? "inviteSent" : "inviteTest"});
    } catch { setDelivery({id: person.id, message: "inviteSendFailed"}); }
    finally { setSending(undefined); }
  }

  async function copy(id: number, url: string) {
    setManual(undefined);
    setCopied(undefined);
    try {
      await navigator.clipboard.writeText(url);
      setCopied(id);
    } catch { setManual(id); }
  }
  return <section className={css.panel}>
    <header className={css.row}>
      <h2>{t("inviteTitle")}</h2>
      <a download="emails.csv" href="data:text/csv;charset=utf-8,%EF%BB%BFemail%0D%0A">{t("inviteTemplate")}</a>
    </header>
    <details>
      <summary>{t("inviteCampaign")} · {campaigns.find(item => String(item.id) === campaign)?.name || t("defaultCampaign")}</summary>
    <div className={css.row}>
      <label>{t("inviteCampaign")} <select value={campaign} disabled={!!busy || !!sending}
        onChange={event => chooseCampaign(event.target.value)}>
        <option value="">{t("defaultCampaign")}</option>
        {campaigns.map(item => <option key={item.id} value={item.id}>{item.name}</option>)}
      </select></label>
      <input maxLength={100} value={name} onChange={event => setName(event.target.value)}
        aria-label={t("campaignName")} placeholder={t("campaignName")} />
      <button type="button" disabled={!name.trim() || !!busy || !!sending}
        onClick={() => void createCampaign()}>{t("newCampaign")}</button>
    </div>
    <OrganizationInvites key={surveyId + scope} scope={scope} revision={revision} surveyId={surveyId} active={active} refresh={() => {
      setRevision(value => value + 1);
      onRefresh();
    }} />
    <AudienceSegments key={surveyId + scope} surveyId={surveyId} scope={scope}
      onImport={() => { setRevision(value => value + 1); onRefresh(); }} />
    </details>
    <div className={css.drop}>
      <div className={css.row} role="group" aria-label={t("inviteTitle")}>
        <button type="button" aria-pressed={!paste} disabled={!!busy}
          onClick={() => { clearSelection(); setPaste(false); }}>
          {text("بارگذاری فایل", "Upload file", "Importer un fichier")}
        </button>
        <button type="button" aria-pressed={paste} disabled={!!busy}
          onClick={() => { clearSelection(); setPaste(true); }}>
          {text("چسباندن ایمیل‌ها", "Paste emails", "Coller les e-mails")}
        </button>
      </div>
      {paste ? (
        <label>
          {text("هر ایمیل را در یک سطر وارد کنید", "One email per line", "Une adresse par ligne")}
          <textarea dir="ltr" rows={5} value={addresses} disabled={!!busy}
            placeholder={"name@example.com\nother@example.com"}
            onChange={event => {
              setAddresses(event.target.value);
              clearSelection();
            }} />
        </label>
      ) : <label htmlFor="invitation-file">{t("inviteGuide")}</label>}
      <div className={css.row}>
        {paste ? (
          <button type="button" disabled={!!busy || !addresses.trim()} onClick={() => {
            const lines = addresses.split(/\r?\n/).map(line => line.trim()).filter(Boolean);
            const file = new File([lines.join("\n")], "emails.csv", { type: "text/csv" });
            setSelected(file);
            void previewFile(file);
          }}>{text("بررسی ایمیل‌ها", "Check email addresses", "Vérifier les adresses")}</button>
        ) : <input ref={fileInput} id="invitation-file" type="file" accept=".csv,text/csv" disabled={!!busy}
          onChange={event => {
            const file = event.target.files?.[0];
            setPreview(undefined);
            setSelected(file);
            setError("");
            setSummary(undefined);
            if (file) void previewFile(file);
          }} />}
        {preview && <button type="button" className={css.action} disabled={!selected || !!busy || preview.new === 0} onClick={upload}>
          {t(busy === "upload" ? "loading" : "importContacts")}
        </button>}
        {busy === "preview" && <span role="status">{t("loading")}</span>}
      </div>
      {preview && <div className={css.summary}>
        <strong role="status">{t("inviteCheck", { total: format(preview.total_rows) })}</strong>
        <p>{t("inviteSummary", { created: format(preview.new), existing: format(preview.existing),
          duplicates: format(preview.duplicates), invalid: format(preview.invalid) })}</p>
        <details>
          <summary>{t("inviteSample")}</summary>
          <ul>{preview.sample.map(item => <li key={item.row} className={css.row}>
            <span>{format(item.row)}</span><bdi>{item.email || "—"}</bdi><span>{t("inviteRow_" + item.status)}</span>
          </li>)}</ul>
          {!!preview.invalid_rows.length && <p>{t("inviteInvalidRows")} <bdi>{preview.invalid_rows.join(", ")}</bdi></p>}
        </details>
      </div>}
      {!!tracking?.unlinked && <button type="button" className={css.action} disabled={!!busy}
        onClick={() => void generate()}>{t("inviteUpload")} ({format(tracking.unlinked)})</button>}
      <p>{t("invitePrivacy")}</p>
    </div>
    {error && <p role="alert">{t(error)}</p>}
    {summary && <div role="status" className={css.summary}>
      {t("inviteSummary", { created: format(summary.created), existing: format(summary.existing),
        duplicates: format(summary.duplicates), invalid: format(summary.invalid) })}
      {summary.invalid_rows.length > 0 && <p>{t("inviteInvalidRows")} <bdi>{summary.invalid_rows.slice(0, 20).map(value => format(value)).join(", ")}{summary.invalid > 20 && " …"}</bdi></p>}
    </div>}
    {tracking && <p>{t("inviteRate", {
      rate: tracking.completion_rate === null ? t("inviteRateUnknown") :
        new Intl.NumberFormat(locale, { style: "percent", maximumFractionDigits: 2 }).format(tracking.completion_rate),
      denominator: format(tracking.denominator), excluded: format(tracking.excluded),
    })}</p>}
    <div className={css.stats} role="group" aria-label={t("inviteFilter")}>
      {filters.map(key => <button key={key} type="button" aria-pressed={status === key}
        onClick={() => { setStatus(key); setPage(1); }}>
        {t("invite_" + key)}
        <strong>{tracking ? format(key === "all" ? tracking.total : tracking.states[key]) : "—"}</strong>
      </button>)}
    </div>
    {feedback && (feedback.counts.bounced > 0 || feedback.counts.complained > 0) &&
      <p role="status" className={css.feedback}>{t("deliveryFeedback", {
        bounced: format(feedback.counts.bounced), complained: format(feedback.counts.complained),
      })}</p>}
    <div className={css.row}>
      <input type="search" dir="auto" aria-label={t("inviteSearch")} placeholder={t("inviteSearch")} value={search}
        onChange={event => { setSearch(event.target.value); setPage(1); }} />
      <button type="button" disabled={loading} onClick={() => setRevision(value => value + 1)}>{t("inviteRefresh")}</button>
      <button type="button" disabled={!tracking?.total || !!tracking.unlinked || !!busy} onClick={download}>{t(busy === "export" ? "inviteDownloading" : "inviteDownload")}</button>
    </div>
    {failed ? <p role="alert">{t("inviteLoadFailed")}</p> : loading ? <p role="status">{t("loading")}</p> :
      !tracking?.results.length ? <p role="status">{t(tracking?.total ? "inviteNoResults" : "inviteEmpty")}</p> :
      <ul className={css.people}>
        {tracking.results.map(person => {
          const key = person.state;
          const link = window.location.origin + "/survey/" + surveyId + "?token=" + encodeURIComponent(person.token || "");
          const bouncing = ["bounced", "complained"].includes(person.delivery_status);
          return <li key={person.id}>
            <div className={css.person}>
              <bdi dir="ltr">{person.email}</bdi>
              <span className={key === "completed" ? css.completed : ["opened", "in_progress"].includes(key) ? css.started : css.pending}>{t("invite_" + key)}</span>
              <div className={css.times}>
                <span className={person.delivery_status === "bounced" ? css.bounced : person.delivery_status === "complained" ? css.complained : undefined}>{t("deliveryLabel")} · {t("deliveryStatus." + person.delivery_status, {defaultValue:person.delivery_status})}</span>
                {person.received_at && <time dateTime={person.received_at}>{t("inviteReceived")} {date.format(new Date(person.received_at))}</time>}
                {person.started_at && <time dateTime={person.started_at}>{t("inviteOpenedAt")} {date.format(new Date(person.started_at))}</time>}
                {person.first_saved_at && <time dateTime={person.first_saved_at}>{t("inviteSaved")} {date.format(new Date(person.first_saved_at))}</time>}
                {person.declined_at && <time dateTime={person.declined_at}>{t("invite_declined")} {date.format(new Date(person.declined_at))}</time>}
                {person.completed_at && <time dateTime={person.completed_at}>{t("inviteCompletedAt")} {date.format(new Date(person.completed_at))}</time>}
              </div>
              <div className={css.controls}>
              {active && person.token && !["expired", "revoked", "declined"].includes(key) && !person.completed_at
                && ["pending","failed"].includes(person.delivery_status) && <button type="button" disabled={!!sending} onClick={() => void send(person)}>
                {t(sending === person.id ? "loading" : "inviteSend")}
              </button>}
              {person.token && !["expired","revoked","declined"].includes(key) && !bouncing && <button type="button" onClick={() => void copy(person.id, link)}>
                {t(copied === person.id ? "urlCopied" : "inviteCopy")}
              </button>}
              </div>
            </div>
            {delivery?.id === person.id && <p role="status">{t(delivery.message)}</p>}
            {manual === person.id && <label>{t("copyManually")}<input autoFocus readOnly dir="ltr" value={link} onFocus={event => event.target.select()} /></label>}
          </li>;
        })}
      </ul>}
    {!loading && pages > 1 && <footer className={css.row}>
      <button type="button" disabled={page === 1} onClick={() => setPage(page - 1)}>{t("invitePrevious")}</button>
      <span>{t("invitePage", { page: format(page), pages: format(pages) })}</span>
      <button type="button" disabled={page >= pages} onClick={() => setPage(page + 1)}>{t("inviteNext")}</button>
    </footer>}
  </section>;
}
