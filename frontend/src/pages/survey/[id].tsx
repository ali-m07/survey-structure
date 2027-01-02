import { useLocale } from "../../i18n/LocaleProvider";
import LanguageSwitcher from "../../components/LanguageSwitcher";
import { useTranslation } from "react-i18next";
import { useEffect, useMemo, useState } from "react";
import { useRouter } from "next/router";
import { apiClient, SURVEY_API } from "../../services/api";
import { Survey } from "../../types/survey";
import { SurveyRunner } from "../../components/SurveyRunner";
import type { GetServerSideProps } from "next";

export const getServerSideProps: GetServerSideProps = async ({ params, query, res }) => {
  const sources = ["'self'"];
  const id = params?.id;
  if (query.embed === "1" && typeof id === "string" && /^\d+$/.test(id)) {
    try {
      const api = process.env.API_PROXY_URL || "http://localhost:8003";
      const response = await fetch(`${api}${SURVEY_API}/public/surveys/${id}/`, {
        signal: AbortSignal.timeout(3500),
      });
      if (response.ok) {
        const survey: Survey = await response.json();
        const origins: unknown = survey.settings?.embed_origins;
        if (Array.isArray(origins)) {
          sources.push(...origins.slice(0, 20).filter((origin): origin is string =>
            typeof origin === "string" &&
            /^https:\/\/[a-z0-9]+(?:[.-][a-z0-9]+)*(?::[0-9]{1,5})?$/i.test(origin)));
        }
      }
    } catch {
      // An unavailable policy service leaves the survey same-origin only.
    }
  }
  res.setHeader("Content-Security-Policy", `object-src 'none'; base-uri 'self'; frame-ancestors ${sources.join(" ")}`);
  res.setHeader("Cache-Control", "private, no-store");
  return { props: {} };
};
export default function PublicSurvey() {
  const { t } = useTranslation("survey");
  const { direction, locale } = useLocale();
  const router = useRouter();
  const [survey, setSurvey] = useState<Survey>();
  const [error, setError] = useState("");
  const token =
    typeof router.query.token === "string" ? router.query.token : undefined;
  const resumeResponseId =
    typeof router.query.resume === "string" ? router.query.resume : undefined;
  const resumeToken =
    typeof router.query.resume_token === "string" ? router.query.resume_token : undefined;
  const resume = useMemo(
    () =>
      resumeResponseId && resumeToken
        ? { responseId: resumeResponseId, token: resumeToken }
        : undefined,
    [resumeResponseId, resumeToken],
  );
  useEffect(() => {
    if (!router.isReady) return;
    let live = true;
    setError("");
    setSurvey(undefined);
    const record = () => {
      if (!live || !token || document.visibilityState !== "visible") return;
      document.removeEventListener("visibilitychange", record);
      void apiClient.request(`${SURVEY_API}/public/surveys/${router.query.id}/open/`, "POST", { token }, true)
        .catch(() => { /* Completion also records a missing first visit. */ });
    };
    apiClient
      .request<Survey>(
        `${SURVEY_API}/public/surveys/${router.query.id}/${token ? `?token=${encodeURIComponent(token)}` : ""}`,
        "GET",
        undefined,
        true,
      )
      .then((data) => {
        if (!live) return;
        setSurvey(data);
        if (token && !data.settings?.anonymous) {
          document.addEventListener("visibilitychange", record);
          record();
        }
      })
      .catch((e) => {
        if (live) setError(String(e));
      });
    return () => {
      live = false;
      document.removeEventListener("visibilitychange", record);
    };
  }, [router.isReady, router.query.id, token]);
  const stripResume = () => {
    if (!resume || !router.isReady) return;
    const query = { ...router.query };
    delete query.resume;
    delete query.resume_token;
    void router.replace({ pathname: router.pathname, query }, undefined, { shallow: true, scroll: false });
  };
  return (
    <main dir={direction} className="min-h-screen bg-[#f7f5f2] p-4 md:p-8">
      <div className="max-w-3xl mx-auto">
        <div className="flex justify-end mb-4">
          <LanguageSwitcher />
        </div>
        {survey ? (
          <SurveyRunner
            key={`${survey.id}:${token || ""}:${resume?.responseId || ""}`}
            survey={survey}
            token={token}
            invitationToken={token}
            resume={resume}
            onResumed={stripResume}
          />
        ) : (
          <p dir={direction} role="status" className="bg-white p-6 rounded">
            {error || t("loadingSurvey")}
          </p>
        )}
      </div>
    </main>
  );
}
