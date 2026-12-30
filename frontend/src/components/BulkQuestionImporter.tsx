import { useEffect, useMemo, useRef, useState } from "react";
import { useTranslation } from "react-i18next";
import { apiClient, SURVEY_API } from "../services/api";
import { savePendingFields } from "../services/autosave";
import {
  QUESTION_CAPABILITIES,
  QUESTION_TYPES,
  type Section,
  type Survey,
} from "../types/survey";
import { parseQuestions } from "../lib/questionImport";
import {
  buildQuestionsFromCsv,
  guessMapping,
  parseCsv,
  pagesFromRows,
  sampleCsv,
  splitOptions,
  type BulkQuestion,
  type CsvMapping,
} from "../lib/csvImport";
import styles from "./BulkQuestionImporter.module.css";

type Props = {
  surveyId: number;
  sectionId?: number;
  revision?: number;
  disabled?: boolean;
  onApplied: (survey: Survey) => void;
  onConflict?: (error: unknown) => boolean;
  /** Existing sections so CSV page values can reuse them. Optional. */
  sections?: Pick<Section, "id" | "title">[];
};

type Mode = "list" | "csv";
type CsvStep = "source" | "map" | "review";

type EditableRow = {
  key: number;
  text: string;
  type: string;
  options: string;
  required: boolean;
  html: string;
  section: string;
  translations: BulkQuestion["translations"];
  /** 1-based CSV row number (header is 1), or null for rows added by hand. */
  sourceRow: number | null;
};

type RowIssue = { kind: "error" | "warning"; message: string };

const MAX_CSV_BYTES = 2 * 1024 * 1024;

const MAPPING_FIELDS: { key: keyof CsvMapping; label: string }[] = [
  { key: "text", label: "csvMapFieldText" },
  { key: "type", label: "csvMapFieldType" },
  { key: "options", label: "csvMapFieldOptions" },
  { key: "required", label: "csvMapFieldRequired" },
  { key: "html", label: "csvMapFieldHtml" },
  { key: "page", label: "csvMapFieldPage" },
  { key: "translation_fa", label: "csvMapFieldFa" },
  { key: "translation_en", label: "csvMapFieldEn" },
  { key: "translation_fr", label: "csvMapFieldFr" },
];

const STEP_LABELS: Record<CsvStep, string> = {
  source: "csvStepSource",
  map: "csvStepMap",
  review: "csvStepReview",
};

