import Head from "next/head";
import { useRouter } from "next/router";
import { useEffect, useState } from "react";
import { useTranslation } from "react-i18next";
import { SurveyRunner } from "../../../components/SurveyRunner";
import { languages, useLocale, type Locale } from "../../../i18n/LocaleProvider";
import { apiClient, SURVEY_API } from "../../../services/api";
import type { Survey } from "../../../types/survey";

export default function PreviewPage() {
  const { query } = useRouter();
  const id = query.id;
  const { t } = useTranslation("survey");
  const { direction } = useLocale();
  const [survey, setSurvey] = useState<Survey>();
  const [language, setLanguage] = useState<Locale>("fa");
  const [error, setError] = useState(false);

  useEffect(() => {
    if (typeof id !== "string" || !/^\d+$/.test(id)) return;
    let active = true;
    setSurvey(undefined);
    setError(false);
    apiClient.get<Survey>(SURVEY_API + "/surveys/" + id + "/")
      .then(data => {
        if (!active) return;
        if (!data.can_edit) {
          setError(true);
          return;
        }
        setLanguage(data.settings?.language || "fa");
        setSurvey(data);
      })
      .catch(() => { if (active) setError(true); });
    return () => { active = false; };
  }, [id]);

  return (
    <main dir={direction} className="min-h-screen bg-[#f7f5f2] p-4 md:p-8">
      <Head><title>{t("preview")} · {survey?.title || ""}</title></Head>
      <div className="mx-auto max-w-3xl">
        {error ? <p role="alert">{t("previewUnavailable")}</p> :
          !survey ? <p role="status">{t("loading")}</p> : (
          <>
            <div className="mb-4 flex flex-wrap items-center justify-between gap-3">
              <strong>{t("preview")}</strong>
              <label className="flex items-center gap-2">
                {t("language")}
                <select value={language} onChange={event => setLanguage(event.target.value as Locale)}>
                  {languages.map(item => <option key={item.code} value={item.code}>{item.label}</option>)}
                </select>
              </label>
            </div>
            <SurveyRunner key={survey.id} survey={survey} preview previewLanguage={language} />
          </>
        )}
      </div>
    </main>
  );
}
