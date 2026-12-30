import { useEffect, useMemo, useState } from "react";
import { useTranslation } from "react-i18next";
import { apiClient, SURVEY_API } from "../services/api";
import { useLocale } from "../i18n/LocaleProvider";
import { useSurvey } from "../hooks/useSurvey";
import {
  METRIC_FORMULAS,
  formatMetricNumber,
  formatMetricValue,
  metricDirectionLabelKey,
  type MetricKind,
} from "../lib/metrics";
import styles from "./MetricDashboard.module.css";

type MetricResult = {
  kind: MetricKind;
  direction?: string | null;
  scale_min: number;
  scale_max: number;
  formula: string;
  sample_size: number;
  n?: number;
  insufficient: boolean;
  value?: number | null;
  score?: number | null;
  top_box?: number | null;
  top_box_count?: number;
  mean?: number | null;
  promoters?: number;
  passives?: number;
  detractors?: number;
  promoter_pct?: number | null;
  passive_pct?: number | null;
  detractor_pct?: number | null;
  label?: string;
};

type TrendRow = { bucket: string; value: number | null; n: number };

type AnalyticsQuestion = {
  id: number;
  text: string;
  type: string;
  count: number;
  metric?: MetricResult;
  trend?: TrendRow[];
  segments?: {
    question_id: number;
    kind: MetricKind;
    overall: MetricResult;
    items: MetricResult[];
  };
};

type AnalyticsResponse = {
  survey_id: number;
  total_responses: number;
  questions: AnalyticsQuestion[];
  metrics: (MetricResult & { question_id: number; text: string })[];
  trend_bucket?: string;
  minimum_sample_size?: number;
  segments?: {
    question_id: number;
    text: string;
    questions: {
      question_id: number;
      text: string;
      kind: MetricKind;
      overall: MetricResult;
      items: MetricResult[];
    }[];
  };
};

export default function MetricDashboard({
  surveyId,
  refreshKey,
}: {
  surveyId: number;
  refreshKey?: number;
}) {
  const { t } = useTranslation("app");
  const { locale } = useLocale();
  const { survey } = useSurvey(String(surveyId));
  const [segment, setSegment] = useState("");
  const [data, setData] = useState<AnalyticsResponse>();
  const [error, setError] = useState(false);
  const [loading, setLoading] = useState(false);
  const [downloading, setDownloading] = useState(false);

  const segmentQuestions = useMemo(
    () =>
      (survey?.sections || [])
        .flatMap((section) => section.questions || [])
        .filter((question) => ["single_choice", "scale"].includes(question.question_type)),
    [survey],
  );

  useEffect(() => {
    let active = true;
    setLoading(true);
    setError(false);
    const params = new URLSearchParams();
    if (segment) params.set("segment", segment);
    const query = params.toString();
    apiClient
      .get<AnalyticsResponse>(
        `${SURVEY_API}/surveys/${surveyId}/analytics/${query ? `?${query}` : ""}`,
      )
      .then((response) => {
        if (active) setData(response);
      })
      .catch(() => {
        if (active) {
          setData(undefined);
          setError(true);
        }
      })
      .finally(() => {
        if (active) setLoading(false);
      });
    return () => {
      active = false;
    };
  }, [surveyId, segment, refreshKey]);

  const download = async () => {
    setDownloading(true);
    try {
      await apiClient.download(
        `${SURVEY_API}/surveys/${surveyId}/metrics/export/?format=csv`,
        `survey-${surveyId}-metrics.csv`,
      );
    } finally {
      setDownloading(false);
    }
  };

  const number = (value: number | null | undefined) => formatMetricNumber(locale, value);
  const trendBucket = data?.trend_bucket === "week" ? t("metrics.trend.week") : t("metrics.trend.day");

  return (
    <section className={styles.dashboard} aria-labelledby="metric-dashboard-title">
      <div className={styles.toolbar}>
        <h2 id="metric-dashboard-title" className="text-xl font-bold">
          {t("metrics.dashboard.title")}
        </h2>
        {segmentQuestions.length > 0 && (
          <label className={styles.field}>
            {t("metrics.segment.label")}
            <select
              className={styles.select}
              value={segment}
              onChange={(event) => setSegment(event.target.value)}
            >
              <option value="">{t("metrics.segment.none")}</option>
              {segmentQuestions.map((question) => (
                <option key={question.id} value={question.id}>
                  {question.question_text}
                </option>
              ))}
            </select>
          </label>
        )}
        <button
          type="button"
          className={styles.button}
          onClick={download}
          disabled={downloading || !data?.metrics?.length}
        >
          {downloading ? t("metrics.export.working") : t("metrics.export.button")}
        </button>
      </div>

      {error && (
        <p className={styles.alert} role="alert">
          {t("metrics.error")}
        </p>
      )}
      {!error && loading && !data && (
        <p className={styles.status} role="status">
          {t("common.loading")}
        </p>
      )}

      {data && data.metrics.length === 0 && (
        <div className={styles.empty}>
          <p>{t("metrics.empty")}</p>
        </div>
      )}

      {data && data.metrics.length > 0 && (
        <>
          <p className={styles.note}>
            {t("metrics.samplePolicy", {
              minimum: data.minimum_sample_size ?? 5,
            })}
          </p>
          <div className={styles.grid}>
            {data.questions
              .filter((question) => question.metric)
              .map((question) => (
                <MetricCard
                  key={question.id}
                  question={question}
                  segment={data.segments?.question_id ? data.segments : undefined}
                  locale={locale}
                  number={number}
                  trendBucket={trendBucket}
                />
              ))}
          </div>
        </>
      )}
    </section>
  );
}

