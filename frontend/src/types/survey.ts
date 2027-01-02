export type Predicate = { question: number; operator: string; value?: unknown };
export type Condition = Predicate | { all: Condition[] } | { any: Condition[] };
export type SurveyLocale = "fa" | "en" | "fr";
export type ContentTranslation = Partial<{
  title: string;
  description: string;
  question_text: string;
  question_html: string;
}>;
export type SurveyTranslations = Partial<Record<SurveyLocale, ContentTranslation>>;
export interface Rules {
  secondary_text?: string;
  allow_other?: boolean;
  other_prompt?: string;
  allow_none?: boolean;
  presentation?: "dropdown";
  option_columns?: 1 | 2;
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
  metric?: {
    kind: "nps" | "csat" | "ces";
    direction?: "higher_better" | "lower_better";
  };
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
  translations?: SurveyTranslations;
  option_ids?: string[];
  option_translations?: Record<string, Partial<Record<SurveyLocale, string>>>;
}
export interface Section {
  id: number;
  survey: number;
  title: string;
  description: string;
  order: number;
  questions: Question[];
  translations?: SurveyTranslations;
}
export interface Survey {
  id: number;
  space?: number | null;
  can_edit?: boolean;
  created_by_id?: string | null;
  title: string;
  description: string;
  status: string;
  sections: Section[];
  settings: Record<string, any>;
  translations?: SurveyTranslations;
  participant_count?: number;
  submission_count?: number;
  published_version?: number;
  revision: number;
  published_revision: number | null;
  starts_at?: string | null;
  ends_at?: string | null;
}
export interface SurveyRevision {
  number: number;
  published: boolean;
  created_at: string;
  created_by_id?: string | null;
  is_current: boolean;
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
export const COMMON_QUESTION_TYPES = ["text", "single_choice", "scale", "matrix", "rating"];
export const QUESTION_GROUPS = Array.from(
  new Set(QUESTION_TYPES.map(type => QUESTION_CAPABILITIES[type].group)),
).map(group => ({
  group,
  types: QUESTION_TYPES.filter(type => QUESTION_CAPABILITIES[type].group === group),
}));
