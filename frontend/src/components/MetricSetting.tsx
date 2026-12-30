import { useEffect, useState } from "react";
import { useTranslation } from "react-i18next";
import type { Question, Rules } from "../types/survey";
import {
  isMetricCompatible,
  metricCompatibleWithRules,
  metricKindsFor,
  withMetric,
  type MetricConfig,
  type MetricDirection,
  type MetricKind,
} from "../lib/metrics";

export default function MetricSetting({
  question,
  save,
}: {
  question: Question;
  save: (rules: Rules) => Promise<void>;
}) {
  const { t } = useTranslation("app");
  const rules = question.validation_rules || {};
  const current = rules.metric;
  const kinds = metricKindsFor(question.question_type);
  const [kind, setKind] = useState<string>(current?.kind || "");
  const [direction, setDirection] = useState<string>(current?.direction || "");
  const [busy, setBusy] = useState(false);
  const [failed, setFailed] = useState(false);

  useEffect(() => {
    setKind(current?.kind || "");
    setDirection(current?.direction || "");
  }, [current?.kind, current?.direction, question.id]);

  if (!isMetricCompatible(question.question_type)) return null;

  const apply = async (nextKind: string, nextDirection: string) => {
    setFailed(false);
    let metric: MetricConfig | null = null;
    if (nextKind) {
      metric = { kind: nextKind as MetricKind };
      if (nextKind === "csat") {
        metric.direction = (nextDirection || "higher_better") as MetricDirection;
      } else if (nextKind === "ces") {
        if (!nextDirection) {
          // CES requires an explicit direction; wait for the author to pick one.
          setKind(nextKind);
          setDirection("");
          return;
        }
        metric.direction = nextDirection as MetricDirection;
      }
    }
    setKind(nextKind);
    setDirection(nextDirection);
    setBusy(true);
    try {
      await save(withMetric(rules, metric));
    } catch {
      setFailed(true);
    } finally {
      setBusy(false);
    }
  };

  const showDirection = kind === "csat" || kind === "ces";
  const directionValue = kind === "csat" ? direction || "higher_better" : direction;

  return (
    <div className="space-y-2">
      <label className="block text-sm font-semibold" htmlFor={`metric-kind-${question.id}`}>
        {t("metrics.setting.label")}
      </label>
      <select
        id={`metric-kind-${question.id}`}
        className="border rounded-lg p-2 w-full"
        value={kind}
        disabled={busy}
        onChange={(event) => apply(event.target.value, directionValue)}
      >
        <option value="">{t("metrics.setting.none")}</option>
        {kinds.map((option) => {
          const compatible = metricCompatibleWithRules(question, option);
          return (
            <option key={option} value={option} disabled={!compatible}>
              {t(`metrics.kind.${option}`)}
              {compatible ? "" : ` — ${t("metrics.setting.incompatible")}`}
            </option>
          );
        })}
      </select>
      {showDirection && (
        <label className="block text-sm font-semibold" htmlFor={`metric-direction-${question.id}`}>
          {t("metrics.setting.direction")}
          <select
            id={`metric-direction-${question.id}`}
            className="border rounded-lg p-2 w-full mt-1"
            value={directionValue}
            disabled={busy}
            onChange={(event) => apply(kind, event.target.value)}
          >
            {kind === "ces" && <option value="">{t("metrics.setting.chooseDirection")}</option>}
            <option value="higher_better">{t("metrics.direction.higherBetter")}</option>
            <option value="lower_better">{t("metrics.direction.lowerBetter")}</option>
          </select>
        </label>
      )}
      {kind === "ces" && !directionValue && (
        <p className="text-xs text-amber-800" role="status">
          {t("metrics.setting.directionRequired")}
        </p>
      )}
      <p className="text-xs opacity-70">{t("metrics.setting.help")}</p>
      {failed && (
        <p className="text-xs text-red-700" role="alert">
          {t("metrics.setting.saveFailed")}
        </p>
      )}
    </div>
  );
}
