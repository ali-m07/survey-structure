import Head from "next/head";
import Link from "next/link";
import { useRouter } from "next/router";
import React, { FormEvent, useEffect, useState } from "react";
import { useTranslation } from "react-i18next";
import { useAuth } from "../hooks/useAuth";
import { useLocale } from "../i18n/LocaleProvider";
import { apiClient, SURVEY_API } from "../services/api";
import { Survey } from "../types/survey";
import styles from "./Surveys.module.css";

const PAGE_SIZE = 8;
const COVER_VARIANTS = [
  "",
  "coverOne",
  "coverTwo",
  "coverThree",
] as const;

export default function Surveys() {
  const { t } = useTranslation("app");
  const { locale, direction } = useLocale();
  const router = useRouter();
  const auth = useAuth();
  const [surveys, setSurveys] = useState<Survey[]>([]);
  const [error, setError] = useState("");
  const [busy, setBusy] = useState(false);
  const [editing, setEditing] = useState<number>();
  const [createOpen, setCreateOpen] = useState(false);
  const [createWithAI, setCreateWithAI] = useState(false);
  const [search, setSearch] = useState("");
  const [status, setStatus] = useState("");
  const [page, setPage] = useState(1);
  const [loading, setLoading] = useState(true);

  const statuses = Array.from(new Set(surveys.map((survey) => survey.status)));
  const filtered = surveys.filter((survey) => {
    const matchesStatus = !status || survey.status === status;
    const text = `${survey.title} ${survey.description || ""}`.toLocaleLowerCase(locale);
    return matchesStatus && text.includes(search.trim().toLocaleLowerCase(locale));
  });
  const totalPages = Math.max(1, Math.ceil(filtered.length / PAGE_SIZE));
  const currentPage = Math.min(page, totalPages);
  const pageItems = filtered.slice((currentPage - 1) * PAGE_SIZE, currentPage * PAGE_SIZE);

  const load = async () => {
    setLoading(true);
    try {
      const data = await apiClient.get<Survey[] | { results: Survey[] }>(
        `${SURVEY_API}/surveys/`,
      );
      setSurveys(Array.isArray(data) ? data : data.results);
      setError("");
    } catch {
      setError(t("common.error"));
    } finally {
      setLoading(false);
    }
  };

  const createSurvey = async (title: string, description: string, ai: boolean) => {
    const created = await apiClient.post<Survey>(`${SURVEY_API}/surveys/`, {
      title: title.trim(),
      description,
      settings: { language: locale },
    });
    const destination = `/surveys/${created.id}/edit${ai ? "?ai=1" : ""}`;
    await router.push(destination);
  };

  useEffect(() => {
    if (auth.loading) return;
    if (!auth.authenticated) {
      void router.replace("/login");
      return;
    }
    void load();
  }, [auth.loading, auth.authenticated, auth.tenant]);

  useEffect(() => {
    if (!router.isReady) return;
    const intent = typeof router.query.new === "string" ? router.query.new : "";
    if (intent === "1" || intent === "ai") {
      setCreateOpen(true);
      setCreateWithAI(intent === "ai");
    }
  }, [router.isReady, router.query.new]);

  const submitCreate = async (event: FormEvent<HTMLFormElement>) => {
    event.preventDefault();
    if (busy) return;
    const form = new FormData(event.currentTarget);
    setBusy(true);
    setError("");
    try {
      await createSurvey(
        String(form.get("title") || "").trim(),
        String(form.get("description") || ""),
        createWithAI,
      );
    } catch {
      setError(t("common.error"));
    } finally {
      setBusy(false);
    }
  };

  const duplicate = async (survey: Survey) => {
    if (busy) return;
    setBusy(true);
    setError("");
    try {
      const copy = await apiClient.post<Survey>(
        `${SURVEY_API}/surveys/${survey.id}/duplicate/`,
        {},
      );
      await router.push(`/surveys/${copy.id}/edit`);
    } catch {
      setError(t("common.error"));
    } finally {
      setBusy(false);
    }
  };

  return (
    <main dir={direction} lang={locale} className={styles.page}>
      <Head>
        <title>{`${t("nav.surveys")} | ${t("brand")}`}</title>
      </Head>
      <div className={styles.shell}>
        <nav className={styles.nav} aria-label={t("nav.workspace")}>
          <strong className={styles.brand}>{t("brand")}</strong>
          <Link href="/workspace">{t("nav.workspace")}</Link>
          <Link href="/analytics">{t("nav.analytics")}</Link>
          <Link href="/templates">{t("nav.templates")}</Link>
          {auth.isAdmin && <Link href="/team">{t("surveys.members")}</Link>}
          <button type="button" className={styles.quietButton} onClick={() => auth.logout()}>
            {t("nav.logout")}
          </button>
        </nav>

        <header className={styles.hero}>
          <div className={styles.heroCopy}>
            <p className={styles.eyebrow}>{t("brand")}</p>
            <h1>{t("surveys.galleryTitle")}</h1>
            <p>{t("surveys.galleryDescription")}</p>
          </div>
          {auth.canEdit && (
            <div className={styles.heroActions}>
              <button
                type="button"
                className={styles.primaryButton}
                onClick={() => {
                  setCreateOpen(true);
                  void router.replace("/surveys?new=1", undefined, { shallow: true });
                }}
              >
                {t("surveys.startBlank")}
              </button>
              <button
                type="button"
                className={styles.secondaryButton}
                disabled={busy}
                onClick={() => void router.push("/surveys?new=ai")}
              >
                {t("surveys.startAI")}
              </button>
            </div>
          )}
        </header>

        <div className={styles.filterRow}>
          <label className={styles.fieldLabel}>
            {t("surveys.organization")}
            <select
              value={auth.tenant || ""}
              onChange={(event) => auth.switchTenant(event.target.value)}
              className={styles.control}
              disabled={auth.loading || !auth.memberships.length}
            >
              {auth.memberships.map((membership) => (
                <option key={membership.tenant_id} value={membership.tenant_id}>
                  {membership.tenant_id}
                </option>
              ))}
            </select>
          </label>
          <span className={styles.summary}>
            {auth.isAdmin
              ? t("roles.admin")
              : auth.canEdit
                ? t("roles.editor")
                : t("roles.viewer")}
          </span>
        </div>

        {error && <p role="alert" className={styles.alert}>{error}</p>}

        {auth.canEdit && createOpen && (
          <section className={styles.createPanel} aria-labelledby="create-survey-heading">
            <h2 id="create-survey-heading">
              {createWithAI ? t("surveys.startAI") : t("surveys.new")}
            </h2>
            <form className={styles.createForm} onSubmit={submitCreate}>
              <label className={styles.fieldLabel}>
                {t("surveys.title")}
                <input
                  name="title"
                  autoFocus
                  required
                  pattern={String.raw`.*\S.*`}
                  disabled={busy}
                  className={styles.control}
                />
              </label>
              <label className={styles.fieldLabel}>
                {t("surveys.description")}
                <textarea name="description" disabled={busy} className={styles.control} />
              </label>
              <div className={styles.formActions}>
                <button type="submit" disabled={busy} className={styles.primaryButton}>
                  {t("surveys.create")}
                </button>
                <button
                  type="button"
                  disabled={busy}
                  className={styles.quietButton}
                  onClick={() => {
                    setCreateOpen(false);
                    setCreateWithAI(false);
                    void router.replace("/surveys", undefined, { shallow: true });
                  }}
                >
                  {t("surveys.cancel")}
                </button>
              </div>
            </form>
          </section>
        )}

        <div className={styles.toolbar}>
          <label className={styles.fieldLabel}>
            {t("surveys.search")}
            <span className={styles.searchWrap}>
              <svg className={styles.searchIcon} viewBox="0 0 24 24" fill="none" aria-hidden="true">
                <circle cx="10.8" cy="10.8" r="6.8" stroke="currentColor" strokeWidth="1.7" />
                <path d="m16 16 4.4 4.4" stroke="currentColor" strokeWidth="1.7" strokeLinecap="round" />
              </svg>
              <input
                type="search"
                value={search}
                onChange={(event) => {
                  setSearch(event.target.value);
                  setPage(1);
                }}
                className={`${styles.control} ${styles.controlSearch}`}
              />
            </span>
          </label>
          {statuses.length > 1 && (
            <label className={styles.fieldLabel}>
              {t("surveys.statusFilter")}
              <select
                className={styles.control}
                value={status}
                onChange={(event) => {
                  setStatus(event.target.value);
                  setPage(1);
                }}
              >
                <option value="">{t("surveys.allStatuses")}</option>
                {statuses.map((value) => (
                  <option key={value} value={value}>
                    {t(`status.${value}`, { defaultValue: value })}
                  </option>
                ))}
              </select>
            </label>
          )}
        </div>

        <div className={styles.metaRow}>
          <span>{t("surveys.galleryCount", { count: filtered.length })}</span>
          <span>{t("surveys.organization")}: {auth.tenant}</span>
        </div>

        <section className={styles.gallery} aria-label={t("nav.surveys")}>
          {pageItems.map((survey, index) => {
            const coverClass = [styles.cover, styles[COVER_VARIANTS[index % COVER_VARIANTS.length]]]
              .filter(Boolean)
              .join(" ");
            const statusClass = survey.status === "active" ? styles.statusActive : styles.statusDraft;
            return (
              <article key={survey.id} className={styles.card}>
                <div className={coverClass} aria-hidden="true">
                  <span className={`${styles.status} ${statusClass}`}>
                    {t(`status.${survey.status}`, { defaultValue: survey.status })}
                  </span>
                </div>
                {editing === survey.id && auth.canEdit && survey.status === "draft" ? (
                  <form
                    className={`${styles.cardBody} ${styles.createForm}`}
                    onSubmit={async (event) => {
                      event.preventDefault();
                      if (busy) return;
                      const fields = new FormData(event.currentTarget);
                      setBusy(true);
                      setError("");
                      try {
                        const updated = await apiClient.patch<Survey>(
                          `${SURVEY_API}/surveys/${survey.id}/`,
                          {
                            title: String(fields.get("title") || "").trim(),
                            description: String(fields.get("description") || ""),
                          },
                        );
                        setSurveys((items) => items.map((item) => item.id === survey.id ? updated : item));
                        setEditing(undefined);
                      } catch {
                        setError(t("common.error"));
                      } finally {
                        setBusy(false);
                      }
                    }}
                  >
                    <label className={styles.fieldLabel}>
                      {t("surveys.title")}
                      <input
                        name="title"
                        autoFocus
                        required
                        pattern={String.raw`.*\S.*`}
                        defaultValue={survey.title}
                        disabled={busy}
                        className={styles.control}
                      />
                    </label>
                    <label className={styles.fieldLabel}>
                      {t("surveys.description")}
                      <textarea
                        name="description"
                        defaultValue={survey.description}
                        disabled={busy}
                        className={styles.control}
                      />
                    </label>
                    <div className={styles.formActions}>
                      <button type="submit" disabled={busy} className={styles.primaryButton}>
                        {t("surveys.save")}
                      </button>
                      <button type="button" disabled={busy} className={styles.quietButton} onClick={() => setEditing(undefined)}>
                        {t("surveys.cancel")}
                      </button>
                    </div>
                  </form>
                ) : (
                  <div className={styles.cardBody}>
                    <h2>{survey.title}</h2>
                    {survey.description && <p className={styles.description}>{survey.description}</p>}
                    <p className={styles.summary}>
                      {t("surveys.summary", {
                        status: t(`status.${survey.status}`, { defaultValue: survey.status }),
                        count: survey.submission_count || 0,
                      })}
                    </p>
                    <div className={styles.cardActions}>
                      {auth.canEdit && survey.status === "draft" && (
                        <button
                          type="button"
                          disabled={busy}
                          className={styles.secondaryButton}
                          onClick={() => setEditing(survey.id)}
                        >
                          {t("surveys.editDetails")}
                        </button>
                      )}
                      {auth.canEdit && survey.status !== "draft" && (
                        <button
                          type="button"
                          disabled={busy}
                          className={styles.primaryButton}
                          onClick={() => void duplicate(survey)}
                        >
                          {t("manage.duplicate")}
                        </button>
                      )}
                      {auth.canEdit && survey.status === "draft" && (
                        <Link className={styles.actionLink} href={`/surveys/${survey.id}/edit`}>
                          {t("manage.builder")}
                        </Link>
                      )}
                      <Link className={styles.actionLink} href={`/surveys/${survey.id}`}>
                        {auth.canEdit ? t("surveys.publishReport") : t("surveys.report")}
                      </Link>
                    </div>
                  </div>
                )}
              </article>
            );
          })}
          {!loading && !pageItems.length && (
            <div className={styles.emptyState} role="status">
              <strong>{surveys.length ? t("surveys.noMatches") : t("surveys.empty")}</strong>
              {auth.canEdit && !surveys.length && (
                <button
                  type="button"
                  className={styles.primaryButton}
                  onClick={() => setCreateOpen(true)}
                >
                  {t("surveys.startBlank")}
                </button>
              )}
            </div>
          )}
        </section>

        {totalPages > 1 && (
          <nav className={styles.pagination} aria-label={t("pagination.label")}>
            <button
              type="button"
              className={styles.secondaryButton}
              disabled={currentPage <= 1}
              onClick={() => setPage(currentPage - 1)}
            >
              {t("pagination.previous")}
            </button>
            <span aria-live="polite">{t("pagination.page", { current: currentPage, total: totalPages })}</span>
            <button
              type="button"
              className={styles.secondaryButton}
              disabled={currentPage >= totalPages}
              onClick={() => setPage(currentPage + 1)}
            >
              {t("pagination.next")}
            </button>
          </nav>
        )}

        {loading && <p role="status" className={styles.summary}>{t("common.loading")}</p>}
      </div>
    </main>
  );
}
