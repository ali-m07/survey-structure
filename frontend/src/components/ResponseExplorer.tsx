import { useCallback, useEffect, useMemo, useState } from "react";
import { useTranslation } from "react-i18next";
import { apiClient, SURVEY_API } from "../services/api";
import { useLocale } from "../i18n/LocaleProvider";
import { useSurvey } from "../hooks/useSurvey";
import type { Question } from "../types/survey";
import {
  EMPTY_FILTERS,
  EXPLORER_LANGUAGES,
  EXPLORER_OPERATORS,
  filtersToQuery,
  filtersToSavedPayload,
  formatAnswerDisplay,
  nextSort,
  normalizeFilterState,
  shortQuestionLabel,
  type ExplorerAnswer,
  type ExplorerFilters,
  type FilterOperator,
  type NormalizedFilters,
} from "../lib/responseExplorer";
import styles from "./ResponseExplorer.module.css";

type ExplorerQuestion = {
  id: number;
  question_text: string;
  question_type: string;
  options?: string[];
};

type Participant = {
  id: number;
  email: string;
  is_anonymous?: boolean;
};

type ResponseRow = {
  id: number;
  response_id: string | null;
  submitted_at: string;
  participant: Participant | null;
  language: string | null;
  revision: number | null;
  answers: ExplorerAnswer[];
};

type ResponsesPage = {
  count: number;
  page: number;
  per_page: number;
  pages: number;
  results: ResponseRow[];
};

type SavedView = {
  id: number;
  name: string;
  filters: NormalizedFilters | Record<string, unknown>;
  columns: string[];
  shared: boolean;
  created_by_id: string | null;
  created_at: string;
  updated_at: string;
};

type CrossTabCell = {
  row_label: string;
  col_label: string;
  count: number | null;
  row_pct: number | null;
  col_pct: number | null;
  suppressed: boolean;
};

type CrossTab = {
  row_question: { id: number; text: string; type: string };
  col_question: { id: number; text: string; type: string };
  total_responses: number;
  denominators: {
    responses: number;
    answered_row: number;
    answered_col: number;
    answered_both: number;
  };
  suppressed: boolean;
  minimum_sample_size: number;
  row_labels?: string[];
  col_labels?: string[];
  row_totals?: Record<string, number>;
  col_totals?: Record<string, number>;
  cells: CrossTabCell[];
};

const CROSS_TAB_TYPES = new Set([
  "single_choice",
  "multiple_choice",
  "scale",
  "boolean",
  "rating",
  "nps",
]);

const PER_PAGE = 25;