export default function BulkQuestionImporter({
  surveyId,
  sectionId,
  revision,
  disabled,
  onApplied,
  onConflict,
  sections = [],
}: Props) {
  const { t } = useTranslation("builderExtras");
  const { t: typeLabel } = useTranslation("survey");

  const [mode, setMode] = useState<Mode>("list");
  const [busy, setBusy] = useState(false);
  const [error, setError] = useState("");
  const [notice, setNotice] = useState("");
  const [retryable, setRetryable] = useState(false);

  // List / JSON mode.
  const [input, setInput] = useState("");
  const parsed = useMemo(() => {
    try {
      return { questions: parseQuestions(input, t), error: "" };
    } catch (e) {
      return { questions: [], error: String(e instanceof Error ? e.message : e) };
    }
  }, [input, t]);

  // CSV wizard.
  const [step, setStep] = useState<CsvStep>("source");
  const [csvText, setCsvText] = useState("");
  const [table, setTable] = useState<{ headers: string[]; rows: string[][] } | null>(null);
  const [mapping, setMapping] = useState<CsvMapping>({});
  const [editable, setEditable] = useState<EditableRow[]>([]);
  const nextKey = useRef(1);
  /** Sections created by this wizard (kept across retries). */
  const createdSections = useRef<Map<string, number>>(new Map());

  // Reset the wizard when the destination changes.
  useEffect(() => {
    setCsvText("");
    setTable(null);
    setMapping({});
    setEditable([]);
    setStep("source");
    setError("");
    setNotice("");
    setRetryable(false);
  }, [surveyId, sectionId]);

  const resetCsv = () => {
    setStep("source");
    setTable(null);
    setCsvText("");
    setMapping({});
    setEditable([]);
    setError("");
    setNotice("");
    setRetryable(false);
    createdSections.current.clear();
  };

  /* ------------------------------- list mode ------------------------------ */

  const applyList = async () => {
    setBusy(true);
    setError("");
    setNotice("");
    setRetryable(false);
    try {
      await savePendingFields();
      const survey = await apiClient.post<Survey>(
        `${SURVEY_API}/surveys/${surveyId}/bulk-questions/`,
        {
          ...(sectionId ? { section: sectionId } : {}),
          questions: parsed.questions,
        },
        typeof revision === "number" ? { "If-Match": `"${revision}"` } : undefined,
      );
      onApplied(survey);
      setInput("");
    } catch (e) {
      if (!onConflict?.(e)) {
        setError(String(e));
        setRetryable(true);
      }
    } finally {
      setBusy(false);
    }
  };

  /* -------------------------------- CSV mode ------------------------------ */

  const loadCsv = (text: string) => {
    const next = parseCsv(text);
    if (!next.headers.length || !next.rows.length) {
      setError(t("csvNoRows"));
      setTable(null);
      setStep("source");
      return;
    }
    setError("");
    setNotice("");
    setCsvText(text);
    setTable(next);
    setMapping(guessMapping(next.headers));
    setEditable([]);
    setStep("map");
  };

  const onCsvFile = async (file: File | undefined) => {
    if (!file) return;
    setError("");
    setNotice("");
    try {
      if (file.size > MAX_CSV_BYTES) throw Error("size");
      const content = await file.text();
      if (content.includes("\u0000")) throw Error("binary");
      loadCsv(content);
    } catch {
      setError(t("csvFileError"));
    }
  };

  const downloadSample = () => {
    const blob = new Blob([sampleCsv()], { type: "text/csv;charset=utf-8" });
    const url = URL.createObjectURL(blob);
    const anchor = document.createElement("a");
    anchor.href = url;
    anchor.download = "questions-example.csv";
    anchor.click();
    URL.revokeObjectURL(url);
  };

  const goToReview = () => {
    if (!table) return;
    if (typeof mapping.text !== "number") {
      setError(t("csvMappingRequiredText"));
      return;
    }
    setError("");
    setNotice("");
    const sectionNames = sections.map((s) => s.title);
    const built = buildQuestionsFromCsv(table.rows, mapping, sectionNames, t);
    // Re-walk every CSV row so error rows stay visible and editable.
    const errorRows = new Set(built.errors.map((e) => e.row));
    const queue = new Map<string, BulkQuestion[]>();
    for (const question of built.questions) {
      const list = queue.get(question.question_text) ?? [];
      list.push(question);
      queue.set(question.question_text, list);
    }
    const cell = (row: string[], key: keyof CsvMapping) => {
      const index = mapping[key];
      return typeof index === "number" ? (row[index] ?? "") : "";
    };
    const rows: EditableRow[] = [];
    table.rows.forEach((cells, index) => {
      const rowNumber = index + 2;
      if (cells.every((value) => value.trim() === "")) return;
      const text = cell(cells, "text").trim();
      const question = text ? queue.get(text)?.shift() : undefined;
      if (question) {
        rows.push({
          key: nextKey.current++,
          text: question.question_text,
          type: question.question_type,
          options: question.options.join(" | "),
          required: question.is_required,
          html: question.question_html,
          section: question.section,
          translations: question.translations,
          sourceRow: rowNumber,
        });
        return;
      }
      if (!errorRows.has(rowNumber)) return;
      rows.push({
        key: nextKey.current++,
        text,
        type: normalizeRowType(cell(cells, "type")),
        options: cell(cells, "options").trim(),
        required: parseLooseBool(cell(cells, "required")),
        html: cell(cells, "html").trim(),
        section: cell(cells, "page").trim(),
        translations: {},
        sourceRow: rowNumber,
      });
    });
    setEditable(rows);
    setStep("review");
  };

  const updateRow = (key: number, patch: Partial<EditableRow>) => {
    setEditable((rows) => rows.map((row) => (row.key === key ? { ...row, ...patch } : row)));
  };

  const removeRow = (key: number) => {
    setEditable((rows) => rows.filter((row) => row.key !== key));
  };

  const addRow = () => {
    setEditable((rows) => [
      ...rows,
      {
        key: nextKey.current++,
        text: "",
        type: "text",
        options: "",
        required: false,
        html: "",
        section: "",
        translations: {},
        sourceRow: null,
      },
    ]);
  };

  const pageValues = useMemo(
    () => (table ? pagesFromRows(table.rows, mapping) : []),
    [table, mapping],
  );

  /** Validate the editable table and group payloads by target section title. */
  const review = useMemo(() => {
    const issues = new Map<number, RowIssue[]>();
    const groups = new Map<string, BulkQuestion[]>();
    const order: string[] = [];
    const seen = new Map<string, number>();
    let valid = 0;
    editable.forEach((row, index) => {
      const rowIssues: RowIssue[] = [];
      const displayRow = row.sourceRow ?? index + 2;
      const text = row.text.trim();
      if (!text) rowIssues.push({ kind: "error", message: t("csvErrorMissingText") });
      if (!QUESTION_TYPES.includes(row.type)) {
        rowIssues.push({ kind: "error", message: t("csvErrorInvalidType", { type: row.type }) });
      }
      const needsOptions = QUESTION_CAPABILITIES[row.type]?.options === true;
      const options = needsOptions ? splitOptions(row.options.replace(/,/g, "|")) : [];
      if (needsOptions && !options.length) {
        rowIssues.push({ kind: "error", message: t("csvErrorMissingOptions") });
      }
      if (text) {
        const key = text.toLocaleLowerCase();
        if (seen.has(key)) {
          rowIssues.push({
            kind: "warning",
            message: t("csvWarnDuplicate", { row: seen.get(key) }),
          });
        } else {
          seen.set(key, displayRow);
        }
      }
      if (rowIssues.length) issues.set(row.key, rowIssues);
      if (rowIssues.some((issue) => issue.kind === "error")) return;
      valid += 1;
      const groupKey = row.section.trim();
      if (!groups.has(groupKey)) {
        groups.set(groupKey, []);
        order.push(groupKey);
      }
      groups.get(groupKey)!.push({
        question_text: text,
        question_type: row.type,
        question_html: row.html.trim(),
        is_required: row.required,
        options,
        validation_rules: {},
        section: groupKey,
        translations: row.translations,
      });
    });
    return { issues, groups, order, valid };
  }, [editable, t]);

  const existingSectionIds = useMemo(() => {
    const map = new Map<string, number>();
    for (const section of sections) {
      map.set(section.title.trim().toLocaleLowerCase(), section.id);
    }
    return map;
  }, [sections]);

  const applyCsv = async () => {
    if (review.valid < 1) return;
    setBusy(true);
    setError("");
    setNotice("");
    setRetryable(false);
    let applied = 0;
    let currentRevision = revision;
    let lastSurvey: Survey | undefined;
    const failedKeys = new Set<number>();
    const translationWork: { id: number; translations: BulkQuestion["translations"] }[] = [];
    try {
      await savePendingFields();
      const headers = () =>
        typeof currentRevision === "number"
          ? { "If-Match": `"${currentRevision}"` }
          : undefined;
      for (const groupKey of review.order) {
        const questions = review.groups.get(groupKey) ?? [];
        if (!questions.length) continue;
        const groupRows = editable.filter((row) => row.section.trim() === groupKey);
        try {
          let targetSection = sectionId;
          if (groupKey) {
            const key = groupKey.toLocaleLowerCase();
            const existing = existingSectionIds.get(key) ?? createdSections.current.get(key);
            if (existing !== undefined) {
              targetSection = existing;
            } else {
              const created = await apiClient.post<Section>(
                `${SURVEY_API}/sections/`,
                {
                  survey: surveyId,
                  title: groupKey.slice(0, 255),
                  description: "",
                  order: sections.length,
                },
                headers(),
              );
              targetSection = created.id;
              createdSections.current.set(key, created.id);
              // Creating a section bumps the survey revision; read the fresh token.
              try {
                const latest = await apiClient.get<Survey>(
                  `${SURVEY_API}/surveys/${surveyId}/`,
                );
                currentRevision =
                  typeof latest.revision === "number" ? latest.revision : undefined;
              } catch {
                currentRevision = undefined;
              }
            }
          }
          const payload = questions.map((q) => ({
            question_text: q.question_text,
            question_type: q.question_type,
            question_html: q.question_html,
            is_required: q.is_required,
            options: q.options,
            validation_rules: q.validation_rules,
          }));
          const survey = await apiClient.post<Survey>(
            `${SURVEY_API}/surveys/${surveyId}/bulk-questions/`,
            {
              ...(targetSection ? { section: targetSection } : {}),
              questions: payload,
            },
            headers(),
          );
          lastSurvey = survey;
          if (typeof survey.revision === "number") currentRevision = survey.revision;
          applied += payload.length;
          // Best-effort translation persistence for the newly appended questions.
          const target = survey.sections.find((s) => s.id === targetSection);
          const appended = target
            ? [...target.questions]
                .sort((a, b) => a.order - b.order || a.id - b.id)
                .slice(-payload.length)
            : [];
          translationWork.push(
            ...appended.map((q, i) => ({
              id: q.id,
              translations: groupRows[i]?.translations ?? {},
            })),
          );
        } catch (e) {
          groupRows.forEach((row) => failedKeys.add(row.key));
          if (onConflict?.(e)) break;
          const message = e instanceof Error ? e.message : String(e);
          const label = groupKey || t("csvSectionCurrent");
          setError(
            applied
              ? t("csvPartialFailure", {
                  done: applied,
                  total: review.valid,
                  page: label,
                  message,
                })
              : t("csvAllFailed", { page: label, message }),
          );
          setRetryable(true);
          break;
        }
      }

      if (translationWork.length) {
        await saveCsvTranslations(surveyId, translationWork).catch(() => {});
      }

      if (failedKeys.size === 0 && lastSurvey) {
        onApplied(lastSurvey);
        const count = applied;
        resetCsv();
        setNotice(t("csvSuccess", { count }));
      } else if (failedKeys.size > 0) {
        // Keep only the rows that were not saved so the user can retry them.
        setEditable((rows) => rows.filter((row) => failedKeys.has(row.key)));
      }
    } catch (e) {
      if (!onConflict?.(e)) {
        setError(String(e));
        setRetryable(true);
      }
    } finally {
      setBusy(false);
    }
  };

  /* --------------------------------- render ------------------------------- */

  const stepIndex = step === "source" ? 0 : step === "map" ? 1 : 2;
  return (
    <details className={styles.importer}>
      <summary>{t("bulkTitle")}</summary>
      <p>{t("bulkHint")}</p>
      <div className={styles.modes} role="tablist" aria-label={t("bulkTitle")}>
        <button
          type="button"
          role="tab"
          aria-selected={mode === "list"}
          onClick={() => setMode("list")}
        >
          {t("bulkModeList")}
        </button>
        <button
          type="button"
          role="tab"
          aria-selected={mode === "csv"}
          onClick={() => setMode("csv")}
        >
          {t("bulkModeCsv")}
        </button>
      </div>

      {mode === "list" && (
        <div>
          <label>
            {t("pasteLabel")}
            <textarea
              disabled={disabled || busy}
              rows={7}
              value={input}
              onChange={(e) => setInput(e.target.value)}
              placeholder={t("pasteExample")}
            />
          </label>
          <label>
            {t("jsonFile")}
            <input
              type="file"
              accept=".json,application/json"
              disabled={disabled || busy}
              onChange={async (event) => {
                const file = event.target.files?.[0];
                event.target.value = "";
                if (!file) return;
                setBusy(true);
                setError("");
                setInput("");
                try {
                  if (file.size > 2 * 1024 * 1024) throw Error();
                  const content = await file.text();
                  if (!/^[\[{]/.test(content.trim())) throw Error();
                  setInput(content);
                } catch {
                  setError(t("jsonFileError"));
                } finally {
                  setBusy(false);
                }
              }}
            />
          </label>
          <details>
            <summary>{t("jsonHelp")}</summary>
            <pre>
              {JSON.stringify(
                [
                  {
                    question_text: t("sampleNps"),
                    question_type: "nps",
                    is_required: true,
                    validation_rules: { min: 0, max: 10 },
                  },
                  {
                    question: t("sampleChoice"),
                    type: "single_choice",
                    options: [t("optionOne"), t("optionTwo")],
                  },
                ],
                null,
                2,
              )}
            </pre>
          </details>
          {parsed.error && <p role="alert">{parsed.error}</p>}
          {error && (
            <div role="alert" className={styles.errorText}>
              <p>{error}</p>
              {retryable && (
                <button type="button" disabled={disabled || busy} onClick={applyList}>
                  {t("csvRetry")}
                </button>
              )}
            </div>
          )}
          {!!parsed.questions.length && (
            <div className={styles.review}>
              <h3>{t("reviewCount", { count: parsed.questions.length })}</h3>
              <ol>
                {parsed.questions.map((q, i) => (
                  <li key={i}>
                    <span>{q.question_text}</span>
                    <small>
                      {typeLabel(`type_${q.question_type}`)} {q.options.join(" · ")}
                    </small>
                  </li>
                ))}
              </ol>
            </div>
          )}
          <button
            type="button"
            disabled={
              disabled || busy || !parsed.questions.length || !!parsed.error
            }
            onClick={applyList}
          >
            {busy
              ? t("importing")
              : t("applyCount", { count: parsed.questions.length })}
          </button>
        </div>
      )}

      {mode === "csv" && (
        <div>
          <ol className={styles.steps}>
            {(["source", "map", "review"] as CsvStep[]).map((value, i) => (
              <li key={value} data-active={stepIndex === i}>
                {i + 1}. {t(STEP_LABELS[value])}
              </li>
            ))}
          </ol>

          {notice && <p role="status">{notice}</p>}
          {error && step !== "review" && (
            <p role="alert" className={styles.errorText}>
              {error}
            </p>
          )}

          {step === "source" && (
            <div className={styles.panel}>
              <h3>{t("csvSourceTitle")}</h3>
              <label>
                {t("csvFileLabel")}
                <input
                  type="file"
                  accept=".csv,text/csv"
                  disabled={disabled || busy}
                  onChange={(e) => {
                    const file = e.target.files?.[0];
                    e.target.value = "";
                    void onCsvFile(file);
                  }}
                />
              </label>
              <label>
                {t("csvPasteLabel")}
                <textarea
                  rows={7}
                  dir="ltr"
                  disabled={disabled || busy}
                  value={csvText}
                  onChange={(e) => setCsvText(e.target.value)}
                  placeholder="question_text,question_type,options,required"
                />
                <span className={styles.hint}>{t("csvPasteHint")}</span>
              </label>
              <div className={styles.rowActions}>
                <button
                  type="button"
                  disabled={disabled || busy || !csvText.trim()}
                  onClick={() => loadCsv(csvText)}
                >
                  {t("csvNextMap")}
                </button>
                <button
                  type="button"
                  className={styles.secondary}
                  disabled={disabled || busy}
                  onClick={downloadSample}
                >
                  {t("csvExampleDownload")}
                </button>
              </div>
            </div>
          )}

          {step === "map" && table && (
            <div className={styles.panel}>
              <h3>{t("csvMapTitle")}</h3>
              <p className={styles.hint}>{t("csvMapHint")}</p>
              <p className={styles.hint}>{t("csvRowCount", { count: table.rows.length })}</p>
              <div className={styles.mappingGrid}>
                {MAPPING_FIELDS.map(({ key, label }) => (
                  <label key={key}>
                    {t(label)}
                    <select
                      value={typeof mapping[key] === "number" ? String(mapping[key]) : ""}
                      onChange={(e) => {
                        const value = e.target.value;
                        setMapping((current) => {
                          const next = { ...current };
                          if (value === "") delete next[key];
                          else next[key] = Number(value);
                          return next;
                        });
                      }}
                    >
                      <option value="">{t("csvMapNone")}</option>
                      {table.headers.map((header, index) => (
                        <option key={`${index}-${header}`} value={index}>
                          {header || `#${index + 1}`}
                        </option>
                      ))}
                    </select>
                  </label>
                ))}
              </div>
              {error && (
                <p role="alert" className={styles.errorText}>
                  {error}
                </p>
              )}
              <div className={styles.rowActions}>
                <button
                  type="button"
                  className={styles.secondary}
                  onClick={() => setStep("source")}
                >
                  {t("csvBack")}
                </button>
                <button type="button" disabled={disabled || busy} onClick={goToReview}>
                  {t("csvStepReview")}
                </button>
              </div>
            </div>
          )}

          {step === "review" && (
            <div className={styles.panel}>
              <h3>{t("csvReviewTitle", { count: editable.length })}</h3>
              <p className={styles.hint}>{t("csvReviewHint")}</p>

              {review.issues.size > 0 && (
                <ul className={styles.issueList}>
                  {Array.from(review.issues.entries()).flatMap(([key, list]) => {
                    const row = editable.find((item) => item.key === key);
                    const rowNumber = row?.sourceRow ?? "-";
                    return list.map((issue, i) => (
                      <li key={`${key}-${i}`} data-kind={issue.kind}>
                        {t("csvRowMessage", { row: rowNumber, message: issue.message })}
                      </li>
                    ));
                  })}
                </ul>
              )}

              <div className={styles.reviewTableWrap}>
                <table className={styles.reviewTable}>
                  <thead>
                    <tr>
                      <th>#</th>
                      <th>{t("csvColText")}</th>
                      <th>{t("csvColType")}</th>
                      <th>{t("csvColOptions")}</th>
                      <th>{t("csvColRequired")}</th>
                      <th>{t("csvColSection")}</th>
                      <th>{t("csvColHtml")}</th>
                      <th />
                    </tr>
                  </thead>
                  <tbody>
                    {editable.map((row, index) => {
                      const rowIssues = review.issues.get(row.key) ?? [];
                      const hasError = rowIssues.some((issue) => issue.kind === "error");
                      const needsOptions = QUESTION_CAPABILITIES[row.type]?.options === true;
                      const sectionValue = row.section;
                      const existing = sections.some(
                        (s) =>
                          s.title.trim().toLocaleLowerCase() ===
                          sectionValue.trim().toLocaleLowerCase(),
                      );
                      const customSection = !!sectionValue && !existing;
                      return (
                        <tr key={row.key} data-error={hasError}>
                          <td className={styles.rowNumber}>{row.sourceRow ?? index + 2}</td>
                          <td>
                            <input
                              type="text"
                              aria-label={`${t("csvColText")} ${index + 1}`}
                              value={row.text}
                              onChange={(e) => updateRow(row.key, { text: e.target.value })}
                            />
                          </td>
                          <td>
                            <select
                              aria-label={`${t("csvColType")} ${index + 1}`}
                              value={row.type}
                              onChange={(e) => updateRow(row.key, { type: e.target.value })}
                            >
                              {QUESTION_TYPES.map((value) => (
                                <option key={value} value={value}>
                                  {typeLabel(`type_${value}`)}
                                </option>
                              ))}
                            </select>
                          </td>
                          <td>
                            {needsOptions ? (
                              <input
                                type="text"
                                aria-label={`${t("csvColOptions")} ${index + 1}`}
                                value={row.options}
                                onChange={(e) => updateRow(row.key, { options: e.target.value })}
                              />
                            ) : (
                              <span className={styles.cellHint}>—</span>
                            )}
                          </td>
                          <td>
                            <input
                              type="checkbox"
                              aria-label={`${t("csvColRequired")} ${index + 1}`}
                              checked={row.required}
                              onChange={(e) =>
                                updateRow(row.key, { required: e.target.checked })
                              }
                            />
                          </td>
                          <td>
                            <select
                              aria-label={`${t("csvColSection")} ${index + 1}`}
                              value={sectionValue}
                              onChange={(e) => updateRow(row.key, { section: e.target.value })}
                            >
                              <option value="">{t("csvSectionCurrent")}</option>
                              {sections.map((s) => (
                                <option key={s.id} value={s.title}>
                                  {s.title}
                                </option>
                              ))}
                              {customSection && (
                                <option value={sectionValue}>
                                  {t("csvNewSectionOption", { title: sectionValue })}
                                </option>
                              )}
                              {pageValues
                                .filter(
                                  (page) =>
                                    page !== sectionValue &&
                                    !sections.some(
                                      (s) =>
                                        s.title.trim().toLocaleLowerCase() ===
                                        page.toLocaleLowerCase(),
                                    ),
                                )
                                .map((page) => (
                                  <option key={page} value={page}>
                                    {t("csvNewSectionOption", { title: page })}
                                  </option>
                                ))}
                            </select>
                          </td>
                          <td>
                            <textarea
                              aria-label={`${t("csvColHtml")} ${index + 1}`}
                              rows={2}
                              dir="ltr"
                              value={row.html}
                              onChange={(e) => updateRow(row.key, { html: e.target.value })}
                            />
                          </td>
                          <td>
                            <button
                              type="button"
                              className={styles.removeRow}
                              aria-label={`${t("csvRemoveRow")} ${index + 1}`}
                              onClick={() => removeRow(row.key)}
                            >
                              {t("csvRemoveRow")}
                            </button>
                            {rowIssues.length > 0 && (
                              <div className={styles.rowIssues}>
                                {rowIssues.map((issue, i) => (
                                  <p key={i} data-kind={issue.kind}>
                                    {issue.message}
                                  </p>
                                ))}
                              </div>
                            )}
                          </td>
                        </tr>
                      );
                    })}
                  </tbody>
                </table>
              </div>

              <div className={styles.rowActions}>
                <button
                  type="button"
                  className={styles.secondary}
                  disabled={disabled || busy}
                  onClick={addRow}
                >
                  {t("csvAddRow")}
                </button>
                <button
                  type="button"
                  className={styles.secondary}
                  disabled={disabled || busy}
                  onClick={() => setStep("map")}
                >
                  {t("csvBack")}
                </button>
                <button
                  type="button"
                  className={styles.secondary}
                  disabled={disabled || busy}
                  onClick={resetCsv}
                >
                  {t("csvReset")}
                </button>
              </div>

              {error && (
                <div role="alert" className={styles.errorText}>
                  <p>{error}</p>
                  {retryable && (
                    <button type="button" disabled={disabled || busy} onClick={applyCsv}>
                      {t("csvRetry")}
                    </button>
                  )}
                </div>
              )}

              <div className={styles.rowActions}>
                <button
                  type="button"
                  disabled={
                    disabled || busy || !editable.length || review.valid < 1
                  }
                  onClick={applyCsv}
                >
                  {busy ? t("csvApplying") : t("csvApplyCount", { count: review.valid })}
                </button>
              </div>
            </div>
          )}
        </div>
      )}
    </details>
  );
}

function normalizeRowType(raw: string): string {
  const value = raw.trim().toLowerCase().replace(/[ -]+/g, "_");
  if (!value) return "text";
  const aliases: Record<string, string> = {
    radio: "single_choice",
    choice: "single_choice",
    single: "single_choice",
    singlechoice: "single_choice",
    dropdown: "single_choice",
    select: "single_choice",
    multiple: "multiple_choice",
    multiplechoice: "multiple_choice",
    checkbox: "multiple_choice",
    checkboxes: "multiple_choice",
    multiselect: "multiple_choice",
    likert: "scale",
    yes_no: "boolean",
    yesno: "boolean",
    textarea: "text",
  };
  return aliases[value] ?? value;
}

function parseLooseBool(raw: string): boolean {
  return /^(true|1|yes|y|بله|بلی|آری|oui|o|۱)$/i.test(raw.trim());
}

/**
 * Persist CSV translation columns after the questions exist. The translations
 * endpoint works from the current sheet version, so it is fetched once per
 * locale and only matching rows are updated. Failures are non-fatal.
 */
async function saveCsvTranslations(
  surveyId: number,
  work: { id: number; translations: BulkQuestion["translations"] }[],
): Promise<void> {
  const locales = ["fa", "en", "fr"] as const;
  for (const locale of locales) {
    const entries = work.filter((item) => item.translations[locale]);
    if (!entries.length) continue;
    const endpoint = `${SURVEY_API}/surveys/${surveyId}/translations/${locale}/`;
    const sheet = await apiClient.get<{
      version: string;
      rows: { key: string; value: string }[];
    }>(endpoint);
    const values: Record<string, string> = Object.fromEntries(
      sheet.rows.map((row) => [row.key, row.value]),
    );
    let changed = false;
    for (const entry of entries) {
      const key = `question.${entry.id}.question_text`;
      const value = entry.translations[locale];
      if (value && key in values && values[key] !== value) {
        values[key] = value;
        changed = true;
      }
    }
    if (!changed) continue;
    await apiClient.post(endpoint, { version: sheet.version, values });
  }
}
