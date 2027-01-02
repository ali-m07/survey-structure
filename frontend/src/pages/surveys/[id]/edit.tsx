import SurveyScreens from "../../../components/SurveyScreens";
import SurveyTabs from "../../../components/SurveyTabs";
import LogicConditions from "../../../components/LogicConditions";
import FlowInspector from "../../../components/FlowInspector";
import RevisionDiff from "../../../components/RevisionDiff";
import BulkQuestionImporter from "../../../components/BulkQuestionImporter";
import QuestionBank from "../../../components/QuestionBank";
import MetricSetting from "../../../components/MetricSetting";
import QuestionComments from "../../../components/QuestionComments";
import RichQuestionEditor from "../../../components/RichQuestionEditor";
import { saveQuestionToBank } from "../../../lib/questionBank";
import { scaleOptionIds } from "../../../lib/scaleOptionIds";
import { parseOptions } from "../../../lib/questionImport";
import { spreadsheetOptions } from "../../../lib/csvImport";
import QuestionAnswerPreview from "../../../components/QuestionAnswerPreview";
import GoalSurveyComposer from "../../../components/GoalSurveyComposer";
import ThemeStudio from "../../../components/ThemeStudio";
import Head from "next/head";
import LanguageSwitcher from "../../../components/LanguageSwitcher";
import styles from "../../../styles/Builder.module.css";
import { useLocale } from "../../../i18n/LocaleProvider";
import { useTranslation } from "react-i18next";
import {
  ReactNode,
  type DragEvent,
  type KeyboardEvent as ReactKeyboardEvent,
  useEffect,
  useRef,
  useState,
} from "react";
import { useRouter } from "next/router";
import Link from "next/link";
import { ApiError, apiClient, SURVEY_API } from "../../../services/api";
import { Survey, SurveyRevision, Section, Question, QUESTION_TYPES, QUESTION_GROUPS, QUESTION_CAPABILITIES, COMMON_QUESTION_TYPES } from "../../../types/survey";
import { AutoField } from "../../../components/AutoField";
import { themeFromSettings } from "../../../lib/theme";
import { registerSave, savePendingFields } from "../../../services/autosave";
import {
  OrderSnapshot,
  reconcileSnapshot,
  sameOrder,
  snapshotSurvey,
  useBuilderHistory,
} from "../../../hooks/useBuilderHistory";
type RevisionConflict = {
  expected: number;
  current: number;
  published_revision: number | null;
};
type DragPayload =
  | { kind: "section"; sectionId: number }
  | { kind: "question"; sectionId: number; questionId: number };
