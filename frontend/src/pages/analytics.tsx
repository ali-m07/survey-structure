import InsightsNav from "../components/InsightsNav";
import Head from "next/head";
import { useRouter } from "next/router";
import { useEffect, useState } from "react";
import { useTranslation } from "react-i18next";
import { useLocale } from "../i18n/LocaleProvider";
import Link from "next/link";
import { useSurveys } from "../hooks/useSurvey";
import MetricDashboard from "../components/MetricDashboard";
import AIInsights from "../components/AIInsights";

export default function Analytics() {
  const { t } = useTranslation("app");
  const { locale, direction } = useLocale();
  const router = useRouter();
  const { surveys, error, loading } = useSurveys();
  const [selected, setSelected] = useState("");

  useEffect(() => {
    const query = router.query.survey;
    const value = Array.isArray(query) ? query[0] : query;
    if (value) setSelected(value);
  }, [router.query.survey]);

  const selectedSurvey = surveys.find((survey) => String(survey.id) === selected);

  const choose = (value: string) => {
    setSelected(value);
    const query = { ...router.query };
    if (value) query.survey = value;
    else delete query.survey;
    void router.replace({ pathname: router.pathname, query }, undefined, {
      shallow: true,
    });
  };

  return (
    <main dir={direction} lang={locale} className="min-h-screen bg-[#f7f5f2] p-4 text-[#34223a] md:p-8">
      <Head>
        <title>
          {t("analytics.title")} | {t("brand")}
        </title>
      </Head>
      <div className="max-w-5xl mx-auto space-y-4">
        <InsightsNav current="analytics" />
        <h1 className="text-3xl font-bold">{t("analytics.title")}</h1>
        {error && <p role="alert">{t("common.error")}</p>}
        {loading && <p>{t("common.loading")}</p>}
        {!loading && !error && !surveys.length && <p>{t("surveys.empty")}</p>}
        {!loading && !error && surveys.length > 0 && (
          <label className="flex flex-col gap-1 max-w-md">
            <span className="text-sm font-semibold">
              {t("metrics.surveySelect.label")}
            </span>
            <select
              className="border rounded-lg p-2 bg-white"
              value={selected}
              onChange={(event) => choose(event.target.value)}
            >
              <option value="">{t("metrics.surveySelect.placeholder")}</option>
              {surveys.map((survey) => (
                <option key={survey.id} value={survey.id}>
                  {survey.title}
                </option>
              ))}
            </select>
          </label>
        )}
        {selected && selectedSurvey && (
          <>
            <MetricDashboard surveyId={selectedSurvey.id} />
            <AIInsights surveyId={selectedSurvey.id} />
            <p>
              <Link href={`/surveys/${selectedSurvey.id}`}>
                {t("metrics.drillDown")}
              </Link>
            </p>
          </>
        )}
        {selected && !loading && !error && !selectedSurvey && (
          <p role="alert">{t("metrics.surveySelect.notFound")}</p>
        )}
        {surveys.map((s) => (
          <article key={s.id} className="bg-white p-6 rounded-2xl border border-[#e3dce5]">
            <h2>{s.title}</h2>
            <p>
              {t("analytics.responses", { count: s.submission_count || 0 })}
            </p>
            <Link href={`/surveys/${s.id}`}>{t("analytics.open")}</Link>
          </article>
        ))}
      </div>
    </main>
  );
}