function MetricCard({
  question,
  segment,
  locale,
  number,
  trendBucket,
}: {
  question: AnalyticsQuestion;
  segment?: AnalyticsResponse["segments"];
  locale: string;
  number: (value: number | null | undefined) => string;
  trendBucket: string;
}) {
  const { t } = useTranslation("app");
  const metric = question.metric!;
  const trend = question.trend || [];
  const segmentGroup = segment?.questions.find((item) => item.question_id === question.id);
  const items = segmentGroup?.items || question.segments?.items || [];

  return (
    <article className={styles.card}>
      <div className={styles.cardHeader}>
        <h3 className={styles.cardTitle}>{question.text}</h3>
        <span className={styles.kind}>{t(`metrics.kind.${metric.kind}`)}</span>
      </div>

      <div className={styles.valueRow}>
        <strong className={styles.value}>
          {formatMetricValue(locale, metric.kind, metric.value)}
        </strong>
        <span className={styles.sample}>
          {t("metrics.sampleSize", { count: metric.sample_size })}
        </span>
      </div>

      {metric.insufficient && (
        <p className={styles.insufficient} role="status">
          {t("metrics.insufficient", { count: metric.sample_size })}
        </p>
      )}

      {metric.kind === "nps" && (
        <div className={styles.bars}>
          <Bar
            label={t("metrics.nps.promoters")}
            pct={metric.promoter_pct}
            count={metric.promoters}
            className={styles.promoter}
            locale={locale}
          />
          <Bar
            label={t("metrics.nps.passives")}
            pct={metric.passive_pct}
            count={metric.passives}
            className={styles.passive}
            locale={locale}
          />
          <Bar
            label={t("metrics.nps.detractors")}
            pct={metric.detractor_pct}
            count={metric.detractors}
            className={styles.detractor}
            locale={locale}
          />
        </div>
      )}

      {metric.kind === "csat" && (
        <div className={styles.bars}>
          <Bar
            label={t("metrics.csat.topBox", {
              min: Math.max(metric.scale_min, metric.scale_max - 1),
              max: metric.scale_max,
            })}
            pct={metric.top_box ?? metric.score ?? null}
            count={metric.top_box_count}
            className={styles.topBox}
            locale={locale}
          />
        </div>
      )}

      {metric.kind === "ces" && (
        <p className={styles.note}>
          {t("metrics.ces.scale", {
            min: number(metric.scale_min),
            max: number(metric.scale_max),
          })}{" "}
          · {t(metricDirectionLabelKey(metric.direction || undefined))}
        </p>
      )}

      <div>
        <p className={styles.note}>{t("metrics.trend.title", { bucket: trendBucket })}</p>
        <TrendChart rows={trend} locale={locale} label={t("metrics.trend.aria")} />
      </div>

      {items.length > 0 && (
        <div>
          <p className={styles.note}>{t("metrics.segment.title")}</p>
          <div className={styles.segments}>
            <div className={`${styles.segment} ${styles.segmentOverall}`}>
              <span className={styles.segmentLabel}>{t("metrics.segment.overall")}</span>
              <span className={styles.segmentValue}>
                {formatMetricValue(locale, metric.kind, metric.value)}
              </span>
              <span className={styles.segmentSample}>
                {t("metrics.sampleSize", { count: metric.sample_size })}
              </span>
            </div>
            {items.map((item) => (
              <div key={item.label || "unknown"} className={styles.segment}>
                <span className={styles.segmentLabel}>
                  {item.label || t("metrics.segment.unknown")}
                </span>
                <span className={styles.segmentValue}>
                  {item.insufficient
                    ? "—"
                    : formatMetricValue(locale, metric.kind, item.value)}
                </span>
                <span className={styles.segmentSample}>
                  {t("metrics.sampleSize", { count: item.n ?? item.sample_size ?? 0 })}
                </span>
                {item.insufficient && (
                  <span className={styles.segmentInsufficient}>
                    {t("metrics.insufficientShort")}
                  </span>
                )}
              </div>
            ))}
          </div>
        </div>
      )}

      <p className={styles.note}>
        {t("metrics.method", {
          formula: t(`metrics.formula.${METRIC_FORMULAS[metric.kind]}`),
          min: number(metric.scale_min),
          max: number(metric.scale_max),
          n: number(metric.sample_size),
        })}
      </p>
    </article>
  );
}

