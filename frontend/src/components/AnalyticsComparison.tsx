import { useEffect, useState } from "react";
import { useTranslation } from "react-i18next";
import { useLocale } from "../i18n/LocaleProvider";
import { apiClient } from "../services/api";

type Comparison = {
  waves: number[];
  heatmap: { unit: string; question_id: number; question: string; average: number }[];
  comparison: { question_id: number; question: string; previous: number; current: number; delta: number }[];
};

export default function AnalyticsComparison({ base }: { base: string }) {
  const { t } = useTranslation("survey", { keyPrefix: "cohortComparison" });
  const { locale } = useLocale();
  const [report, setReport] = useState<Comparison>();
  const [failed, setFailed] = useState(false);
  useEffect(() => {
    let active = true;
    setReport(undefined);
    setFailed(false);
    apiClient.get<Comparison>(base + "/analytics/comparison/")
      .then(data => { if (active) setReport(data); })
      .catch(() => { if (active) setFailed(true); });
    return () => { active = false; };
  }, [base]);

  const number = new Intl.NumberFormat(locale, { maximumFractionDigits: 2 });
  const units = Array.from(new Set(report?.heatmap.map(cell => cell.unit)));
  const questions = Array.from(new Map(report?.heatmap.map(cell => [cell.question_id, cell.question])));
  const averages = new Map(report?.heatmap.map(cell => [JSON.stringify([cell.question_id, cell.unit]), cell.average]));
  return (
    <section className="space-y-3 rounded-xl border p-4">
      <h3 className="font-semibold">{t("title")}</h3>
      <p className="text-sm">{t("scope")}</p>
      {failed && <p role="alert">{t("error")}</p>}
      {!failed && !report && <p role="status">{t("loading")}</p>}
      {report && !report.comparison.length && !units.length && <p>{t("empty")}</p>}
      {!!units.length && <div className="overflow-x-auto">
        <table className="w-full border-collapse text-start">
          <caption className="text-start font-semibold">{t("heatmap", { wave: number.format(report!.waves[0]) })}</caption>
          <thead><tr><th scope="col">{t("question")}</th>{units.map(unit => <th key={unit} scope="col">{unit}</th>)}</tr></thead>
          <tbody>{questions.map(([id, question]) => {
            const values = units.map(unit => averages.get(JSON.stringify([id, unit])));
            const scores = values.filter((value): value is number => value !== undefined);
            const low = Math.min(...scores);
            const high = Math.max(...scores);
            return <tr key={id}><th scope="row" className="p-2 text-start">{question}</th>
              {units.map((unit, index) => {
                const value = values[index];
                const intensity = value === undefined || high === low ? 0 : (value - low) / (high - low);
                return <td key={unit} className="p-2 text-center text-slate-950"
                  style={{ backgroundColor: value === undefined ? undefined : `rgba(14,116,144,${0.08 + 0.29 * intensity})` }}>
                  {value === undefined ? "—" : number.format(value)}
                </td>;
              })}
            </tr>;
          })}</tbody>
        </table>
      </div>}
      {!!report?.comparison.length && <div className="overflow-x-auto">
        <table className="w-full border-collapse text-start">
          <caption className="text-start font-semibold">{t("waves")}</caption>
          <thead><tr><th scope="col">{t("question")}</th>
            <th scope="col">{t("version", { wave: number.format(report.waves[1]) })}</th>
            <th scope="col">{t("version", { wave: number.format(report.waves[0]) })}</th>
            <th scope="col">{t("change")}</th></tr></thead>
          <tbody>{report.comparison.map(row => <tr key={row.question_id}>
            <th scope="row" className="p-2 text-start">{row.question}</th>
            <td className="p-2 text-center">{number.format(row.previous)}</td>
            <td className="p-2 text-center">{number.format(row.current)}</td>
            <td className="p-2 text-center">{row.delta > 0 ? "+" : ""}{number.format(row.delta)}</td>
          </tr>)}</tbody>
        </table>
      </div>}
    </section>
  );
}
