import { useTranslation } from "react-i18next";
import { useCallback, useEffect, useMemo, useRef, useState } from "react";
import { Survey, Question, QUESTION_CAPABILITIES, SurveyLocale } from "../types/survey";
import { apiClient, ApiError, SURVEY_API } from "../services/api";
import QuestionContent from "./QuestionContent";
import { activeQuestions, present } from "../lib/logic";
import { displaySections, shuffled as shuffleOptions } from "../lib/displayOrder";
import { useLocale } from "../i18n/LocaleProvider";
import { optionLabelForLocale, pairedLabel, surveyDisplay } from "../lib/surveyLocalization";
import styles from "./SurveyRunner.module.css";
import {
  Theme,
  themeCssVars,
  themeFromSettings,
  themeText,
  isValidLogoUrl,
} from "../lib/theme";
export { activeQuestions, isVisible } from "../lib/logic";
type Answers = Record<string, any>;
const OTHER_PREFIX = "__porsnama_other__:";
const NONE_VALUE = "__porsnama_none__";
const SAVE_DELAY = 1200;
type SaveState = "idle" | "saving" | "saved" | "error";
type Session = { responseId: string; resumeToken: string };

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
  if (["single_choice", "scale"].includes(q.question_type) && value === NONE_VALUE && !r.allow_none)
    return t("exclusiveNone");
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
  survey: source,
  preview: previewOnly = false,
  previewLanguage,
  offlineSubmit,
  token,
  invitationToken,
  resume,
  onResumed,
}: {
  survey: Survey;
  preview?: boolean;
  previewLanguage?: SurveyLocale;
  offlineSubmit?: (answers: {question: number; answer_value: unknown}[], language: string) => Promise<void>;
  token?: string;
  invitationToken?: string;
  resume?: { responseId: string; token: string };
  onResumed?: () => void;
}) {
  const preview = previewOnly || !!offlineSubmit;
  const { t } = useTranslation("survey", { lng: previewLanguage });
  const { locale } = useLocale();
  const { survey, primary, secondary, parallel } = useMemo(
    () => surveyDisplay(source, preview ? previewLanguage : locale), [source, preview, locale, previewLanguage],
  );
  const alternateQuestions = useMemo(() => new Map(
    parallel?.sections.flatMap(section => section.questions.map(question => [question.id, question] as const)),
  ), [parallel]);
  function second(first?: string, other?: string) {
    if (!secondary || !other || other === first) return null;
    return <span lang={secondary} dir={secondary === "fa" ? "rtl" : "ltr"}
      className="block mt-1 text-[0.9em] font-normal">{other}</span>;
  }
  const invite = invitationToken ?? token;
  const theme: Theme = useMemo(() => themeFromSettings(survey.settings), [survey.settings]);
  const vars = useMemo(() => themeCssVars(theme), [theme]);
  const partial = survey.settings?.partial_responses;
  const partialEnabled = partial?.enabled !== false;
  const consentText = useMemo(() => {
    const raw = partial?.consent_text;
    if (typeof raw === "string") return raw.trim();
    if (raw && typeof raw === "object") return themeText(raw, locale);
    return "";
  }, [partial, locale]);
  const [answers, setAnswers] = useState<Answers>({});
  const [page, setPage] = useState(0);
  const [questionIndex, setQuestionIndex] = useState(0);
  const [errors, setErrors] = useState<Record<string, string>>({});
  const [error, setError] = useState("");
  const [started, setStarted] = useState(false);
  const [done, setDone] = useState(false);
  const [declined, setDeclined] = useState(false);
  const [busy, setBusy] = useState(false);
  const [ready, setReady] = useState(false);
  const [responseId, setResponseId] = useState("");
  const [session, setSession] = useState<Session | null>(null);
  const [consent, setConsent] = useState(false);
  const [consentError, setConsentError] = useState(false);
  const [saveState, setSaveState] = useState<SaveState>("idle");
  const [savedAt, setSavedAt] = useState("");
  const [resumeNotice, setResumeNotice] = useState("");
  const [copyStatus, setCopyStatus] = useState("");
  const [copyLink, setCopyLink] = useState("");
  const [resuming, setResuming] = useState(!!resume && !preview);
  const sessionRef = useRef<Session | null>(null);
  const answersRef = useRef<Answers>({});
  const pageRef = useRef(0);
  const saveTimer = useRef<ReturnType<typeof setTimeout> | null>(null);
  const dirtyRef = useRef(false);
  const key = `survey-draft:${survey.id}:${survey.published_version || 0}:${invite || "public"}`;
  const contentLanguage = survey.settings?.language || "fa";
  const rtl = contentLanguage === "fa";

  useEffect(() => { sessionRef.current = session; }, [session]);
  useEffect(() => { answersRef.current = answers; }, [answers]);
  useEffect(() => { pageRef.current = page; }, [page]);

  const sessionUrl = (id: string) =>
    `${SURVEY_API}/public/surveys/${survey.id}/sessions/${id}/`;

  const persistLocal = useCallback(
    (next: { answers?: Answers; page?: number; responseId?: string; completed?: boolean; session?: Session | null; consent?: boolean }) => {
      try {
        const existing = localStorage.getItem(key);
        const previous = existing ? JSON.parse(existing) : {};
        localStorage.setItem(
          key,
          JSON.stringify({
            answers: next.completed ? {} : next.answers ?? previous.answers ?? {},
            page: next.page ?? previous.page ?? 0,
            responseId: next.responseId ?? previous.responseId ?? responseId,
            completed: next.completed ?? previous.completed ?? false,
            session: next.session !== undefined ? next.session : previous.session ?? null,
            consent: next.consent ?? previous.consent ?? false,
          }),
        );
      } catch {
        setError(t("storage"));
      }
    },
    [key, responseId, t],
  );

  // Initial load: local draft first, then server resume when ?resume=... is present.
  useEffect(() => {
    if (preview) {
      setReady(true);
      setResuming(false);
      return;
    }
    let live = true;
    let initialId = "";
    let draft: any = null;
    try {
      const saved = localStorage.getItem(key);
      if (saved) {
        draft = JSON.parse(saved);
        initialId = draft.responseId || crypto.randomUUID();
        setStarted(Object.keys(draft.answers || {}).length > 0 || draft.page > 0);
        setAnswers(draft.answers || {});
        setPage(draft.page || 0);
        setResponseId(initialId);
        setDone(!!draft.completed);
        setConsent(!!draft.consent);
        if (draft.session?.responseId && draft.session?.resumeToken) {
          setSession(draft.session);
        }
      } else {
        initialId = crypto.randomUUID();
        setResponseId(initialId);
      }
    } catch {
      initialId = crypto.randomUUID();
      setResponseId(initialId);
    }
    if (resume) {
      setResuming(true);
      apiClient
        .request<any>(
          `${sessionUrl(resume.responseId)}?resume_token=${encodeURIComponent(resume.token)}`,
          "GET",
          undefined,
          true,
        )
        .then((data) => {
          if (!live) return;
          onResumed?.();
          if (data?.status === "completed") {
            setDone(true);
            setStarted(true);
            setSession(null);
            setResponseId(resume.responseId);
            persistLocal({ responseId: resume.responseId, completed: true, session: null, answers: {} });
            setResumeNotice(t("resumeCompleted"));
            return;
          }
          const restored = data?.answers && typeof data.answers === "object" ? data.answers : {};
          const nextSession = { responseId: resume.responseId, resumeToken: resume.token };
          setAnswers(restored);
          setPage(typeof data?.page === "number" && data.page >= 0 ? data.page : 0);
          setResponseId(resume.responseId);
          setSession(nextSession);
          setStarted(Object.keys(restored).length > 0 || (data?.page || 0) > 0);
          setConsent(true);
          setDone(false);
          persistLocal({
            answers: restored,
            page: typeof data?.page === "number" ? data.page : 0,
            responseId: resume.responseId,
            session: nextSession,
            consent: true,
            completed: false,
          });
        })
        .catch((e) => {
          if (!live) return;
          onResumed?.();
          setResumeNotice(t("resumeInvalid"));
        })
        .finally(() => {
          if (live) setResuming(false);
        });
    }
    setReady(true);
    return () => { live = false; };
    // eslint-disable-next-line react-hooks/exhaustive-deps
  }, [key, preview, resume?.responseId, resume?.token]);

  useEffect(() => {
    if (ready && !preview && !resuming) {
      persistLocal({ answers: done ? {} : answers, page, responseId, completed: done });
    }
    // eslint-disable-next-line react-hooks/exhaustive-deps
  }, [answers, page, ready, done, responseId, session, consent, preview, resuming, key]);

  const visible = useMemo(() => activeQuestions(survey, answers), [survey, answers]);
  const visibleAnswers: Answers = Object.fromEntries(visible.map((q) => [q.id, answers[q.id]]));
  const ordered = useMemo(() => survey.settings?.randomize_questions
    ? displaySections(survey.sections, preview ? "preview" : responseId)
    : survey.sections, [survey, preview, responseId]);
  const sections = ordered
    .map((s) => ({
      ...s,
      questions: s.questions.filter((q) => visible.some((v) => v.id === q.id)),
    }))
    .filter((s) => s.questions.length);
  const currentPage = Math.min(page, Math.max(0, sections.length - 1));
  const current = sections[currentPage];
  const alternateSection = parallel?.sections.find(s => s.id === current?.id);
  const oneQuestion = theme.mode === "one_question";
  const safeIndex = current ? Math.min(questionIndex, Math.max(0, current.questions.length - 1)) : 0;
  const shownQuestions = oneQuestion && current ? [current.questions[safeIndex]] : current?.questions || [];
  const heading = useRef<HTMLHeadingElement>(null);
  const firstInvalid = useRef<HTMLDivElement>(null);
  const invalidId = shownQuestions.find((q) => errors[q.id])?.id;
  const previousStep = useRef(`${currentPage}:${safeIndex}`);
  useEffect(() => {
    const step = `${currentPage}:${safeIndex}`;
    if (previousStep.current !== step || done) {
      previousStep.current = step;
      heading.current?.focus();
    }
  }, [currentPage, safeIndex, done]);
  const [validationAttempt, setValidationAttempt] = useState(0);
  useEffect(() => {
    firstInvalid.current?.focus();
  }, [validationAttempt]);

  const check = (questions: Question[]) => {
    const found: Record<string, string> = {};
    questions.forEach((q) => {
      const message = validate(q, answersRef.current[q.id] ?? answers[q.id], t);
      if (message) found[q.id] = message;
    });
    setErrors(found);
    if (Object.keys(found).length) setValidationAttempt((attempt) => attempt + 1);
    return !Object.keys(found).length;
  };

  const syncAnswers = (): Answers =>
    Object.fromEntries(
      Object.entries(answersRef.current).filter(([qid]) => visible.some((q) => String(q.id) === qid)),
    );

  const pushSession = useCallback(async (): Promise<boolean> => {
    const active = sessionRef.current;
    if (!active || preview) return false;
    setSaveState("saving");
    try {
      const body = {
        answers: syncAnswers(),
        page: pageRef.current,
        language: contentLanguage,
      };
      const data = await apiClient.request<{ saved_at?: string }>(
        sessionUrl(active.responseId),
        "PUT",
        body,
        true,
        { "X-Resume-Token": active.resumeToken },
      );
      const time = data?.saved_at ? new Date(data.saved_at) : new Date();
      setSavedAt(
        time.toLocaleTimeString(
          locale === "fa" ? "fa-IR" : locale === "fr" ? "fr-FR" : "en-GB",
          { hour: "2-digit", minute: "2-digit" },
        ),
      );
      setSaveState("saved");
      dirtyRef.current = false;
      return true;
    } catch {
      setSaveState("error");
      return false;
    }
    // eslint-disable-next-line react-hooks/exhaustive-deps
  }, [survey.id, preview, contentLanguage, locale, visible]);

  const ensureSession = useCallback(async (): Promise<Session | null> => {
    if (preview || !partialEnabled) return null;
    if (sessionRef.current) return sessionRef.current;
    if (consentText && !consent) return null;
    try {
      const data = await apiClient.request<any>(
        `${SURVEY_API}/public/surveys/${survey.id}/sessions/`,
        "POST",
        {
          response_id: responseId,
          ...(invite ? { token: invite } : {}),
          language: contentLanguage,
          consent: consentText ? true : consent,
        },
        true,
      );
      if (!data?.resume_token) return null;
      const next = { responseId: data.response_id || responseId, resumeToken: data.resume_token };
      setSession(next);
      sessionRef.current = next;
      if (data.status === "completed") setDone(true);
      return next;
    } catch (e) {
      if (e instanceof ApiError && e.status === 410) setSaveState("error");
      return null;
    }
  }, [preview, partialEnabled, consentText, consent, survey.id, responseId, invite, contentLanguage]);

  const scheduleSave = useCallback(() => {
    if (preview || !partialEnabled || !sessionRef.current) return;
    dirtyRef.current = true;
    if (saveTimer.current) clearTimeout(saveTimer.current);
    saveTimer.current = setTimeout(() => {
      saveTimer.current = null;
      void pushSession();
    }, SAVE_DELAY);
  }, [preview, partialEnabled, pushSession]);

  useEffect(() => {
    if (done || preview || !partialEnabled) return;
    if (!started && Object.keys(answers).length === 0) return;
    if (!sessionRef.current && !resuming) {
      if (!consentText || consent) void ensureSession();
    }
    // eslint-disable-next-line react-hooks/exhaustive-deps
  }, [started, done, consent, consentText, preview, partialEnabled, answers]);

  useEffect(() => {
    return () => {
      if (saveTimer.current) clearTimeout(saveTimer.current);
    };
  }, []);

  const pageChange = (next: number) => {
    setPage(next);
    pageRef.current = next;
    if (!preview) persistLocal({ page: next, answers: answersRef.current, responseId });
    setQuestionIndex(0);
    if (sessionRef.current && !preview && partialEnabled) {
      if (saveTimer.current) clearTimeout(saveTimer.current);
      saveTimer.current = null;
      void pushSession();
    }
  };

  const submit = async () => {
    if (!check(visible)) {
      const invalid = sections.findIndex((s) => s.questions.some((q) => validate(q, answers[q.id], t)));
      if (invalid >= 0) pageChange(invalid);
      return;
    }
    setBusy(true);
    setError("");
    if (saveTimer.current) clearTimeout(saveTimer.current);
    try {
      const rows = visible.filter(q => present(answers[q.id]))
        .map(q => ({ question: q.id, answer_value: answers[q.id] }));
      if (offlineSubmit) {
        await offlineSubmit(rows, contentLanguage);
        return;
      }
      if (!preview)
        await apiClient.request(
          `${SURVEY_API}/public/surveys/${survey.id}/submit/`,
          "POST",
          {
            token: invite,
            response_id: responseId,
            language: contentLanguage,
            ...(sessionRef.current ? { resume_token: sessionRef.current.resumeToken } : {}),
            answers: rows,
          },
          true,
        );
      setDone(true);
      setSession(null);
      sessionRef.current = null;
      if (!preview) try { localStorage.removeItem(key); } catch { /* storage unavailable */ }
    } catch (e) {
      setError(String(e));
    } finally {
      setBusy(false);
    }
  };

  const start = async () => {
    if (consentText && !consent && partialEnabled && !preview) {
      setConsentError(true);
      return;
    }
    setConsentError(false);
    setStarted(true);
    requestAnimationFrame(() => heading.current?.focus());
    if (!preview && partialEnabled && !sessionRef.current) void ensureSession();
  };

  const clearDraft = async () => {
    if (!confirm(t("clearConfirm"))) return;
    if (sessionRef.current && !preview) {
      try {
        await apiClient.request(sessionUrl(sessionRef.current.responseId), "DELETE", undefined, true, {
          "X-Resume-Token": sessionRef.current.resumeToken,
        });
      } catch {
        // Best effort: expired or unknown sessions still clear local state.
      }
    }
    if (saveTimer.current) clearTimeout(saveTimer.current);
    setErrors({});
    setError("");
    setAnswers({});
    answersRef.current = {};
    setPage(0);
    setQuestionIndex(0);
    setDone(false);
    setSession(null);
    sessionRef.current = null;
    setSaveState("idle");
    setSavedAt("");
    setResponseId(crypto.randomUUID());
    try { localStorage.removeItem(key); } catch { /* storage unavailable */ }
  };

  const resumeLink = () => {
    if (typeof window === "undefined" || !sessionRef.current) return "";
    const url = new URL(window.location.href);
    url.searchParams.delete("resume");
    url.searchParams.delete("resume_token");
    url.searchParams.set("resume", sessionRef.current.responseId);
    url.searchParams.set("resume_token", sessionRef.current.resumeToken);
    if (invite) url.searchParams.set("token", invite);
    return url.toString();
  };

  const copyResume = async () => {
    const link = resumeLink();
    if (!link) return;
    try {
      await navigator.clipboard.writeText(link);
      setCopyStatus(t("resumeLinkCopied"));
    } catch {
      setCopyStatus(t("resumeLinkManual"));
    }
    setCopyLink(link);
  };

  const logo = isValidLogoUrl(theme.logo_url) ? theme.logo_url : "";
  const welcomeTitle = themeText(theme.welcome_title, primary) || survey.title;
  const welcomeText = themeText(theme.welcome_text, primary) || survey.description;
  const finishTitle = (lng: SurveyLocale) => themeText(theme.completion_title, lng) || t(previewOnly ? "previewDone" : "submitted", { lng });
  const finishText = (lng: SurveyLocale) => themeText(theme.completion_text, lng) || t("thanks", { lng });
  const completionTitle = finishTitle(primary);
  const completionText = finishText(primary);

  if (survey.settings?.welcome === true && !started && !done) {
    if (!ready || resuming) return <p role="status">{t("loading")}</p>;
    return (
      <section dir={rtl ? "rtl" : "ltr"} lang={contentLanguage} style={vars}
        className={`mx-auto max-w-3xl px-6 py-16 text-center break-words ${styles.root} ${styles.card} ${styles.screen}`}>
        {logo && <img src={logo} alt="" className={styles.logo} />}
        <h1 className="text-3xl font-bold" dir="auto">{welcomeTitle}
          {secondary && second(welcomeTitle, themeText(theme.welcome_title, secondary) || parallel?.title)}</h1>
        {welcomeText && <p dir="auto" className={`mx-auto my-6 max-w-lg whitespace-pre-wrap leading-8 ${styles.muted}`}>{welcomeText}
          {secondary && second(welcomeText, themeText(theme.welcome_text, secondary) || parallel?.description)}</p>}
        {resumeNotice && <p role="status" className={styles.accent}>{resumeNotice}</p>}
        {consentText && !preview && partialEnabled && (
          <label className={`mx-auto my-4 flex max-w-lg items-start gap-2 text-start ${styles.muted}`}>
            <input type="checkbox" checked={consent} onChange={(e) => { setConsent(e.target.checked); setConsentError(false); }} />
            <span>{consentText}</span>
          </label>
        )}
        {consentError && <p role="alert" className={styles.errorText}>{t("consentRequired")}</p>}
        <button className={`px-10 py-3 font-semibold ${styles.primary}`} onClick={() => void start()}>{t("startSurvey")}</button>
      </section>
    );
  }
  if (declined) return <p role="status">{t("invite_declined")}</p>;
  if (done)
    return (
      <section dir={rtl ? "rtl" : "ltr"} lang={contentLanguage} style={vars}
        className={`p-8 text-center space-y-4 ${styles.root} ${styles.card} ${styles.screen}`}>
        {logo && <img src={logo} alt="" className={styles.logo} />}
        <span className={styles.completeMark} aria-hidden="true">✓</span>
        <h1 ref={heading} tabIndex={-1} className="text-2xl font-bold">{completionTitle}{secondary && second(completionTitle, finishTitle(secondary))}</h1>
        <p className="whitespace-pre-wrap leading-8">{completionText}{secondary && second(completionText, finishText(secondary))}</p>
        {(preview || survey.settings?.allow_multiple) && (
          <button
            className={`px-5 py-3 ${styles.secondary}`}
            onClick={() => {
              setDone(false);
              setAnswers({});
              setPage(0);
              setQuestionIndex(0);
              setResponseId(crypto.randomUUID());
              setSession(null);
              sessionRef.current = null;
              if (!preview) try { localStorage.removeItem(key); } catch { /* storage unavailable */ }
              setStarted(false);
            }}
          >
            {t("restart")}
          </button>
        )}
      </section>
    );
  if (!ready || resuming) return <p role="status">{t("loading")}</p>;
  const isLastQuestion = !oneQuestion || safeIndex >= (current?.questions.length || 1) - 1;
  const isLastPage = currentPage >= sections.length - 1;
  const atEnd = isLastQuestion && isLastPage;
  const answeredCount = visible.filter(q => present(answers[q.id]) && !validate(q, answers[q.id], t)).length;
  return (
    <section
      dir={rtl ? "rtl" : "ltr"}
      lang={contentLanguage}
      style={vars}
      className={`p-4 md:p-8 shadow-sm break-words ${styles.root} ${styles.card}`}
    >
      {logo && <img src={logo} alt="" className={styles.logo} />}
      <h1 className="text-2xl font-bold">{survey.title}{second(survey.title, parallel?.title)}</h1>
      {survey.description && <p className={`whitespace-pre-wrap leading-7 ${styles.muted}`}>{survey.description}{second(survey.description, parallel?.description)}</p>}
      {preview ? (
        <p className={styles.previewNotice}>{t("previewNotice")}</p>
      ) : (
        <p className={`text-sm ${styles.muted}`}>{t("draftNotice")}</p>
      )}
      {resumeNotice && <p role="status" className={styles.accent}>{resumeNotice}</p>}
      {consentText && !preview && partialEnabled && !session && (
        <div className={`mt-3 text-sm ${styles.bar}`}>
          <label className="flex items-start gap-2">
            <input type="checkbox" checked={consent} onChange={(e) => setConsent(e.target.checked)} />
            <span>{consentText}</span>
          </label>
        </div>
      )}
      {theme.show_progress && visible.length > 0 && (
        <div className={styles.progressPanel}>
          <div className={styles.progressLabels}>
            <span id="survey-progress">
              {t("answeredProgress", { lng: primary, current: answeredCount, total: visible.length })}
            </span>
            <strong>{new Intl.NumberFormat(primary, { style: "percent" }).format(answeredCount / visible.length)}</strong>
          </div>
          <progress aria-labelledby="survey-progress" className={styles.progress}
            max={visible.length} value={answeredCount} />
          {sections.length > 1 && <span className={styles.muted}>
            {t("pageProgress", { lng: primary, current: currentPage + 1, total: sections.length })}
          </span>}
        </div>
      )}
      {invite && !preview && !survey.settings?.anonymous && (
        <button type="button" disabled={busy} className="text-sm underline"
          onClick={async () => {
            if (!window.confirm(t("declineConfirm"))) return;
            setBusy(true);
            try {
              await apiClient.request(`${SURVEY_API}/public/surveys/${survey.id}/decline/`, "POST", {token:invite, confirm:true}, true);
              if (saveTimer.current) clearTimeout(saveTimer.current);
              sessionRef.current = null;
              setReady(false);
              setDone(true);
              setDeclined(true);
              try { localStorage.removeItem(key); } catch { /* storage unavailable */ }
            } catch { setError(t("declineFailed")); }
            finally { setBusy(false); }
          }}>{t("declineInvite")}</button>
      )}
      {error && (
        <p role="alert" className={styles.errorText}>
          {error}
        </p>
      )}
      {!preview && partialEnabled && session && (
        <div className={`mt-3 text-sm ${styles.bar}`}>
          {saveState === "saving" && <span role="status" className={styles.muted}>{t("saveSaving")}</span>}
          {saveState === "saved" && <span role="status" className={styles.muted}>{t("saveSaved", { time: savedAt })}</span>}
          {saveState === "error" && (
            <span role="alert" className={styles.errorText}>
              {t("saveFailed")}{" "}
              <button type="button" className="underline" onClick={() => void pushSession()}>{t("retry")}</button>
            </span>
          )}
          {Object.keys(syncAnswers()).length > 0 && (
            <button type="button" className="underline" onClick={() => void copyResume()}>{t("resumeLink")}</button>
          )}
          {copyStatus && <span role="status" className={styles.accent}>{copyStatus}</span>}
          {copyLink && (
            <input
              readOnly
              dir="ltr"
              aria-label={t("resumeLink")}
              className={`w-full text-xs ${styles.input}`}
              value={copyLink}
              onFocus={(e) => e.currentTarget.select()}
            />
          )}
        </div>
      )}
      <form
        className={`mt-6 ${styles.gap}`}
        onSubmit={(e) => {
          e.preventDefault();
          if (!atEnd) {
            const questions = oneQuestion && current ? [current.questions[safeIndex]] : current?.questions || [];
            if (current && check(questions)) {
              if (oneQuestion && safeIndex < current.questions.length - 1) {
                setQuestionIndex(safeIndex + 1);
              } else {
                pageChange(currentPage + 1);
              }
            }
          } else submit();
        }}
      >
        <fieldset disabled={busy} className={styles.gap}>
          {!current && <p role="status">{t("noVisibleQuestions")}</p>}
          {current && (
            <>
              <h2 ref={heading} tabIndex={-1} className="text-xl font-bold">{current.title}{second(current.title, alternateSection?.title)}</h2>
              {current.description && <p className={styles.muted}>{current.description}{second(current.description, alternateSection?.description)}</p>}
              {shownQuestions.map((q) => (
                <div
                  key={q.id}
                  ref={q.id === invalidId ? firstInvalid : undefined}
                  tabIndex={-1}
                  role="group"
                  aria-labelledby={`label-${q.id}`}
                  aria-describedby={errors[q.id] ? `error-${q.id}` : undefined}
                  className={`space-y-3 pt-5 scroll-mt-6 ${styles.field}`}
                >
                  <div className={styles.questionLabel} id={`label-${q.id}`}>
                    <QuestionContent
                      text={q.question_text}
                      html={q.question_html}
                      answers={visibleAnswers}
                    />
                    {secondary && alternateQuestions.has(q.id) && (() => {
                      const other = alternateQuestions.get(q.id)!;
                      if (other.question_text === q.question_text && other.question_html === q.question_html) return null;
                      return <div dir={secondary === "fa" ? "rtl" : "ltr"} lang={secondary} className="mt-2 font-normal">
                        <QuestionContent text={other.question_text} html={other.question_html} answers={visibleAnswers} />
                      </div>;
                    })()}
                    {!secondary && q.validation_rules?.secondary_text && (
                      <div dir='auto' className={`mt-2 whitespace-pre-wrap break-words font-medium ${styles.accent}`}>
                        {q.validation_rules.secondary_text}
                      </div>
                    )}
                    {q.is_required && <span className={styles.danger}> *</span>}
                  </div>
                  <QuestionAnswerInput
                    q={q}
                    primary={primary}
                    secondary={secondary}
                    shuffleSeed={
                      survey.settings?.randomize_options
                        ? preview
                          ? "preview"
                          : responseId
                        : undefined
                    }
                    value={answers[q.id]}
                    onChange={(value) => {
                      setAnswers((previous) => ({ ...previous, [q.id]: value }));
                      if (errors[q.id]) {
                        setErrors({ ...errors, [q.id]: validate(q, value, t) });
                      }
                      scheduleSave();
                    }}
                  />
                  {errors[q.id] && (
                    <p id={`error-${q.id}`} role="alert" className={styles.errorText}>
                      {validate(q, answers[q.id], (key, options) => String(t(key, { ...options, lng: primary })))}
                      {secondary && second("", validate(q, answers[q.id], (key, options) => String(t(key, { ...options, lng: secondary }))))}
                    </p>
                  )}
                </div>
              ))}
            </>
          )}
          <div className={`flex flex-wrap gap-3 pt-5 ${styles.field}`}>
            {theme.show_back && (currentPage > 0 || safeIndex > 0) && (
              <button
                type="button"
                disabled={currentPage === 0 && safeIndex === 0}
                className={`px-5 py-3 ${styles.secondary}`}
                onClick={() => {
                  if (oneQuestion && safeIndex > 0) setQuestionIndex(safeIndex - 1);
                  else if (currentPage > 0) {
                    pageChange(currentPage - 1);
                    if (oneQuestion) setQuestionIndex(sections[currentPage - 1].questions.length - 1);
                  }
                }}
              >
                {t("previous")}
              </button>
            )}
            <button
              type="submit"
              disabled={!visible.length || busy}
              className={`px-6 py-3 font-semibold ${styles.primary}`}
            >
              {busy
                ? t("submitting")
                : atEnd
                  ? t(previewOnly ? "finishPreview" : "submit")
                  : t("next")}
            </button>
            {!preview && (
              <button
                type="button"
                className={`ms-auto px-3 py-3 hover:underline ${styles.muted}`}
                onClick={() => void clearDraft()}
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
  primary,
  secondary,
  value,
  onChange,
  shuffleSeed,
  inputId,
}: {
  q: Question;
  primary?: SurveyLocale;
  secondary?: SurveyLocale;
  inputId?: string;
  shuffleSeed?: string;
  value: any;
  onChange: (v: any) => void;
}) {
  const { t: translate } = useTranslation("survey");
  const { locale: fallback } = useLocale();
  const locale = primary || fallback;
  const t = (key: string, values?: { number: number }) => pairedLabel(translate(key, { ...values, lng: locale }), locale,
    secondary && translate(key, { ...values, lng: secondary }), secondary);
  const label = (option: string, field?: string) => {
    const read = (language: SurveyLocale) => {
      const matrix = q.translations?.[language] as Record<string, string> | undefined;
      return (field && matrix?.[field + option]) || (field === "matrix_rows_" ? option : choiceLabel(q, option, language));
    };
    return pairedLabel(read(locale), locale, secondary && read(secondary), secondary);
  };
  const r = q.validation_rules || {};
  const identity = inputId || String(q.id);
  const otherInput = useRef<HTMLInputElement>(null);
  const focusOther = useRef(false);
  const multiple = q.question_type === "multiple_choice";
  const selected = Array.isArray(value) ? value : [];
  const otherValue = multiple
    ? selected.find((item: string) => item.startsWith(OTHER_PREFIX))
    : typeof value === "string" && value.startsWith(OTHER_PREFIX) ? value : undefined;
  const otherPrompt = r.other_prompt?.trim() || t("otherOptionPlaceholder");
  useEffect(() => {
    if (focusOther.current && otherValue !== undefined) otherInput.current?.focus();
    focusOther.current = false;
  }, [otherValue]);
  const common = {
    "aria-labelledby": `label-${identity}`,
    className: styles.input,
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
        className={styles.choices}
      >
        {[
          [true, t("yes")],
          [false, t("no")],
        ].map(([v, label]) => (
          <label key={String(v)} className={`${styles.option} ${styles.choice}`}>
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
      return <FilteredChoice key={identity} options={options} labels={Object.fromEntries(options.map(option => [option, label(option)]))} labelId={common["aria-labelledby"]} value={value} onChange={onChange} allowOther={!!r.allow_other} allowNone={!!r.allow_none} noneOption={t("noneOfTheAbove")} otherOption={t("otherOption")} otherPlaceholder={otherPrompt} />;
    }
    return (
      <div
        role="group"
        aria-labelledby={`label-${identity}`}
        className={numeric ? styles.scores : q.question_type === "scale" ? styles.scale : styles.choices}
        data-columns={numeric ? undefined : r.option_columns}
      >
        {options.map((option, index) => (
          <label
            key={option}
            className={`${styles.option} ${numeric ? styles.score : styles.choice}`}
            data-scale={q.question_type === "scale" ? index + 1 : undefined}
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
            {q.question_type === "scale" && <span className={styles.scaleIndex} aria-hidden="true">
              {(index + 1).toLocaleString(locale)}
            </span>}
            <span dir="auto">{label(option)}</span>
          </label>
        ))}
        {r.allow_other && !numeric && (
          <div className={`${styles.option} ${styles.extraChoice}`}>
            <label className={styles.extraLabel}>
              <input
                type={multiple ? "checkbox" : "radio"}
                name={`q-${identity}`}
                checked={otherValue !== undefined}
                onChange={event => {
                  focusOther.current = event.target.checked;
                  if (!multiple) {
                    onChange(OTHER_PREFIX);
                    return;
                  }
                  const rest = selected.filter((item: string) => !item.startsWith(OTHER_PREFIX) && item !== NONE_VALUE);
                  onChange(event.target.checked ? [...rest, OTHER_PREFIX] : rest);
                }}
              />
              {t("otherOption")}
            </label>
            {otherValue !== undefined && (
              <input ref={otherInput} type="text" dir="auto" maxLength={500}
                aria-label={otherPrompt} placeholder={otherPrompt}
                className={styles.input} value={otherValue.slice(OTHER_PREFIX.length)}
                onChange={event => {
                  const next = OTHER_PREFIX + event.target.value;
                  onChange(multiple ? selected.map((item: string) => item.startsWith(OTHER_PREFIX) ? next : item) : next);
                }}
              />
            )}
          </div>
        )}
        {r.allow_none && !numeric && (
          <label className={`${styles.option} ${styles.extraChoice}`}>
            <input
              type={multiple ? "checkbox" : "radio"}
              name={`q-${identity}`}
              checked={multiple ? selected.includes(NONE_VALUE) : value === NONE_VALUE}
              onChange={event => onChange(multiple ? event.target.checked ? [NONE_VALUE] : [] : NONE_VALUE)}
            />
            {t("noneOfTheAbove")}
          </label>
        )}
        {q.question_type === "nps" && (
          <div className={`basis-full flex justify-between text-sm ${styles.muted}`}>
            <span>{t("npsLow")}</span>
            <span>{t("npsHigh")}</span>
          </div>
        )}
      </div>
    );
  }
  if (q.question_type === "matrix") {
    const rows = r.rows || [];
    const columns = r.columns || q.options;
    const answers: Record<string, string> = value && typeof value === "object" ? value : {};
    const columnLabel = (column: string) => label(column, "matrix_columns_");
    const rowLabel = (row: string) => label(row, "matrix_rows_");
    return (
      <div className={styles.matrixWrap}>
        <table className={styles.matrixTable} aria-labelledby={common["aria-labelledby"]}
          data-wide={columns.length > 7 || undefined}>
          <thead>
            <tr>
              <th scope="col">{t("matrixStatements")}</th>
              {columns.map(column => <th key={column} scope="col"><bdi>{columnLabel(column)}</bdi></th>)}
            </tr>
          </thead>
          <tbody>
            {rows.map((row, index) => (
              <tr key={row}>
                <th scope="row"><bdi>{rowLabel(row)}</bdi></th>
                {columns.map(column => (
                  <td key={column}>
                    <label className={styles.matrixCell}>
                      <input type="radio" name={`q-${identity}-row-${index}`}
                        aria-label={rowLabel(row) + " · " + columnLabel(column)}
                        checked={Object.prototype.hasOwnProperty.call(answers, row) && answers[row] === column}
                        onChange={() => onChange({ ...answers, [row]: column })} />
                      <bdi>{columnLabel(column)}</bdi>
                    </label>
                  </td>
                ))}
              </tr>
            ))}
          </tbody>
        </table>
      </div>
    );
  }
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
                  <option key={option} value={option}>{label(option)}</option>
                ))}
            </select>
          </label>
        ))}
      </div>
    );
  }
  return (
    <p role="alert" className={styles.errorText}>
      {t("unsupported")}
    </p>
  );
}

