import type { Section } from "../types/survey";

export function shuffled<T>(items: T[], seed: string) {
  let state = 2166136261;
  for (let i = 0; i < seed.length; i++)
    state = Math.imul(state ^ seed.charCodeAt(i), 16777619) >>> 0;
  const result = [...items];
  for (let i = result.length - 1; i > 0; i--) {
    state = (Math.imul(state, 1664525) + 1013904223) >>> 0;
    const j = state % (i + 1);
    [result[i], result[j]] = [result[j], result[i]];
  }
  return result;
}

export function displaySections(sections: Section[], seed: string) {
  const dependent = sections.some(section => section.questions.some(q => {
    const rules = q.validation_rules;
    return rules?.routes?.length || Object.keys(rules?.jump_to || {}).length ||
      rules?.display_if || rules?.page_if || q.question_text.includes("{{") ||
      q.question_html?.includes("{{") || JSON.stringify(q.translations || {}).includes("{{");
  }));
  if (!seed || dependent) return sections;
  return sections.map(section => ({
    ...section,
    questions: shuffled([...section.questions].sort((a,b) => a.order - b.order || a.id - b.id),
      seed + ":section:" + section.id),
  }));
}
