export type Predicate = { question: number; operator: string; value?: unknown };
export type Condition = Predicate | { all: Condition[] } | { any: Condition[] };
export interface Rules {
  presentation?: "dropdown";
  min?: number;
  max?: number;
  min_length?: number;
  max_length?: number;
  min_choices?: number;
  max_choices?: number;
  rows?: string[];
  columns?: string[];
  display_if?: Condition;
  page_if?: Condition;
  routes?: { when: Condition; target: number | "end" }[];
  jump_to?: Record<string, number>;
}
export interface Question {
  id: number;
  section: number;
  question_text: string;
  question_html?: string;
  question_type: string;
  is_required: boolean;
  order: number;
  options: string[];
  validation_rules: Rules;
}
export interface Section {
  id: number;
  survey: number;
  title: string;
  description: string;
  order: number;
  questions: Question[];
}
export interface Survey {
  id: number;
  title: string;
  description: string;
  status: string;
  sections: Section[];
  settings: Record<string, any>;
  participant_count?: number;
  submission_count?: number;
  published_version?: number;
  starts_at?: string | null;
  ends_at?: string | null;
}
interface Capability {
  group: "input" | "choice" | "scale" | "structured";
  options?: boolean;
  dropdown?: boolean;
  jump?: boolean;
}
export const QUESTION_CAPABILITIES: Readonly<Record<string, Capability>> = {
  text: { group: "input" },
  email: { group: "input" },
  number: { group: "input" },
  single_choice: { group: "choice", options: true, dropdown: true, jump: true },
  multiple_choice: { group: "choice", options: true },
  boolean: { group: "choice", jump: true },
  rating: { group: "scale", jump: true },
  scale: { group: "scale", options: true, jump: true },
  nps: { group: "scale", jump: true },
  matrix: { group: "structured" },
  ranking: { group: "structured", options: true },
  date: { group: "structured" },
};
export const QUESTION_TYPES = Object.keys(QUESTION_CAPABILITIES);
export const QUESTION_GROUPS = Array.from(
  new Set(QUESTION_TYPES.map(type => QUESTION_CAPABILITIES[type].group)),
).map(group => ({
  group,
  types: QUESTION_TYPES.filter(type => QUESTION_CAPABILITIES[type].group === group),
}));
