import { useCallback, useRef, useState } from "react";
import type { Survey } from "../types/survey";

export type OrderSnapshot = {
  sections: number[];
  questions: Record<string, number[]>;
};

export const MAX_HISTORY = 50;

export function snapshotSurvey(survey: Survey): OrderSnapshot {
  return {
    sections: survey.sections.map((section) => section.id),
    questions: Object.fromEntries(
      survey.sections.map((section) => [
        String(section.id),
        section.questions.map((question) => question.id),
      ]),
    ),
  };
}

/**
 * Fit a stored snapshot to the survey as it exists now: unknown ids are
 * dropped and newly created sections/questions keep their current place.
 */
export function reconcileSnapshot(
  survey: Survey,
  snapshot: OrderSnapshot,
): OrderSnapshot {
  const currentSections = survey.sections.map((section) => section.id);
  const sections = snapshot.sections.filter(
    (sectionId) => currentSections.indexOf(sectionId) !== -1,
  );
  currentSections.forEach((sectionId) => {
    if (sections.indexOf(sectionId) === -1) sections.push(sectionId);
  });

  const currentQuestions = new Set<number>();
  survey.sections.forEach((section) =>
    section.questions.forEach((question) => currentQuestions.add(question.id)),
  );

  const seen = new Set<number>();
  const questions: Record<string, number[]> = {};
  sections.forEach((sectionId) => {
    const list = (snapshot.questions[String(sectionId)] ?? []).filter(
      (questionId) =>
        currentQuestions.has(questionId) && !seen.has(questionId),
    );
    list.forEach((questionId) => seen.add(questionId));
    questions[String(sectionId)] = list;
  });
  survey.sections.forEach((section) => {
    const list = questions[String(section.id)];
    section.questions.forEach((question) => {
      if (!seen.has(question.id)) {
        list.push(question.id);
        seen.add(question.id);
      }
    });
  });
  return { sections, questions };
}

export function sameOrder(left: OrderSnapshot, right: OrderSnapshot) {
  if (left.sections.length !== right.sections.length) return false;
  if (left.sections.some((id, index) => id !== right.sections[index]))
    return false;
  return left.sections.every((sectionId) => {
    const a = left.questions[String(sectionId)] ?? [];
    const b = right.questions[String(sectionId)] ?? [];
    return a.length === b.length && a.every((id, index) => id === b[index]);
  });
}

type HistoryState = { past: OrderSnapshot[]; future: OrderSnapshot[] };

export function useBuilderHistory(limit = MAX_HISTORY) {
  const [state, setState] = useState<HistoryState>({ past: [], future: [] });
  const ref = useRef(state);
  ref.current = state;

  const update = useCallback((next: HistoryState) => {
    ref.current = next;
    setState(next);
  }, []);

  const record = useCallback(
    (before: OrderSnapshot) => {
      const { past } = ref.current;
      update({ past: [...past, before].slice(-limit), future: [] });
    },
    [limit, update],
  );

  const clear = useCallback(() => update({ past: [], future: [] }), [update]);

  const peekUndo = useCallback(() => {
    const { past } = ref.current;
    return past.length ? past[past.length - 1] : undefined;
  }, []);

  const peekRedo = useCallback(() => {
    const { future } = ref.current;
    return future.length ? future[future.length - 1] : undefined;
  }, []);

  const commitUndo = useCallback(
    (current: OrderSnapshot) => {
      const { past, future } = ref.current;
      if (!past.length) return;
      update({
        past: past.slice(0, -1),
        future: [...future, current].slice(-limit),
      });
    },
    [limit, update],
  );

  const commitRedo = useCallback(
    (current: OrderSnapshot) => {
      const { past, future } = ref.current;
      if (!future.length) return;
      update({
        past: [...past, current].slice(-limit),
        future: future.slice(0, -1),
      });
    },
    [limit, update],
  );

  return {
    canUndo: state.past.length > 0,
    canRedo: state.future.length > 0,
    record,
    clear,
    peekUndo,
    peekRedo,
    commitUndo,
    commitRedo,
  };
}
