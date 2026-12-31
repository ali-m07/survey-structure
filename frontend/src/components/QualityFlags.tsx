import { useCallback, useEffect, useState } from "react";
import { useTranslation } from "react-i18next";
import { apiClient } from "../services/api";
import { useLocale } from "../i18n/LocaleProvider";
import styles from "./QualityFlags.module.css";

type FlagStatus = "open" | "confirmed" | "dismissed" | "removed_response";
type FlagType =
  | "duplicate"
  | "fast"
  | "pattern"
  | "contradiction"
  | "robot"
  | "manual";

type QualityFlag = {
  id: number;
  submission: number;
  response_id: string | null;
  flag_type: FlagType;
  reason: string;
  score: Record<string, unknown>;
  status: FlagStatus;
  resolved_by: string | null;
  resolved_at: string | null;
  created_at: string;
};

type FlagsPage = {
  count: number;
  results: QualityFlag[];
};

const PER_PAGE = 50;
const STATUS_FILTERS: Array<"open" | "confirmed" | "dismissed" | "all"> = [
  "open",
  "confirmed",
  "dismissed",
  "all",
];

export default function QualityFlags({ base }: { base: string }) {
  const { t } = useTranslation("app");
  const { locale, direction } = useLocale();
  const [filter, setFilter] = useState<"open" | "confirmed" | "dismissed" | "all">("open");
  const [page, setPage] = useState(1);
  const [data, setData] = useState<FlagsPage>();
  const [failed, setFailed] = useState(false);
  const [busy, setBusy] = useState(false);
  const [notice, setNotice] = useState("");
  const endpoint = `${base}/quality-flags/`;

  const load = useCallback(async () => {
    setFailed(false);
    try {
      setData(
        await apiClient.get<FlagsPage>(
          `${endpoint}?status=${filter}&page=${page}`,
        ),
      );
    } catch {
      setFailed(true);
    }
  }, [endpoint, filter, page]);

  useEffect(() => {
    void load();
  }, [load]);

  const resolve = async (flag: QualityFlag, status: "confirmed" | "dismissed" | "removed_response") => {
    if (status === "removed_response" && !confirm(t("qualityFlags.removeConfirm"))) return;
    setBusy(true);
    setNotice("");
    try {
      await apiClient.post(`${endpoint}${flag.id}/resolve/`, { status });
      setNotice(t("qualityFlags.resolved", { status: t(`qualityFlags.status.${status}`) }));
      await load();
    } catch {
      setFailed(true);
    } finally {
      setBusy(false);
    }
  };

  const pages = data ? Math.max(1, Math.ceil(data.count / PER_PAGE)) : 1;
  const dateFormatter = new Intl.DateTimeFormat(
    locale === "fa" ? "fa-IR" : locale === "fr" ? "fr-FR" : "en-GB",
  );

  return (
    <section className={styles.panel} aria-labelledby="quality-flags-title">
      <div className={styles.header}>
        <h3 id="quality-flags-title" className={styles.title}>
          {t("qualityFlags.title")}
        </h3>
        <div className={styles.filters} role="group" aria-label={t("qualityFlags.filterLabel")}>
          {STATUS_FILTERS.map(value => (
            <button
              key={value}
              type="button"
              className={styles.filter}
              aria-pressed={filter === value}
              onClick={() => {
                setFilter(value);
                setPage(1);
              }}
            >
              {t(`qualityFlags.filter.${value}`)}
            </button>
          ))}
        </div>
      </div>
      {failed && <p role="alert">{t("qualityFlags.loadFailed")}</p>}
      {notice && <p role="status">{notice}</p>}
      {!failed && !data && <p role="status">{t("common.loading")}</p>}
      {data && data.results.length === 0 && <p>{t("qualityFlags.empty")}</p>}
      {data && data.results.length > 0 && (
        <ul className={styles.list} dir={direction}>
          {data.results.map(flag => (
            <li key={flag.id} className={styles.flag}>
              <div className={styles.meta}>
                <span className={styles.type}>{t(`qualityFlags.type.${flag.flag_type}`)}</span>
                <span
                  className={`${styles.badge} ${
                    flag.status === "open" ? styles.badgeOpen : styles.badgeResolved
                  }`}
                >
                  {t(`qualityFlags.status.${flag.status}`)}
                </span>
                <span>{dateFormatter.format(new Date(flag.created_at))}</span>
                {flag.response_id && (
                  <span className={styles.score}>#{flag.submission}</span>
                )}
              </div>
              {flag.reason && <p className={styles.reason}>{flag.reason}</p>}
              {flag.score && Object.keys(flag.score).length > 0 && (
                <p className={styles.score}>{JSON.stringify(flag.score)}</p>
              )}
              <div className={styles.actions}>
                {flag.status === "open" && (
                  <>
                    <button type="button" disabled={busy} onClick={() => void resolve(flag, "confirmed")}>
                      {t("qualityFlags.confirm")}
                    </button>
                    <button type="button" disabled={busy} onClick={() => void resolve(flag, "dismissed")}>
                      {t("qualityFlags.dismiss")}
                    </button>
                    <button
                      type="button"
                      className={styles.danger}
                      disabled={busy}
                      onClick={() => void resolve(flag, "removed_response")}
                    >
                      {t("qualityFlags.removeResponse")}
                    </button>
                  </>
                )}
                {flag.status !== "open" && flag.resolved_by && (
                  <span>
                    {t("qualityFlags.resolvedBy", {
                      user: flag.resolved_by,
                      date: dateFormatter.format(new Date(flag.resolved_at ?? flag.created_at)),
                    })}
                  </span>
                )}
              </div>
            </li>
          ))}
        </ul>
      )}
      {data && data.count > PER_PAGE && (
        <div className={styles.pagination}>
          <button type="button" disabled={page <= 1} onClick={() => setPage(value => value - 1)}>
            {t("qualityFlags.previous")}
          </button>
          <span>
            {t("qualityFlags.pageOf", { page, pages })}
          </span>
          <button type="button" disabled={page >= pages} onClick={() => setPage(value => value + 1)}>
            {t("qualityFlags.next")}
          </button>
        </div>
      )}
    </section>
  );
}
