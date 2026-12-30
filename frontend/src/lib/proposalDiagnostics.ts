import { QUESTION_TYPES } from "../types/survey";

export type ProposalQuestion = {
  question_text: string;
  question_type: string;
  is_required: boolean;
  options: string[];
  validation_rules: Record<string, unknown>;
};

export type ProposalSection = {
  title: string;
  questions: ProposalQuestion[];
};

export type Proposal = {
  title: string;
  description: string;
  sections: ProposalSection[];
};

export type DiagnosticCode =
  | "ambiguous"
  | "leading"
  | "duplicate"
  | "unsupported_type"
  | "too_long"
  | "double_barreled";

export type Diagnostic = {
  code: DiagnosticCode;
  question_index: number;
  message_key: string;
};

export type Diagnostics = {
  warnings: Diagnostic[];
  summary: { total: number; warnings: number; by_code: Record<string, number> };
};

const QUESTION_VERB =
  /[?؟]|\b(is|are|do|does|did|was|were|can|could|would|should|how|what|which|why|when|where|who)\b|آیا|چگونه|چطور|چه|چرا|کدام|کجا|است|هست|می‌|est-ce|quel|quelle|comment|pourquoi|combien/i;
const CONJUNCTION = /\s(?:and|و)\s/i;
const AUXILIARY = /\b(is|are|was|were|do|does|did|can|could|would|should|will|have|has|had)\b|آیا|است|هست|بود|شد/i;
const LEADING_PHRASES = [
  "don't you agree",
  "do you agree that",
  "wouldn't you",
  "isn't it",
  "surely",
  "obviously",
  "everyone knows",
  "of course",
  "آیا موافق نیستید",
  "مگر نه",
  "آیا قبول ندارید",
  "همه می‌دانند",
  "n'est-ce pas",
  "ne pensez-vous pas",
  "n'êtes-vous pas d'accord",
];
const GENERIC_PATTERN = /\betc\.?\b|and more|و غیره|و غیرش|و دیگر|و غیر/i;
const REPEATED_WORD = /(?:^|\s)([A-Za-z0-9_\u0600-\u06FF]+)\s+\1(?=\s|$)/i;

function isRecord(value: unknown): value is Record<string, unknown> {
  return !!value && typeof value === "object" && !Array.isArray(value);
}

export function normalizeText(value: string): string {
  return value
    .toLowerCase()
    .replace(/[^\w\s\u0600-\u06FF\u00C0-\u017F]/g, " ")
    .replace(/\s+/g, " ")
    .trim();
}

function normalizeQuestion(raw: unknown): ProposalQuestion {
  const item = isRecord(raw) ? raw : {};
  const text = typeof item.question_text === "string" ? item.question_text : "";
  const kind =
    typeof item.question_type === "string" && QUESTION_TYPES.includes(item.question_type)
      ? item.question_type
      : typeof item.question_type === "string" && item.question_type
        ? item.question_type
        : "text";
  return {
    question_text: text,
    question_type: kind,
    is_required: typeof item.is_required === "boolean" ? item.is_required : false,
    options: Array.isArray(item.options)
      ? item.options.filter((option): option is string => typeof option === "string")
      : [],
    validation_rules: isRecord(item.validation_rules) ? { ...item.validation_rules } : {},
  };
}

/** Accept an edited proposal array, ``{sections}`` or the full proposal object. */
export function normalizeProposal(input: unknown): Proposal | null {
  let raw = input;
  if (isRecord(raw) && "proposal" in raw) raw = raw.proposal;
  let title = "";
  let description = "";
  let sections: unknown;
  if (Array.isArray(raw)) {
    const looksLikeSections = raw.some((entry) => isRecord(entry) && Array.isArray(entry.questions));
    sections = looksLikeSections ? raw : [{ title: "", questions: raw }];
  } else if (isRecord(raw) && Array.isArray(raw.sections)) {
    title = typeof raw.title === "string" ? raw.title : "";
    description = typeof raw.description === "string" ? raw.description : "";
    sections = raw.sections;
  } else {
    return null;
  }
  const cleanSections: ProposalSection[] = (sections as unknown[])
    .filter(isRecord)
    .map((section) => ({
      title: typeof section.title === "string" ? section.title : "",
      questions: Array.isArray(section.questions)
        ? section.questions.map(normalizeQuestion)
        : [],
    }))
    .filter((section) => section.questions.length > 0);
  if (!cleanSections.length) return null;
  return { title, description, sections: cleanSections };
}

/** Move a question up (-1) or down (1) inside its section; returns a new proposal. */
export function reorderItem(
  proposal: Proposal,
  sectionIndex: number,
  questionIndex: number,
  offset: -1 | 1,
): Proposal {
  const section = proposal.sections[sectionIndex];
  if (!section) return proposal;
  const target = questionIndex + offset;
  if (target < 0 || target >= section.questions.length) return proposal;
  const questions = [...section.questions];
  [questions[questionIndex], questions[target]] = [questions[target], questions[questionIndex]];
  const sections = proposal.sections.map((entry, index) =>
    index === sectionIndex ? { ...entry, questions } : entry,
  );
  return { ...proposal, sections };
}

export function removeItem(
  proposal: Proposal,
  sectionIndex: number,
  questionIndex: number,
): Proposal {
  const sections = proposal.sections
    .map((section, index) =>
      index === sectionIndex
        ? { ...section, questions: section.questions.filter((_, qi) => qi !== questionIndex) }
        : section,
    )
    .filter((section) => section.questions.length > 0);
  return { ...proposal, sections };
}

/**
 * Client mirror of ``generation.diagnose_proposal``. These are review
 * suggestions only, never a claim about scientific validity.
 */
export function diagnoseProposal(proposal: Proposal, existing?: string[]): Diagnostics {
  const warnings: Diagnostic[] = [];
  const byCode: Record<string, number> = {};
  const items = proposal.sections.flatMap((section) => section.questions);
  const seen: Record<string, number> = {};
  for (const question of items) {
    const key = normalizeText(question.question_text || "");
    if (key) seen[key] = (seen[key] || 0) + 1;
  }
  const existingKeys = new Set(
    (existing || []).filter((value): value is string => typeof value === "string").map(normalizeText),
  );
  items.forEach((question, index) => {
    const title = (question.question_text || "").trim();
    const lower = title.toLowerCase();
    const warn = (code: DiagnosticCode) => {
      warnings.push({ code, question_index: index, message_key: `diagnostics.${code}` });
      byCode[code] = (byCode[code] || 0) + 1;
    };
    if (!QUESTION_TYPES.includes(question.question_type)) warn("unsupported_type");
    if (title.length > 500) warn("too_long");
    let ambiguous = !!title && title.length < 12;
    if (title && !QUESTION_VERB.test(lower)) ambiguous = true;
    if (GENERIC_PATTERN.test(lower) || REPEATED_WORD.test(title)) ambiguous = true;
    if (ambiguous) warn("ambiguous");
    if (title && LEADING_PHRASES.some((phrase) => lower.includes(phrase))) warn("leading");
    const normalized = normalizeText(title);
    if (normalized && ((seen[normalized] || 0) > 1 || existingKeys.has(normalized))) {
      warn("duplicate");
    }
    const marks = (title.match(/[?؟]/g) || []).length;
    if (marks > 1) {
      warn("double_barreled");
    } else {
      const parts = title.split(CONJUNCTION);
      if (parts.length >= 2 && parts.filter((part) => AUXILIARY.test(part)).length >= 2) {
        warn("double_barreled");
      }
    }
  });
  return {
    warnings,
    summary: { total: items.length, warnings: warnings.length, by_code: byCode },
  };
}
