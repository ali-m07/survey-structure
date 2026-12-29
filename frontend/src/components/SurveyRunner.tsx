import { useTranslation } from "react-i18next";
import { useEffect, useMemo, useRef, useState } from "react";
import { Survey, Question, QUESTION_CAPABILITIES } from "../types/survey";
import { apiClient, SURVEY_API } from "../services/api";
import QuestionContent from "./QuestionContent";
import { activeQuestions, present } from "../lib/logic";
import { useLocale } from "../i18n/LocaleProvider";
import { optionLabelForLocale } from "../lib/surveyLocalization";
export { activeQuestions, isVisible } from "../lib/logic";
type Answers = Record<string, any>;
const OTHER_PREFIX = "__porsnama_other__:";
const NONE_VALUE = "__porsnama_none__";
function validate(
  q: Question,
  value: any,
  t: (key: string, options?: any) => string,
) {
  const r = q.validation_rules || {};
  if (!present(value)) return q.is_required ? t("requiredAnswer") : "";
  if (["number", "rating", "nps"].includes(q.question_type)) {
    if (!Number.isFinite(Number(value))) return t("validNumber");
    const min = q.question_type === "nps" ? 0 : r.min;
    const max = q.question_type === "nps" ? 10 : r.max;
    if (min !== undefined && Number(value) < min)
      return t("minimum", { value: min });
    if (max !== undefined && Number(value) > max)
      return t("maximum", { value: max });
  }
  if (q.question_type === "text" || q.question_type === "email") {
    if (r.min_length && String(value).length < r.min_length)
      return t("minimumLength", { value: r.min_length });
    if (r.max_length && String(value).length > r.max_length)
      return t("maximumLength", { value: r.max_length });
    if (
      q.question_type === "email" &&
      !/^[^\s@]+@[^\s@]+\.[^\s@]+$/.test(value)
    )
      return t("validEmail");
  }
  if (q.question_type === "multiple_choice") {
    if (value.includes(NONE_VALUE))
      return r.allow_none && value.length === 1 ? "" : t("exclusiveNone");
    if (value.some((item: string) => item.startsWith(OTHER_PREFIX) && (!item.slice(OTHER_PREFIX.length).trim() || item.slice(OTHER_PREFIX.length).trim().length > 500)))
      return t("otherRequired");
    if (r.min_choices && value.length < r.min_choices)
      return t("minimumSelections", { value: r.min_choices });
    if (r.max_choices && value.length > r.max_choices)
      return t("maximumSelections", { value: r.max_choices });
  }
  if (["single_choice", "scale"].includes(q.question_type) && typeof value === "string" && value.startsWith(OTHER_PREFIX)) {
    const text = value.slice(OTHER_PREFIX.length).trim();
    if (!r.allow_other || !text || text.length > 500) return t("otherRequired");
  }
  if (
    q.question_type === "ranking" &&
    (!Array.isArray(value) ||
      value.length !== q.options.length ||
      new Set(value).size !== value.length ||
      value.some((item) => !q.options.includes(item)))
  )
    return t("rankAll");
  if (
    q.question_type === "matrix" &&
    (r.rows || []).some((row) => !value?.[row])
  )
    return t("matrixAll");
  return "";
}
export function SurveyRunner({
  survey,
  preview = false,
  token,
}: {
  survey: Survey;
  preview?: boolean;
  token?: string;
}) {
  const { t } = useTranslation("survey");
  const [answers, setAnswers] = useState<Answers>({});
  const [page, setPage] = useState(0);
  const [errors, setErrors] = useState<Record<string, string>>({});
  const [error, setError] = useState("");
  const [started, setStarted] = useState(false);
  const [done, setDone] = useState(false);
  const [busy, setBusy] = useState(false);
  const [ready, setReady] = useState(false);
  const [responseId, setResponseId] = useState("");
  const key = `survey-draft:${survey.id}:${survey.published_version || 0}:${token || "public"}`;
  useEffect(() => {
    if (preview) {
      setReady(true);
      return;
    }
    try {
      const saved = localStorage.getItem(key);
      if (saved) {
        const draft = JSON.parse(saved);
        setStarted(Object.keys(draft.answers || {}).length > 0 || draft.page > 0);
        setAnswers(draft.answers || {});
        setPage(draft.page || 0);
        setResponseId(draft.responseId || crypto.randomUUID());
        setDone(!!draft.completed);
      } else setResponseId(crypto.randomUUID());
    } catch {
      setResponseId(crypto.randomUUID());
    }
    setReady(true);
  }, [key, preview]);
  useEffect(() => {
    if (ready && !preview) {
      try {
        localStorage.setItem(
          key,
          JSON.stringify({
            answers: done ? {} : answers,
            page,
            responseId,
            completed: done,
          }),
        );
      } catch {
        setError(t("storage"));
      }
    }
  }, [answers, page, ready, done, responseId, key, preview]);
  const visible = useMemo(
    () => activeQuestions(survey, answers),
    [survey, answers],
  );
  const visibleAnswers: Answers = Object.fromEntries(
    visible.map((q) => [q.id, answers[q.id]]),
  );
  const sections = survey.sections
    .map((s) => ({
      ...s,
      questions: s.questions.filter((q) => visible.some((v) => v.id === q.id)),
    }))
    .filter((s) => s.questions.length);
  const currentPage = Math.min(page, Math.max(0, sections.length - 1));
  const current = sections[currentPage];
  const heading = useRef<HTMLHeadingElement>(null);
  const firstInvalid = useRef<HTMLDivElement>(null);
  const invalidId = current?.questions.find((q) => errors[q.id])?.id;
  const previousPage = useRef(currentPage);
  useEffect(() => {
    if (previousPage.current !== currentPage || done) {
      previousPage.current = currentPage;
      heading.current?.focus();
    }
  }, [currentPage, done]);
  const [validationAttempt, setValidationAttempt] = useState(0);
  useEffect(() => {
    firstInvalid.current?.focus();
  }, [validationAttempt]);
  const contentLanguage = survey.settings?.language || "fa";
  const rtl = contentLanguage === "fa";
  const check = (questions: Question[]) => {
    const found: Record<string, string> = {};
    questions.forEach((q) => {
      const message = validate(q, answers[q.id], t);
      if (message) found[q.id] = message;
    });
    setErrors(found);
    if (Object.keys(found).length) setValidationAttempt((attempt) => attempt + 1);
    return !Object.keys(found).length;
  };
  const submit = async () => {
    if (!check(visible)) {
      const invalid = sections.findIndex((s) =>
        s.questions.some((q) => validate(q, answers[q.id], t)),
      );
      if (invalid >= 0) setPage(invalid);
      return;
    }
    setBusy(true);
    setError("");
    try {
      if (!preview)
        await apiClient.request(
          `${SURVEY_API}/public/surveys/${survey.id}/submit/`,
          "POST",
          {
            token,
            response_id: responseId,
            language: contentLanguage,
            answers: visible
              .filter((q) => present(answers[q.id]))
              .map((q) => ({ question: q.id, answer_value: answers[q.id] })),
          },
          true,
        );
      setDone(true);
    } catch (e) {
      setError(String(e));
    } finally {
      setBusy(false);
    }
  };
  if (survey.settings?.welcome === true && !started && !done) {
    if (!ready) return <p role="status">{t("loading")}</p>;
    return (
      <section dir={rtl ? "rtl" : "ltr"} lang={contentLanguage}
        className="mx-auto max-w-3xl rounded-3xl border border-[#ded2de] bg-white px-6 py-20 text-center shadow-sm break-words">
        <h1 className="text-3xl font-bold text-[#3d2547]" dir="auto">{survey.title}</h1>
        <p dir="auto" className="mx-auto my-6 max-w-lg whitespace-pre-wrap leading-8 text-[#65586b]">{survey.description}</p>
        <button className="rounded-full bg-[#623371] px-10 py-3 font-semibold text-white hover:bg-[#452052]"
          onClick={() => {
            setStarted(true);
            requestAnimationFrame(() => heading.current?.focus());
          }}>{t("startSurvey")}</button>
      </section>
    );
  }
  if (done)
    return (
      <section
        dir={rtl ? "rtl" : "ltr"}
        className="bg-white p-8 rounded shadow text-center space-y-4"
      >
        <h1 ref={heading} tabIndex={-1} className="text-2xl font-bold">
          {preview ? t("previewDone") : t("submitted")}
        </h1>
        <p>{t("thanks")}</p>
        {(preview || survey.settings?.allow_multiple) && (
          <button
            className="border p-3 rounded"
            onClick={() => {
              setDone(false);
              setAnswers({});
              setPage(0);
              setResponseId(crypto.randomUUID());
            }}
          >
            {t("restart")}
          </button>
        )}
      </section>
    );
  return (
    <section
      dir={rtl ? "rtl" : "ltr"}
      lang={contentLanguage}
      className="bg-white p-4 md:p-8 rounded-2xl shadow-sm space-y-6 text-slate-900 break-words"
    >
      <h1 className="text-2xl font-bold">{survey.title}</h1>
      {survey.description && <p className="whitespace-pre-wrap leading-7 text-slate-700">{survey.description}</p>}
      {preview ? (
        <p className="bg-yellow-50 p-3">{t("previewNotice")}</p>
      ) : (
        <p className="text-sm text-gray-600">{t("draftNotice")}</p>
      )}
      <div className="space-y-2 text-sm text-slate-600">
        <progress
          aria-labelledby="survey-progress"
          className="block h-2 w-full overflow-hidden rounded-full accent-purple-700"
          max={Math.max(1, sections.length)}
          value={current ? currentPage + 1 : 0}
        />
        <p id="survey-progress">
          {t("progress", {
            current: Math.min(currentPage + 1, sections.length),
            total: sections.length,
          })}
        </p>
      </div>
      {error && (
        <p role="alert" className="text-red-700">
          {error}
        </p>
      )}
      <form
        onSubmit={(e) => {
          e.preventDefault();
          if (currentPage < sections.length - 1) {
            if (current && check(current.questions)) setPage(currentPage + 1);
          } else submit();
        }}
      >
        <fieldset disabled={busy} className="space-y-6">
          {!current && <p role="status">{t("noVisibleQuestions")}</p>}
          {current && (
            <>
              <h2 ref={heading} tabIndex={-1} className="text-xl font-bold">{current.title}</h2>
              {current.description && <p className="text-slate-600">{current.description}</p>}
              {current.questions.map((q) => (
                <div
                  key={q.id}
                  ref={q.id === invalidId ? firstInvalid : undefined}
                  tabIndex={-1}
                  role="group"
                  aria-labelledby={`label-${q.id}`}
                  aria-describedby={errors[q.id] ? `error-${q.id}` : undefined}
                  className="space-y-3 border-t border-slate-200 pt-5 scroll-mt-6"
                >
                  <div className="font-semibold block" id={`label-${q.id}`}>
                    <QuestionContent
                      text={q.question_text}
                      html={q.question_html}
                      answers={visibleAnswers}
                    />
                    {q.validation_rules?.secondary_text && (
                      <div dir='auto' className='mt-2 whitespace-pre-wrap break-words font-medium text-[#663877]'>
                        {q.validation_rules.secondary_text}
                      </div>
                    )}
                    {q.is_required && <span className="text-red-700"> *</span>}
                  </div>
                  <QuestionAnswerInput
                    q={q}
                    shuffleSeed={
                      survey.settings?.randomize_options
                        ? preview
                          ? "preview"
                          : responseId
                        : undefined
                    }
                    value={answers[q.id]}
                    onChange={(value) => {
                      setAnswers({ ...answers, [q.id]: value });
                      if (errors[q.id]) {
                        setErrors({ ...errors, [q.id]: validate(q, value, t) });
                      }
                    }}
                  />
                  {errors[q.id] && (
                    <p id={`error-${q.id}`} role="alert" className="text-red-700">
                      {errors[q.id]}
                    </p>
                  )}
                </div>
              ))}
            </>
          )}
          <div className="flex flex-wrap gap-3 border-t border-slate-200 pt-5">
            <button
              type="button"
              disabled={currentPage === 0}
              className="border border-slate-300 px-5 py-3 rounded-lg hover:bg-slate-50"
              onClick={() => setPage(Math.max(0, currentPage - 1))}
            >
              {t("previous")}
            </button>
            <button
              type="submit"
              disabled={!visible.length}
              className="bg-purple-700 hover:bg-purple-800 text-white px-6 py-3 rounded-lg font-semibold"
            >
              {busy
                ? t("submitting")
                : currentPage < sections.length - 1
                  ? t("next")
                  : t("submit")}
            </button>
            {!preview && (
              <button
                type="button"
                className="ms-auto px-3 py-3 text-slate-600 hover:underline"
                onClick={() => {
                  if (confirm(t("clearConfirm"))) {
                    setErrors({});
                    setError("");
                    setAnswers({});
                    setPage(0);
                    setResponseId(crypto.randomUUID());
                    localStorage.removeItem(key);
                  }
                }}
              >
                {t("clearDraft")}
              </button>
            )}
          </div>
        </fieldset>
      </form>
    </section>
  );
}
export function QuestionAnswerInput({
  q,
  value,
  onChange,
  shuffleSeed,
  inputId,
}: {
  q: Question;
  inputId?: string;
  shuffleSeed?: string;
  value: any;
  onChange: (v: any) => void;
}) {
  const { t } = useTranslation("survey");
  const { locale } = useLocale();
  const matrixLabels = q.translations?.[locale] as Record<string, string> | undefined;
  const r = q.validation_rules || {};
  const identity = inputId || String(q.id);
  const common = {
    "aria-labelledby": `label-${identity}`,
    className: "border border-slate-300 p-3 rounded-lg w-full focus:border-purple-700",
  };
  if (q.question_type === "text")
    return (
      <textarea
        {...common}
        value={value || ""}
        onChange={(e) => onChange(e.target.value)}
        maxLength={r.max_length}
        rows={3}
      />
    );
  if (["date", "email", "number"].includes(q.question_type))
    return (
      <input
        {...common}
        type={q.question_type}
        value={value ?? ""}
        min={r.min}
        max={r.max}
        onChange={(e) =>
          onChange(
            q.question_type === "number" && e.target.value !== ""
              ? Number(e.target.value)
              : e.target.value,
          )
        }
      />
    );
  if (q.question_type === "boolean")
    return (
      <div
        role="group"
        aria-labelledby={`label-${identity}`}
        className="flex gap-4"
      >
        {[
          [true, t("yes")],
          [false, t("no")],
        ].map(([v, label]) => (
          <label key={String(v)} className="cursor-pointer rounded-lg border p-3 has-[:checked]:border-purple-700 has-[:checked]:bg-purple-50">
            <input
              type="radio"
              name={`q-${identity}`}
              checked={value === v}
              onChange={() => onChange(v)}
            />{" "}
            {label}
          </label>
        ))}
      </div>
    );
  if (
    ["single_choice", "multiple_choice", "scale", "rating", "nps"].includes(
      q.question_type,
    )
  ) {
    const numeric = q.question_type === "rating" || q.question_type === "nps";
    const options = numeric
      ? Array.from(
          {
            length: Math.max(
              0,
              Math.min(
                101,
                (q.question_type === "nps" ? 10 : (r.max ?? 5)) -
                  (q.question_type === "nps" ? 0 : (r.min ?? 1)) +
                  1,
              ),
            ),
          },
          (_, i) => String(i + (q.question_type === "nps" ? 0 : (r.min ?? 1))),
        )
      : shuffleSeed &&
          ["single_choice", "multiple_choice"].includes(q.question_type)
        ? shuffleOptions(q.options, `${shuffleSeed}:${q.id}`)
        : q.options;
    if (QUESTION_CAPABILITIES[q.question_type]?.dropdown && r.presentation === "dropdown") {
      return <FilteredChoice key={identity} options={options} labels={choiceLabels(q, options, locale)} labelId={common["aria-labelledby"]} value={value} onChange={onChange} allowOther={!!r.allow_other} otherOption={t("otherOption")} otherPlaceholder={t("otherOptionPlaceholder")} />;
    }
    return (
      <div
        role="group"
        aria-labelledby={`label-${identity}`}
        className="flex flex-wrap gap-3"
      >
        {options.map((option) => (
          <label
            key={option}
            className={`border border-slate-300 rounded-lg p-3 cursor-pointer transition-colors hover:bg-slate-50 has-[:checked]:bg-purple-50 has-[:checked]:border-purple-700 focus-within:ring-2 focus-within:ring-purple-600 ${numeric ? "min-w-11 text-center" : "max-w-full"}`}
          >
            <input
              type={
                q.question_type === "multiple_choice" ? "checkbox" : "radio"
              }
              name={`q-${identity}`}
              className={numeric ? "sr-only" : ""}
              checked={
                q.question_type === "multiple_choice"
                  ? (value || []).includes(option)
                  : value === (numeric ? Number(option) : option)
              }
              onChange={(e) =>
                onChange(
                  q.question_type === "multiple_choice"
                    ? e.target.checked
                    ? [...(value || []).filter((item: string) => item !== NONE_VALUE), option]
                      : (value || []).filter((x: string) => x !== option)
                    : numeric
                      ? Number(option)
                      : option,
                )
              }
            />{" "}
            <span>{choiceLabel(q, option, locale)}</span>
          </label>
        ))}
        {r.allow_other && ["single_choice", "multiple_choice"].includes(q.question_type) && (
          <label className="w-full max-w-xl rounded-lg border border-slate-300 p-3 has-[:checked]:border-purple-700 has-[:checked]:bg-purple-50">
            <span className="flex items-center gap-2">
              <input
                type={q.question_type === "multiple_choice" ? "checkbox" : "radio"}
                name={`q-${identity}`}
                checked={q.question_type === "multiple_choice"
                  ? Array.isArray(value) && value.some((item: string) => item.startsWith(OTHER_PREFIX))
                  : typeof value === "string" && value.startsWith(OTHER_PREFIX)}
                onChange={(event) => {
                  if (q.question_type === "multiple_choice") {
                    const selected: string[] = Array.isArray(value) ? value : [];
                    const withoutOther = selected.filter((item) => !item.startsWith(OTHER_PREFIX) && item !== NONE_VALUE);
                    onChange(event.target.checked ? [...withoutOther, OTHER_PREFIX] : withoutOther);
                  } else {
                    onChange(OTHER_PREFIX);
                  }
                }}
              />
              {t("otherOption")}
            </span>
            {(q.question_type === "multiple_choice"
              ? Array.isArray(value) && value.some((item: string) => item.startsWith(OTHER_PREFIX))
              : typeof value === "string" && value.startsWith(OTHER_PREFIX)) && (
              <input
                type="text"
                dir="auto"
                maxLength={500}
                aria-label={t("otherOptionPlaceholder")}
                placeholder={t("otherOptionPlaceholder")}
                className="mt-3 w-full rounded-md border border-slate-300 px-3 py-2"
                value={q.question_type === "multiple_choice"
                  ? (Array.isArray(value) ? value.find((item: string) => item.startsWith(OTHER_PREFIX))?.slice(OTHER_PREFIX.length) : "") || ""
                  : typeof value === "string" ? value.slice(OTHER_PREFIX.length) : ""}
                onChange={(event) => {
                  const nextOther = `${OTHER_PREFIX}${event.target.value}`;
                  if (q.question_type === "multiple_choice") {
                    const selected: string[] = Array.isArray(value) ? value : [];
                    onChange(selected.map((item) => item.startsWith(OTHER_PREFIX) ? nextOther : item));
                  } else onChange(nextOther);
                }}
              />
            )}
          </label>
        )}
        {r.allow_none && q.question_type === "multiple_choice" && (
          <label className="w-full rounded-lg border border-slate-300 p-3 has-[:checked]:border-purple-700 has-[:checked]:bg-purple-50">
            <input
              type="checkbox"
              checked={Array.isArray(value) && value.includes(NONE_VALUE)}
              onChange={(event) => onChange(event.target.checked ? [NONE_VALUE] : [])}
            />{" "}{t("noneOfTheAbove")}
          </label>
        )}
        {q.question_type === "nps" && (
          <div className="basis-full flex justify-between text-sm text-gray-600">
            <span>{t("npsLow")}</span>
            <span>{t("npsHigh")}</span>
          </div>
        )}
      </div>
    );
  }
  if (q.question_type === "matrix")
    return (
      <div className="space-y-3">
        {(r.rows || []).map((row) => (
          <label key={row} className="block">
            {matrixLabels?.["matrix_rows_" + row] || row}
            <select
              {...common}
              value={value?.[row] || ""}
              onChange={(e) => onChange({ ...value, [row]: e.target.value })}
            >
              <option value="">{t("select")}</option>
              {(r.columns || q.options).map((column) => (
                <option key={column} value={column}>{matrixLabels?.["matrix_columns_" + column] || choiceLabel(q, column, locale)}</option>
              ))}
            </select>
          </label>
        ))}
      </div>
    );
  if (q.question_type === "ranking") {
    const selected: string[] = Array.isArray(value) ? value : [];
    return (
      <div className="space-y-2">
        {q.options.map((_, i) => (
          <label key={i} className="block">
            {t("rank", { number: i + 1 })}
            <select
              {...common}
              value={selected[i] || ""}
              onChange={(e) => {
                const next = [...selected];
                next[i] = e.target.value;
                onChange(next);
              }}
            >
              <option value="">{t("select")}</option>
              {q.options
                .filter(
                  (option) =>
                    !selected.includes(option) || selected[i] === option,
                )
                .map((option) => (
                  <option key={option} value={option}>{choiceLabel(q, option, locale)}</option>
                ))}
            </select>
          </label>
        ))}
      </div>
    );
  }
  return (
    <p role="alert" className="text-red-700">
      {t("unsupported")}
    </p>
  );
}
function shuffleOptions(options: string[], seed: string) {
  let state = 2166136261;
  for (let i = 0; i < seed.length; i++)
    state = Math.imul(state ^ seed.charCodeAt(i), 16777619) >>> 0;
  const shuffled = [...options];
  for (let i = shuffled.length - 1; i > 0; i--) {
    state = (Math.imul(state, 1664525) + 1013904223) >>> 0;
    const j = state % (i + 1);
    [shuffled[i], shuffled[j]] = [shuffled[j], shuffled[i]];
  }
  return shuffled;
}

