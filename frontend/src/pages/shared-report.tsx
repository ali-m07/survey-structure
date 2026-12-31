import Head from "next/head";
import { useEffect, useState } from "react";
import { useTranslation } from "react-i18next";
import { apiClient, SURVEY_API } from "../services/api";

type SharedReport = {
  title: string;
  total_responses: number;
  questions: { text: string; count: number; average?: number; nps?: number }[];
};

export default function PublicReport() {
  const { t, i18n } = useTranslation("survey");
  const [report, setReport] = useState<SharedReport>();
  const [unavailable, setUnavailable] = useState(false);
  useEffect(() => {
    let active = true;
    const token = window.location.hash.slice(1);
    if (!token) { setUnavailable(true); return; }
    void apiClient.request<SharedReport>(`${SURVEY_API}/shared-report/`, "POST", { token }, true)
      .then(data => { if (active) setReport(data); })
      .catch(() => { if (active) setUnavailable(true); });
    return () => { active = false; };
  }, []);
  return <main className="mx-auto max-w-3xl space-y-5 p-6" dir={i18n.dir()}>
    <Head><title>{t("reportShare.title")}</title><meta name="referrer" content="no-referrer" />
      <meta name="robots" content="noindex,nofollow" /></Head>
    {unavailable ? <p role="alert">{t("reportShare.unavailable")}</p> :
      report ? <>
        <h1 className="text-2xl font-bold">{report.title}</h1>
        <p>{t("reportBuilder.total", { count: report.total_responses })}</p>
        <dl className="grid gap-3 sm:grid-cols-2">
          {report.questions.map((item, index) => <div key={index} className="rounded border p-3">
            <dt>{item.text}</dt><dd>{t("reportBuilder.total", { count: item.count })}</dd>
            {item.average != null && <dd>{t("reportBuilder.average", { value: item.average.toFixed(2) })}</dd>}
            {item.nps != null && <dd>NPS {item.nps.toFixed(2)}</dd>}
          </div>)}
        </dl>
      </> : <p role="status">{t("reportShare.loading")}</p>}
  </main>;
}
