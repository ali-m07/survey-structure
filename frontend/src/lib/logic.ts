import type { Condition, Question, Survey } from "../types/survey";

type Answers = Record<string, unknown>;

export function present(value: unknown) {
  return value !== undefined && value !== null && value !== "" &&
    (typeof value !== "object" || Object.keys(value).length > 0);
}

export function matches(rule: Condition, answers: Answers): boolean {
  if ("all" in rule)
    return rule.all.length > 0 && rule.all.every(child => matches(child, answers));
  if ("any" in rule)
    return rule.any.some(child => matches(child, answers));
  const value = answers[rule.question];
  if (!present(value)) return false;
  switch (rule.operator) {
    case "answered": return true;
    case "equals": return value === rule.value;
    case "not_equals": return value !== rule.value;
    case "contains":
      return Array.isArray(value)
        ? value.includes(rule.value)
        : typeof value === "string" && typeof rule.value === "string" &&
          value.includes(rule.value);
    case "greater_than": return Number(value) > Number(rule.value);
    case "less_than": return Number(value) < Number(rule.value);
    default: return false;
  }
}

export function isVisible(q: Question, answers: Answers): boolean {
  return !q.validation_rules?.display_if || matches(q.validation_rules.display_if, answers);
}

export interface FlowStep {
  question: Question;
  reason: "visible" | "page" | "condition" | "skipped" | "ended";
  target?: number | "end";
  routeIndex?: number;
}

/** Evaluate only reachable answers, including when a draft restores stale input. */
export function traceSurvey(survey: Survey, answers: Answers): FlowStep[] {
  const steps: FlowStep[] = [];
  const reachable: Answers = {};
  const ahead = new Set(survey.sections.flatMap(s => s.questions.map(q => q.id)));
  let destination: number | "end" | undefined;
  for (const section of survey.sections) {
    const gate = section.questions[0]?.validation_rules?.page_if;
    const showPage = !gate || matches(gate, reachable);
    for (const question of section.questions) {
      ahead.delete(question.id);
      if (destination === question.id) destination = undefined;
      if (destination !== undefined) {
        steps.push({ question, reason: destination === "end" ? "ended" : "skipped" });
        continue;
      }
      if (!showPage || !isVisible(question, reachable)) {
        steps.push({ question, reason: showPage ? "condition" : "page" });
        continue;
      }
      const step: FlowStep = { question, reason: "visible" };
      steps.push(step);
      const answer = answers[question.id];
      reachable[question.id] = answer;
      const rules = question.validation_rules;
      const index = rules?.routes?.findIndex(route => matches(route.when, reachable)) ?? -1;
      const target = index >= 0
        ? rules.routes?.[index].target
        : present(answer) && typeof answer !== "object"
          ? rules?.jump_to?.[String(answer)]
          : undefined;
      // Ignore a stale destination while previewing unpublished edits.
      if (target === "end" || (typeof target === "number" && ahead.has(target))) {
        destination = step.target = target;
        if (index >= 0) step.routeIndex = index;
      }
    }
  }
  return steps;
}

export function activeQuestions(survey: Survey, answers: Answers) {
  return traceSurvey(survey, answers)
    .filter(step => step.reason === "visible")
    .map(step => step.question);
}