function Bar({
  label,
  pct,
  count,
  className,
  locale,
}: {
  label: string;
  pct: number | null | undefined;
  count: number | undefined;
  className: string;
  locale: string;
}) {
  const width = Math.max(0, Math.min(100, pct ?? 0));
  return (
    <div className={styles.barRow}>
      <span>{label}</span>
      <div className={styles.barTrack} aria-hidden="true">
        <div className={`${styles.barFill} ${className}`} style={{ width: `${width}%` }} />
      </div>
      <span>
        {pct === null || pct === undefined
          ? "—"
          : `${formatMetricNumber(locale, pct)}%`}
        {count !== undefined ? ` (${formatMetricNumber(locale, count)})` : ""}
      </span>
    </div>
  );
}

function TrendChart({
  rows,
  locale,
  label,
}: {
  rows: TrendRow[];
  locale: string;
  label: string;
}) {
  const { t } = useTranslation("app");
  if (!rows.length) {
    return (
      <p className={styles.note} role="status">
        {t("metrics.trend.empty")}
      </p>
    );
  }
  const values = rows.map((row) => row.value ?? 0);
  const low = Math.min(...values);
  const high = Math.max(...values);
  const span = high - low || 1;
  const width = 300;
  const height = 100;
  const pad = 10;
  const step = rows.length > 1 ? (width - pad * 2) / (rows.length - 1) : 0;
  const points = rows.map((row, index) => {
    const x = pad + index * step;
    const y = height - pad - ((row.value ?? low) - low) / span * (height - pad * 2);
    return { x, y, row };
  });
  const polyline = points.map((point) => `${point.x},${point.y}`).join(" ");

  return (
    <div>
      <svg
        className={styles.trend}
        viewBox={`0 0 ${width} ${height}`}
        preserveAspectRatio="none"
        role="img"
        aria-label={label}
      >
        <title>{label}</title>
        <line
          x1={pad}
          y1={height - pad}
          x2={width - pad}
          y2={height - pad}
          stroke="#e4dae5"
          strokeWidth="1"
        />
        <polyline className={styles.trendLine} points={polyline} />
        {points.map((point) => (
          <circle
            key={point.row.bucket}
            cx={point.x}
            cy={point.y}
            r={3}
            className={point.row.n < 5 ? styles.trendDotLow : styles.trendDot}
          >
            <title>
              {`${point.row.bucket} · ${formatMetricNumber(locale, point.row.value)} · n=${point.row.n}`}
            </title>
          </circle>
        ))}
      </svg>
      <table className="sr-only">
        <caption>{label}</caption>
        <thead>
          <tr>
            <th>{t("metrics.trend.bucket")}</th>
            <th>{t("metrics.trend.value")}</th>
            <th>{t("metrics.trend.n")}</th>
          </tr>
        </thead>
        <tbody>
          {rows.map((row) => (
            <tr key={row.bucket}>
              <td>{row.bucket}</td>
              <td>{formatMetricNumber(locale, row.value)}</td>
              <td>{row.n}</td>
            </tr>
          ))}
        </tbody>
      </table>
    </div>
  );
}
