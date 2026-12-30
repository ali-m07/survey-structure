import { apiClient, SURVEY_API } from "../services/api";
import type { Question, Survey } from "../types/survey";

export type BankCategory =
  | "feedback"
  | "satisfaction"
  | "events"
  | "research"
  | "custom";

export type BankLanguage = "fa" | "en" | "fr";

export type BankQuestion = {
  question_text: string;
  question_type: string;
  is_required?: boolean;
  options?: string[];
  validation_rules?: Record<string, unknown>;
  question_html?: string;
  translations?: Record<string, { question_text?: string; question_html?: string }>;
  option_translations?: Record<string, Record<string, string>>;
};

export type QuestionBankItem = {
  id: number;
  title: string;
  description: string;
  category: BankCategory;
  tags: string[];
  language: BankLanguage;
  questions: BankQuestion[];
  question_types: string[];
  version: number;
  favorite: boolean;
  archived: boolean;
  created_at: string;
  updated_at: string;
};

export type GallerySet = {
  id: string;
  key: string;
  title: string;
  description: string;
  category: BankCategory;
  language: BankLanguage;
  languages: BankLanguage[];
  questions: BankQuestion[];
  builtin: boolean;
  editable_starting_point: boolean;
  version: number;
};

export type BankListResponse = {
  count: number;
  results: QuestionBankItem[];
};

export const BANK_API = `${SURVEY_API}/question-bank/`;

export type BankQuery = {
  search?: string;
  category?: string;
  language?: string;
  type?: string;
  favorite?: boolean;
  archived?: boolean;
  page?: number;
};

export function bankQueryString(query: BankQuery): string {
  const params = new URLSearchParams();
  if (query.search?.trim()) params.set("search", query.search.trim());
  if (query.category) params.set("category", query.category);
  if (query.language) params.set("language", query.language);
  if (query.type) params.set("type", query.type);
  if (query.favorite) params.set("favorite", "1");
  if (query.archived) params.set("archived", "1");
  if (query.page && query.page > 1) params.set("page", String(query.page));
  const value = params.toString();
  return value ? `?${value}` : "";
}

export function listBank(query: BankQuery = {}) {
  return apiClient.get<BankListResponse>(`${BANK_API}${bankQueryString(query)}`);
}

export function getGallery() {
  return apiClient.get<GallerySet[]>(`${SURVEY_API}/templates/gallery/`);
}

export function createBankItem(payload: {
  title: string;
  description?: string;
  category: BankCategory;
  tags?: string[];
  language: BankLanguage;
  questions: BankQuestion[];
}) {
  return apiClient.post<QuestionBankItem>(BANK_API, payload);
}

export function updateBankItem(
  id: number,
  payload: Partial<{
    title: string;
    description: string;
    category: BankCategory;
    tags: string[];
    language: BankLanguage;
    questions: BankQuestion[];
  }>,
) {
  return apiClient.patch<QuestionBankItem>(`${BANK_API}${id}/`, payload);
}

export function archiveBankItem(id: number) {
  return apiClient.delete<void>(`${BANK_API}${id}/`);
}

export function toggleBankFavorite(id: number) {
  return apiClient.post<{ favorite: boolean }>(`${BANK_API}${id}/favorite/`, {});
}

export function insertBankItem(
  surveyId: number,
  payload: { item?: number; gallery?: string; questions?: BankQuestion[]; section?: number },
  revision?: number,
) {
  return apiClient.post<Survey & { remapped_references?: number }>(
    `${SURVEY_API}/surveys/${surveyId}/insert-bank/`,
    payload,
    typeof revision === "number" ? { "If-Match": `"${revision}"` } : undefined,
  );
}

/**
 * Save one question from the builder into the organization question bank.
 * Returns the created bank item. Throws on failure so callers can surface it.
 */
export async function saveQuestionToBank(
  question: Pick<
    Question,
    "question_text" | "question_type" | "is_required" | "options" | "validation_rules" | "question_html"
  >,
  language: BankLanguage = "fa",
  options: { title?: string; category?: BankCategory; tags?: string[] } = {},
) {
  const text = (question.question_text || "").trim();
  const title = (options.title || text).slice(0, 80).trim() || "Question";
  return createBankItem({
    title,
    description: "",
    category: options.category || "custom",
    tags: options.tags || [],
    language,
    questions: [
      {
        question_text: text,
        question_type: question.question_type,
        is_required: !!question.is_required,
        options: question.options || [],
        validation_rules: (question.validation_rules || {}) as Record<string, unknown>,
        question_html: question.question_html || "",
      },
    ],
  });
}

/** Convert a gallery set into a bank item payload for "Save to bank". */
export function galleryToBankPayload(set: GallerySet, language: BankLanguage) {
  return {
    title: set.title,
    description: set.description,
    category: set.category,
    tags: [set.category, "gallery"],
    language,
    questions: set.questions.map((question) => ({
      ...question,
      translations: question.translations,
    })),
  };
}