function choiceLabel(q: Question, option: string, locale: "fa" | "en" | "fr") {
  const index = q.options.indexOf(option);
  return index < 0 ? option : optionLabelForLocale(q, index, locale);
}


function FilteredChoice({ options, labels = {}, labelId, value, onChange, allowOther, allowNone, noneOption, otherOption, otherPlaceholder }: {
  options: string[];
  labels?: Record<string, string>;
  labelId: string;
  value?: string;
  onChange: (value: string) => void;
  allowOther?: boolean;
  allowNone?: boolean;
  noneOption?: string;
  otherOption?: string;
  otherPlaceholder?: string;
}) {
  const { t } = useTranslation("builderExtras");
  const [query, setQuery] = useState("");
  const term = query.trim().toLocaleLowerCase();
  const matches = options.filter(option => (labels[option] || option).toLocaleLowerCase().includes(term));
  const otherSelected = !!value?.startsWith(OTHER_PREFIX);
  const otherInput = useRef<HTMLInputElement>(null);
  const focusOther = useRef(false);
  useEffect(() => {
    if (otherSelected && focusOther.current) otherInput.current?.focus();
    focusOther.current = false;
  }, [otherSelected]);
  return (
    <div className="space-y-2" role="group" aria-labelledby={labelId}>
      <input type="search" className={styles.input} aria-label={t("filterChoices")}
        placeholder={t("filterChoices")} value={query} onChange={event => setQuery(event.target.value)} />
      <select className={styles.input} aria-labelledby={labelId} value={otherSelected ? OTHER_PREFIX : value ?? ""}
        onChange={event => {
          focusOther.current = event.target.value === OTHER_PREFIX;
          onChange(event.target.value);
          setQuery("");
        }}>
        <option value="">{t("chooseAnswer")}</option>
        {value && !otherSelected && !matches.includes(value) && options.includes(value) && <option value={value}>{labels[value] || value}</option>}
        {matches.map(option => <option key={option} value={option}>{labels[option] || option}</option>)}
        {allowOther && <option value={OTHER_PREFIX}>{otherOption}</option>}
        {allowNone && <option value={NONE_VALUE}>{noneOption}</option>}
      </select>
      {allowOther && otherSelected && <input ref={otherInput} type="text" dir="auto" maxLength={500}
        aria-label={otherPlaceholder} placeholder={otherPlaceholder}
        className={styles.input} value={value?.slice(OTHER_PREFIX.length) || ""}
        onChange={event => onChange(`${OTHER_PREFIX}${event.target.value}`)} />}
      <p role="status">{term && t("matchingOptions", { count: matches.length })}</p>
    </div>
  );
}