export default function ResponseExplorer({
  surveyId,
  refreshKey,
}: {
  surveyId: number;
  refreshKey?: number;
}) {
  const { t } = useTranslation("app");
  const { locale, direction } = useLocale();
  const { survey } = useSurvey(String(surveyId));
  const [tab, setTab] = useState<"responses" | "crosstab">("responses");
  const [filters, setFilters] = useState<ExplorerFilters>(() => normalizeFilterState(EMPTY_FILTERS));
  const [sort, setSort] = useState<{ sort: string; order: "asc" | "desc" }>({
    sort: "submitted_at",
    order: "desc",
  });
  const [page, setPage] = useState(1);
  const [data, setData] = useState<ResponsesPage>();
  const [loading, setLoading] = useState(false);
  const [failed, setFailed] = useState(false);
  const [selected, setSelected] = useState<ResponseRow>();
  const [detail, setDetail] = useState<ResponseRow>();
  const [detailFailed, setDetailFailed] = useState(false);
  const [views, setViews] = useState<SavedView[]>([]);
  const [selectedView, setSelectedView] = useState("");
  const [viewName, setViewName] = useState("");
  const [viewShared, setViewShared] = useState(false);
  const [viewMessage, setViewMessage] = useState("");
  const [viewFailed, setViewFailed] = useState(false);
  const [exporting, setExporting] = useState(false);
  const [exportFailed, setExportFailed] = useState(false);
  const [rowQuestion, setRowQuestion] = useState("");
  const [colQuestion, setColQuestion] = useState("");
  const [crossTab, setCrossTab] = useState<CrossTab>();
  const [crossLoading, setCrossLoading] = useState(false);
  const [crossFailed, setCrossFailed] = useState(false);

  const questions: ExplorerQuestion[] = useMemo(
    () =>
      (survey?.sections || []).flatMap((section) =>
        (section.questions || []).map((question: Question) => ({
          id: question.id,
          question_text: question.question_text,
          question_type: question.question_type,
          options: question.options,
        })),
      ),
    [survey],
  );

  const crossQuestions = useMemo(
    () => questions.filter((question) => CROSS_TAB_TYPES.has(question.question_type)),
    [questions],
  );

  const query = useMemo(() => filtersToQuery(filters), [filters]);

  const loadViews = useCallback(async () => {
    try {
      const rows = await apiClient.get<SavedView[]>(`${SURVEY_API}/surveys/${surveyId}/views/`);
      setViews(Array.isArray(rows) ? rows : []);
    } catch {
      setViews([]);
    }
  }, [surveyId]);

  useEffect(() => {
    void loadViews();
  }, [loadViews, refreshKey]);

  useEffect(() => {
    if (tab !== "responses") return;
    let active = true;
    setLoading(true);
    setFailed(false);
    const params = new URLSearchParams(query);
    params.set("page", String(page));
    params.set("per_page", String(PER_PAGE));
    params.set("sort", sort.sort);
    params.set("order", sort.order);
    apiClient
      .get<ResponsesPage>(`${SURVEY_API}/surveys/${surveyId}/responses/?${params.toString()}`)
      .then((response) => {
        if (active) setData(response);
      })
      .catch(() => {
        if (active) {
          setData(undefined);
          setFailed(true);
        }
      })
      .finally(() => {
        if (active) setLoading(false);
      });
    return () => {
      active = false;
    };
  }, [surveyId, tab, query, page, sort.sort, sort.order, refreshKey]);

  useEffect(() => {
    if (tab !== "crosstab") return;
    if (!rowQuestion || !colQuestion || rowQuestion === colQuestion) {
      setCrossTab(undefined);
      setCrossFailed(false);
      return;
    }
    let active = true;
    setCrossLoading(true);
    setCrossFailed(false);
    const params = new URLSearchParams(query);
    params.set("row", rowQuestion);
    params.set("col", colQuestion);
    apiClient
      .get<CrossTab>(`${SURVEY_API}/surveys/${surveyId}/cross-tab/?${params.toString()}`)
      .then((response) => {
        if (active) setCrossTab(response);
      })
      .catch(() => {
        if (active) {
          setCrossTab(undefined);
          setCrossFailed(true);
        }
      })
      .finally(() => {
        if (active) setCrossLoading(false);
      });
    return () => {
      active = false;
    };
  }, [surveyId, tab, query, rowQuestion, colQuestion, refreshKey]);

  useEffect(() => {
    if (!selected) {
      setDetail(undefined);
      return;
    }
    let active = true;
    setDetailFailed(false);
    apiClient
      .get<ResponseRow>(`${SURVEY_API}/surveys/${surveyId}/responses/${selected.id}/`)
      .then((response) => {
        if (active) setDetail(response);
      })
      .catch(() => {
        if (active) {
          setDetail(selected);
          setDetailFailed(true);
        }
      });
    return () => {
      active = false;
    };
  }, [surveyId, selected]);

  const changeFilters = (next: ExplorerFilters) => {
    setFilters(normalizeFilterState(next));
    setPage(1);
  };

  const updatePredicate = (index: number, patch: Partial<ExplorerFilters["predicates"][number]>) => {
    const predicates = filters.predicates.map((predicate, position) =>
      position === index ? { ...predicate, ...patch } : predicate,
    );
    changeFilters({ ...filters, predicates });
  };

  const addPredicate = () => {
    if (!questions.length) return;
    changeFilters({
      ...filters,
      predicates: [
        ...filters.predicates,
        { questionId: questions[0].id, operator: "equals" as FilterOperator, value: "" },
      ],
    });
  };

  const removePredicate = (index: number) => {
    changeFilters({
      ...filters,
      predicates: filters.predicates.filter((_, position) => position !== index),
    });
  };

  const loadSavedView = (value: string) => {
    setSelectedView(value);
    const view = views.find((item) => String(item.id) === value);
    if (!view) return;
    setFilters(normalizeFilterState(view.filters));
    setViewName(view.name);
    setViewShared(Boolean(view.shared));
    setPage(1);
    setViewMessage("");
    setViewFailed(false);
  };

  const saveView = async () => {
    setViewMessage("");
    setViewFailed(false);
    const name = viewName.trim();
    if (!name) return;
    try {
      const created = await apiClient.post<SavedView>(`${SURVEY_API}/surveys/${surveyId}/views/`, {
        name,
        filters: filtersToSavedPayload(filters),
        columns: ["submitted_at", "language"],
        shared: viewShared,
      });
      setSelectedView(String(created.id));
      setViewMessage(t("explorer.views.saved", { name: created.name }));
      await loadViews();
    } catch {
      setViewFailed(true);
      setViewMessage(t("explorer.views.error"));
    }
  };

  const deleteView = async () => {
    setViewMessage("");
    setViewFailed(false);
    if (!selectedView) return;
    try {
      await apiClient.delete(`${SURVEY_API}/views/${selectedView}/`);
      setSelectedView("");
      setViewMessage(t("explorer.views.deleted"));
      await loadViews();
    } catch {
      setViewFailed(true);
      setViewMessage(t("explorer.views.error"));
    }
  };

  const exportCsv = async () => {
    setExporting(true);
    setExportFailed(false);
    try {
      const params = new URLSearchParams(query);
      params.set("format", "csv");
      await apiClient.download(
        `${SURVEY_API}/surveys/${surveyId}/responses/export/?${params.toString()}`,
        `survey-${surveyId}-responses.csv`,
      );
    } catch {
      setExportFailed(true);
    } finally {
      setExporting(false);
    }
  };

  const toggleSort = (column: string, defaultOrder: "asc" | "desc") => {
    setSort((current) => nextSort(current, column, defaultOrder));
    setPage(1);
  };

  const languageLabel = (code: string) => {
    if (code === "fa") return t("explorer.filters.languageFa");
    if (code === "en") return t("explorer.filters.languageEn");
    if (code === "fr") return t("explorer.filters.languageFr");
    return code;
  };

  const numberFormat = new Intl.NumberFormat(locale, { maximumFractionDigits: 1 });
  const dateFormat = new Intl.DateTimeFormat(locale, { dateStyle: "short", timeStyle: "short" });
  const formatDate = (value: string) => {
    const date = new Date(value);
    return Number.isNaN(date.getTime()) ? value : dateFormat.format(date);
  };

  const sortMark = (column: string) => {
    if (sort.sort !== column) return null;
    return <span className={styles.sortMark}>{sort.order === "asc" ? "▲" : "▼"}</span>;
  };

  const answerFor = (row: ResponseRow, questionId: number): ExplorerAnswer | undefined =>
    row.answers.find((answer) => answer.question_id === questionId);

  const filterPanel = (
    <section className={styles.filters} aria-labelledby="explorer-filters-title">
      <div className={styles.filtersHeader}>
        <h3 id="explorer-filters-title" className={styles.filtersTitle}>
          {t("explorer.filters.title")}
        </h3>
        <button
          type="button"
          className={styles.button}
          onClick={() => changeFilters(EMPTY_FILTERS)}
          disabled={!query}
        >
          {t("explorer.filters.clear")}
        </button>
      </div>
      <div className={styles.filterGrid}>
        <label className={styles.field}>
          {t("explorer.filters.start")}
          <input
            type="date"
            className={styles.input}
            value={filters.start}
            max={filters.end || undefined}
            onChange={(event) => changeFilters({ ...filters, start: event.target.value })}
          />
        </label>
        <label className={styles.field}>
          {t("explorer.filters.end")}
          <input
            type="date"
            className={styles.input}
            value={filters.end}
            min={filters.start || undefined}
            onChange={(event) => changeFilters({ ...filters, end: event.target.value })}
          />
        </label>
        <label className={styles.field}>
          {t("explorer.filters.language")}
          <select
            className={styles.select}
            value={filters.language}
            onChange={(event) =>
              changeFilters({ ...filters, language: event.target.value as ExplorerFilters["language"] })
            }
          >
            {EXPLORER_LANGUAGES.map((code) => (
              <option key={code || "all"} value={code}>
                {code ? languageLabel(code) : t("explorer.filters.languageAll")}
              </option>
            ))}
          </select>
        </label>
      </div>
      <div className={styles.predicates}>
        {filters.predicates.map((predicate, index) => (
          <div key={`${index}-${predicate.questionId}`} className={styles.predicate}>
            <label className={`${styles.field} ${styles.predicateQuestion}`}>
              {t("explorer.filters.question")}
              <select
                className={styles.select}
                value={predicate.questionId}
                onChange={(event) =>
                  updatePredicate(index, { questionId: Number(event.target.value) })
                }
              >
                {questions.map((question) => (
                  <option key={question.id} value={question.id}>
                    {shortQuestionLabel(question.question_text, 64)}
                  </option>
                ))}
              </select>
            </label>
            <label className={styles.field}>
              {t("explorer.filters.operator")}
              <select
                className={styles.select}
                value={predicate.operator}
                onChange={(event) =>
                  updatePredicate(index, { operator: event.target.value as FilterOperator })
                }
              >
                {EXPLORER_OPERATORS.map((operator) => (
                  <option key={operator} value={operator}>
                    {t(`explorer.operators.${operator}`)}
                  </option>
                ))}
              </select>
            </label>
            <label className={styles.field}>
              {t("explorer.filters.value")}
              <input
                className={styles.input}
                type="text"
                value={predicate.value}
                disabled={predicate.operator === "answered" || predicate.operator === "empty"}
                placeholder={
                  predicate.operator === "gte" || predicate.operator === "lte"
                    ? "4"
                    : t("explorer.filters.value")
                }
                onChange={(event) => updatePredicate(index, { value: event.target.value })}
              />
            </label>
            <button
              type="button"
              className={`${styles.button} ${styles.buttonDanger}`}
              onClick={() => removePredicate(index)}
              aria-label={t("explorer.filters.remove")}
            >
              ×
            </button>
          </div>
        ))}
        <div>
          <button
            type="button"
            className={styles.button}
            onClick={addPredicate}
            disabled={!questions.length}
          >
            + {t("explorer.filters.add")}
          </button>
        </div>
      </div>
    </section>
  );

  const savedViewsPanel = (
    <div className={styles.savedViews}>
      <label className={styles.field}>
        {t("explorer.views.title")}
        <select
          className={styles.select}
          value={selectedView}
          onChange={(event) => loadSavedView(event.target.value)}
        >
          <option value="">{views.length ? t("explorer.views.select") : t("explorer.views.none")}</option>
          {views.map((view) => (
            <option key={view.id} value={view.id}>
              {view.name}
              {view.shared ? " · " + t("explorer.views.shared") : ""}
            </option>
          ))}
        </select>
      </label>
      <label className={styles.field}>
        {t("explorer.views.name")}
        <input
          className={styles.input}
          type="text"
          maxLength={120}
          value={viewName}
          placeholder={t("explorer.views.namePlaceholder")}
          onChange={(event) => setViewName(event.target.value)}
        />
      </label>
      <label className={styles.field}>
        <span>{t("explorer.views.shared")}</span>
        <input
          type="checkbox"
          checked={viewShared}
          onChange={(event) => setViewShared(event.target.checked)}
        />
      </label>
      <button
        type="button"
        className={`${styles.button} ${styles.buttonPrimary}`}
        onClick={saveView}
        disabled={!viewName.trim()}
      >
        {t("explorer.views.save")}
      </button>
      <button
        type="button"
        className={`${styles.button} ${styles.buttonDanger}`}
        onClick={deleteView}
        disabled={!selectedView}
      >
        {t("explorer.views.delete")}
      </button>
    </div>
  );

  const pages = data?.pages || 0;
  const currentPage = data?.page || page;

  return (
    <section
      className={styles.explorer}
      dir={direction}
      lang={locale}
      aria-labelledby="response-explorer-title"
    >
      <h2 id="response-explorer-title" className="text-xl font-bold">
        {t("explorer.title")}
      </h2>
      <div className={styles.tabs} role="tablist" aria-label={t("explorer.title")}>
        {(["responses", "crosstab"] as const).map((key) => (
          <button
            key={key}
            type="button"
            role="tab"
            aria-selected={tab === key}
            className={styles.tab}
            onClick={() => setTab(key)}
          >
            {key === "responses" ? t("explorer.tabs.responses") : t("explorer.tabs.crosstab")}
          </button>
        ))}
      </div>

      {filterPanel}

      {tab === "responses" && (
        <div className={styles.panel} role="tabpanel">
          <div className={styles.toolbar}>
            {savedViewsPanel}
            <div>
              <button
                type="button"
                className={`${styles.button} ${styles.buttonPrimary}`}
                onClick={exportCsv}
                disabled={exporting}
              >
                {exporting ? t("explorer.export.working") : t("explorer.export.button")}
              </button>
            </div>
          </div>
          {viewMessage && (
            <p className={viewFailed ? styles.alert : styles.status} role={viewFailed ? "alert" : "status"}>
              {viewMessage}
            </p>
          )}
          {exportFailed && (
            <p className={styles.alert} role="alert">
              {t("explorer.export.error")}
            </p>
          )}

          {failed && (
            <p className={styles.alert} role="alert">
              {t("explorer.table.error")}
            </p>
          )}
          {!failed && loading && !data && (
            <p className={styles.status} role="status">
              {t("common.loading")}
            </p>
          )}
          {!failed && data && data.count === 0 && (
            <p className={styles.empty} role="status">
              {t("explorer.table.empty")}
            </p>
          )}
          {!failed && data && data.count > 0 && (
            <>
              <div className={styles.tableWrap}>
                <table className={styles.table}>
                  <thead>
                    <tr>
                      <th scope="col">
                        <button
                          type="button"
                          className={styles.headerButton}
                          onClick={() => toggleSort("submitted_at", "desc")}
                          aria-label={t("explorer.table.sortBy", { column: t("explorer.table.submittedAt") })}
                        >
                          {t("explorer.table.submittedAt")}
                          {sortMark("submitted_at")}
                        </button>
                      </th>
                      <th scope="col">{t("explorer.table.language")}</th>
                      {questions.map((question) => {
                        const column = `q.${question.id}`;
                        const label = shortQuestionLabel(question.question_text);
                        return (
                          <th key={question.id} scope="col">
                            <button
                              type="button"
                              className={styles.headerButton}
                              onClick={() => toggleSort(column, "asc")}
                              aria-label={t("explorer.table.sortBy", { column: label })}
                              title={question.question_text}
                            >
                              {label}
                              {sortMark(column)}
                            </button>
                          </th>
                        );
                      })}
                    </tr>
                  </thead>
                  <tbody>
                    {data.results.map((row) => (
                      <tr
                        key={row.id}
                        onClick={() => setSelected(row)}
                        aria-label={t("explorer.table.rowLabel", { id: row.id })}
                      >
                        <td>
                          <button
                            type="button"
                            className={styles.rowButton}
                            onClick={(event) => {
                              event.stopPropagation();
                              setSelected(row);
                            }}
                          >
                            {formatDate(row.submitted_at)}
                          </button>
                        </td>
                        <td>{row.language ? languageLabel(row.language) : "—"}</td>
                        {questions.map((question) => {
                          const answer = answerFor(row, question.id);
                          const display = formatAnswerDisplay(answer);
                          return (
                            <td key={question.id}>
                              {display.empty ? (
                                <span className={styles.cellEmpty}>—</span>
                              ) : (
                                display.summary
                              )}
                            </td>
                          );
                        })}
                      </tr>
                    ))}
                  </tbody>
                </table>
              </div>
              <div className={styles.pagination}>
                <span className={styles.paginationInfo}>
                  {t("explorer.pagination.count", { count: numberFormat.format(data.count) })}
                  {" · "}
                  {pages > 0
                    ? t("explorer.pagination.info", {
                        page: numberFormat.format(currentPage),
                        pages: numberFormat.format(pages),
                      })
                    : t("explorer.pagination.empty")}
                </span>
                <div>
                  <button
                    type="button"
                    className={styles.button}
                    onClick={() => setPage(Math.max(1, currentPage - 1))}
                    disabled={loading || currentPage <= 1}
                  >
                    {t("explorer.pagination.prev")}
                  </button>{" "}
                  <button
                    type="button"
                    className={styles.button}
                    onClick={() => setPage(currentPage + 1)}
                    disabled={loading || currentPage >= pages}
                  >
                    {t("explorer.pagination.next")}
                  </button>
                </div>
              </div>
            </>
          )}

          {selected && (
            <>
              <div className={styles.drawerBackdrop} onClick={() => setSelected(undefined)} />
              <aside
                className={styles.drawer}
                role="dialog"
                aria-modal="true"
                aria-labelledby="explorer-detail-title"
              >
                <div className={styles.drawerHeader}>
                  <h3 id="explorer-detail-title" className={styles.drawerTitle}>
                    {t("explorer.table.detail")} #{selected.id}
                  </h3>
                  <button
                    type="button"
                    className={styles.button}
                    onClick={() => setSelected(undefined)}
                  >
                    {t("explorer.table.close")}
                  </button>
                </div>
                <div className={styles.drawerBody}>
                  {detailFailed && (
                    <p className={styles.alert} role="alert">
                      {t("explorer.table.error")}
                    </p>
                  )}
                  <div className={styles.meta}>
                    <span>
                      {t("explorer.table.submittedAt")}: {formatDate((detail || selected).submitted_at)}
                    </span>
                    <span>
                      {t("explorer.table.language")}:{" "}
                      {(detail || selected).language
                        ? languageLabel((detail || selected).language as string)
                        : "—"}
                    </span>
                    <span>
                      {t("explorer.table.participant")}:{" "}
                      {(detail || selected).participant
                        ? (detail || selected).participant?.email
                        : t("explorer.table.anonymous")}
                    </span>
                  </div>
                  <div>
                    <h4 className="font-semibold">{t("explorer.table.answers")}</h4>
                    <div className={styles.predicates}>
                      {(detail || selected).answers.map((answer) => {
                        const display = formatAnswerDisplay(answer);
                        return (
                          <article key={answer.question_id} className={styles.answer}>
                            <p className={styles.answerQuestion}>
                              {answer.text}{" "}
                              <span className={styles.answerType}>{answer.type}</span>
                            </p>
                            {display.empty ? (
                              <p className={styles.answerEmpty}>{t("explorer.table.emptyAnswer")}</p>
                            ) : (
                              <ul className={styles.answerList}>
                                {display.lines.map((line, index) => (
                                  <li key={`${answer.question_id}-${index}`}>{line}</li>
                                ))}
                              </ul>
                            )}
                            {display.codes.length > 0 && (
                              <div className={styles.codes} aria-label={t("explorer.table.optionCodes")}>
                                {display.codes.map((code) => (
                                  <code key={code} className={styles.code} dir="ltr">
                                    {code}
                                  </code>
                                ))}
                              </div>
                            )}
                          </article>
                        );
                      })}
                    </div>
                  </div>
                </div>
              </aside>
            </>
          )}
        </div>
      )}

      {tab === "crosstab" && (
        <div className={styles.panel} role="tabpanel">
          <div className={styles.crosstabControls}>
            <label className={styles.field}>
              {t("explorer.crosstab.row")}
              <select
                className={styles.select}
                value={rowQuestion}
                onChange={(event) => setRowQuestion(event.target.value)}
              >
                <option value="">{t("explorer.crosstab.choose")}</option>
                {crossQuestions.map((question) => (
                  <option key={question.id} value={question.id}>
                    {shortQuestionLabel(question.question_text, 64)}
                  </option>
                ))}
              </select>
            </label>
            <label className={styles.field}>
              {t("explorer.crosstab.col")}
              <select
                className={styles.select}
                value={colQuestion}
                onChange={(event) => setColQuestion(event.target.value)}
              >
                <option value="">{t("explorer.crosstab.choose")}</option>
                {crossQuestions.map((question) => (
                  <option key={question.id} value={question.id}>
                    {shortQuestionLabel(question.question_text, 64)}
                  </option>
                ))}
              </select>
            </label>
          </div>
          {crossQuestions.length < 2 && (
            <p className={styles.status} role="status">
              {t("explorer.crosstab.onlyChoice")}
            </p>
          )}
          {crossQuestions.length >= 2 && (!rowQuestion || !colQuestion) && (
            <p className={styles.status} role="status">
              {t("explorer.crosstab.needQuestions")}
            </p>
          )}
          {rowQuestion && colQuestion && rowQuestion === colQuestion && (
            <p className={styles.alert} role="alert">
              {t("explorer.crosstab.needQuestions")}
            </p>
          )}
          {crossFailed && (
            <p className={styles.alert} role="alert">
              {t("explorer.crosstab.error")}
            </p>
          )}
          {crossLoading && !crossTab && (
            <p className={styles.status} role="status">
              {t("common.loading")}
            </p>
          )}
          {crossTab && (
            <>
              <dl className={styles.denominators} aria-label={t("explorer.crosstab.denominators")}>
                <div>
                  <dt>{t("explorer.crosstab.responses")}</dt>
                  <dd>{numberFormat.format(crossTab.denominators.responses)}</dd>
                </div>
                <div>
                  <dt>{t("explorer.crosstab.answeredRow")}</dt>
                  <dd>{numberFormat.format(crossTab.denominators.answered_row)}</dd>
                </div>
                <div>
                  <dt>{t("explorer.crosstab.answeredCol")}</dt>
                  <dd>{numberFormat.format(crossTab.denominators.answered_col)}</dd>
                </div>
                <div>
                  <dt>{t("explorer.crosstab.answeredBoth")}</dt>
                  <dd>{numberFormat.format(crossTab.denominators.answered_both)}</dd>
                </div>
              </dl>
              {crossTab.suppressed && (
                <p className={styles.status} role="status">
                  {t("explorer.crosstab.suppressedNote", { minimum: crossTab.minimum_sample_size })}
                </p>
              )}
              {crossTab.total_responses === 0 && (
                <p className={styles.empty} role="status">
                  {t("explorer.crosstab.empty")}
                </p>
              )}
              {crossTab.total_responses > 0 && (
                <div className={styles.matrixWrap}>
                  <table className={styles.matrix}>
                    <thead>
                      <tr>
                        <th scope="col">
                          {crossTab.row_question.text} / {crossTab.col_question.text}
                        </th>
                        {crossTabColLabels(crossTab).map((label) => (
                          <th key={label} scope="col">
                            {label}
                          </th>
                        ))}
                        <th scope="col">{t("explorer.crosstab.total")}</th>
                      </tr>
                    </thead>
                    <tbody>
                      {crossTabRowLabels(crossTab).map((rowLabel) => (
                        <tr key={rowLabel}>
                          <th scope="row">{rowLabel}</th>
                          {crossTabColLabels(crossTab).map((colLabel) => {
                            const cell = crossTab.cells.find(
                              (item) => item.row_label === rowLabel && item.col_label === colLabel,
                            );
                            return (
                              <td key={`${rowLabel}-${colLabel}`}>
                                {!cell || cell.suppressed ? (
                                  <span className={styles.cellSuppressed}>
                                    {t("explorer.crosstab.suppressed")}
                                  </span>
                                ) : (
                                  <>
                                    <span className={styles.cellCount}>
                                      {numberFormat.format(cell.count ?? 0)}
                                    </span>
                                    {cell.row_pct !== null && (
                                      <span className={styles.cellPct}>
                                        {t("explorer.crosstab.rowPct", {
                                          value: numberFormat.format(cell.row_pct),
                                        })}
                                      </span>
                                    )}
                                    {cell.col_pct !== null && (
                                      <span className={styles.cellPct}>
                                        {t("explorer.crosstab.colPct", {
                                          value: numberFormat.format(cell.col_pct),
                                        })}
                                      </span>
                                    )}
                                  </>
                                )}
                              </td>
                            );
                          })}
                          <td className={styles.matrixTotal}>
                            {numberFormat.format(
                              crossTab.row_totals?.[rowLabel] ??
                                crossTab.cells
                                  .filter((cell) => cell.row_label === rowLabel && !cell.suppressed)
                                  .reduce((sum, cell) => sum + (cell.count ?? 0), 0),
                            )}
                          </td>
                        </tr>
                      ))}
                      <tr>
                        <th scope="row" className={styles.matrixTotal}>
                          {t("explorer.crosstab.total")}
                        </th>
                        {crossTabColLabels(crossTab).map((colLabel) => (
                          <td key={colLabel} className={styles.matrixTotal}>
                            {numberFormat.format(
                              crossTab.col_totals?.[colLabel] ??
                                crossTab.cells
                                  .filter((cell) => cell.col_label === colLabel && !cell.suppressed)
                                  .reduce((sum, cell) => sum + (cell.count ?? 0), 0),
                            )}
                          </td>
                        ))}
                        <td className={styles.matrixTotal}>
                          {numberFormat.format(crossTab.denominators.responses)}
                        </td>
                      </tr>
                    </tbody>
                  </table>
                </div>
              )}
            </>
          )}
        </div>
      )}
    </section>
  );
}

function crossTabRowLabels(data: CrossTab): string[] {
  if (Array.isArray(data.row_labels) && data.row_labels.length) return data.row_labels;
  const labels: string[] = [];
  for (const cell of data.cells) {
    if (!labels.includes(cell.row_label)) labels.push(cell.row_label);
  }
  return labels;
}

function crossTabColLabels(data: CrossTab): string[] {
  if (Array.isArray(data.col_labels) && data.col_labels.length) return data.col_labels;
  const labels: string[] = [];
  for (const cell of data.cells) {
    if (!labels.includes(cell.col_label)) labels.push(cell.col_label);
  }
  return labels;
}