function choiceLabel(q: Question, option: string, locale: "fa" | "en" | "fr") {
  const index = q.options.indexOf(option);
  return index < 0 ? option : optionLabelForLocale(q, index, locale);
}

function choiceLabels(q: Question, options: string[], locale: "fa" | "en" | "fr") {
  return Object.fromEntries(options.map((option) => [option, choiceLabel(q, option, locale)]));
}

function FilteredChoice({ options, labels = {}, labelId, value, onChange, allowOther, otherOption, otherPlaceholder }: {
  options: string[];
  labels?: Record<string, string>;
  labelId: string;
  value?: string;
  onChange: (value: string) => void;
  allowOther?: boolean;
  otherOption?: string;
  otherPlaceholder?: string;
}) {
  const { t } = useTranslation("builderExtras");
  const [query, setQuery] = useState("");
  const term = query.trim().toLocaleLowerCase();
  const matches = options.filter(option => (labels[option] || option).toLocaleLowerCase().includes(term));
  const otherSelected = !!value?.startsWith(OTHER_PREFIX);
  return (
    <div className="space-y-2" role="group" aria-labelledby={labelId}>
      <input type="search" className="border p-3 rounded w-full" aria-label={t("filterChoices")}
        placeholder={t("filterChoices")} value={query} onChange={event => setQuery(event.target.value)} />
      <select className="border p-3 rounded w-full" aria-labelledby={labelId} value={otherSelected ? OTHER_PREFIX : value ?? ""}
        onChange={event => { onChange(event.target.value === OTHER_PREFIX ? OTHER_PREFIX : event.target.value); setQuery(""); }}>
        <option value="">{t("chooseAnswer")}</option>
        {value && !otherSelected && !matches.includes(value) && options.includes(value) && <option value={value}>{labels[value] || value}</option>}
        {matches.map(option => <option key={option} value={option}>{labels[option] || option}</option>)}
        {allowOther && <option value={OTHER_PREFIX}>{otherOption}</option>}
      </select>
      {allowOther && otherSelected && <input type="text" dir="auto" maxLength={500}
        aria-label={otherPlaceholder} placeholder={otherPlaceholder}
        className="border p-3 rounded w-full" value={value?.slice(OTHER_PREFIX.length) || ""}
        onChange={event => onChange(`${OTHER_PREFIX}${event.target.value}`)} />}
      <p role="status">{term && t("matchingOptions", { count: matches.length })}</p>
    </div>
  );
}
