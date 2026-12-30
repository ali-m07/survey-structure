import { useEffect, useState } from "react";
import { useTranslation } from "react-i18next";
import { useLocale } from "../i18n/LocaleProvider";
import { ApiError, apiClient, SURVEY_API } from "../services/api";
import css from "./DeliveryConsole.module.css";

type DeliveryStatus = "pending" | "sending" | "delivered" | "failed" | "dead";
type Delivery = {
  id: number;
  event_id: string | null;
  event_type: string;
  status: DeliveryStatus;
  attempts: number;
  max_attempts: number;
  next_attempt_at: string | null;
  last_attempt_at: string | null;
  response_status: number | null;
  last_error: string;
  delivered_at: string | null;
  created_at: string;
  submission: number | null;
};
type DeliveryPage = { count: number; page?: number; pages?: number; results: Delivery[] };
type TestOutcome = { status: string; response_status: number | null; error: string };

const filters: Array<"all" | DeliveryStatus> = ["all", "pending", "sending", "delivered", "failed", "dead"];
const PAGE_SIZE = 20;

export function DeliveryConsole({ webhookId, refreshKey }: { webhookId: number; refreshKey?: number }) {
  const { t } = useTranslation("app");
  const { locale } = useLocale();
  const base = `${SURVEY_API}/webhooks/${webhookId}`;
  const [status, setStatus] = useState<(typeof filters)[number]>("all");
  const [page, setPage] = useState(1);
  const [data, setData] = useState<DeliveryPage>();
  const [loading, setLoading] = useState(true);
  const [failed, setFailed] = useState(false);
  const [error, setError] = useState("");
  const [busy, setBusy] = useState<number | null>(null);
  const [revision, setRevision] = useState(0);
  const [testing, setTesting] = useState(false);
  const [outcome, setOutcome] = useState<TestOutcome | null>(null);
  const date = new Intl.DateTimeFormat(locale, { dateStyle: "short", timeStyle: "short" });
  const number = new Intl.NumberFormat(locale);
  const pages = Math.max(1, Math.ceil((data?.count || 0) / PAGE_SIZE));

  useEffect(() => {
    let current = true;
    setLoading(true);
    setFailed(false);
    const query = new URLSearchParams({ page: String(page), status });
    apiClient
      .get<DeliveryPage>(`${base}/deliveries/?${query}`)
      .then((result) => {
        if (current) setData(result);
      })
      .catch(() => {
        if (current) {
          setFailed(true);
          setData(undefined);
        }
      })
      .finally(() => {
        if (current) setLoading(false);
      });
    return () => {
      current = false;
    };
  }, [base, page, status, revision, refreshKey]);

  const formatTime = (value: string | null) => (value ? date.format(new Date(value)) : "—");

  async function replay(delivery: Delivery) {
    if (busy !== null || !window.confirm(t("webhooks.replayConfirm", { id: delivery.id }))) return;
    setBusy(delivery.id);
    setError("");
    try {
      await apiClient.post(`${base}/deliveries/${delivery.id}/replay/`, {});
      setRevision((value) => value + 1);
    } catch (caught) {
      setError(caught instanceof ApiError && caught.status === 409 ? "webhooks.replayConflict" : "webhooks.replayFailed");
    } finally {
      setBusy(null);
    }
  }

  async function sendTest() {
    if (testing) return;
    setTesting(true);
    setOutcome(null);
    setError("");
    try {
      setOutcome(await apiClient.post<TestOutcome>(`${base}/test/`, {}));
    } catch {
      setError("webhooks.testFailed");
    } finally {
      setTesting(false);
    }
  }

  return (
    <section className={css.console} aria-label={t("webhooks.consoleTitle")}>
      <div className={css.header}>
        <h3>{t("webhooks.consoleTitle")}</h3>
        <button type="button" className={css.action} onClick={sendTest} disabled={testing}>
          {testing ? t("webhooks.testing") : t("webhooks.sendTest")}
        </button>
      </div>
      {outcome && (
        <p role="status" className={outcome.status === "delivered" ? css.ok : css.bad}>
          {outcome.status === "delivered"
            ? t("webhooks.testDelivered", { status: outcome.response_status ?? "2xx" })
            : t("webhooks.testFailedStatus", {
                status: outcome.response_status ?? t("webhooks.noResponse"),
                error: outcome.error || "",
              })}
        </p>
      )}
      <div className={css.controls}>
        <label>
          {t("webhooks.statusFilter")}
          <select
            value={status}
            onChange={(event) => {
              setStatus(event.target.value as (typeof filters)[number]);
              setPage(1);
            }}
          >
            {filters.map((item) => (
              <option key={item} value={item}>
                {item === "all" ? t("webhooks.allStatuses") : t(`webhooks.status.${item}`)}
              </option>
            ))}
          </select>
        </label>
        <button type="button" onClick={() => setRevision((value) => value + 1)} disabled={loading}>
          {t("webhooks.refresh")}
        </button>
      </div>
      {error && (
        <p role="alert" className={css.bad}>
          {t(error)}
        </p>
      )}
      {loading && <p role="status">{t("common.loading")}</p>}
      {!loading && failed && (
        <p role="alert" className={css.bad}>
          {t("webhooks.loadFailed")}
        </p>
      )}
      {!loading && !failed && data && data.results.length === 0 && (
        <p className={css.empty}>{t("webhooks.empty")}</p>
      )}
      {!loading && !failed && data && data.results.length > 0 && (
        <ol className={css.list}>
          {data.results.map((delivery) => (
            <li key={delivery.id} className={css.item}>
              <div className={css.top}>
                <span className={`${css.badge} ${css[delivery.status]}`}>
                  {t(`webhooks.status.${delivery.status}`)}
                </span>
                <span className={css.event} title={delivery.event_id || undefined}>
                  <bdi>{delivery.event_id ? delivery.event_id.slice(0, 8) : "—"}</bdi>
                </span>
                <span className={css.meta}>{delivery.event_type}</span>
                <span className={css.meta}>
                  {t("webhooks.attempts", {
                    attempts: number.format(delivery.attempts),
                    max: number.format(delivery.max_attempts),
                  })}
                </span>
              </div>
              <dl className={css.details}>
                <div>
                  <dt>{t("webhooks.createdAt")}</dt>
                  <dd>{formatTime(delivery.created_at)}</dd>
                </div>
                <div>
                  <dt>{t("webhooks.lastAttempt")}</dt>
                  <dd>{formatTime(delivery.last_attempt_at)}</dd>
                </div>
                <div>
                  <dt>{t("webhooks.nextAttempt")}</dt>
                  <dd>{formatTime(delivery.next_attempt_at)}</dd>
                </div>
                <div>
                  <dt>{t("webhooks.responseStatus")}</dt>
                  <dd>{delivery.response_status ?? "—"}</dd>
                </div>
              </dl>
              {delivery.last_error && <p className={css.error}>{delivery.last_error}</p>}
              {(delivery.status === "failed" || delivery.status === "dead") && (
                <button
                  type="button"
                  className={css.action}
                  onClick={() => replay(delivery)}
                  disabled={busy !== null}
                >
                  {busy === delivery.id ? t("webhooks.replaying") : t("webhooks.replay")}
                </button>
              )}
            </li>
          ))}
        </ol>
      )}
      {!loading && !failed && data && data.count > PAGE_SIZE && (
        <nav className={css.pager} aria-label={t("pagination.label")}>
          <button type="button" onClick={() => setPage((value) => Math.max(1, value - 1))} disabled={page <= 1}>
            {t("pagination.previous")}
          </button>
          <span>{t("pagination.page", { current: page, total: pages })}</span>
          <button type="button" onClick={() => setPage((value) => Math.min(pages, value + 1))} disabled={page >= pages}>
            {t("pagination.next")}
          </button>
        </nav>
      )}
    </section>
  );
}

export default DeliveryConsole;
