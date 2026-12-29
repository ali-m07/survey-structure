import Head from "next/head";
import { useTranslation } from "react-i18next";
import { useLocale } from "../i18n/LocaleProvider";
import React, { useEffect, useState } from "react";
import Link from "next/link";
import { useRouter } from "next/router";
import { apiClient, SURVEY_API } from "../services/api";
import { Survey } from "../types/survey";
import { useAuth } from "../hooks/useAuth";
export default function Surveys() {
  const { t } = useTranslation("app");
  const { locale, direction } = useLocale();
  const router = useRouter();
  const auth = useAuth();
  const [surveys, setSurveys] = useState<Survey[]>([]);
  const [error, setError] = useState("");
  const [busy, setBusy] = useState(false);
  const [editing, setEditing] = useState<number>();
  const [search, setSearch] = useState("");
  const [status, setStatus] = useState("");
  const statuses = Array.from(new Set(surveys.map((survey) => survey.status)));
  const [page, setPage] = useState(1);
  const [loading, setLoading] = useState(true);
  const filtered = surveys.filter((survey) =>
    (!status || survey.status === status) &&
    `${survey.title} ${survey.description || ""}`
      .toLocaleLowerCase(locale)
      .includes(search.trim().toLocaleLowerCase(locale)),
  );
  const totalPages = Math.max(1, Math.ceil(filtered.length / 8));
  const currentPage = Math.min(page, totalPages);
  const load = async () => {
    setEditing(undefined);
    setLoading(true);
    try {
      const data = await apiClient.get<Survey[] | { results: Survey[] }>(
        `${SURVEY_API}/surveys/`,
      );
      setSurveys(Array.isArray(data) ? data : data.results);
      setStatus("");
      setPage(1);
      setError("");
    } catch (e) {
      setError(t("common.error"));
    } finally {
      setLoading(false);
    }
  };
  useEffect(() => {
    if (!auth.loading) {
      if (!auth.authenticated) router.replace("/login");
      else {
        load();
      }
    }
  }, [auth.loading, auth.authenticated, auth.tenant]);
  return (
    <main
      dir={direction}
      lang={locale}
      className="min-h-screen bg-[#faf7f2] text-[#322138] [&_a]:focus-visible:outline [&_button]:focus-visible:outline [&_button]:disabled:opacity-50 p-4 md:p-8"
    >
      <Head>
        <title>
          {t("nav.surveys")} | {t("brand")}
        </title>
      </Head>
      <div className="max-w-5xl mx-auto space-y-6">
        <nav className="flex flex-wrap gap-4 items-center border-b border-[#ded3df] pb-4 text-sm font-medium [&_a]:hover:underline">
          <strong className="me-auto text-xl text-[#663877]">{t("brand")}</strong>
          <Link href="/workspace">{t("nav.workspace")}</Link>
          <Link href="/analytics">{t("nav.analytics")}</Link>
          <Link href="/templates">{t("nav.templates")}</Link>
          <button onClick={() => auth.logout()}>{t("nav.logout")}</button>
        </nav>
        <h1 className="text-3xl font-bold">{t("nav.surveys")}</h1>
        <div className="flex flex-wrap items-center gap-4">
          <label className="flex flex-wrap items-center gap-2 min-w-0">
            {t("surveys.organization")}
            <select
              value={auth.tenant || ""}
              onChange={(e) => auth.switchTenant(e.target.value)}
              className="border p-2 rounded-lg bg-white max-w-full"
              disabled={auth.loading || !auth.memberships.length}
            >
              {auth.memberships.map((membership) => (
                <option key={membership.tenant_id} value={membership.tenant_id}>
                  {membership.tenant_id}
                </option>
              ))}
            </select>
          </label>
          <span className="text-sm text-slate-600">
            {auth.isAdmin
              ? t("roles.admin")
              : auth.canEdit
                ? t("roles.editor")
                : t("roles.viewer")}
          </span>
          {auth.isAdmin && <Link href="/team">{t("surveys.members")}</Link>}
        </div>
        {error && (
          <p role="alert" className="text-red-700 bg-white p-4">
            {t("common.error")}
          </p>
        )}
        {auth.canEdit && (
          <form
            className="bg-white p-5 rounded-2xl border border-[#ded3df] space-y-3"
            onSubmit={async (e) => {
              e.preventDefault();
              setBusy(true);
              const form = new FormData(e.currentTarget);
              try {
                const s = await apiClient.post<Survey>(
                  `${SURVEY_API}/surveys/`,
                  {
                    title: String(form.get("title")).trim(),
                    description: form.get("description"),
                    settings: { language: locale },
                  },
                );
                router.push(`/surveys/${s.id}/edit`);
              } catch (e) {
                setError(t("common.error"));
              } finally {
                setBusy(false);
              }
            }}
          >
            <h2 className="text-xl font-semibold">{t("surveys.new")}</h2>
            <label className="block">
              {t("surveys.title")}
              <input
                name="title"
                pattern={String.raw`.*\S.*`}
                required
                className="block border border-[#cbbacf] p-3 rounded-lg w-full mt-1 focus:ring-2 focus:ring-[#9159aa]"
              />
            </label>
            <label className="block">
              {t("surveys.description")}
              <textarea
                name="description"
                className="block border border-[#cbbacf] p-3 rounded-lg w-full mt-1 focus:ring-2 focus:ring-[#9159aa]"
              />
            </label>
            <button
              disabled={busy}
              className="bg-[#43264f] hover:bg-[#684079] text-white px-5 py-3 rounded-lg"
            >
              {t("surveys.create")}
            </button>
          </form>
        )}
        <div className="grid gap-4 sm:grid-cols-[1fr_auto] items-end">
          <label className="block space-y-2">
            {t("surveys.search")}
            <input
              type="search"
              value={search}
              onChange={(event) => {
                setSearch(event.target.value);
                setPage(1);
              }}
              className="block border border-[#cbbacf] p-3 rounded-lg w-full bg-white focus:ring-2 focus:ring-[#9159aa]"
            />
          </label>
          {statuses.length > 1 && (
            <select
              aria-label={t("surveys.statusFilter")}
              className="border border-[#cbbacf] rounded-lg bg-white p-3 focus:ring-2 focus:ring-[#9159aa]"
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
          )}
        </div>
        <div className="grid md:grid-cols-2 gap-4">
          {filtered.slice((currentPage - 1) * 8, currentPage * 8).map((s) => (
            <article
              key={s.id}
              className="bg-white p-5 rounded-2xl border border-[#ded3df] flex flex-col gap-3 min-w-0"
            >
              {editing === s.id && auth.canEdit && s.status === "draft" ? (
                <form
                  className="space-y-3"
                  onSubmit={async (event) => {
                    event.preventDefault();
                    if (busy) return;
                    const fields = new FormData(event.currentTarget);
                    setBusy(true);
                    setError("");
                    try {
                      const updated = await apiClient.patch<Survey>(
                        `${SURVEY_API}/surveys/${s.id}/`,
                        {
                          title: String(fields.get("title")).trim(),
                          description: fields.get("description"),
                        },
                      );
                      setSurveys((items) => items.map((item) => item.id === s.id ? updated : item));
                      setEditing(undefined);
                    } catch {
                      setError(t("common.error"));
                    } finally {
                      setBusy(false);
                    }
                  }}
                >
                  <label className="block">
                    {t("surveys.title")}
                    <input name="title" autoFocus required pattern={String.raw`.*\S.*`}
                      defaultValue={s.title} disabled={busy} className="block w-full rounded-lg border p-3" />
                  </label>
                  <label className="block">
                    {t("surveys.description")}
                    <textarea name="description" defaultValue={s.description} disabled={busy}
                      className="block w-full rounded-lg border p-3" />
                  </label>
                  <div className="flex gap-3">
                    <button disabled={busy} className="rounded-lg bg-[#43264f] px-4 py-3 text-white">
                      {t("surveys.save")}
                    </button>
                    <button type="button" disabled={busy} onClick={() => setEditing(undefined)}>
                      {t("surveys.cancel")}
                    </button>
                  </div>
                </form>
              ) : (
                <>
                  <h2 className="text-xl font-semibold break-words">{s.title}</h2>
                  <p className="break-words text-[#6e5a70]">{s.description}</p>
                  <p className="text-sm text-[#6e5a70]">
                    {t("surveys.summary", {
                      status: t(`status.${s.status}`, { defaultValue: s.status }),
                      count: s.submission_count || 0,
                    })}
                  </p>
                  <div className="mt-auto flex flex-wrap gap-3 [&_a]:rounded-lg [&_a]:bg-[#f3ebf6] [&_a]:px-4 [&_a]:py-3 [&_a]:font-medium [&_a]:text-[#663877] [&_a]:hover:bg-[#e9deef]">
                    {auth.canEdit && s.status === "draft" && (
                      <button disabled={busy} className="rounded-lg border px-4 py-3"
                        onClick={() => setEditing(s.id)}>
                        {t("surveys.editDetails")}
                      </button>
                    )}
                    {auth.canEdit && s.status !== "draft" && (
                      <button disabled={busy} className="rounded-lg bg-[#43264f] px-4 py-3 text-white"
                        onClick={async () => {
                          if (busy) return;
                          setBusy(true);
                          setError("");
                          try {
                            const copy = await apiClient.post<Survey>(`${SURVEY_API}/surveys/${s.id}/duplicate/`, {});
                            await router.push(`/surveys/${copy.id}/edit`);
                          } catch {
                            setError(t("common.error"));
                          } finally {
                            setBusy(false);
                          }
                        }}>
                        {t("manage.duplicate")}
                      </button>
                    )}
                    {auth.canEdit && s.status === "draft" && (
                      <Link href={`/surveys/${s.id}/edit`}>
                        {t("manage.builder")}
                      </Link>
                    )}
                    <Link href={`/surveys/${s.id}`}>
                      {auth.canEdit
                        ? t("surveys.publishReport")
                        : t("surveys.report")}
                    </Link>
                  </div>
                </>
              )}
            </article>
          ))}
        </div>
        {!loading && !!surveys.length && !filtered.length && (
          <p role="status">{t("surveys.noMatches")}</p>
        )}
        {totalPages > 1 && (
          <nav
            aria-label={t("pagination.label")}
            className="flex flex-wrap gap-4 items-center"
          >
            <button
              disabled={currentPage <= 1}
              onClick={() => setPage(currentPage - 1)}
            >
              {t("pagination.previous")}
            </button>
            <span aria-live="polite">
              {t("pagination.page", {
                current: currentPage,
                total: totalPages,
              })}
            </span>
            <button
              disabled={currentPage >= totalPages}
              onClick={() => setPage(currentPage + 1)}
            >
              {t("pagination.next")}
            </button>
          </nav>
        )}
        {loading && <p role="status">{t("common.loading")}</p>}
        {!auth.loading && !loading && !surveys.length && !error && (
          <p>{t("surveys.empty")}</p>
        )}
      </div>
    </main>
  );
}