type DropTarget = {
  kind: "section" | "question";
  id: number;
  sectionId: number;
  position: "before" | "after";
};
export default function Builder() {
  const { t } = useTranslation("survey");
  const { t: translate } = useTranslation("translations");
  const { t: extra } = useTranslation("builderExtras");
  const { t: appT } = useTranslation("app");
  const { direction, locale } = useLocale();
  const router = useRouter();
  const { query } = router;
  const id = query.id;
  const [survey, setSurvey] = useState<Survey>();
  const [error, setError] = useState("");
  const [busy, setBusy] = useState(false);
  const [saved, setSaved] = useState(false);
  const [search, setSearch] = useState("");

  const [selectedSection, setSelectedSection] = useState<number>();
  const [selectedQuestion, setSelectedQuestion] = useState<number>();
  const [liveDraft, setLiveDraft] = useState<{ id: number; changes: Partial<Question> }>();
  const previewChanges = (id: number, changes: Partial<Question>) => {
    setLiveDraft(current => ({
      id,
      changes: { ...(current?.id === id ? current.changes : {}), ...changes },
    }));
  };
  const history = useBuilderHistory();
  const revisionRef = useRef<number | undefined>(undefined);
  const queueRef = useRef<Promise<unknown>>(Promise.resolve());
  const undoRef = useRef<() => void>(() => {});
  const redoRef = useRef<() => void>(() => {});
  const dragRef = useRef<DragPayload | null>(null);
  const [conflict, setConflict] = useState<RevisionConflict | null>(null);
  const [reloadEpoch, setReloadEpoch] = useState(0);
  const [revisions, setRevisions] = useState<SurveyRevision[]>([]);
  const [revisionsLoading, setRevisionsLoading] = useState(false);
  const [revisionsError, setRevisionsError] = useState("");
  const [restoring, setRestoring] = useState<number | null>(null);
  const [announcement, setAnnouncement] = useState("");
  const [dragging, setDragging] = useState<DragPayload | null>(null);
  const [dropTarget, setDropTarget] = useState<DropTarget | null>(null);
  const handleConflict = (e: unknown): boolean => {
    if (!(e instanceof ApiError) || e.status !== 409) return false;
    const data = e.data as Record<string, unknown> | null;
    if (!data || typeof data !== "object" || data.code !== "revision_conflict")
      return false;
    setConflict({
      expected:
        typeof data.expected === "number"
          ? data.expected
          : revisionRef.current ?? 0,
      current:
        typeof data.current === "number"
          ? data.current
          : revisionRef.current ?? 0,
      published_revision:
        typeof data.published_revision === "number"
          ? data.published_revision
          : null,
    });
    setSaved(false);
    history.clear();
    return true;
  };
  const load = async () => {
    if (!id) return false;
    try {
      const current = await apiClient.get<Survey>(`${SURVEY_API}/surveys/${id}/`);
      if (!current.can_edit) {
        setSurvey(undefined);
        await router.replace(`/surveys/${id}?view=report`);
        return false;
      }
      revisionRef.current = current.revision;
      setLiveDraft(undefined);
      setSurvey(current);
      setSaved(true);
      setError("");
      return true;
    } catch (e) {
      setError(String(e));
      return false;
    }
  };
  useEffect(() => {
    load();
  }, [id]);
  useEffect(() => {
    const onKeyDown = (event: KeyboardEvent) => {
      if (!(event.ctrlKey || event.metaKey) || event.altKey) return;
      const target = event.target as HTMLElement | null;
      if (
        target &&
        (target.isContentEditable ||
          ["INPUT", "TEXTAREA", "SELECT"].includes(target.tagName))
      )
        return;
      const key = event.key.toLowerCase();
      if (key === "z" && !event.shiftKey) {
        event.preventDefault();
        undoRef.current();
      } else if ((key === "z" && event.shiftKey) || key === "y") {
        event.preventDefault();
        redoRef.current();
      }
    };
    window.addEventListener("keydown", onKeyDown);
    return () => window.removeEventListener("keydown", onKeyDown);
  }, []);
  const scrollRequest = useRef(0);
  const newQuestionId = useRef<number>();
  const lastScrolledQuestion = useRef<number>();
  useEffect(() => {
    if (
      !selectedQuestion ||
      selectedQuestion === lastScrolledQuestion.current ||
      (!scrollRequest.current &&
        !window.matchMedia("(max-width: 650px)").matches) ||
      !survey?.sections.some((section) =>
        section.questions.some((question) => question.id === selectedQuestion),
      )
    )
      return;
    const frame = requestAnimationFrame(() => {
      const editor = document.getElementById(`question-${selectedQuestion}`);
      if (!editor) return;
      scrollRequest.current = 0;
      lastScrolledQuestion.current = selectedQuestion;
      if (newQuestionId.current === selectedQuestion) {
        newQuestionId.current = undefined;
        const wording = editor.querySelector<HTMLInputElement | HTMLTextAreaElement>("input[type=text], input:not([type]), textarea");
        wording?.focus({ preventScroll: true });
        wording?.select();
      }
      editor.scrollIntoView({
        block: "start",
        behavior: window.matchMedia("(prefers-reduced-motion: reduce)").matches
          ? "instant"
          : "smooth",
      });
    });
    return () => cancelAnimationFrame(frame);
  }, [selectedQuestion, survey]);
  const navigateToQuestion = (sectionId: number, questionId: number) => {
    scrollRequest.current += 1;
    lastScrolledQuestion.current = undefined;
    setSelectedSection(sectionId);
    setSelectedQuestion(questionId);
  };
  const enqueue = <T,>(task: () => Promise<T>): Promise<T> => {
    const run = queueRef.current.catch(() => {}).then(task);
    queueRef.current = run.catch(() => {});
    return run;
  };
  const refreshRevision = async () => {
    if (!id) return;
    try {
      const latest = await apiClient.get<Survey>(`${SURVEY_API}/surveys/${id}/`);
      revisionRef.current = latest.revision;
      setSurvey((current) =>
        current
          ? {
              ...current,
              revision: latest.revision,
              published_revision: latest.published_revision,
            }
          : current,
      );
    } catch {
      // Keep the previous token; a stale write surfaces as a conflict.
    }
  };
  const mutate = <T,>(
    request: (headers: Record<string, string>) => Promise<T>,
  ): Promise<T> =>
    enqueue(async () => {
      const revision = revisionRef.current;
      const headers: Record<string, string> =
        typeof revision === "number" ? { "If-Match": `"${revision}"` } : {};
      try {
        const result = await request(headers);
        const response = result as unknown as Partial<Survey> | null;
        if (
          response &&
          typeof response === "object" &&
          typeof response.revision === "number"
        ) {
          const nextRevision = response.revision;
          revisionRef.current = nextRevision;
          setSurvey((current) =>
            current
              ? {
                  ...current,
                  revision: nextRevision,
                  published_revision:
                    response.published_revision !== undefined
                      ? response.published_revision
                      : current.published_revision,
                }
              : current,
          );
        } else {
          await refreshRevision();
        }
        return result;
      } catch (e) {
        handleConflict(e);
        throw e;
      }
    });
  const action = async (
    fn: () => Promise<unknown>,
    confirmSave = false,
  ): Promise<boolean> => {
    if (busy) return false;
    setBusy(true);
    setSaved(false);
    setError("");
    try {
      await savePendingFields();
      await fn();
      const loaded = await load();
      if (loaded) setSaved(true);
      else if (confirmSave) setSaved(false);
      return loaded;
    } catch (e) {
      if (!handleConflict(e)) setError(String(e));
      return false;
    } finally {
      setBusy(false);
    }
  };
  const patch = async (kind: string, key: number, data: unknown) => {
    await mutate((headers) =>
      apiClient.patch(`${SURVEY_API}/${kind}/${key}/`, data, headers),
    );
  };
  if (!survey)
    return (
      <main className="p-8" dir={direction}>
        {error || t("loading")} <Link href="/surveys">{t("back")}</Link>
      </main>
    );
  const matches = (question: Question) =>
    question.question_text.toLocaleLowerCase(locale).includes(search.trim().toLocaleLowerCase(locale));
  const locked = survey.status !== "draft";
  const theme = themeFromSettings(survey.settings);
  const layoutText = (fa: string, en: string, fr: string) => ({ fa, en, fr })[locale];
  const pageTitle = (number: number) =>
    layoutText("صفحهٔ ", "Page ", "Page ") + number.toLocaleString(locale);
  const updateLayout = (changes: Partial<typeof theme>) =>
    action(() => patch("surveys", survey.id, {
      settings: { ...survey.settings, theme: { ...theme, ...changes } },
    }));
  const canEdit = survey.can_edit === true;
  const totalQuestions = survey.sections.reduce(
    (total, section) => total + section.questions.length,
    0,
  );
  const matchCount = survey.sections.reduce(
    (total, section) => total + section.questions.filter(matches).length,
    0,
  );
  const statusText = conflict
    ? t("conflict.status")
    : busy
      ? t("saving")
      : saved
        ? t("saved")
        : t("unsaved");
  const formatDate = (value: string) => {
    const date = new Date(value);
    if (Number.isNaN(date.getTime())) return value;
    try {
      return new Intl.DateTimeFormat(locale, {
        dateStyle: "medium",
        timeStyle: "short",
      }).format(date);
    } catch {
      return date.toLocaleString();
    }
  };
  const loadRevisions = async () => {
    try {
      setRevisionsLoading(true);
      setRevisionsError("");
      const list = await apiClient.get<SurveyRevision[]>(
        `${SURVEY_API}/surveys/${survey.id}/revisions/`,
      );
      setRevisions(Array.isArray(list) ? list : []);
    } catch (e) {
      setRevisionsError(String(e));
    } finally {
      setRevisionsLoading(false);
    }
  };
  const restoreRevision = async (number: number) => {
    if (busy) return;
    setBusy(true);
    setSaved(false);
    setError("");
    setRestoring(number);
    try {
      await savePendingFields();
      const draft = await apiClient.post<Survey>(
        `${SURVEY_API}/surveys/${survey.id}/revisions/${number}/restore/`,
        {},
      );
      await router.push(`/surveys/${draft.id}/edit`);
    } catch (e) {
      if (!handleConflict(e)) setError(String(e));
    } finally {
      setRestoring(null);
      setBusy(false);
    }
  };
  const reloadLatest = async () => {
    setConflict(null);
    setError("");
    setSaved(false);
    history.clear();
    setBusy(true);
    try {
      const loaded = await load();
      if (loaded) setReloadEpoch((value) => value + 1);
    } finally {
      setBusy(false);
    }
  };
  const keepEditing = () => {
    const next = conflict;
    if (next) {
      revisionRef.current = next.current;
      setSurvey((current) =>
        current
          ? {
              ...current,
              revision: next.current,
              published_revision:
                next.published_revision ?? current.published_revision,
            }
          : current,
      );
    }
    setConflict(null);
    void refreshRevision();
  };
  const questionUpdate = async (q: Question, data: Partial<Question>) => {
    await patch("questions", q.id, data);
    setSurvey((current) =>
      current
        ? {
            ...current,
            sections: current.sections.map((s) => ({
              ...s,
              questions: s.questions.map((item) =>
                item.id === q.id ? { ...item, ...data } : item,
              ),
            })),
          }
        : current,
    );
  };
  const applyOrder = async (next: OrderSnapshot) => {
    const result = await mutate((headers) =>
      apiClient.post<Survey>(
        `${SURVEY_API}/surveys/${survey.id}/reorder/`,
        { sections: next.sections, questions: next.questions },
        headers,
      ),
    );
    if (result && Array.isArray(result.sections)) {
      revisionRef.current = result.revision;
      const section = result.sections.find(item =>
        item.questions.some(question => question.id === selectedQuestion),
      );
      if (section) setSelectedSection(section.id);
      setSurvey(result);
    } else {
      await load();
    }
  };
  const focusOutline = (elementId: string) => {
    if (typeof window === "undefined") return;
    window.setTimeout(() => {
      document.getElementById(elementId)?.focus();
    }, 0);
  };
  const changeOrder = async (next: OrderSnapshot, message: string) => {
    const before = snapshotSurvey(survey);
    if (sameOrder(before, next)) return false;
    const ok = await action(() => applyOrder(next));
    if (ok) {
      history.record(before);
      if (selectedQuestion) {
        lastScrolledQuestion.current = undefined;
        scrollRequest.current += 1;
      }
      setAnnouncement(message);
    }
    return ok;
  };
  const moveSection = (sectionId: number, delta: number) => {
    const next = snapshotSurvey(survey);
    const index = next.sections.indexOf(sectionId);
    const target = index + delta;
    if (index < 0 || target < 0 || target >= next.sections.length)
      return Promise.resolve(false);
    [next.sections[index], next.sections[target]] = [
      next.sections[target],
      next.sections[index],
    ];
    return changeOrder(
      next,
      delta < 0 ? t("studio.movedUp") : t("studio.movedDown"),
    ).then((ok) => {
      if (ok) focusOutline(`outline-section-${sectionId}`);
      return ok;
    });
  };
  const moveQuestion = (
    sectionId: number,
    questionId: number,
    delta: number,
    focusId?: string,
  ) => {
    const next = snapshotSurvey(survey);
    const list = next.questions[String(sectionId)];
    if (!list) return Promise.resolve(false);
    const index = list.indexOf(questionId);
    const target = index + delta;
    if (index < 0 || target < 0 || target >= list.length)
      return Promise.resolve(false);
    [list[index], list[target]] = [list[target], list[index]];
    return changeOrder(
      next,
      delta < 0 ? t("studio.movedUp") : t("studio.movedDown"),
    ).then((ok) => {
      if (ok && focusId) focusOutline(focusId);
      return ok;
    });
  };
  const moveQuestionToSection = (
    fromSectionId: number,
    questionId: number,
    toSectionId: number,
    focusId?: string,
  ) => {
    if (fromSectionId === toSectionId) return Promise.resolve(false);
    const next = snapshotSurvey(survey);
    const source = next.questions[String(fromSectionId)];
    const target = next.questions[String(toSectionId)];
    if (!source || !target) return Promise.resolve(false);
    const index = source.indexOf(questionId);
    if (index < 0) return Promise.resolve(false);
    source.splice(index, 1);
    target.push(questionId);
    const sectionTitle =
      survey.sections.find((section) => section.id === toSectionId)?.title ||
      t("newSection");
    if (selectedQuestion === questionId) setSelectedSection(toSectionId);
    return changeOrder(
      next,
      t("studio.movedToSection", { section: sectionTitle }),
    ).then((ok) => {
      if (ok && focusId) focusOutline(focusId);
      return ok;
    });
  };
  const undo = async () => {
    if (busy || !history.canUndo) return;
    const target = history.peekUndo();
    if (!target) return;
    const current = snapshotSurvey(survey);
    const ok = await action(() =>
      applyOrder(reconcileSnapshot(survey, target)),
    );
    if (ok) {
      history.commitUndo(current);
      setAnnouncement(t("studio.undoDone"));
    }
  };
  const redo = async () => {
    if (busy || !history.canRedo) return;
    const target = history.peekRedo();
    if (!target) return;
    const current = snapshotSurvey(survey);
    const ok = await action(() =>
      applyOrder(reconcileSnapshot(survey, target)),
    );
    if (ok) {
      history.commitRedo(current);
      setAnnouncement(t("studio.redoDone"));
    }
  };
  undoRef.current = () => {
    void undo();
  };
  redoRef.current = () => {
    void redo();
  };
  const handleSectionKeyDown = (
    event: ReactKeyboardEvent<HTMLButtonElement>,
    sectionId: number,
  ) => {
    if (!event.altKey) return;
    if (event.key === "ArrowUp" || event.key === "ArrowDown") {
      event.preventDefault();
      void moveSection(sectionId, event.key === "ArrowUp" ? -1 : 1);
    }
  };
  const handleQuestionKeyDown = (
    event: ReactKeyboardEvent<HTMLButtonElement>,
    sectionId: number,
    questionId: number,
  ) => {
    if (!event.altKey) return;
    const focusId = `outline-question-${questionId}`;
    if (event.key === "ArrowUp" || event.key === "ArrowDown") {
      event.preventDefault();
      void moveQuestion(
        sectionId,
        questionId,
        event.key === "ArrowUp" ? -1 : 1,
        focusId,
      );
    } else if (event.key === "ArrowLeft" || event.key === "ArrowRight") {
      event.preventDefault();
      const sectionIndex = survey.sections.findIndex(
        (section) => section.id === sectionId,
      );
      const target =
        survey.sections[sectionIndex + (event.key === "ArrowLeft" ? -1 : 1)];
      if (!target) return;
      void moveQuestionToSection(sectionId, questionId, target.id, focusId);
    }
  };
  const startDrag = (event: DragEvent<HTMLElement>, payload: DragPayload) => {
    if (busy || locked) return;
    dragRef.current = payload;
    setDragging(payload);
    if (event.dataTransfer) {
      event.dataTransfer.effectAllowed = "move";
      try {
        event.dataTransfer.setData("text/plain", JSON.stringify(payload));
      } catch {
        // Some browsers ignore custom drag data.
      }
    }
  };
  const endDrag = () => {
    dragRef.current = null;
    setDragging(null);
    setDropTarget(null);
  };
  const clearDropTarget = (event: DragEvent<HTMLElement>) => {
    const related = event.relatedTarget as Node | null;
    if (!related || !event.currentTarget.contains(related))
      setDropTarget(null);
  };
  const handleDragOver = (
    event: DragEvent<HTMLElement>,
    target: Omit<DropTarget, "position">,
  ) => {
    const payload = dragRef.current;
    if (!payload) return;
    if (payload.kind === "section" && target.kind !== "section") return;
    if (payload.kind === "section" && payload.sectionId === target.id) return;
    if (
      payload.kind === "question" &&
      target.kind === "question" &&
      payload.questionId === target.id
    )
      return;
    if (
      payload.kind === "question" &&
      target.kind === "section" &&
      payload.sectionId === target.id
    )
      return;
    event.preventDefault();
    if (event.dataTransfer) event.dataTransfer.dropEffect = "move";
    const rect = event.currentTarget.getBoundingClientRect();
    const position =
      event.clientY < rect.top + rect.height / 2 ? "before" : "after";
    setDropTarget((previous) =>
      previous &&
      previous.kind === target.kind &&
      previous.id === target.id &&
      previous.sectionId === target.sectionId &&
      previous.position === position
        ? previous
        : { ...target, position },
    );
  };
  const handleDrop = (
    event: DragEvent<HTMLElement>,
    target: Omit<DropTarget, "position">,
  ) => {
    event.preventDefault();
    const payload = dragRef.current;
    const drop = dropTarget;
    endDrag();
    if (!payload) return;
    const position: "before" | "after" =
      drop && drop.kind === target.kind && drop.id === target.id
        ? drop.position
        : "after";
    if (payload.kind === "section" && target.kind === "section") {
      if (payload.sectionId === target.id) return;
      const next = snapshotSurvey(survey);
      const fromIndex = next.sections.indexOf(payload.sectionId);
      if (fromIndex < 0) return;
      next.sections.splice(fromIndex, 1);
      const targetIndex = next.sections.indexOf(target.id);
      if (targetIndex < 0) return;
      next.sections.splice(
        position === "before" ? targetIndex : targetIndex + 1,
        0,
        payload.sectionId,
      );
      void changeOrder(next, t("studio.movedSection"));
      return;
    }
    if (payload.kind === "question" && target.kind === "question") {
      if (payload.questionId === target.id) return;
      const next = snapshotSurvey(survey);
      const source = next.questions[String(payload.sectionId)];
      if (!source) return;
      const fromIndex = source.indexOf(payload.questionId);
      if (fromIndex < 0) return;
      source.splice(fromIndex, 1);
      const destination = next.questions[String(target.sectionId)];
      if (!destination) return;
      const targetIndex = destination.indexOf(target.id);
      if (targetIndex < 0) return;
      destination.splice(
        position === "before" ? targetIndex : targetIndex + 1,
        0,
        payload.questionId,
      );
      void changeOrder(next, t("studio.movedQuestion"));
      return;
    }
    if (payload.kind === "question" && target.kind === "section") {
      const next = snapshotSurvey(survey);
      const source = next.questions[String(payload.sectionId)];
      const destination = next.questions[String(target.id)];
      if (!source || !destination) return;
      const fromIndex = source.indexOf(payload.questionId);
      if (fromIndex < 0) return;
      source.splice(fromIndex, 1);
      destination.push(payload.questionId);
      const sectionTitle =
        survey.sections.find((section) => section.id === target.id)?.title ||
        t("newSection");
      void changeOrder(
        next,
        t("studio.movedToSection", { section: sectionTitle }),
      );
    }
  };
  const highlightMatch = (text: string) => {
    const needle = search.trim().toLocaleLowerCase(locale);
    if (!needle) return text;
    const haystack = text.toLocaleLowerCase(locale);
    const nodes: ReactNode[] = [];
    let start = 0;
    let index = haystack.indexOf(needle);
    let key = 0;
    while (index !== -1) {
      if (index > start) nodes.push(text.slice(start, index));
      nodes.push(
        <mark key={key++}>{text.slice(index, index + needle.length)}</mark>,
      );
      start = index + needle.length;
      index = haystack.indexOf(needle, start);
    }
    if (!nodes.length) return text;
    if (start < text.length) nodes.push(text.slice(start));
    return nodes;
  };
  const copy = async (q: Question, section: number, order: number) =>
    mutate((headers) =>
      apiClient.post(
        `${SURVEY_API}/questions/`,
        {
          section,
          question_text: q.question_text,
          question_html: q.question_html || "",
          question_type: q.question_type,
          is_required: q.is_required,
          options: q.options,
          validation_rules: q.validation_rules,
          order,
        },
        headers,
      ),
    );
  const activeSection =
    survey.sections.find((s) => s.id === selectedSection) || survey.sections[0];
  const activeQuestion =
    activeSection?.questions.find((q) => q.id === selectedQuestion) ||
    activeSection?.questions[0];
  const createQuestion = (type: string) =>
    action(async () => {
      let section = activeSection;
      if (!section) {
        section = await mutate((headers) =>
          apiClient.post<Section>(
            `${SURVEY_API}/sections/`,
            {
              survey: survey.id,
              title: t("newSection"),
              description: "",
              order: 0,
            },
            headers,
          ),
        );
      }
      const defaults = questionDefaults(type, t);
      const question = await mutate((headers) =>
        apiClient.post<Question>(
          `${SURVEY_API}/questions/`,
          {
            section: section!.id,
            question_text: t("newQuestion"),
            question_type: type,
            is_required: false,
            order: section!.questions?.length || 0,
            ...defaults,
          },
          headers,
        ),
      );
      newQuestionId.current = question.id;
      setSelectedSection(section!.id);
      setSelectedQuestion(question.id);
    });
  return (
    <main dir={direction} className={styles.builder} onChangeCapture={() => setSaved(false)}>
      <Head>
        <title>
          {t("builder")} | {survey.title}
        </title>
      </Head>
      <div className={styles.container}>
        <SurveyTabs id={survey.id} current="edit" canEdit={true}
          navigate={url => void action(() => router.push(url))} />
        <nav className="flex flex-wrap items-center gap-4">
          <Link className={styles.brand} href="/workspace" onClick={(event) => {
            event.preventDefault();
            action(() => router.push("/workspace"));
          }}>{t("workspaceHome")}</Link>
          <Link
            href={`/surveys/${id}/translations`}
            aria-disabled={busy}
            onClick={event => {
              event.preventDefault();
              action(() => router.push(`/surveys/${id}/translations`));
            }}
          >{translate("title")}</Link>
          <button type="button" disabled={busy} onClick={async () => {
            const tab = window.open("about:blank", "_blank");
            if (tab) tab.opener = null;
            const saved = await action(async () => {}, true);
            if (!saved) {
              tab?.close();
              return;
            }
            const path = "/surveys/" + survey.id + "/preview";
            if (tab) tab.location.replace(path);
            else void router.push(path);
          }}>
            {t("preview")} <span aria-hidden="true">↗</span>
          </button>
          <button disabled={busy} onClick={() => action(async () => {}, true)}>
            {t("saveAll")}
          </button>
          <LanguageSwitcher />
          <span
            role="status"
            className={conflict ? styles.statusConflict : undefined}
          >
            {statusText}
          </span>
        </nav>
        <header className={styles.heading}>
          <div>
            <h1>{survey.title || t("builder")}</h1>
            <p className={styles.revisionLine}>
              {t("revision.draft", { revision: survey.revision })}
              {" · "}
              {survey.published_revision !== null &&
              survey.published_revision !== undefined
                ? t("revision.published", {
                    revision: survey.published_revision,
                  })
                : t("revision.unpublished")}
            </p>
          </div>
          <span>
            {t("studio.questionCount", {
              count: survey.sections.flatMap((s) => s.questions).length,
            })}
          </span>
        </header>
        {conflict && (
          <div role="alert" className={styles.conflict}>
            <div>
              <p className={styles.conflictTitle}>{t("conflict.title")}</p>
              <p>
                {t("conflict.detail", {
                  expected: conflict.expected,
                  current: conflict.current,
                })}
              </p>
              {conflict.published_revision !== null && (
                <p>
                  {t("conflict.published", {
                    revision: conflict.published_revision,
                  })}
                </p>
              )}
            </div>
            <div className={styles.conflictActions}>
              <button
                type="button"
                disabled={busy}
                onClick={() => void reloadLatest()}
              >
                {t("conflict.reload")}
              </button>
              <button type="button" onClick={keepEditing}>
                {t("conflict.keepEditing")}
              </button>
            </div>
          </div>
        )}
        {error && (
          <p role="alert" className="bg-red-50 text-red-800 p-4">
            {error}
          </p>
        )}
        {locked && (
          <div className={styles.locked}>
            <p>{t("locked")}</p>
            <button
              disabled={busy}
              onClick={() =>
                action(async () => {
                  const draft = await apiClient.post<Survey>(
                    `${SURVEY_API}/surveys/${survey.id}/duplicate/`,
                    {},
                  );
                  await router.push(`/surveys/${draft.id}/edit`);
                })
              }
            >
              {t("studio.duplicateDraft")}
            </button>
          </div>
        )}
          <fieldset key={reloadEpoch} disabled={busy || locked} className={styles.layout}>
            <details className={styles.composer} open={query.ai === "1"}>
              <summary>{t("creationTools")}</summary>
              <GoalSurveyComposer
                surveyId={survey.id}
                language={survey.settings?.language || locale}
                revision={survey.revision}
                disabled={busy || locked}
                onConflict={handleConflict}
                onApplied={(next) => {
                  revisionRef.current = next.revision;
                  setSurvey(next);
                  const section = next.sections[next.sections.length - 1];
                  setSelectedSection(section?.id);
                  setSelectedQuestion(section?.questions[0]?.id);
                }}
              />
              <BulkQuestionImporter
                surveyId={survey.id}
                sectionId={activeSection?.id}
                sections={survey.sections}
                revision={survey.revision}
                disabled={busy || locked}
                onConflict={handleConflict}
                onApplied={(next) => {
                  const previousIds = new Set(
                    survey.sections.flatMap((s) =>
                      s.questions.map((q) => q.id),
                    ),
                  );
                  revisionRef.current = next.revision;
                  setSurvey(next);
                  const imported = next.sections
                    .flatMap((s) => s.questions)
                    .find((q) => !previousIds.has(q.id));
                  if (imported) {
                    setSelectedSection(imported.section);
                    setSelectedQuestion(imported.id);
                  }
                }}
              />
              <FlowInspector key={survey.id} survey={survey} select={q => action(async () => {
                navigateToQuestion(q.section, q.id);
              })} />
              <QuestionBank
                surveyId={survey.id}
                sectionId={activeSection?.id}
                revision={survey.revision}
                disabled={busy || locked}
                onConflict={handleConflict}
                onApplied={(next) => {
                  revisionRef.current = next.revision;
                  setSurvey(next);
                  const lastSection = next.sections[next.sections.length - 1];
                  setSelectedSection(lastSection?.id);
                  setSelectedQuestion(
                    lastSection?.questions[lastSection.questions.length - 1]?.id,
                  );
                }}
              />
            </details>
            <aside className={styles.toolbox}>
              <h2>{t("studio.addType")}</h2>

              <div className={styles.types}>
                {COMMON_QUESTION_TYPES.map((type) => (
                  <button key={type} onClick={() => createQuestion(type)}>
                    <TypeIcon type={type} />
                    <span>{t(`type_${type}`)}</span>
                  </button>
                ))}
              </div>
              <details>
                <summary>{extra("allQuestionTypes")}</summary>
              {QUESTION_GROUPS.map(({group, types}) => (
                <section key={group} className={styles.typeGroup}>
                  <h3>{extra("group_" + group)}</h3>
                  <div className={styles.types}>
                {types.filter((type) => !COMMON_QUESTION_TYPES.includes(type)).map((type) => (
                  <button key={type} onClick={() => createQuestion(type)}>
                    <TypeIcon type={type} />
                    <span>{t(`type_${type}`)}</span>
                  </button>
                ))}
              </div>
                </section>
              ))}
              </details>
              <OutlineDisclosure
                activeId={activeQuestion?.id}
                label={activeQuestion?.question_text || t("studio.outline")}
                count={survey.sections.flatMap((s) => s.questions).length}
              >
                <h2>{t("studio.outline")}</h2>
                <input type="search" value={search} onChange={(event) => setSearch(event.target.value)}
                  aria-label={t("questionSearch")} placeholder={t("questionSearch")} />
                <div className={styles.outlineActions}>
                  <button
                    type="button"
                    disabled={busy || locked || !history.canUndo}
                    onClick={() => void undo()}
                  >
                    {t("studio.undo")}
                  </button>
                  <button
                    type="button"
                    disabled={busy || locked || !history.canRedo}
                    onClick={() => void redo()}
                  >
                    {t("studio.redo")}
                  </button>
                  <span role="status" className={styles.outlineStatus}>
                    {statusText}
                  </span>
                </div>
                <p role="status" aria-live="polite" className={styles.srOnly}>
                  {announcement}
                </p>
                {search.trim() && (
                  <p role="status" className={styles.searchCount}>
                    {t("studio.searchCount", {
                      shown: matchCount,
                      total: totalQuestions,
                    })}
                  </p>
                )}
                {search && matchCount === 0 && (
                  <p role="status">{t("noResults")}</p>
                )}
                {!survey.sections.length && <p>{t("studio.outlineEmpty")}</p>}
                {survey.sections.map((section, index) => (!search || section.questions.some(matches)) && (
                  <div key={section.id} className={styles.outline}>
                    <div
                      className={`${styles.outlineItem} ${styles.outlineSection} ${
                        dragging?.kind === "section" &&
                        dragging.sectionId === section.id
                          ? styles.dragging
                          : ""
                      } ${
                        dropTarget?.kind === "section" && dropTarget.id === section.id
                          ? dropTarget.position === "before"
                            ? styles.dropBefore
                            : styles.dropAfter
                          : ""
                      }`}
                      draggable={!busy && !locked}
                      onDragStart={(event) =>
                        startDrag(event, { kind: "section", sectionId: section.id })
                      }
                      onDragOver={(event) =>
                        handleDragOver(event, {
                          kind: "section",
                          id: section.id,
                          sectionId: section.id,
                        })
                      }
                      onDragLeave={clearDropTarget}
                      onDrop={(event) =>
                        handleDrop(event, {
                          kind: "section",
                          id: section.id,
                          sectionId: section.id,
                        })
                      }
                      onDragEnd={endDrag}
                    >
                      <span
                        className={styles.dragHandle}
                        aria-hidden="true"
                        title={t("studio.dragHandle")}
                      >
                        ⋮⋮
                      </span>
                      <button
                        id={`outline-section-${section.id}`}
                        className={
                          activeSection?.id === section.id ? styles.active : ""
                        }
                        aria-grabbed={
                          dragging?.kind === "section" &&
                          dragging.sectionId === section.id
                        }
                        onKeyDown={(event) =>
                          handleSectionKeyDown(event, section.id)
                        }
                        onClick={() =>
                          action(async () => {
                            setSelectedSection(section.id);
                            if (section.questions[0])
                              navigateToQuestion(
                                section.id,
                                section.questions[0].id,
                              );
                            else setSelectedQuestion(undefined);
                          })
                        }
                      >
                        {index + 1}. {section.title || t("newSection")}
                      </button>
                    </div>
                    {section.questions.map((q, questionIndex) => matches(q) && (
                      <div
                        key={q.id}
                        className={`${styles.outlineItem} ${
                          dragging?.kind === "question" &&
                          dragging.questionId === q.id
                            ? styles.dragging
                            : ""
                        } ${
                          dropTarget?.kind === "question" && dropTarget.id === q.id
                            ? dropTarget.position === "before"
                              ? styles.dropBefore
                              : styles.dropAfter
                            : ""
                        }`}
                        draggable={!busy && !locked}
                        onDragStart={(event) =>
                          startDrag(event, {
                            kind: "question",
                            sectionId: section.id,
                            questionId: q.id,
                          })
                        }
                        onDragOver={(event) =>
                          handleDragOver(event, {
                            kind: "question",
                            id: q.id,
                            sectionId: section.id,
                          })
                        }
                        onDragLeave={clearDropTarget}
                        onDrop={(event) =>
                          handleDrop(event, {
                            kind: "question",
                            id: q.id,
                            sectionId: section.id,
                          })
                        }
                        onDragEnd={endDrag}
                      >
                        <span
                          className={styles.dragHandle}
                          aria-hidden="true"
                          title={t("studio.dragHandle")}
                        >
                          ⋮⋮
                        </span>
                        <button
                          id={`outline-question-${q.id}`}
                          aria-current={activeQuestion?.id === q.id ? "step" : undefined}
                          aria-grabbed={
                            dragging?.kind === "question" &&
                            dragging.questionId === q.id
                          }
                          className={
                            activeQuestion?.id === q.id ? styles.active : ""
                          }
                          onKeyDown={(event) =>
                            handleQuestionKeyDown(event, section.id, q.id)
                          }
                          onClick={() =>
                            action(async () => {
                              navigateToQuestion(section.id, q.id);
                            })
                          }
                        >
                          <span>{questionIndex + 1}</span>
                          {highlightMatch(q.question_text || t("studio.untitledQuestion"))}
                          <small>{t(`type_${q.question_type}`)}</small>
                        </button>
                      </div>
                    ))}
                  </div>
                ))}
              </OutlineDisclosure>
            </aside>
            <div className={styles.canvas}>
              <details className={styles.settings}>
                <summary>{t("studio.surveySettings")}</summary>
                <section className="bg-white p-6 rounded shadow space-y-3">
                  <AutoField
                    label={t("title")}
                    value={survey.title}
                    onSave={async (title) => {
                      await patch("surveys", survey.id, { title });
                      setSurvey((current) =>
                        current ? { ...current, title } : current,
                      );
                    }}
                  />
                  <AutoField
                    label={t("description")}
                    value={survey.description}
                    multiline
                    onSave={async (description) => {
                      await patch("surveys", survey.id, { description });
                      setSurvey((current) =>
                        current ? { ...current, description } : current,
                      );
                    }}
                  />
                  <ThemeStudio survey={survey} onSurvey={(next) => { revisionRef.current = next.revision; setSurvey(next); }} disabled={busy || locked} />
                  <label>
                    {t("language")}{" "}
                    <select
                      value={survey.settings?.language || "fa"}
                      onChange={(e) => {
                        const value = e.target.value;
                        action(() =>
                          patch("surveys", survey.id, {
                            settings: {
                              ...survey.settings,
                              language: value,
                              secondary_language: value === survey.settings?.secondary_language
                                ? (survey.settings?.language || "fa") : survey.settings?.secondary_language,
                            },
                          }),
                        );
                      }}
                    >
                      <option value="fa">فارسی</option>
                      <option value="en">English</option>
                      <option value="fr">Français</option>
                    </select>
                  </label>
                  <label className="block">
                    {translate("dualLanguage")}{" "}
                    <select
                      value={survey.settings?.secondary_language || ""}
                      onChange={(event) => {
                        const secondary_language = event.target.value || undefined;
                        action(() => patch("surveys", survey.id, {
                          settings: { ...survey.settings, secondary_language },
                        }));
                      }}
                    >
                      <option value="">{translate("singleLanguage")}</option>
                      {Object.entries({ fa: "فارسی", en: "English", fr: "Français" })
                        .filter(([code]) => code !== (survey.settings?.language || "fa"))
                        .map(([code, name]) => <option key={code} value={code}>{name}</option>)}
                    </select>
                  </label>
                  <label className="block">
                    <input
                      type="checkbox"
                      checked={!!survey.settings?.allow_multiple}
                      onChange={(e) => {
                        const checked = e.target.checked;
                        action(() =>
                          patch("surveys", survey.id, {
                            settings: {
                              ...survey.settings,
                              allow_multiple: checked,
                            },
                          }),
                        );
                      }}
                    />{" "}
                    {t("multiple")}
                  </label>
                  <label className="block">
                    <input type="checkbox"
                      disabled={!!(survey.settings?.sensitive || survey.settings?.exam)}
                      checked={survey.settings?.offline === true && !survey.settings.sensitive && !survey.settings.exam}
                      onChange={event => {
                        const offline = event.target.checked;
                        action(() => patch("surveys", survey.id, { settings: { ...survey.settings, offline } }));
                      }}
                    />{" "}
                    {{fa:"اجازه گردآوری آفلاین (به‌جز آزمون و فرم حساس)",en:"Allow offline collection (except exams and sensitive forms)",fr:"Autoriser la collecte hors ligne (hors examens et formulaires sensibles)"}[locale]}
                  </label>
                  <label className="block">
                    <input
                      type="checkbox"
                      checked={!!survey.settings?.invitation_only}
                      onChange={(e) => {
                        const checked = e.target.checked;
                        action(() =>
                          patch("surveys", survey.id, {
                            settings: {
                              ...survey.settings,
                              invitation_only: checked,
                            },
                          }),
                        );
                      }}
                    />{" "}
                    {t("invitationOnly")}
                  </label>
                  <label className="block">
                    <input type="checkbox" checked={survey.settings?.anonymous === true}
                      onChange={event => {
                        const checked = event.target.checked;
                        action(() => patch("surveys", survey.id, {
                          settings: { ...survey.settings, anonymous: checked },
                        }));
                      }} />{" "}
                    {extra("anonymousMode")}
                    <small className="block text-slate-600">{extra("anonymousHint")}</small>
                  </label>
                  {(["starts_at", "ends_at"] as const).map((key) => (
                    <label key={key} className="block">
                      {key === "starts_at" ? t("starts") : t("ends")}
                      <input
                        type="datetime-local"
                        className="border p-2 block"
                        value={survey[key] ? localDateTime(survey[key]!) : ""}
                        onChange={(e) => {
                          const value = e.target.value;
                          action(() =>
                            patch("surveys", survey.id, {
                              [key]: value
                                ? new Date(value).toISOString()
                                : null,
                            }),
                          );
                        }}
                      />
                    </label>
                  ))}
                  <label className="block">
                    <input
                      type="checkbox"
                      checked={!!survey.settings?.randomize_options}
                      onChange={(e) => {
                        const checked = e.target.checked;
                        action(() =>
                          patch("surveys", survey.id, {
                            settings: {
                              ...survey.settings,
                              randomize_options: checked,
                            },
                          }),
                        );
                      }}
                    />{" "}
                    {t("randomize")}
                  </label>{" "}
                  <label className="block">
                    <input type="checkbox" checked={!!survey.settings?.randomize_questions}
                      onChange={event => {
                        const checked = event.target.checked;
                        action(() => patch("surveys", survey.id, {
                          settings: { ...survey.settings, randomize_questions: checked },
                        }));
                      }} />{" "}
                    {t("shuffleQuestions")}
                  </label>
                  <label className="block">
                    {appT("review.title")}{" "}
                    <select
                      value={survey.settings?.review?.status || "draft"}
                      disabled={busy || locked}
                      onChange={(event) => {
                        const status = event.target.value;
                        action(async () => {
                          await apiClient.post(
                            `${SURVEY_API}/surveys/${survey.id}/review/`,
                            {
                              status,
                              note: survey.settings?.review?.note || "",
                            },
                          );
                        });
                      }}
                    >
                      {(
                        [
                          "draft",
                          "in_review",
                          "approved",
                          "changes_requested",
                        ] as const
                      ).map((status) => (
                        <option key={status} value={status}>
                          {appT(`review.status.${status}`)}
                        </option>
                      ))}
                    </select>
                  </label>
                  <AutoField
                    label={appT("review.note")}
                    value={survey.settings?.review?.note || ""}
                    multiline
                    disabled={busy || locked}
                    onSave={async (note) => {
                      await apiClient.post(
                        `${SURVEY_API}/surveys/${survey.id}/review/`,
                        {
                          status: survey.settings?.review?.status || "draft",
                          note,
                        },
                      );
                    }}
                  />
                  <label className="flex items-center gap-2">
                    <input
                      type="checkbox"
                      checked={survey.settings?.allow_viewer_comments === true}
                      disabled={busy || locked}
                      onChange={(event) => {
                        const allow_viewer_comments = event.target.checked;
                        action(() =>
                          patch("surveys", survey.id, {
                            settings: { ...survey.settings, allow_viewer_comments },
                          }),
                        );
                      }}
                    />
                    {appT("review.allowViewerComments")}
                  </label>
                </section>
              </details>
              <SurveyScreens survey={survey}
                saveAll={() => void action(async () => {}, true)}
                save={async draft => {
                  const settings = { ...survey.settings, welcome: draft.welcome, theme: { ...theme, ...draft.theme } };
                  await patch("surveys", survey.id, { settings });
                  setSurvey(current => current ? { ...current, settings } : current);
                }} />
              <div className={styles.pageControls}>
                <div className={styles.pageBar}>
                  <label>{layoutText("صفحه‌بندی", "Pagination", "Pagination")}
                    <select value={theme.mode}
                      onChange={event => void updateLayout({ mode: event.target.value === "one_question" ? "one_question" : event.target.value === "compact" ? "compact" : "standard" })}>
                      <option value="standard">{layoutText("چند سؤال در هر صفحه", "Multiple questions per page", "Plusieurs questions par page")}</option>
                      <option value="one_question">{t("themeStudio.mode_one_question")}</option>
                      <option value="compact">{t("themeStudio.mode_compact")}</option>
                    </select>
                  </label>
                  <label className="flex items-center gap-2">
                    <input type="checkbox" checked={theme.show_progress}
                      onChange={event => void updateLayout({ show_progress: event.target.checked })} />
                    {t("themeStudio.showProgress")}
                  </label>
                </div>
              <div className={styles.pageBar}>
                {activeSection && <select aria-label={layoutText("صفحهٔ فعلی", "Current page", "Page actuelle")} value={activeSection.id}
                  onChange={event => {
                    const target = survey.sections.find(item => item.id === Number(event.target.value));
                    if (target) action(async () => {
                      setSelectedSection(target.id);
                      if (target.questions[0])
                        navigateToQuestion(target.id, target.questions[0].id);
                      else setSelectedQuestion(undefined);
                    });
                  }}>
                  {survey.sections.map((item, index) => <option key={item.id} value={item.id}>
                    {item.title === pageTitle(index + 1) ? item.title : pageTitle(index + 1) + " · " + item.title} ({item.questions.length.toLocaleString(locale)})
                  </option>)}
                </select>}
              <button
                className={styles.addSection}
                onClick={() =>
                  action(async () => {
                    const section = await mutate((headers) =>
                      apiClient.post<{ id: number }>(
                        `${SURVEY_API}/sections/`,
                        {
                          survey: survey.id,
                          title: pageTitle(survey.sections.length + 1),
                          description: "",
                          order: Math.max(-1, ...survey.sections.map(s => s.order)) + 1,
                        },
                        headers,
                      ),
                    );
                    setSelectedSection(section.id);
                    setSearch("");
                    setSelectedQuestion(undefined);
                  })
                }
              >
                {layoutText("+ افزودن صفحه", "+ Add page", "+ Ajouter une page")}
              </button>
              </div>
              </div>
              {!survey.sections.length && (
                <div className={styles.empty}>
                  <h2>{t("studio.startTitle")}</h2>
                  <p>{t("studio.startHint")}</p>
                  <button onClick={() => createQuestion("single_choice")}>
                    {t("studio.startChoice")}
                  </button>
                  <button onClick={() => createQuestion("scale")}>{t("addScale")}</button>
                </div>
              )}
              {survey.sections.map(
                (section, si) =>
                  activeSection?.id === section.id && (
                    <section
                      key={section.id}
                      className="bg-white p-5 rounded shadow space-y-4"
                    >
                      <details className={styles.sectionSettings} open={!section.questions.length}>
                        <summary>{pageTitle(si + 1)} · {layoutText("تنظیمات صفحه", "Page settings", "Réglages de la page")}</summary>
                      <div className="flex flex-wrap gap-3">

                        <button
                          aria-label={t("moveUp")}
                          disabled={si === 0}
                          onClick={() => void moveSection(section.id, -1)}
                        >
                          <svg
                            width="18"
                            height="18"
                            viewBox="0 0 24 24"
                            fill="none"
                            stroke="currentColor"
                            strokeWidth="1.7"
                            aria-hidden="true"
                          >
                            <path d="M12 20V4M5 11l7-7 7 7" />
                          </svg>
                        </button>
                        <button
                          aria-label={t("moveDown")}
                          disabled={si === survey.sections.length - 1}
                          onClick={() => void moveSection(section.id, 1)}
                        >
                          <svg
                            width="18"
                            height="18"
                            viewBox="0 0 24 24"
                            fill="none"
                            stroke="currentColor"
                            strokeWidth="1.7"
                            aria-hidden="true"
                          >
                            <path d="M12 4v16M5 13l7 7 7-7" />
                          </svg>
                        </button>
                        <button
                          onClick={() =>
                            action(() =>
                              mutate((headers) =>
                                apiClient.post(
                                  `${SURVEY_API}/sections/${section.id}/duplicate/`,
                                  {},
                                  headers,
                                ),
                              ),
                            )
                          }
                        >
                          {t("copySection")}
                        </button>
                        <button
                          className="text-red-700"
                          onClick={() => {
                            if (confirm(t("confirmSection")))
                              action(() =>
                                mutate((headers) =>
                                  apiClient.delete(
                                    `${SURVEY_API}/sections/${section.id}/`,
                                    headers,
                                  ),
                                ),
                              );
                          }}
                        >
                          {t("deleteSection")}
                        </button>
                      </div>
                      <AutoField
                        label={t("sectionTitle")}
                        value={section.title}
                        onSave={async (title) => {
                          await patch("sections", section.id, { title });
                          setSurvey((current) =>
                            current
                              ? {
                                  ...current,
                                  sections: current.sections.map((item) =>
                                    item.id === section.id
                                      ? { ...item, title }
                                      : item,
                                  ),
                                }
                              : current,
                          );
                        }}
                      />
                      <AutoField
                        label={t("sectionDescription")}
                        value={section.description}
                        onSave={(description) =>
                          patch("sections", section.id, { description })
                        }
                      />
                      </details>
                      {!section.questions.length && (
                        <p className="text-gray-600">{t("noQuestions")}</p>
                      )}
                      {section.questions.map((q, qi) => {
                        const active = activeQuestion?.id === q.id;
                        const target = { kind: "question" as const, id: q.id, sectionId: section.id };
                        const marker = dropTarget?.kind === "question" && dropTarget.id === q.id
                          ? dropTarget.position === "before" ? styles.dropBefore : styles.dropAfter
                          : "";
                        const grip = (
                          <span className={styles.cardGrip} title={t("studio.dragHandle")}
                            draggable={!busy && !locked}
                            onDragStart={event => startDrag(event, {
                              kind: "question", sectionId: section.id, questionId: q.id,
                            })}
                            onDragEnd={endDrag} aria-hidden="true">⋮⋮</span>
                        );
                        return (
                          <div key={q.id} className={styles.cardTarget + " " + marker + (active ? " " + styles.activeCard : "")}
                            onDragOver={event => handleDragOver(event, target)}
                            onDragLeave={clearDropTarget}
                            onDrop={event => handleDrop(event, target)}>
                            {!active ? (
                              <div className={styles.questionSummary}>
                                {grip}
                                <button type="button" onClick={() => action(async () => {
                                  navigateToQuestion(section.id, q.id);
                                })}>
                                  <span>{qi + 1}</span>
                                  <bdi>{q.question_text || t("studio.untitledQuestion")}</bdi>
                                  <small>{t("type_" + q.question_type)}</small>
                                </button>
                              </div>
                            ) : (
                            <article
                              id={`question-${q.id}`}
                              className={`${styles.question} ${activeQuestion?.id === q.id ? styles.selected : ""}`}
                              onFocus={() => setSelectedQuestion(q.id)}
                            >
                              <div className="flex flex-wrap gap-3">
                                <span>
                                  {grip}
                                  {t("studio.questionNumber", {
                                    number: qi + 1,
                                    id: q.id,
                                  })}
                                </span>
                                <button
                                  aria-label={t("moveUp")}
                                  disabled={qi === 0}
                                  onClick={() =>
                                    void moveQuestion(section.id, q.id, -1)
                                  }
                                >
                                  <svg
                                    width="18"
                                    height="18"
                                    viewBox="0 0 24 24"
                                    fill="none"
                                    stroke="currentColor"
                                    strokeWidth="1.7"
                                    aria-hidden="true"
                                  >
                                    <path d="M12 20V4M5 11l7-7 7 7" />
                                  </svg>
                                </button>
                                <button
                                  aria-label={t("moveDown")}
                                  disabled={qi === section.questions.length - 1}
                                  onClick={() =>
                                    void moveQuestion(section.id, q.id, 1)
                                  }
                                >
                                  <svg
                                    width="18"
                                    height="18"
                                    viewBox="0 0 24 24"
                                    fill="none"
                                    stroke="currentColor"
                                    strokeWidth="1.7"
                                    aria-hidden="true"
                                  >
                                    <path d="M12 4v16M5 13l7 7 7-7" />
                                  </svg>
                                </button>
                                <button
                                  onClick={() =>
                                    action(() =>
                                      copy(
                                        q,
                                        section.id,
                                        section.questions.length,
                                      ),
                                    )
                                  }
                                >
                                  {t("copy")}
                                </button>
                                <button
                                  className="text-red-700"
                                  onClick={() => {
                                    if (confirm(t("confirmQuestion")))
                                      action(async () => {
                                        await mutate((headers) =>
                                          apiClient.delete(
                                            `${SURVEY_API}/questions/${q.id}/`,
                                            headers,
                                          ),
                                        );
                                        setSelectedQuestion(undefined);
                                      });
                                  }}
                                >
                                  {t("delete")}
                                </button>
                                <label>
                                  {layoutText("انتقال به صفحه", "Move to page", "Déplacer vers la page")}{" "}
                                  <select
                                    value={section.id}
                                    onChange={(e) => {
                                      const value = e.target.value;
                                      const destination =
                                        value === "new" ? "new" : Number(value);
                                      const before = snapshotSurvey(survey);
                                      action(async () => {
                                        const result = await mutate((headers) =>
                                          apiClient.post<{ section: number }>(
                                            `${SURVEY_API}/questions/${q.id}/move-section/`,
                                            {
                                              section: destination,
                                              from_section: section.id,
                                              title: pageTitle(survey.sections.length + 1),
                                            },
                                            headers,
                                          ),
                                        );
                                        setSearch("");
                                        setSelectedSection(result.section);
                                        setSelectedQuestion(q.id);
                                        const latest = await apiClient
                                          .get<Survey>(`${SURVEY_API}/surveys/${survey.id}/`)
                                          .catch(() => null);
                                        if (latest) {
                                          revisionRef.current = latest.revision;
                                          setSurvey(latest);
                                          history.record(
                                            reconcileSnapshot(latest, before),
                                          );
                                        }
                                      });
                                    }}
                                  >
                                    {survey.sections.map((s) => (
                                      <option key={s.id} value={s.id}>
                                        {s.title} · #{s.id}
                                      </option>
                                    ))}
                                    <option value="new">{layoutText("＋ صفحهٔ جدید", "＋ New page", "＋ Nouvelle page")}</option>
                                  </select>
                                </label>
                              </div>
                              <AutoField
                                label={t("studio.questionWording")}
                                value={q.question_text}
                                onDraft={question_text => previewChanges(q.id, { question_text })}
                                multiline
                                onSave={(question_text) =>
                                  questionUpdate(q, { question_text })
                                }
                              />
                              <details className={styles.richEditor}>
                                <summary>{extra("htmlTitle")}</summary>
                                <p>{extra("htmlHint")}</p>
                                <RichQuestionEditor
                                  question={q}
                                  save={(question_html) =>
                                    questionUpdate(q, { question_html })
                                  }
                                  pipingQuestions={(() => {
                                    const all = survey.sections.flatMap(
                                      (s) => s.questions,
                                    );
                                    const at = all.findIndex(
                                      (item) => item.id === q.id,
                                    );
                                    return all
                                      .slice(0, at < 0 ? 0 : at)
                                      .map((item) => ({
                                        id: item.id,
                                        label: `${item.id}. ${item.question_text}`,
                                      }));
                                  })()}
                                />
                              </details>
                              <label>
                                {t("type")}{" "}
                                <select
                                  value={q.question_type}
                                  onChange={(e) => {
                                    const value = e.target.value;
                                    action(() =>
                                      questionUpdate(q, {
                                        question_type: value,
                                        ...questionDefaults(value, t),
                                      }),
                                    );
                                  }}
                                >
                                  {QUESTION_TYPES.map((value) => (
                                    <option key={value} value={value}>
                                      {t(`type_${value}`)}
                                    </option>
                                  ))}
                                </select>
                              </label>
                              <label className="block">
                                <input
                                  type="checkbox"
                                  checked={q.is_required}
                                  onChange={(e) => {
                                    const checked = e.target.checked;
                                    action(() =>
                                      questionUpdate(q, {
                                        is_required: checked,
                                      }),
                                    );
                                  }}
                                />{" "}
                                {t("required")}
                              </label>
                              <RuleEditor
                                key={`${q.id}-${q.question_type}`}
                                question={q}
                                questions={survey.sections.flatMap(section => section.questions)}
                                onDraft={validation_rules => previewChanges(q.id, { validation_rules })}
                                save={validation_rules => questionUpdate(q, { validation_rules })}
                              >
                              {QUESTION_CAPABILITIES[q.question_type]?.options && (
                                <OptionsEditor
                                  key={`${q.id}-${q.question_type}`}
                                  value={q.options || []}
                                  optionIds={q.option_ids || []}
                                  optionTranslations={q.option_translations || {}}
                                  isScale={q.question_type === "scale"}
                                  onDraft={(options, option_ids, option_translations) =>
                                    previewChanges(q.id, { options, option_ids, option_translations })
                                  }
                                  save={(options, option_ids, option_translations) =>
                                    questionUpdate(q, { options, option_ids, option_translations })
                                  }
                                />
                              )}
                              </RuleEditor>
                              <details className={styles.richEditor}>
                                <summary>{appT("comments.title")}</summary>
                                <QuestionComments
                                  surveyId={survey.id}
                                  questionId={q.id}
                                  questionText={q.question_text}
                                  revision={survey.revision}
                                  canWrite={survey.can_edit !== false && !locked}
                                  allowViewerComment={
                                    !!survey.settings?.allow_viewer_comments
                                  }
                                />
                              </details>
                              <button
                                type="button"
                                disabled={busy || locked}
                                onClick={() =>
                                  action(async () => {
                                    await saveQuestionToBank(
                                      q,
                                      (survey.settings?.language as
                                        | "fa"
                                        | "en"
                                        | "fr") || locale,
                                    );
                                  })
                                }
                              >
                                {appT("bank.saveToBank")}
                              </button>
                              <MetricSetting
                                key={`metric-${q.id}-${q.question_type}`}
                                question={q}
                                save={(rules) =>
                                  questionUpdate(q, { validation_rules: rules })
                                }
                              />
                            </article>
                            )}
                            {active && <aside className={styles.answerPreview} aria-label={extra("answerPreview")}>
                              <h3>{extra("answerPreview")}</h3>
                              <QuestionAnswerPreview
                                theme={theme}
                                language={survey.settings?.language || locale}
                                key={`${q.id}-${q.question_type}`}
                                question={liveDraft?.id === q.id ? { ...q, ...liveDraft.changes } : q}
                              />
                            </aside>}
                          </div>
                        );
                      })}
                      <div role="group" aria-label={t("addQuestion")} className="rounded-2xl border border-dashed border-[#bda9c4] bg-white p-4">
                        <h3 className="mb-3 font-semibold">{t("addQuestion")}</h3>
                        <div className="grid grid-cols-2 gap-2 md:grid-cols-4">
                          {(["single_choice", "multiple_choice", "scale", "text"] as const).map(type => (
                            <button
                              key={type}
                              type="button"
                              disabled={busy || locked}
                              onClick={() => createQuestion(type)}
                              className="flex min-h-12 items-center justify-center gap-2 rounded-xl border border-[#d8cadd] px-2 py-3 text-sm font-medium text-[#512e5c] hover:bg-[#f3ebf6] focus-visible:ring-2 focus-visible:ring-[#663877] disabled:opacity-50"
                            >
                              <span aria-hidden="true">+</span>{t("type_" + type)}
                            </button>
                          ))}
                        </div>
                      </div>
                    </section>
                  ),
              )}
            </div>
          </fieldset>
          <details
            className={styles.settings}
            onToggle={(event) => {
              if (event.currentTarget.open) void loadRevisions();
            }}
          >
            <summary>{t("history.title")}</summary>
            <section className={styles.historyBody}>
              {revisionsLoading && (
                <p role="status">{t("history.loading")}</p>
              )}
              {revisionsError && (
                <p role="alert">{t("history.loadFailed")}</p>
              )}
              {!revisionsLoading && !revisionsError && !revisions.length && (
                <p>{t("history.empty")}</p>
              )}
              {!!revisions.length && (
                <ul className={styles.historyList}>
                  {revisions.map((revision) => (
                    <li key={revision.number} className={styles.historyItem}>
                      <div>
                        <strong>
                          {revision.number === 0 ? t("history.baseline") : t("history.revision", { number: revision.number })}
                        </strong>
                        {revision.is_current && (
                          <span className={styles.badge}>
                            {t("history.current")}
                          </span>
                        )}
                        {revision.published && (
                          <span className={styles.badge}>
                            {t("history.published")}
                          </span>
                        )}
                        <small>{formatDate(revision.created_at)}</small>
                      </div>
                      <button
                        type="button"
                        disabled={
                          busy || !canEdit || restoring !== null
                        }
                        onClick={() => void restoreRevision(revision.number)}
                      >
                        {restoring === revision.number
                          ? t("history.restoring")
                          : t("history.restore")}
                      </button>
                      <RevisionDiff key={survey.revision} surveyId={survey.id} number={revision.number} />
                    </li>
                  ))}
                </ul>
              )}
            </section>
          </details>
      </div>
    </main>
  );
}
function OptionsEditor({
  value,
  optionIds,
  optionTranslations,
  isScale = false,
  onDraft,
  save,
}: {
  value: string[];
  optionIds: string[];
  optionTranslations: Record<string, Partial<Record<"fa" | "en" | "fr", string>>>;
  isScale?: boolean;
  onDraft: (options: string[], ids: string[], translations: NonNullable<Question["option_translations"]>) => void;
  save: (options: string[], optionIds: string[], translations: Record<string, Partial<Record<"fa" | "en" | "fr", string>>>) => Promise<void>;
}) {
  const { t } = useTranslation("survey");
  const { locale } = useLocale();
  const scalePresets = [
    { id: "agreement3", label: t("studio.presetAgreement3"), keys: ["disagree", "neutral", "agree"] },
    { id: "agreement5", label: t("studio.presetAgreement5"), keys: ["stronglyDisagree", "disagree", "neitherAgreeNorDisagree", "agree", "stronglyAgree"] },
    { id: "agreement7", label: t("studio.presetAgreement7"), keys: ["stronglyDisagree", "disagree", "somewhatDisagree", "neitherAgreeNorDisagree", "somewhatAgree", "agree", "stronglyAgree"] },
    { id: "satisfaction5", label: t("studio.presetSatisfaction5"), keys: ["satisfactionVeryDissatisfied", "satisfactionDissatisfied", "satisfactionNeutral", "satisfactionSatisfied", "satisfactionVerySatisfied"] },
  ] as const;
  const presetOptions = (preset: (typeof scalePresets)[number], language: "fa" | "en" | "fr") =>
    preset.keys.map((key) => t(`studio.${key}`, { lng: language }));
  const [draft, setDraft] = useState(value);
  const [draftIds, setDraftIds] = useState(() =>
    value.map((_, index) => optionIds[index] || crypto.randomUUID()),
  );
  const { t: extra } = useTranslation("builderExtras");
  const [optionInput, setOptionInput] = useState("");
  const [pending, setPending] = useState<{ index: number; id: string }>();
  const pendingInput = useRef<HTMLInputElement>(null);
  const focusId = useRef<string>();
  const inputs = useRef(new Map<string, HTMLInputElement>());
  useEffect(() => {
    if (pending) pendingInput.current?.focus();
    else if (focusId.current) {
      inputs.current.get(focusId.current)?.focus();
      focusId.current = undefined;
    }
  }, [pending, draftIds]);
  const [optionError, setOptionError] = useState("");
  const [status, setStatus] = useState("");
  const [failed, setFailed] = useState(false);
  const currentPreset = isScale
    ? scalePresets.find((preset) =>
        (["fa", "en", "fr"] as const).some((language) =>
          presetOptions(preset, language).length === draft.length &&
          presetOptions(preset, language).every((option, index) => option === draft[index]),
        ),
      )
    : undefined;
  const dragged = useRef<string>();
  const [marker, setMarker] = useState<{ id: string; after: boolean }>();
  const [moved, setMoved] = useState("");
  const moveOption = (from: number, to: number) => {
    const ids = [...draftIdsRef.current];
    if (from < 0 || to < 0 || to >= ids.length || from === to) return;
    const values = [...draftRef.current];
    ids.splice(to, 0, ...ids.splice(from, 1));
    values.splice(to, 0, ...values.splice(from, 1));
    change(values, ids, translationsRef.current, true);
    setMoved(t("studio.optionNumber", { number: to + 1 }) + " · " + values[to]);
  };
  const clearDrag = () => {
    dragged.current = undefined;
    setMarker(undefined);
  };
  const draftRef = useRef(value);
  const draftIdsRef = useRef(draftIds);
  const translationsRef = useRef(optionTranslations);
  const dirty = useRef(false);
  const revision = useRef(0);
  const timer = useRef<ReturnType<typeof setTimeout>>();
  const saver = useRef(save);
  const sequence = useRef(Promise.resolve());
  saver.current = save;
  const flush = () => {
    if (timer.current) clearTimeout(timer.current);
    sequence.current = sequence.current
      .catch(() => {})
      .then(async () => {
        if (!dirty.current) return;
        const snapshot = [...draftRef.current];
        const idsSnapshot = [...draftIdsRef.current];
        const translationsSnapshot = { ...translationsRef.current };
        const savingRevision = revision.current;
        setStatus("saving");
        setFailed(false);
        try {
          await saver.current(snapshot, idsSnapshot, translationsSnapshot);
          if (savingRevision === revision.current) dirty.current = false;
          setStatus(dirty.current ? "unsaved" : "saved");
        } catch (error) {
          dirty.current = true;
          setFailed(true);
          setStatus(String(error));
          throw error;
        }
      });
    sequence.current.catch(() => {});
    return sequence.current;
  };
  useEffect(() => {
    if (!dirty.current) {
      draftRef.current = value;
      draftIdsRef.current = value.map((_, index) => optionIds[index] || crypto.randomUUID());
      setDraft(value);
      setDraftIds(draftIdsRef.current);
      translationsRef.current = optionTranslations;
    }
  }, [value, optionIds, optionTranslations]);
  useEffect(() => {
    const unregister = registerSave(flush);
    const warn = (event: BeforeUnloadEvent) => {
      if (dirty.current) {
        event.preventDefault();
        event.returnValue = "";
      }
    };
    window.addEventListener("beforeunload", warn);
    return () => {
      unregister();
      window.removeEventListener("beforeunload", warn);
      flush().catch(() => {});
    };
  }, []);
  const change = (
    next: string[],
    nextIds: string[],
    nextTranslations = translationsRef.current,
    immediately = false,
  ) => {
    setOptionError("");
    draftRef.current = next;
    draftIdsRef.current = nextIds;
    translationsRef.current = nextTranslations;
    setDraft(next);
    setDraftIds(nextIds);
    onDraft(next, nextIds, nextTranslations);
    revision.current++;
    dirty.current = true;
    setFailed(false);
    setStatus("unsaved");
    if (timer.current) clearTimeout(timer.current);
    if (immediately) flush().catch(() => {});
    else
      timer.current = setTimeout(() => {
        flush().catch(() => {});
      }, 900);
  };
  function insertBlank(index: number) {
    setOptionError("");
    if (pending) {
      pendingInput.current?.focus();
      return;
    }
    setPending({ index, id: crypto.randomUUID() });
  }

  function applyList(next: string[], focusIndex?: number) {
    if (!next.length || next.some(item => !item.trim()) || new Set(next.map(item => item.trim())).size !== next.length) {
      setOptionError(extra("badLabels"));
      return;
    }
    const previous = new Map(draftRef.current.map((item, index) => [item, draftIdsRef.current[index]]));
    const ids = next.map(item => previous.get(item) ?? crypto.randomUUID());
    const keep = new Set(ids);
    const translations = Object.fromEntries(
      Object.entries(translationsRef.current).filter(([id]) => keep.has(id))
    );
    if (focusIndex !== undefined) focusId.current = ids[focusIndex];
    setPending(undefined);
    change(next, ids, translations, true);
    setOptionInput("");
  }

  function pasteRows(event: React.ClipboardEvent<HTMLInputElement>, index: number, blank = false) {
    const clipboard = event.clipboardData.getData("text/plain");
    if (!/[\r\n\t]/.test(clipboard)) return;
    event.preventDefault();
    const rows = spreadsheetOptions(clipboard);
    if (!rows.length) return;
    const items = draftRef.current;
    const selected = event.currentTarget.selectionStart === 0 &&
      event.currentTarget.selectionEnd === event.currentTarget.value.length;
    const defaults = !isScale && items.length === 3 && items.every((item, pos) =>
      (["fa", "en", "fr"] as const).some(lng => item === t("studio.optionNumber", { lng, number: pos + 1 }))
    );
    const replaceDefaults = defaults && !blank && rows.length > 1;
    const replaceField = !blank && (selected || !items[index]?.trim());
    const start = replaceDefaults ? 0 : blank || replaceField ? index : index + 1;
    const count = replaceDefaults ? items.length : replaceField ? 1 : 0;
    const next = [...items];
    next.splice(start, count, ...rows);
    applyList(next, start + rows.length - 1);
  }

  const rows = draft.map((option, index) => ({ option, index, id: draftIds[index] }));
  if (pending) rows.splice(pending.index, 0, { option: "", ...pending });
  return (
    <div className={styles.options}>
      <h3>{t("options")}</h3>
      <p className={styles.optionTips}>{extra("optionTips")}</p>
      {isScale && (
        <div className="mb-4">
          <label className="grid gap-2 text-sm font-semibold">
            {t("studio.likertPresets")}
            <select value={currentPreset?.id || "custom"} className="min-h-12"
              onChange={event => {
                const preset = scalePresets.find(item => item.id === event.target.value);
                if (!preset) return;
                if (!currentPreset && !window.confirm(t("studio.replaceCustomOptions"))) return;
                  const nextOptions = presetOptions(preset, locale);
                  const nextIds = scaleOptionIds(
                    draftRef.current, draftIdsRef.current, currentPreset?.keys,
                    nextOptions, preset.keys, () => crypto.randomUUID(),
                  );
                  const nextTranslations = Object.fromEntries(
                    preset.keys.map((key, index) => {
                      const id = nextIds[index];
                      const existing = translationsRef.current[id];
                      const translations = existing && Object.keys(existing).length
                        ? existing
                        : Object.fromEntries((['fa', 'en', 'fr'] as const).map((language) => [
                            language,
                            t(`studio.${key}`, { lng: language }),
                          ]));
                      return [id, translations];
                    }),
                  );
                  change(nextOptions, nextIds, nextTranslations, true);
              }}>
              {scalePresets.map(preset => (
                <option key={preset.id} value={preset.id}>{preset.label}</option>
              ))}
              <option value="custom" disabled>{extra("customScale")}</option>
            </select>
          </label>
        </div>
      )}
          <details>
            <summary className="cursor-pointer font-semibold">{extra("pasteOptions")}</summary>
            <label className="mt-2 block">
              {extra("optionHint")}
              <textarea rows={3} dir="auto" className="mt-2 w-full rounded-lg border p-3"
                placeholder={[extra("optionOne"), extra("optionTwo")].join("\n")}
                value={optionInput} onChange={event => {
                  setOptionInput(event.target.value);
                  setOptionError("");
                }} />
            </label>
            <div className="flex flex-wrap gap-2">
              {(["appendOptions", "replaceOptions"] as const).map(mode =>
                <button type="button" className="rounded-lg border px-3 py-2 hover:bg-[#f3ebf6]"
                  disabled={!optionInput.trim()} key={mode} onClick={() => {
                    try {
                      const parsed = parseOptions(optionInput, extra);
                      const append = mode === "appendOptions";
                      const next = append ? [...draft, ...parsed] : parsed;
                      if (!append && !window.confirm(extra("confirmReplace"))) return;
                      applyList(next);
                    } catch (error) {
                      setOptionError(error instanceof Error ? error.message : extra("badLabels"));
                    }
                  }}>{extra(mode)}</button>
              )}
            </div>
          </details>
          {optionError && <p className={styles.optionError} role="alert">{optionError}</p>}
          {rows.map(({ option, index, id }) => id === pending?.id ? (
            <div className={styles.optionRow + " " + styles.pendingOption} key={id}>
              <span className={styles.optionGrip} aria-hidden="true">+</span>
              <label>
                {extra("newOption")}
                <input ref={pendingInput} dir="auto" value="" enterKeyHint="next" placeholder={extra("newOption")}
                  onPaste={event => pasteRows(event, index, true)}
                  onKeyDown={event => {
                    if (event.key === "Escape") {
                      focusId.current = draftIdsRef.current[Math.max(0, index - 1)];
                      setPending(undefined);
                    }
                    if (event.key === "Enter" && !event.nativeEvent.isComposing) event.preventDefault();
                  }}
                  onBlur={() => setPending(undefined)}
                  onChange={event => {
                    if (!event.target.value.trim()) return;
                    const values = [...draftRef.current];
                    const ids = [...draftIdsRef.current];
                    values.splice(index, 0, event.target.value);
                    ids.splice(index, 0, id);
                    setPending(undefined);
                    focusId.current = id;
                    change(values, ids);
                  }} />
              </label>
            </div>
          ) : (
            <div key={id}
              className={styles.optionRow + (marker?.id === draftIds[index] ? " " + (marker.after ? styles.optionAfter : styles.optionBefore) : "")}
              onDragOver={event => {
                if (!dragged.current) return;
                event.preventDefault();
                event.stopPropagation();
                event.dataTransfer.dropEffect = "move";
                const box = event.currentTarget.getBoundingClientRect();
                setMarker({ id: draftIds[index], after: event.clientY > box.top + box.height / 2 });
              }}
              onDragLeave={event => {
                if (!event.currentTarget.contains(event.relatedTarget as Node | null)) setMarker(undefined);
              }}
              onDrop={event => {
                if (!dragged.current) return;
                event.preventDefault();
                event.stopPropagation();
                const from = draftIdsRef.current.indexOf(dragged.current);
                const box = event.currentTarget.getBoundingClientRect();
                const after = event.clientY > box.top + box.height / 2;
                clearDrag();
                moveOption(from, index + Number(after) - Number(from < index));
              }}>
              <span className={styles.optionGrip} draggable title={t("studio.dragHandle")} aria-hidden="true"
                onDragStart={event => {
                  event.stopPropagation();
                  dragged.current = draftIds[index];
                  event.dataTransfer.effectAllowed = "move";
                  event.dataTransfer.setData("text/plain", draftIds[index]);
                }}
                onDragEnd={clearDrag}>⋮⋮</span>
              <label>
                {t("studio.optionNumber", { number: index + 1 })}
                <input
                  dir="auto"
                  ref={node => {
                    if (node) inputs.current.set(id, node);
                    else inputs.current.delete(id);
                  }}
                  value={option}
                  enterKeyHint="next"
                  onPaste={event => pasteRows(event, index)}
                  onKeyDown={event => {
                    if (event.key !== "Enter" || event.nativeEvent.isComposing || event.repeat) return;
                    event.preventDefault();
                    if (!option.trim()) return;
                    insertBlank(index + 1);
                  }}
                  onChange={(event) => {
                    const next = [...draftRef.current];
                    next[index] = event.target.value;
                    change(next, draftIdsRef.current);
                  }}
                  onBlur={() => {
                    flush().catch(() => {});
                  }}
                />
              </label>
              <button type="button" disabled={index === 0}
                aria-label={t("moveUp") + " · " + t("studio.optionNumber", { number: index + 1 })}
                onClick={() => moveOption(index, index - 1)}>↑</button>
              <button type="button" disabled={index === draft.length - 1}
                aria-label={t("moveDown") + " · " + t("studio.optionNumber", { number: index + 1 })}
                onClick={() => moveOption(index, index + 1)}>↓</button>
              <button type="button"
                disabled={draft.length <= 2}
                aria-label={t("studio.removeOption", { number: index + 1 })}
                onClick={() =>
                  change(
                    draftRef.current.filter((_, i) => i !== index),
                    draftIdsRef.current.filter((_, i) => i !== index),
                    Object.fromEntries(Object.entries(translationsRef.current).filter(([id]) => id !== draftIdsRef.current[index])),
                    true,
                  )
                }
              >
                <svg
                  width="18"
                  height="18"
                  viewBox="0 0 24 24"
                  fill="none"
                  stroke="currentColor"
                  strokeWidth="1.7"
                  aria-hidden="true"
                >
                  <path d="M6 6l12 12M6 18L18 6" />
                </svg>
              </button>
            </div>
          ))}
          <button type="button" onClick={() => insertBlank(draft.length)}>
            <span aria-hidden="true">+ </span>
            {t("studio.addOption")}
          </button>
      <span className="sr-only" role="status">{moved}</span>
      <p role="status">
        {failed ? t("error", { message: status }) : status ? t(status) : ""}
      </p>
      {failed && (
        <button
          onClick={() => {
            flush().catch(() => {});
          }}
        >
          {t("retry")}
        </button>
      )}
    </div>
  );
}
function TypeIcon({ type }: { type: string }) {
  const paths: Record<string, string> = {
    text: "M5 6h14M5 12h14M5 18h9",
    email: "M4 6h16v12H4zM4 6l8 6 8-6",
    number: "M9 3L7 21M17 3l-2 18M4 9h17M3 15h17",
    single_choice: "M5 7h1M10 7h10M5 12h1M10 12h10M5 17h1M10 17h10",
    multiple_choice: "M3 5h5v5H3zM11 7h10M3 14h5v5H3zM11 16h10",
    boolean: "M3 12l5 5L20 5",
    rating: "M12 3l3 6 7 1-5 5 1 7-6-3-6 3 1-7-5-5 7-1z",
    scale: "M4 12h16M4 8v8M10 8v8M16 8v8M20 8v8",
    nps: "M4 17l5-5 4 3 7-10M15 5h5v5",
    matrix: "M3 3h18v18H3zM3 9h18M3 15h18M9 3v18M15 3v18",
    ranking: "M4 5h2M10 5h10M4 12h2M10 12h7M4 19h2M10 19h4",
    date: "M4 5h16v16H4zM4 10h16M8 3v4M16 3v4",
  };
  return (
    <svg
      viewBox="0 0 24 24"
      aria-hidden="true"
      fill="none"
      stroke="currentColor"
      strokeWidth="1.6"
      strokeLinecap="round"
      strokeLinejoin="round"
    >
      <path d={paths[type]} />
    </svg>
  );
}
function questionDefaults(
  type: string,
  t: (key: string, options?: any) => string,
) {
  const options = ["single_choice", "multiple_choice", "ranking"].includes(type)
    ? [1, 2, 3].map((number) => t("studio.optionNumber", { number }))
    : type === "scale"
      ? ["studio.stronglyDisagree", "studio.disagree", "studio.neitherAgreeNorDisagree", "studio.agree", "studio.stronglyAgree"].map((key) => t(key))
      : [];
  const scaleKeys = [
    "studio.stronglyDisagree",
    "studio.disagree",
    "studio.neitherAgreeNorDisagree",
    "studio.agree",
    "studio.stronglyAgree",
  ];
  const option_ids = type === "scale" ? scaleKeys.map(() => crypto.randomUUID()) : undefined;
  const option_translations = option_ids
    ? Object.fromEntries(option_ids.map((id, index) => [
        id,
        Object.fromEntries((['fa', 'en', 'fr'] as const).map((locale) => [
          locale,
          t(scaleKeys[index], { lng: locale }),
        ])),
      ]))
    : undefined;
  const validation_rules =
    type === "rating"
      ? { min: 1, max: 5 }
      : type === "nps"
        ? { min: 0, max: 10 }
        : type === "matrix"
          ? {
              rows: [
                t("studio.rowNumber", { number: 1 }),
                t("studio.rowNumber", { number: 2 }),
              ],
              columns: [t("studio.disagree"), t("studio.agree")],
            }
          : {};
  return { options, option_ids, option_translations: option_translations || {}, validation_rules };
}
function localDateTime(value: string) {
  const date = new Date(value);
  return new Date(date.getTime() - date.getTimezoneOffset() * 60000)
    .toISOString()
    .slice(0, 16);
}
function RuleEditor({
  question,
  questions,
  children,
  onDraft,
  save,
}: {
  question: Question;
  questions: Question[];
  children: ReactNode;
  onDraft: (rules: Question["validation_rules"]) => void;
  save: (rules: any) => Promise<void>;
}) {
  const { t } = useTranslation("survey");
  const { t: extra } = useTranslation("builderExtras");
  const [rules, setRules] = useState(question.validation_rules || {});
  const [matrixRows, setMatrixRows] = useState(
    (question.validation_rules?.rows || []).join("\n"),
  );
  const [matrixColumns, setMatrixColumns] = useState(
    (question.validation_rules?.columns || []).join("\n"),
  );
  const [status, setStatus] = useState("");
  const rulesRef = useRef(rules);
  const rulesDirty = useRef(false);
  const saveRef = useRef(save);
  saveRef.current = save;
  const sequence = useRef(Promise.resolve());
  const flush = () => {
    const snapshot = structuredClone(rulesRef.current);
    sequence.current = sequence.current
      .catch(() => {})
      .then(async () => {
        if (!rulesDirty.current) return;
        await saveRef.current(snapshot);
        if (JSON.stringify(snapshot) === JSON.stringify(rulesRef.current))
          rulesDirty.current = false;
        setStatus(t("saved"));
      });
    return sequence.current;
  };
  useEffect(() => registerSave(flush), []);
  const index = questions.findIndex((q) => q.id === question.id);
  const earlier = questions.slice(0, index);
  const later = questions.slice(index + 1);
  const bounds = ["number", "rating"].includes(question.question_type)
    ? [
        ["min", t("min")],
        ["max", t("max")],
      ]
    : ["text", "email"].includes(question.question_type)
      ? [
          ["min_length", t("minLength")],
          ["max_length", t("maxLength")],
        ]
      : question.question_type === "multiple_choice"
        ? [
            ["min_choices", t("minChoices")],
            ["max_choices", t("maxChoices")],
          ]
        : [];
  const update = (key: string, value: any) => {
    const next = { ...rulesRef.current, [key]: value };
    if (value === undefined) delete next[key as keyof typeof next];
    rulesRef.current = next;
    rulesDirty.current = true;
    setRules(next);
    onDraft(next);
    setStatus(t("unsaved"));
  };
  const triggerOptions =
    question.question_type === "boolean"
      ? ["true", "false"]
      : question.question_type === "nps"
        ? Array.from({ length: 11 }, (_, i) => String(i))
        : question.question_type === "rating"
          ? Array.from(
              {
                length: Math.min(
                  101,
                  Math.max(0, (rules.max ?? 5) - (rules.min ?? 1) + 1),
                ),
              },
              (_, i) => String(i + (rules.min ?? 1)),
            )
          : question.options || [];
  const { locale } = useLocale();
  const text = (fa: string, en: string, fr: string) => ({ fa, en, fr })[locale];
  const canLayout = ["single_choice", "multiple_choice", "scale"].includes(question.question_type);
  return (
    <>
      {canLayout && rules.presentation !== "dropdown" && (
        <div className={styles.columnPicker} role="group" aria-label={text("چیدمان گزینه‌ها", "Choice layout", "Disposition des choix")}>
          <span>{text("چیدمان گزینه‌ها", "Choice layout", "Disposition des choix")}</span>
          <button type="button" aria-pressed={rules.option_columns === undefined}
            onClick={() => {
              update("option_columns", undefined);
              flush().catch(error => setStatus(String(error)));
            }}>{text("خودکار", "Auto", "Auto")}</button>
          {([1, 2] as const).map(count => (
            <button type="button" key={count} aria-pressed={rules.option_columns === count}
              onClick={() => {
                update("option_columns", count);
                flush().catch(error => setStatus(String(error)));
              }}>
              {count === 1 ? text("یک ستون", "One column", "Une colonne") : text("دو ستون", "Two columns", "Deux colonnes")}
            </button>
          ))}
        </div>
      )}
      {children}
      {canLayout && (
        <div className={styles.extraOptions}>
          <div className={styles.extraActions}>
            {(["allow_other", "allow_none"] as const).map(key => (
              <button type="button" key={key} aria-pressed={!!rules[key]}
                onClick={() => {
                  update(key, !rules[key]);
                  flush().catch(error => setStatus(String(error)));
                }}>
                <span aria-hidden="true">{rules[key] ? "✓" : "+"}</span>
                {key === "allow_other" ? t("otherOption") : t("noneOfTheAbove")}
              </button>
            ))}
          </div>
          {rules.allow_other && (
            <label className={styles.otherPrompt}>
              {extra("otherPrompt")}
              <input dir="auto" maxLength={160} value={rules.other_prompt || ""}
                placeholder={t("otherOptionPlaceholder")}
                onChange={event => update("other_prompt", event.target.value || undefined)}
                onBlur={() => flush().catch(error => setStatus(String(error)))} />
            </label>
          )}
          {rules.allow_none && question.question_type === "multiple_choice" && (
            <p className={styles.extraHint}>{t("exclusiveNone")}</p>
          )}
        </div>
      )}
      <details className={styles.logicEditor}>
        <summary>{question.question_type === "matrix" ? t("studio.matrixSettings") : t("logic")}</summary>
        <div className="space-y-4 pt-3">
      {question.question_type === "nps" && <p>{extra("npsFixed")}</p>}
      {QUESTION_CAPABILITIES[question.question_type]?.dropdown && (
        <label className="flex items-center gap-2">
          <input type="checkbox" checked={rules.presentation === "dropdown"}
            onChange={(event) => {
              update("presentation", event.target.checked ? "dropdown" : undefined);
              flush().catch((error) => setStatus(String(error)));
            }}
          />
          {extra("dropdownMode")}
        </label>
      )}
      {bounds.map(([key, label]) => (
        <label key={key} className="block">
          {label}
          <input
            className="border p-2 block"
            type="number"
            value={(rules as any)[key] ?? ""}
            onChange={(e) =>
              update(
                key,
                e.target.value === "" ? undefined : Number(e.target.value),
              )
            }
          />
        </label>
      ))}
      {question.question_type === "matrix" &&
        ["rows", "columns"].map((key) => (
          <label key={key} className="block">
            {t(key === "rows" ? "matrixRows" : "matrixColumns")}
            <textarea
              className="border p-2 w-full"
              value={key === "rows" ? matrixRows : matrixColumns}
              onChange={(e) => {
                if (key === "rows") setMatrixRows(e.target.value);
                else setMatrixColumns(e.target.value);
                update(
                  key,
                  e.target.value
                    .split("\n")
                    .map((v) => v.trim())
                    .filter(Boolean),
                );
              }}
            />
          </label>
        ))}
      <div className={styles.logicSteps}>
      <LogicConditions
        question={question}
        earlier={earlier}
        later={later}
        rules={rules}
        update={update}
      />
      {QUESTION_CAPABILITIES[question.question_type]?.jump &&
        (later.length ? (
          <details className={styles.branchTable} open={!!Object.keys(rules.jump_to || {}).length}>
            <summary>{t("branch")}</summary>
            {triggerOptions.map((trigger) => (
              <label key={trigger} className={styles.branchRow}>
                <bdi>
                {t("answerTrigger", {
                  answer:
                    trigger === "true"
                      ? t("yes")
                      : trigger === "false"
                        ? t("no")
                        : trigger,
                })}
                </bdi>
                <select
                  value={rules.jump_to?.[trigger] || ""}
                  onChange={(e) => {
                    const branches = { ...rules.jump_to };
                    if (e.target.value)
                      branches[trigger] = Number(e.target.value);
                    else delete branches[trigger];
                    update("jump_to", branches);
                  }}
                >
                  <option value="">{t("normal")}</option>
                  {later.map((q) => (
                    <option key={q.id} value={q.id}>
                      {q.question_text}
                    </option>
                  ))}
                </select>
              </label>
            ))}
          </details>
        ) : (
          <p className={styles.branchHint}>{extra("laterQuestionNeeded")}</p>
        ))}
      </div>
      <button type="button"
        className={styles.logicSave}
        onClick={async () => {
          try {
            await flush();
            setStatus(t("saved"));
          } catch (e) {
            setStatus(String(e));
          }
        }}
      >
        {t("saveLogic")}
      </button>
        </div>
      </details>
      {status && <p role="status">{status}</p>}
    </>
  );
}

function OutlineDisclosure({
  activeId,
  label,
  count,
  children,
}: {
  activeId?: number;
  label: string;
  count: number;
  children: ReactNode;
}) {
  const { t } = useTranslation("builderExtras");
  const [open, setOpen] = useState(true);
  useEffect(() => {
    const media = window.matchMedia("(max-width: 650px)");
    const apply = () => setOpen(!media.matches);
    apply();
    media.addEventListener("change", apply);
    return () => media.removeEventListener("change", apply);
  }, []);
  useEffect(() => {
    if (window.matchMedia("(max-width: 650px)").matches) setOpen(false);
  }, [activeId]);
  return (
    <details
      className={styles.outlineDisclosure}
      open={open}
      onToggle={(e) => setOpen(e.currentTarget.open)}
    >
      <summary>
        <span>{label}</span>
        <small>{t("outlineCount", { count })}</small>
      </summary>
      {children}
    </details>
  );
}
