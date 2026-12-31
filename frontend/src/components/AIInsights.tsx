import { useMemo, useState } from "react";
import { useTranslation } from "react-i18next";
import { useLocale } from "../i18n/LocaleProvider";
import { apiClient } from "../services/api";
import { useSurvey } from "../hooks/useSurvey";
import { Question } from "../types/survey";

type TranslateResult = {
  status: string;
  error?: string;
  method?: string;
  translations?: Record<string, Record<string, string>>;
  suggestion?: boolean;
  notice?: string;
};

type ClusterResult = {
  status: string;
  error?: string;
  method?: string;
  ai?: boolean;
  note?: string;
  clusters?: {
    label: string;
    answer_ids: number[];
    evidence: { answer_id: number; quote: string }[];
  }[];
  keywords?: { word: string; count: number }[];
};

type SummarizeResult = {
  status: string;
  error?: string;
  method?: string;
  generated?: boolean;
  summary?: string;
  disclaimer?: string;
  total_responses?: number;
  evidence?: { question_id: number; question: string; count: number }[];
};

type Outcome<T> = { state: "idle" | "loading" } | { state: "done"; data: T } | { state: "error" };

const LOCALES = ["fa", "en", "fr"] as const;

export default function AIInsights({ surveyId }: { surveyId: number }) {
  const { t } = useTranslation("app");
  const { locale } = useLocale();
  const { survey } = useSurvey(String(surveyId));
  const [open, setOpen] = useState(false);
  const [translate, setTranslate] = useState<Outcome<TranslateResult>>({ state: "idle" });
  const [cluster, setCluster] = useState<Outcome<ClusterResult>>({ state: "idle" });
  const [summarize, setSummarize] = useState<Outcome<SummarizeResult>>({ state: "idle" });
  const [targets, setTargets] = useState<string[]>(["en"]);
  const [questionId, setQuestionId] = useState("");

  const questions = useMemo(
    () => (survey?.sections || []).flatMap((section) => section.questions || []),
    [survey],
  );
  const textQuestions = questions.filter((question: Question) => question.question_type === "text");

  const run = async <T,>(feature: string, body: unknown, apply: (data: T) => void) => {
    setOutcome(feature, { state: "loading" });
    try {
      const data = await apiClient.post<T>(`/api/v1/survey/surveys/${surveyId}/ai/${feature}/`, body);
      apply(data);
    } catch (error) {
      setOutcome(feature, { state: "error" });
    }
  };

  const setOutcome = (feature: string, outcome: Outcome<never>) => {
    if (feature === "translate") setTranslate(outcome as Outcome<TranslateResult>);
    if (feature === "cluster") setCluster(outcome as Outcome<ClusterResult>);
    if (feature === "summarize") setSummarize(outcome as Outcome<SummarizeResult>);
  };

  const suggestTranslations = () =>
    run<TranslateResult>(
      "translate",
      {
        texts: Object.fromEntries(
          questions.map((question: Question) => [String(question.id), question.question_text]),
        ),
        target_locales: targets,
      },
      (data) => setTranslate({ state: "done", data }),
    );

  const clusterAnswers = () =>
    run<ClusterResult>("cluster", { question: Number(questionId) }, (data) =>
      setCluster({ state: "done", data }),
    );

  const summarizeResponses = () =>
    run<SummarizeResult>("summarize", {}, (data) => setSummarize({ state: "done", data }));

  const toggleLocale = (value: string) =>
    setTargets((current) =>
      current.includes(value) ? current.filter((item) => item !== value) : [...current, value],
    );

  return (
    <section className="rounded-xl border p-4 space-y-3">
      <button
        type="button"
        className="font-semibold"
        aria-expanded={open}
        onClick={() => setOpen(!open)}
      >
        {t("aiInsights.title")}
      </button>
      {open && (
        <div className="space-y-6" dir={locale === "fa" ? "rtl" : "ltr"}>
          <p className="text-sm">{t("aiInsights.scope")}</p>

          <div className="space-y-2">
            <h4 className="font-semibold">{t("aiInsights.translate.title")}</h4>
            <div className="flex flex-wrap gap-3 items-center">
              {LOCALES.map((value) => (
                <label key={value} className="flex items-center gap-1 text-sm">
                  <input
                    type="checkbox"
                    checked={targets.includes(value)}
                    onChange={() => toggleLocale(value)}
                  />
                  {value}
                </label>
              ))}
              <button
                type="button"
                className="border rounded-lg px-3 py-1 bg-white disabled:opacity-50"
                disabled={!targets.length || !questions.length}
                onClick={suggestTranslations}
              >
                {t("aiInsights.translate.action")}
              </button>
            </div>
            {translate.state === "loading" && <p role="status">{t("common.loading")}</p>}
            {translate.state === "error" && (
              <p role="alert">{t("aiInsights.unavailable")}</p>
            )}
            {translate.state === "done" && (
              <div className="space-y-2">
                <p className="text-sm">{t("aiInsights.translate.notice")}</p>
                <ul className="text-sm space-y-2">
                  {Object.entries(translate.data.translations || {}).map(([key, byLocale]) => (
                    <li key={key}>
                      <span className="font-semibold">{key}</span>
                      <ul>
                        {Object.entries(byLocale).map(([loc, text]) => (
                          <li key={loc}>
                            {loc}: {text}
                          </li>
                        ))}
                      </ul>
                    </li>
                  ))}
                </ul>
              </div>
            )}
          </div>

          <div className="space-y-2">
            <h4 className="font-semibold">{t("aiInsights.cluster.title")}</h4>
            <div className="flex flex-wrap gap-2 items-center">
              <select
                className="border rounded-lg p-1 bg-white"
                value={questionId}
                onChange={(event) => setQuestionId(event.target.value)}
              >
                <option value="">{t("aiInsights.cluster.select")}</option>
                {textQuestions.map((question: Question) => (
                  <option key={question.id} value={question.id}>
                    {question.question_text}
                  </option>
                ))}
              </select>
              <button
                type="button"
                className="border rounded-lg px-3 py-1 bg-white disabled:opacity-50"
                disabled={!questionId}
                onClick={clusterAnswers}
              >
                {t("aiInsights.cluster.action")}
              </button>
            </div>
            {cluster.state === "loading" && <p role="status">{t("common.loading")}</p>}
            {cluster.state === "error" && <p role="alert">{t("aiInsights.unavailable")}</p>}
            {cluster.state === "done" && (
              <div className="space-y-2 text-sm">
                <p>
                  {cluster.data.method === "keyword_frequency"
                    ? t("aiInsights.cluster.fallback")
                    : t("aiInsights.cluster.method")}
                </p>
                {cluster.data.method === "keyword_frequency" && (
                  <p>{(cluster.data.keywords || []).map((item) => `${item.word} (${item.count})`).join(", ")}</p>
                )}
                <ul className="space-y-2">
                  {(cluster.data.clusters || []).map((item) => (
                    <li key={item.label}>
                      <span className="font-semibold">{item.label}</span>
                      <ul>
                        {item.evidence.map((evidence) => (
                          <li key={evidence.answer_id}>
                            #{evidence.answer_id}: {evidence.quote}
                          </li>
                        ))}
                      </ul>
                    </li>
                  ))}
                </ul>
              </div>
            )}
          </div>

          <div className="space-y-2">
            <h4 className="font-semibold">{t("aiInsights.summarize.title")}</h4>
            <button
              type="button"
              className="border rounded-lg px-3 py-1 bg-white"
              onClick={summarizeResponses}
            >
              {t("aiInsights.summarize.action")}
            </button>
            {summarize.state === "loading" && <p role="status">{t("common.loading")}</p>}
            {summarize.state === "error" && <p role="alert">{t("aiInsights.unavailable")}</p>}
            {summarize.state === "done" && (
              <div className="space-y-2 text-sm">
                <p>{summarize.data.summary}</p>
                <p>{t("aiInsights.summarize.evidence")}</p>
                <ul>
                  {(summarize.data.evidence || []).map((item) => (
                    <li key={item.question_id}>
                      {item.question} — {t("analytics.responses", { count: item.count })}
                    </li>
                  ))}
                </ul>
                <p className="text-xs">{summarize.data.disclaimer}</p>
              </div>
            )}
          </div>
        </div>
      )}
    </section>
  );
}
