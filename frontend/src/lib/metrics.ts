import type { Question, Rules } from "../types/survey";

export type MetricKind = "nps" | "csat" | "ces";
export type MetricDirection = "higher_better" | "lower_better";

export interface MetricConfig {
  kind: MetricKind;
  direction?: MetricDirection;
}

export const METRIC_FORMULAS: Record<MetricKind, string> = {
  nps: "nps_promoter_minus_detractor",
  csat: "csat_top_box",
  ces: "ces_mean",
};

/** Kinds an author may assign per question type; unsupported types get none. */
export function metricKindsFor(questionType: string): MetricKind[] {
  if (questionType === "nps") return ["nps"];
  if (questionType === "rating") return ["csat", "ces"];
  if (questionType === "scale") return ["csat"];
  return [];
}

export function isMetricCompatible(questionType: string): boolean {
  return metricKindsFor(questionType).length > 0;
}

/**
 * Whether the question's numeric bounds satisfy the metric contract:
 * csat needs bounds covering 1..5, ces needs numeric bounds and a direction.
 */
export function metricCompatibleWithRules(question: Question, kind: MetricKind): boolean {
  if (!metricKindsFor(question.question_type).includes(kind)) return false;
  const rules = question.validation_rules || {};
  const min = rules.min ?? (question.question_type === "nps" ? 0 : 1);
  const max = rules.max ?? (question.question_type === "nps" ? 10 : 5);
  if (typeof min !== "number" || typeof max !== "number" || min > max) return false;
  if (kind === "nps") return question.question_type === "nps";
  if (kind === "csat") return min <= 1 && max >= 5;
  if (kind === "ces") return question.question_type === "rating";
  return false;
}

/** Return rules with `metric` replaced (or removed when metric is null). */
export function withMetric(rules: Rules, metric: MetricConfig | null): Rules {
  const next: Rules = { ...(rules || {}) };
  if (metric) next.metric = metric;
  else delete next.metric;
  return next;
}

export function metricDirectionLabelKey(direction?: string): string {
  return direction === "lower_better"
    ? "metrics.direction.lowerBetter"
    : "metrics.direction.higherBetter";
}

export function formatMetricNumber(
  locale: string,
  value: number | null | undefined,
  maximumFractionDigits = 2,
): string {
  if (value === null || value === undefined || Number.isNaN(value)) return "—";
  return new Intl.NumberFormat(locale, { maximumFractionDigits }).format(value);
}

export function formatMetricPercent(
  locale: string,
  value: number | null | undefined,
): string {
  if (value === null || value === undefined || Number.isNaN(value)) return "—";
  const formatted = new Intl.NumberFormat(locale, { maximumFractionDigits: 2 }).format(value);
  return `${formatted}%`;
}

export function formatMetricValue(
  locale: string,
  kind: MetricKind | string,
  value: number | null | undefined,
): string {
  if (value === null || value === undefined) return "—";
  if (kind === "csat") return formatMetricPercent(locale, value);
  return formatMetricNumber(locale, value);
}
