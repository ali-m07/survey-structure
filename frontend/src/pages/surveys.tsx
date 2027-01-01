import Head from "next/head";
import Link from "next/link";
import { useRouter } from "next/router";
import React, { FormEvent, useEffect, useState } from "react";
import { useTranslation } from "react-i18next";
import { useAuth } from "../hooks/useAuth";
import { useLocale } from "../i18n/LocaleProvider";
import { apiClient, SURVEY_API } from "../services/api";
import { Survey } from "../types/survey";
import SpacePanel, { canEditSpace, useSpaces } from "../components/SpacePanel";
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
  const { spaces, reloadSpaces, spacesFailed } = useSpaces();
  const spaceParam = router.query.space;
  const selected = typeof spaceParam === "string" && /^(none|[1-9]\d*)$/.test(spaceParam)
    ? spaceParam : "all";
  const [moving, setMoving] = useState<Survey>();
  const [moveError, setMoveError] = useState("");
  const [notice, setNotice] = useState("");
  const dialog = React.useRef<HTMLDialogElement>(null);
  const [surveys, setSurveys] = useState<Survey[]>([]);
  const [error, setError] = useState("");
  const [busy, setBusy] = useState(false);
  const [editing, setEditing] = useState<number>();
  const [createOpen, setCreateOpen] = useState(false);
  const [createWithAI, setCreateWithAI] = useState(false);
  const [layout, setLayout] = useState<"grid" | "list">("grid");
  const [search, setSearch] = useState("");
  const [status, setStatus] = useState("");
  const [page, setPage] = useState(1);
  const [loading, setLoading] = useState(true);

  const selectSpace = (space: string) => {
    const query = { ...router.query };
    if (space === "all") delete query.space;
    else query.space = space;
    void router.replace({ pathname: "/surveys", query }, undefined, { shallow: true, scroll: false });
    setPage(1);
    setNotice("");
    setStatus("");
  };
  const showCreate = (intent?: "1" | "ai") => {
    const query = { ...router.query };
    if (intent) query.new = intent;
    else delete query.new;
    void router.replace({ pathname: "/surveys", query }, undefined, { shallow: true, scroll: false });
  };
  const spaceName = (id?: number | null) => id == null
    ? t("surveys.unassigned")
    : spaces.find((space) => space.id === id)?.name ?? t("surveys.spaceUnavailable");
  const canCreate = canEditSpace(auth.canEdit, spaces, selected);
  const writableSpaces = spaces.filter(space => canEditSpace(auth.canEdit, spaces, String(space.id)));
  const spaceOptions = <>
    {(!moving || auth.isAdmin || moving.created_by_id === String(auth.user?.id)) &&
      <option value="none">{t("surveys.unassigned")}</option>}
    {writableSpaces.map((space) => <option key={space.id} value={space.id}>{space.name}</option>)}
  </>;
  const moveSurvey = async (event: FormEvent<HTMLFormElement>) => {
    event.preventDefault();
    if (!moving || busy || !canEditSpace(auth.canEdit, spaces, String(moving.space ?? "none"))) return;
    const destination = new FormData(event.currentTarget).get("space");
    const space = destination === "none" ? null : Number(destination);
    if (!canEditSpace(auth.canEdit, spaces, String(destination))) return;
    if (space === (moving.space ?? null)) {
      dialog.current?.close();
      return;
    }
    setBusy(true);
    setMoveError("");
    try {
      await apiClient.post(`${SURVEY_API}/surveys/${moving.id}/move/`, { space });
      setSurveys((items) => items.map((item) => item.id === moving.id ? { ...item, space } : item));
      setNotice(t("surveys.moved", { title: moving.title, space: spaceName(space) }));
      dialog.current?.close();
    } catch {
      setMoveError(t("surveys.moveFailed"));
      void reloadSpaces();
    } finally {
      setBusy(false);
    }
  };
  useEffect(() => {
    if (moving) dialog.current?.showModal();
  }, [moving]);

  const scoped = surveys.filter(survey =>
    selected === "all" || String(survey.space ?? "none") === selected);
  const statuses = Array.from(new Set(scoped.map(survey => survey.status)));
  const matching = scoped.filter(survey =>
    `${survey.title} ${survey.description || ""}`.toLocaleLowerCase(locale)
      .includes(search.trim().toLocaleLowerCase(locale)));
  const filtered = matching.filter(survey => !status || survey.status === status);
  const number = new Intl.NumberFormat(locale);
  const resetFilters = () => { setSearch(""); setStatus(""); setPage(1); };
  const totalPages = Math.max(1, Math.ceil(filtered.length / PAGE_SIZE));
  const currentPage = Math.min(page, totalPages);
  const pageItems = filtered.slice((currentPage - 1) * PAGE_SIZE, currentPage * PAGE_SIZE);

  const loadVersion = React.useRef(0);
  const load = async () => {
    const version = ++loadVersion.current;
    setLoading(true);
    try {
      const data = await apiClient.get<Survey[] | { results: Survey[] }>(
        `${SURVEY_API}/surveys/`,
      );
      if (version !== loadVersion.current) return;
      setSurveys(Array.isArray(data) ? data : data.results);
      setError("");
    } catch {
      if (version === loadVersion.current) setError(t("common.error"));
    } finally {
      if (version === loadVersion.current) setLoading(false);
    }
  };

  const createSurvey = async (title: string, description: string, ai: boolean, space: number | null) => {
    const created = await apiClient.post<Survey>(`${SURVEY_API}/surveys/`, {
      title: title.trim(),
      description,
      space,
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
    setSurveys([]);
    setEditing(undefined);
    setMoving(undefined);
    resetFilters();
    void load();
    return () => { ++loadVersion.current; };
  }, [auth.loading, auth.authenticated, auth.tenant]);

  useEffect(() => {
    if (!router.isReady) return;
    const intent = typeof router.query.new === "string" ? router.query.new : "";
    setCreateOpen(intent === "1" || intent === "ai");
    setCreateWithAI(intent === "ai");
  }, [router.isReady, router.query.new]);

  const submitCreate = async (event: FormEvent<HTMLFormElement>) => {
    event.preventDefault();
    if (busy || !canCreate) return;
    const form = new FormData(event.currentTarget);
    if (!canEditSpace(auth.canEdit, spaces, String(form.get("space")))) return;
    setBusy(true);
    setError("");
    try {
      await createSurvey(
        String(form.get("title") || "").trim(),
        String(form.get("description") || ""),
        createWithAI,
        form.get("space") === "none" ? null : Number(form.get("space")),
      );
    } catch {
      setError(t("common.error"));
    } finally {
      setBusy(false);
    }
  };

  const duplicate = async (survey: Survey) => {
    if (busy || !canEditSpace(auth.canEdit, spaces, String(survey.space ?? "none"))) return;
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

        <div className={styles.workspace}>
        <aside className={styles.sidebar}>
        <div className={styles.filterRow}>
          <label className={styles.fieldLabel}>
            {t("surveys.organization")}
            <select
              value={auth.tenant || ""}
              onChange={(event) => {
                void router.replace("/surveys", undefined, { shallow: true });
                auth.switchTenant(event.target.value);
              }}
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

        <SpacePanel spaces={spaces} reloadSpaces={reloadSpaces} failed={spacesFailed} surveys={surveys}
          selected={selected} onSelect={selectSpace} />
        </aside>
        <div className={styles.content}>
        <header className={styles.hero}>
          <div>
            <h1>{t("surveys.galleryTitle")}</h1>
            <p>{t("surveys.galleryDescription")}</p>
          </div>
          {canCreate && (
            <div className={styles.heroActions}>
              <button
                type="button"
                className={styles.primaryButton}
                onClick={() => showCreate("1")}
              >
                <span aria-hidden="true" className={styles.plus}>+</span>{t("surveys.startBlank")}
              </button>
              <button
                type="button"
                className={styles.secondaryButton}
                disabled={busy}
                onClick={() => showCreate("ai")}
              >
                {t("surveys.startAI")}
              </button>
            </div>
          )}
        </header>

        {error && <p role="alert" className={styles.alert}>{error}</p>}

        {canCreate && createOpen && (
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
              <label className={styles.fieldLabel}>
                {t("surveys.destination")}
                <select key={selected} name="space" className={styles.control}
                  defaultValue={selected === "all" ? "none" : selected} disabled={busy} required>
                  {selected !== "none" && selected !== "all" && !spaces.some((s) => String(s.id) === selected) &&
                    <option value={selected} disabled>{t("surveys.spaceUnavailable")}</option>}
                  {spaceOptions}
                </select>
              </label>
              <div className={styles.formActions}>
                <button type="submit" disabled={busy} className={styles.primaryButton}>
                  {t("surveys.create")}
                </button>
                <button
                  type="button"
                  disabled={busy}
                  className={styles.quietButton}
                  onClick={() => showCreate()}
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
          <div className={styles.layouts}>
            {(["grid", "list"] as const).map(mode =>
              <button key={mode} type="button" aria-label={t(`surveys.layout.${mode}`)}
                title={t(`surveys.layout.${mode}`)} aria-pressed={layout === mode}
                onClick={() => setLayout(mode)}>
                <svg viewBox="0 0 24 24" width="19" height="19" fill="none" stroke="currentColor" strokeWidth="1.8" aria-hidden="true">
                  {mode === "grid" ? <path d="M3 3h7v7H3zM14 3h7v7h-7zM3 14h7v7H3zM14 14h7v7h-7z"/> :
                    <path d="M3 5h3m3 0h12M3 12h3m3 0h12M3 19h3m3 0h12"/>}
                </svg>
              </button>)}
          </div>
        </div>
        {!loading && (statuses.length > 0 || status) && (
          <div className={styles.filters} role="group" aria-label={t("surveys.statusFilter")}>
            {["", ...statuses].map(value => (
              <button key={value} type="button" aria-pressed={status === value}
                onClick={() => { setStatus(value); setPage(1); }}>
                {value ? t(`status.${value}`, { defaultValue: value }) : t("surveys.allStatuses")}
                <span>{number.format(value ? matching.filter(item => item.status === value).length : matching.length)}</span>
              </button>
            ))}
            {(search || status) && <button type="button" onClick={resetFilters}>{t("surveys.clearFilters")}</button>}
          </div>
        )}
        <div className={styles.metaRow}>
          <span>{t("surveys.galleryCount", { count: filtered.length })}</span>
          <bdi>{selected === "all" ? auth.tenant : spaceName(selected === "none" ? null : Number(selected))}</bdi>
        </div>

        {notice && <p role="status" className={styles.notice}>{notice}</p>}
        <dialog ref={dialog} className={styles.moveDialog} aria-labelledby="move-title"
          onCancel={(event) => { if (busy) event.preventDefault(); }}
          onClose={() => setMoving(undefined)}>
          {moving && <form className={styles.createForm} onSubmit={moveSurvey}>
            <h2 id="move-title">{t("surveys.move")}</h2>
            <strong dir="auto">{moving.title}</strong>
            <label className={styles.fieldLabel}>
              {t("surveys.destination")}
              <select name="space" className={styles.control} required disabled={busy} defaultValue="">
                <option value="" disabled>{t("surveys.chooseSpace")}</option>
                {spaceOptions}
              </select>
            </label>
            <p className={styles.summary}>{t("surveys.moveHelp")}</p>
            {moveError && <p role="alert" className={styles.alert}>{moveError}</p>}
            <div className={styles.formActions}>
              <button type="submit" className={styles.primaryButton} disabled={busy}>{t("surveys.move")}</button>
              <button type="button" className={styles.quietButton} disabled={busy}
                onClick={() => dialog.current?.close()}>{t("surveys.cancel")}</button>
            </div>
          </form>}
        </dialog>
        <section className={styles.gallery} data-layout={layout} aria-label={t("nav.surveys")}>
          {pageItems.map((survey) => {
            const canEdit = canEditSpace(auth.canEdit, spaces, String(survey.space ?? "none"));
            const coverClass = [styles.cover, styles[COVER_VARIANTS[survey.id % COVER_VARIANTS.length]]]
              .filter(Boolean)
              .join(" ");
            const statusClass = survey.status === "active" ? styles.statusActive : survey.status === "draft" ? styles.statusDraft : "";
            return (
              <article key={survey.id} className={styles.card}>
                <div className={coverClass}>
                  <span className={`${styles.status} ${statusClass}`}>
                    {t(`status.${survey.status}`, { defaultValue: survey.status })}
                  </span>
                </div>
                {editing === survey.id && canEdit && survey.status === "draft" ? (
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
                    <div className={styles.spaceLine}>
                      <span>
                        <svg viewBox="0 0 24 24" fill="none" stroke="currentColor" strokeWidth="1.7" aria-hidden="true">
                          <path d="M3 7a2 2 0 0 1 2-2h5l2 2h7a2 2 0 0 1 2 2v9a2 2 0 0 1-2 2H5a2 2 0 0 1-2-2zM3 10h18" />
                        </svg>
                        <bdi>{spaceName(survey.space)}</bdi>
                      </span>
                      {canEdit && writableSpaces.length > 0 && <button type="button" className={styles.quietButton} disabled={busy}
                        aria-haspopup="dialog" aria-label={t("surveys.moveNamed", { title: survey.title })}
                        onClick={() => { setMoveError(""); setMoving(survey); }}>
                        {t("surveys.move")}
                      </button>}
                    </div>
                    <h2><Link href={canEdit && survey.status === "draft" ? `/surveys/${survey.id}/edit` : `/surveys/${survey.id}${canEdit ? "" : "?view=report"}`}><bdi>{survey.title}</bdi></Link></h2>
                    {survey.description && <p className={styles.description}>{survey.description}</p>}
                    <p className={styles.summary}>
                      {t("surveys.summary", {
                        status: t(`status.${survey.status}`, { defaultValue: survey.status }),
                        count: survey.submission_count || 0,
                      })}
                    </p>
                    <div className={styles.cardActions}>
                      {canEdit && survey.status === "draft" && (
                        <button
                          type="button"
                          disabled={busy}
                          className={styles.secondaryButton}
                          onClick={() => setEditing(survey.id)}
                        >
                          {t("surveys.editDetails")}
                        </button>
                      )}
                      {canEdit && survey.status !== "draft" && (
                        <button
                          type="button"
                          disabled={busy}
                          className={styles.primaryButton}
                          onClick={() => void duplicate(survey)}
                        >
                          {t("manage.duplicate")}
                        </button>
                      )}
                      {canEdit && survey.status === "draft" && (
                        <Link className={styles.actionLink} href={`/surveys/${survey.id}/edit`}>
                          {t("manage.builder")}
                        </Link>
                      )}
                      <Link className={styles.actionLink} href={`/surveys/${survey.id}${canEdit ? "" : "?view=report"}`}>
                        {canEdit ? t("surveys.publishReport") : t("surveys.report")}
                      </Link>
                    </div>
                  </div>
                )}
              </article>
            );
          })}
          {!loading && !error && !pageItems.length && (
            <div className={styles.emptyState} role="status">
              <strong>{search || status ? t("surveys.noMatches") : t("surveys.empty")}</strong>
              {canCreate && !search && !status && (
                <button
                  type="button"
                  className={styles.primaryButton}
                  onClick={() => showCreate("1")}
                >
                  <span aria-hidden="true" className={styles.plus}>+</span>{t("surveys.startBlank")}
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
        </div>
      </div>
    </main>
  );
}
