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
          <label className="grid gap-2 rounded-2xl border border-[#e3dce5] bg-white p-5">
            <span className="text-sm font-semibold">
              {t("metrics.surveySelect.label")}
            </span>
            <select
              className="min-h-12 w-full rounded-xl border border-[#cdbccf] bg-[#faf8fb] px-3"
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
              <Link className="inline-flex min-h-11 items-center rounded-xl bg-[#482c50] px-4 text-white" href={`/surveys/${selectedSurvey.id}`}>
                {t("metrics.drillDown")}
              </Link>
            </p>
          </>
        )}
        {selected && !loading && !error && !selectedSurvey && (
          <p role="alert">{t("metrics.surveySelect.notFound")}</p>
        )}
        {!selected && surveys.map((s) => (
          <article key={s.id} className="bg-white p-6 rounded-2xl border border-[#e3dce5]">
            <h2 className="text-lg font-semibold">{s.title}</h2>
            <p>
              {t("analytics.responses", { count: s.submission_count || 0 })}
            </p>
            <button type="button" className="mt-3 min-h-11 rounded-xl bg-[#f3ebf6] px-4 font-semibold text-[#482c50]"
              onClick={() => choose(String(s.id))}>{t("analytics.open")}</button>
          </article>
        ))}
      </div>
    </main>
  );
}
