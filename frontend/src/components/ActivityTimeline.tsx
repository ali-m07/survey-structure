import { useEffect, useState } from "react";
import { useTranslation } from "react-i18next";
import { apiClient, SURVEY_API } from "../services/api";
import { useLocale } from "../i18n/LocaleProvider";
import styles from "./ActivityTimeline.module.css";

export type ActivityDetail = {
  model?: string | null;
  survey_id?: number | string | null;
  question_id?: number | string | null;
  section_id?: number | string | null;
};

export type ActivityEvent = {
  id: number;
  action: string;
  model: string | null;
  created_at: string;
  user: string | null;
  detail: ActivityDetail;
};

type ActivityPayload = {
  count: number;
  results: ActivityEvent[];
};

type RelativeUnit =
  | "year"
  | "month"
  | "week"
  | "day"
  | "hour"
  | "minute"
  | "second";

const RELATIVE_STEPS: [RelativeUnit, number][] = [
  ["year", 31536000000],
  ["month", 2592000000],
  ["week", 604800000],
  ["day", 86400000],
  ["hour", 3600000],
  ["minute", 60000],
];

const PER_PAGE = 50;

function useTimeFormatters() {
  const { locale } = useLocale();
  const absolute = (value: string) => {
    const date = new Date(value);
    if (Number.isNaN(date.getTime())) return value;
    try {
      return new Intl.DateTimeFormat(locale, {
        dateStyle: "medium",
        timeStyle: "short",
      }).format(date);
    } catch {
      return date.toLocaleString();
    }
  };
  const relative = (value: string) => {
    const date = new Date(value);
    if (Number.isNaN(date.getTime())) return value;
    const diff = date.getTime() - Date.now();
    try {
      const formatter = new Intl.RelativeTimeFormat(locale, { numeric: "auto" });
      for (const [unit, size] of RELATIVE_STEPS) {
        if (Math.abs(diff) >= size) {
          return formatter.format(Math.round(diff / size), unit);
        }
      }
      return formatter.format(Math.round(diff / 1000), "second");
    } catch {
      return absolute(value);
    }
  };
  return { absolute, relative };
}

export default function ActivityTimeline({
  surveyId,
  refreshKey,
}: {
  surveyId: number;
  refreshKey?: number;
}) {
  const { t } = useTranslation("app");
  const { locale, direction } = useLocale();
  const { absolute, relative } = useTimeFormatters();
  const [page, setPage] = useState(1);
  const [data, setData] = useState<ActivityPayload>();
  const [loading, setLoading] = useState(true);
  const [failed, setFailed] = useState(false);

  useEffect(() => {
    setPage(1);
  }, [surveyId, refreshKey]);

  useEffect(() => {
    let active = true;
    setLoading(true);
    setFailed(false);
    apiClient
      .get<ActivityPayload>(
        `${SURVEY_API}/surveys/${surveyId}/activity/?page=${page}`,
      )
      .then((response) => {
        if (active) setData(response);
      })
      .catch(() => {
        if (active) {
          setData(undefined);
          setFailed(true);
        }
      })
      .finally(() => {
        if (active) setLoading(false);
      });
    return () => {
      active = false;
    };
  }, [surveyId, page, refreshKey]);

  const actionLabel = (action: string) =>
    t(`activity.action.${action}`, { defaultValue: action });

  const detailSummary = (event: ActivityEvent) => {
    const detail = event.detail || {};
    const parts: string[] = [];
    if (detail.question_id !== undefined && detail.question_id !== null) {
      parts.push(t("activity.detailQuestion", { id: detail.question_id }));
    }
    if (detail.section_id !== undefined && detail.section_id !== null) {
      parts.push(t("activity.detailSection", { id: detail.section_id }));
    }
    if (event.model) parts.push(event.model);
    return parts;
  };

  const count = data?.count ?? 0;
  const pages = Math.max(1, Math.ceil(count / PER_PAGE));

  return (
    <section
      className={styles.timeline}
      dir={direction}
      lang={locale}
      aria-label={t("activity.title")}
    >
      <div className={styles.header}>
        <h3 className={styles.heading}>{t("activity.title")}</h3>
        {data && (
          <span className={styles.count}>
            {t("activity.count", { total: count })}
          </span>
        )}
      </div>
      {failed && (
        <p className={styles.alert} role="alert">
          {t("activity.loadFailed")}
        </p>
      )}
      {!failed && loading && !data && (
        <p className={styles.status} role="status">
          {t("activity.loading")}
        </p>
      )}
      {!failed && data && data.results.length === 0 && (
        <p className={styles.empty} role="status">
          {t("activity.empty")}
        </p>
      )}
      {!failed && data && data.results.length > 0 && (
        <ol className={styles.list}>
          {data.results.map((event) => {
            const parts = detailSummary(event);
            return (
              <li key={event.id} className={styles.item}>
                <div className={styles.itemHeader}>
                  <strong className={styles.action}>
                    {actionLabel(event.action)}
                  </strong>
                  <span className={styles.user}>
                    {event.user || t("activity.system")}
                  </span>
                  <span className={styles.time}>
                    <time
                      dateTime={event.created_at}
                      title={absolute(event.created_at)}
                    >
                      {relative(event.created_at)}
                    </time>
                    <span className={styles.absolute}>
                      {absolute(event.created_at)}
                    </span>
                  </span>
                </div>
                {parts.length > 0 && (
                  <p className={styles.detail}>{parts.join(" · ")}</p>
                )}
              </li>
            );
          })}
        </ol>
      )}
      {data && pages > 1 && (
        <div className={styles.pagination}>
          <button
            type="button"
            className={styles.button}
            disabled={loading || page <= 1}
            onClick={() => setPage((current) => Math.max(1, current - 1))}
          >
            {t("activity.prev")}
          </button>
          <span className={styles.pageInfo}>
            {t("activity.page", { page, pages })}
          </span>
          <button
            type="button"
            className={styles.button}
            disabled={loading || page >= pages}
            onClick={() => setPage((current) => current + 1)}
          >
            {t("activity.next")}
          </button>
        </div>
      )}
    </section>
  );
}
