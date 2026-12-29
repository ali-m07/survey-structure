import Head from "next/head";
import { useTranslation } from "react-i18next";
import { useLocale } from "../../i18n/LocaleProvider";
import { useEffect, useState } from "react";
import { useRouter } from "next/router";
import Link from "next/link";
import { apiClient, SURVEY_API } from "../../services/api";
import { Survey } from "../../types/survey";
import { useAuth } from "../../hooks/useAuth";
import { Webhooks } from "../../components/Webhooks";
import styles from "../../styles/Publish.module.css";

type Report = {
  survey_id: number;
  total_responses: number;
  questions: {
    id: number;
    text: string;
    count: number;
    average?: number;
    nps?: number;
    distribution: Record<string, number>;
    text_insights?: { keywords: {word: string; count: number}[] };
  }[];
};

export default function ManageSurvey() {
  const { t } = useTranslation("app");
  const { t: label } = useTranslation("survey");
  const { locale, direction } = useLocale();
  const router = useRouter();
  const auth = useAuth();
  const id = router.query.id;
  const [survey, setSurvey] = useState<Survey>();
  const canEdit = auth.canEdit && survey?.can_edit === true;
  const [analytics, setAnalytics] = useState<Report>();
  const [refresh, setRefresh] = useState(0);
  const [reportError, setReportError] = useState(false);
  const [copyStatus, setCopyStatus] = useState("");
  const [participants, setParticipants] = useState<any[]>([]);
  const [error, setError] = useState("");
  const [notice, setNotice] = useState("");
  const [busy, setBusy] = useState(false);
  const [start, setStart] = useState("");
  const [end, setEnd] = useState("");
  const [history, setHistory] = useState<any[]>([]);
  const load = async () => {
    if (!id) return;
    try {
      const current = await apiClient.get<Survey>(`${SURVEY_API}/surveys/${id}/`);
      setSurvey(current);
      const list = auth.canEdit && current.can_edit
        ? await apiClient.get<any>(`${SURVEY_API}/participants/?survey=${id}`)
        : [];
      setParticipants(Array.isArray(list) ? list : list.results || []);
    } catch (e) {
      setError(t("common.error"));
    }
  };
  useEffect(() => {
    if (!auth.loading) {
      if (!auth.authenticated) router.replace("/login");
      else load();
    }
  }, [id, auth.loading, auth.authenticated, auth.tenant, auth.canEdit]);
  const action = async (fn: () => Promise<any>) => {
    setBusy(true);
    setError("");
    setNotice("");
    try {
      const result = await fn();
      await load();
      return result;
    } catch (e) {
      setError(t("common.error"));
    } finally {
      setBusy(false);
    }
  };
  const section = router.query.view === "history" ? "history"
    : router.query.view === "report" || !canEdit ? "report" : "publish";
  const base = `${SURVEY_API}/surveys/${id}`;
  const invalidRange = Boolean(start && end && start > end);
  const filters = new URLSearchParams({
    ...(start ? { start } : {}),
    ...(end ? { end } : {}),
  }).toString();
  useEffect(() => {
    if (section !== "report" || !survey || String(survey.id) !== id || invalidRange) return;
    let active = true;
    setAnalytics(undefined);
    setReportError(false);
    apiClient.get<Report>(`${base}/analytics/?${filters}`)
      .then(data => { if (active) setAnalytics(data); })
      .catch(() => { if (active) setReportError(true); });
    return () => { active = false; };
  }, [base, section, survey?.id, id, filters, invalidRange, refresh]);

  if (!survey || String(survey.id) !== id)
    return (
      <main dir={direction} lang={locale} className="p-8">
        {error ? t("common.error") : t("common.loading")}{" "}
        <Link href="/surveys">{t("nav.back")}</Link>
      </main>
    );
  const publicLink = typeof window === "undefined" ? "" : `${window.location.origin}/survey/${id}`;
  const encoded = encodeURIComponent(publicLink);
  const number = new Intl.NumberFormat(locale, { maximumFractionDigits: 1 });
  const shares = [
    ["Telegram", `https://t.me/share/url?url=${encoded}`],
    ["WhatsApp", `https://wa.me/?text=${encoded}`],
    ["LinkedIn", `https://www.linkedin.com/sharing/share-offsite/?url=${encoded}`],
    [t("manage.email"), `mailto:?subject=${encodeURIComponent(survey.title)}&body=${encoded}`],
  ];
  return (
    <main
      dir={direction}
      lang={locale}
      className="min-h-screen bg-[#faf7f2] text-[#322138] break-words [&_a]:text-[#663877] [&_a]:underline [&_button]:disabled:opacity-50 p-4 md:p-8"
    >
      <Head>
        <title>
          {survey.title} | {t("brand")}
        </title>
      </Head>
      <div className={styles.shell}>
        <nav className={styles.nav}>
          <Link href="/surveys">{t("nav.surveys")}</Link>
          {canEdit && <Link href={`/surveys/${id}/edit`}>{t("manage.builder")}</Link>}
          {[
            ...(canEdit ? [["publish", t("manage.publish")]] : []),
            ["report", t("manage.analytics")],
            ["history", t("manage.history")],
          ].map(([key, title]) => (
            <Link key={key} href={`/surveys/${id}?view=${key}`} shallow
              aria-current={section === key ? "page" : undefined}
              onClick={() => {setCopyStatus(""); setNotice("");}}>
              {title}
            </Link>
          ))}
        </nav>
        <header className={styles.header}>
          <div>
            <h1 className="font-bold"><bdi>{survey.title}</bdi></h1>
            {survey.description && <p><bdi>{survey.description}</bdi></p>}
          </div>
          <span>{t(`status.${survey.status}`, {defaultValue: survey.status})}</span>
        </header>
        <dl className={styles.stats}>
          <div><dt>{label("totalSubmissions")}</dt><dd>{number.format(survey.submission_count ?? 0)}</dd></div>
          <div><dt>{label("participantsTotal")}</dt><dd>{number.format(survey.participant_count ?? 0)}</dd></div>
          <div><dt>{label("questionsTotal")}</dt><dd>{number.format(survey.sections.reduce((sum, item) => sum + item.questions.length, 0))}</dd></div>
        </dl>
        {error && (
          <p role="alert" className="text-red-700 bg-white p-4">
            {t("common.error")}
          </p>
        )}
        <p role="status" className="text-[#663877]">
          {busy ? t("common.loading") : notice}
        </p>
        <fieldset disabled={busy} className="space-y-6 min-w-0" aria-busy={busy}>
          {section === "publish" && canEdit && (
            <section className="bg-white rounded-2xl border border-[#ded3df] p-4 sm:p-6 space-y-4">
              <h2 className="text-xl font-bold">{t("manage.publish")}</h2>
              <div className="flex flex-wrap gap-4">
                {survey.status === "draft" && (
                  <button
                    className="bg-[#43264f] hover:bg-[#684079] text-white p-3 rounded-lg"
                    onClick={() =>
                      action(() => apiClient.post(`${base}/publish/`, {}))
                    }
                  >
                    {t("manage.publishFixed")}
                  </button>
                )}
                {survey.status === "active" && (
                  <button
                    className="border p-3 rounded"
                    onClick={() => {
                      if (confirm(t("manage.closeConfirm")))
                        action(() => apiClient.post(`${base}/close/`, {}));
                    }}
                  >
                    {t("manage.close")}
                  </button>
                )}
                <button
                  className="border p-3 rounded"
                  onClick={() =>
                    action(async () => {
                      const copy = await apiClient.post<Survey>(
                        `${base}/duplicate/`,
                        {},
                      );
                      router.push(`/surveys/${copy.id}/edit`);
                    })
                  }
                >
                  {t("manage.duplicate")}
                </button>
              </div>
              {survey.status === "active" &&
                !survey.settings?.invitation_only && (
                  <div className={styles.share}>
                    <label htmlFor="public-url">{t("manage.responseLink")}</label>
                    <div className={styles.linkRow}>
                      <input id="public-url" readOnly dir="ltr" onFocus={event => event.currentTarget.select()}
                        className="border p-3 rounded" value={publicLink}/>
                      <button className="bg-[#43264f] text-white" onClick={async () => {
                        try {
                          await navigator.clipboard.writeText(publicLink);
                          setCopyStatus(label("urlCopied"));
                        } catch {
                          document.getElementById("public-url")?.focus();
                          setCopyStatus(label("copyManually"));
                        }
                      }}>{label("copyPublicUrl")}</button>
                      <a href={publicLink} target="_blank" rel="noopener noreferrer">
                        {t("manage.openPublic")}
                      </a>
                    </div>
                    <p role="status">{copyStatus}</p>
                    <div className={styles.channels}>
                      {shares.map(([name, href]) => (
                        <a key={name} href={href} target="_blank" rel="noopener noreferrer">{name}</a>
                      ))}
                      <button
                        onClick={() =>
                          action(() =>
                            apiClient.download(
                              `${base}/qr/`,
                              `survey-${id}-qr.png`,
                            ),
                          )
                        }
                      >
                        {t("manage.qr")}
                      </button>
                    </div>
                  </div>
                )}
              {survey.settings?.invitation_only && (
                <p>{t("manage.inviteOnly")}</p>
              )}
            </section>
          )}
          {section === "publish" && canEdit && (
            <section className="bg-white rounded-2xl border border-[#ded3df] p-4 sm:p-6 space-y-4">
              <h2 className="text-xl font-bold">{t("manage.invite")}</h2>
              <form
                className="flex flex-wrap gap-3 items-end"
                onSubmit={(e) => {
                  e.preventDefault();
                  const form = new FormData(e.currentTarget);
                  action(() =>
                    apiClient.post(`${SURVEY_API}/participants/`, {
                      survey: survey.id,
                      email: form.get("email"),
                      is_anonymous: form.get("anonymous") === "on",
                    }),
                  );
                }}
              >
                <label>
                  {t("manage.email")}
                  <input
                    name="email"
                    type="email"
                    required
                    className="border p-2 block rounded-lg max-w-full"
                  />
                </label>
                <label>
                  <input name="anonymous" type="checkbox" />{" "}
                  {t("manage.anonymous")}
                </label>
                <button className="border p-3 rounded">
                  {t("manage.addParticipant")}
                </button>
              </form>
              <div className="space-y-3">
                {participants.map((p) => (
                  <div key={p.id} className="border p-3 rounded space-y-2">
                    <p>
                      {p.email} ·{" "}
                      {p.completed_at
                        ? t("manage.completed")
                        : p.delivery_status
                          ? t(`status.${p.delivery_status}`, {
                              defaultValue: p.delivery_status,
                            })
                          : t("manage.registered")}
                    </p>
                    <button
                      className="border p-2 rounded"
                      onClick={() =>
                        action(async () => {
                          const result = await apiClient.post<any>(
                            `${SURVEY_API}/participants/${p.id}/send_invitation/`,
                            {},
                          );
                          setNotice(
                            t("manage.delivery", {
                              status: t(`status.${result.status}`, {
                                defaultValue: result.status,
                              }),
                            }),
                          );
                        })
                      }
                    >
                      {t("manage.send")}
                    </button>
                    {p.token && (
                      <label className="block text-sm">
                        {t("manage.personalLink")}
                        <input
                          className="border p-2 w-full"
                          readOnly dir="ltr" onFocus={(event) => event.currentTarget.select()}
                          value={
                            typeof window === "undefined"
                              ? ""
                              : `${window.location.origin}/survey/${id}?token=${encodeURIComponent(p.token)}`
                          }
                        />
                      </label>
                    )}
                  </div>
                ))}
              </div>
            </section>
          )}
          {section === "report" && <section className="bg-white rounded-2xl border border-[#ded3df] p-4 sm:p-6 space-y-4">
            <h2 className="text-xl font-bold">{t("manage.analytics")}</h2>
            <div className="flex flex-wrap gap-3 items-end">
              <label>
                {t("manage.startDate")}
                <input
                  type="date"
                  value={start}
                  max={end || undefined}
                  onChange={(e) => {
                    setStart(e.target.value);
                    setAnalytics(undefined);
                  }}
                  className="border p-2 block rounded-lg max-w-full"
                />
              </label>
              <label>
                {t("manage.endDate")}
                <input
                  type="date"
                  value={end}
                  min={start || undefined}
                  aria-invalid={invalidRange}
                  onChange={(e) => {
                    setEnd(e.target.value);
                    setAnalytics(undefined);
                  }}
                  className="border p-2 block rounded-lg max-w-full"
                />
              </label>
            </div>
            {invalidRange && (
              <p role="alert" className="text-red-700">
                {t("manage.startDate")} &le; {t("manage.endDate")}
              </p>
            )}
            <button
              disabled={invalidRange}
              className="bg-[#43264f] text-white p-3 rounded-lg"
              onClick={() => setRefresh(value => value + 1)}
            >
              {t("manage.getReport")}
            </button>
            <div className="flex flex-wrap gap-4">
              {["csv", "xlsx", "pdf"].map((format) => (
                <button
                  key={format}
                  disabled={invalidRange}
                  className="border rounded-lg px-4 py-3 hover:bg-[#faf7f2]"
                  onClick={() =>
                    action(() =>
                      apiClient.download(
                        `${base}/export/?format=${format}&${filters}`,
                        `survey-${id}.${format}`,
                      ),
                    )
                  }
                >
                  {t("manage.export", { format: format.toUpperCase() })}
                </button>
              ))}
            </div>
            {!invalidRange && reportError && <p role="alert">{t("common.error")}</p>}
            {!invalidRange && !reportError && !analytics && <p role="status">{t("common.loading")}</p>}
            {analytics && analytics.survey_id === survey.id && (
              <>
                <p>
                  {t("manage.responseCount", {
                    count: analytics.total_responses,
                  })}
                </p>
                {analytics.total_responses === 0 && <p>{label("emptyReport")}</p>}
                <div className={styles.charts}>
                {analytics.questions.map(q => (
                  <article key={q.id} className="border p-4 rounded">
                    <h3 className="font-bold">{q.text}</h3>
                    <p>
                      {t("manage.count", { count: q.count })}
                      {q.average !== undefined
                        ? t("manage.average", { value: number.format(q.average) })
                        : ""}
                      {q.nps !== undefined ? ` · NPS: ${number.format(q.nps)}` : ""}
                    </p>
                    {Boolean(q.text_insights?.keywords.length) && (
                      <p className="text-sm">
                        {t("manage.keywords")}{" "}
                        {q.text_insights?.keywords
                          .map(({word, count}) => `${word}: ${count}`)
                          .join(" · ")}
                      </p>
                    )}
                    <div className="space-y-2">
                      {Object.entries(q.distribution || {}).map(
                        ([label, count]) => (
                          <div key={label}>
                            <div className="flex justify-between gap-3">
                              <span className="break-all">{label}</span>
                              <span>{String(count)}</span>
                            </div>
                            <progress
                              className="w-full accent-[#663877]"
                              aria-label={label}
                              value={Number(count)}
                              max={Math.max(1, q.count)}
                            />
                          </div>
                        ),
                      )}
                    </div>
                  </article>
                ))}
                </div>
              </>
            )}
          </section>}
          {section === "history" && <section className="bg-white p-4 sm:p-6 rounded-2xl border border-[#ded3df] space-y-3">
            <h2 className="text-xl font-bold">{t("manage.history")}</h2>
            <button
              onClick={() =>
                action(async () =>
                  setHistory(await apiClient.get(`${base}/history/`)),
                )
              }
            >
              {t("manage.getHistory")}
            </button>
            {history.map((event) => (
              <p key={event.id}>
                {t(`history.${event.action}`, { defaultValue: event.action })} ·{" "}
                {new Date(event.created_at).toLocaleString(
                  locale === "fa"
                    ? "fa-IR"
                    : locale === "fr"
                      ? "fr-FR"
                      : "en-GB",
                )}
              </p>
            ))}
          </section>}
          {section === "publish" && canEdit && <Webhooks surveyId={survey.id} />}
        </fieldset>
      </div>
    </main>
  );
}
