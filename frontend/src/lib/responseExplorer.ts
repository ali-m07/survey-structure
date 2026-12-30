/**
 * Pure helpers for the response explorer (issue #16).
 *
 * The backend filter contract is a flat query-parameter map:
 *   start, end, language, participant,
 *   q.<question_id> (=, repeatable for OR), q.<id>__contains|gte|lte|answered|empty.
 * These helpers translate between that query string and a structured filter
 * state used by the filter builder and saved views, without React or DOM.
 */

export type FilterOperator = "equals" | "contains" | "gte" | "lte" | "answered" | "empty";

export interface QuestionPredicate {
  questionId: number;
  operator: FilterOperator;
  /** Raw text as typed by the user; ignored for answered/empty. */
  value: string;
}

export interface ExplorerFilters {
  start: string;
  end: string;
  language: "" | "fa" | "en" | "fr";
  participant: string;
  predicates: QuestionPredicate[];
}

export const EXPLORER_OPERATORS: FilterOperator[] = [
  "equals",
  "contains",
  "gte",
  "lte",
  "answered",
  "empty",
];

export const EXPLORER_LANGUAGES: Array<"" | "fa" | "en" | "fr"> = ["", "fa", "en", "fr"];

/** Normalized filter shape stored by the backend SavedReportView. */
export interface NormalizedFilters {
  start: string | null;
  end: string | null;
  language: string | null;
  participant: number | null;
  predicates: { question_id: number; operator: string; value: unknown }[];
}

export const EMPTY_FILTERS: ExplorerFilters = {
  start: "",
  end: "",
  language: "",
  participant: "",
  predicates: [],
};

function asString(value: unknown): string {
  if (value === null || value === undefined) return "";
  if (Array.isArray(value)) return asString(value[value.length - 1]);
  return String(value);
}

/**
 * Coerce any incoming shape (URL query, saved-view dict, partial edits) into a
 * complete, predictable filter state. Unknown keys are dropped.
 */
export function normalizeFilterState(input: unknown): ExplorerFilters {
  const source = (input && typeof input === "object" ? input : {}) as Record<string, unknown>;
  const start = asString(source.start);
  const end = asString(source.end);
  const language = asString(source.language);
  const participant = asString(source.participant);
  const predicates: QuestionPredicate[] = [];

  if (Array.isArray(source.predicates)) {
    for (const item of source.predicates) {
      if (!item || typeof item !== "object") continue;
      const row = item as Record<string, unknown>;
      const questionId = Number(row.question_id ?? row.questionId);
      const operator = asString(row.operator) as FilterOperator;
      if (!Number.isFinite(questionId) || !EXPLORER_OPERATORS.includes(operator)) continue;
      const rawValue = row.value;
      const value = Array.isArray(rawValue)
        ? rawValue.map((entry) => asString(entry)).join("|")
        : asString(rawValue);
      predicates.push({ questionId, operator, value });
    }
  } else if (source.predicates && typeof source.predicates === "object") {
    // Tolerate `{ "q.5": "4" }` maps too.
    for (const [key, rawValue] of Object.entries(source.predicates as Record<string, unknown>)) {
      const parsed = parsePredicateKey(key);
      if (!parsed) continue;
      predicates.push({
        questionId: parsed.questionId,
        operator: parsed.operator,
        value: asString(rawValue),
      });
    }
  }

  // Also accept flat `q.<id>` keys directly (e.g. from a saved query snapshot).
  for (const [key, rawValue] of Object.entries(source)) {
    if (!key.startsWith("q.")) continue;
    const parsed = parsePredicateKey(key);
    if (!parsed) continue;
    const values = Array.isArray(rawValue) ? rawValue : [rawValue];
    for (const value of values) {
      if (value === null || value === undefined || value === "") continue;
      predicates.push({
        questionId: parsed.questionId,
        operator: parsed.operator,
        value: asString(value),
      });
    }
  }

  return {
    start,
    end,
    language: (["fa", "en", "fr"].includes(language) ? language : "") as ExplorerFilters["language"],
    participant,
    predicates,
  };
}

function parsePredicateKey(key: string): { questionId: number; operator: FilterOperator } | null {
  if (!key.startsWith("q.")) return null;
  let body = key.slice(2);
  let operator: FilterOperator = "equals";
  for (const candidate of EXPLORER_OPERATORS) {
    const suffix = `__${candidate}`;
    if (body.endsWith(suffix)) {
      body = body.slice(0, -suffix.length);
      operator = candidate;
      break;
    }
  }
  const questionId = Number(body);
  if (!Number.isInteger(questionId) || questionId <= 0) return null;
  return { questionId, operator };
}

/**
 * Serialize filter state into the backend query string (without leading `?`).
 * Empty fields are omitted; repeated `q.<id>` params express OR within a question.
 */
export function filtersToQuery(input: unknown): string {
  const filters = normalizeFilterState(input);
  const params = new URLSearchParams();
  if (filters.start) params.set("start", filters.start);
  if (filters.end) params.set("end", filters.end);
  if (filters.language) params.set("language", filters.language);
  if (filters.participant.trim()) params.set("participant", filters.participant.trim());
  for (const predicate of filters.predicates) {
    if (!Number.isInteger(predicate.questionId) || predicate.questionId <= 0) continue;
    const suffix = predicate.operator === "equals" ? "" : `__${predicate.operator}`;
    const key = `q.${predicate.questionId}${suffix}`;
    if (predicate.operator === "answered" || predicate.operator === "empty") {
      params.append(key, "1");
      continue;
    }
    const value = predicate.value.trim();
    if (!value) continue;
    // `equals` may carry an OR list separated by "|" (matches repeatable params).
    const parts = predicate.operator === "equals" ? value.split("|") : [value];
    for (const part of parts) {
      const trimmed = part.trim();
      if (trimmed) params.append(key, trimmed);
    }
  }
  return params.toString();
}

/**
 * Parse a query string or URLSearchParams back into filter state.
 * Unknown params (page, sort, order, per_page, format) are ignored.
 */
export function queryToFilters(query: string | URLSearchParams | Record<string, unknown>): ExplorerFilters {
  const params =
    query instanceof URLSearchParams
      ? query
      : typeof query === "string"
        ? new URLSearchParams(query.replace(/^\?/, ""))
        : new URLSearchParams(
            Object.entries(query).flatMap(([key, value]) =>
              Array.isArray(value) ? value.map((entry) => [key, String(entry)]) : [[key, String(value ?? "")]],
            ) as [string, string][],
          );
  const predicates: QuestionPredicate[] = [];
  const seen = new Set<string>();
  params.forEach((value, key) => {
    if (!key.startsWith("q.")) return;
    const parsed = parsePredicateKey(key);
    if (!parsed) return;
    if (parsed.operator === "answered" || parsed.operator === "empty") {
      // Keep only one row per question/operator pair.
      const marker = `${parsed.questionId}:${parsed.operator}`;
      if (seen.has(marker)) return;
      seen.add(marker);
      predicates.push({ questionId: parsed.questionId, operator: parsed.operator, value: "1" });
      return;
    }
    // Collapse repeated `q.<id>` values into a single OR predicate.
    const existing = predicates.find(
      (item) => item.questionId === parsed.questionId && item.operator === parsed.operator,
    );
    if (existing) {
      const parts = existing.value.split("|").filter(Boolean);
      if (!parts.includes(value)) existing.value = [...parts, value].join("|");
    } else {
      predicates.push({ questionId: parsed.questionId, operator: parsed.operator, value });
    }
  });
  return normalizeFilterState({
    start: params.get("start") || "",
    end: params.get("end") || "",
    language: params.get("language") || "",
    participant: params.get("participant") || "",
    predicates,
  });
}

/** Convert UI filter state into the backend SavedReportView `filters` payload. */
export function filtersToSavedPayload(input: unknown): NormalizedFilters {
  const filters = normalizeFilterState(input);
  const predicates: NormalizedFilters["predicates"] = [];
  for (const predicate of filters.predicates) {
    if (predicate.operator === "answered" || predicate.operator === "empty") {
      predicates.push({ question_id: predicate.questionId, operator: predicate.operator, value: true });
      continue;
    }
    const value = predicate.value.trim();
    if (!value) continue;
    if (predicate.operator === "equals") {
      const parts = value.split("|").map((part) => part.trim()).filter(Boolean);
      if (parts.length) predicates.push({ question_id: predicate.questionId, operator: "equals", value: parts });
    } else if (predicate.operator === "gte" || predicate.operator === "lte") {
      const number = Number(value);
      if (Number.isFinite(number)) {
        predicates.push({ question_id: predicate.questionId, operator: predicate.operator, value: [number] });
      }
    } else {
      predicates.push({ question_id: predicate.questionId, operator: predicate.operator, value: [value] });
    }
  }
  return {
    start: filters.start || null,
    end: filters.end || null,
    language: filters.language || null,
    participant: filters.participant.trim() ? Number(filters.participant.trim()) : null,
    predicates,
  };
}

export interface ExplorerAnswer {
  question_id: number;
  text: string;
  type: string;
  value: unknown;
  display: string;
  option_ids: string[];
  is_empty: boolean;
}

export interface AnswerDisplay {
  /** Readable lines, one per option/row/ranked item. */
  lines: string[];
  /** Stable option ids (or ranked ids) shown as small codes. */
  codes: string[];
  /** Compact single-line summary for table cells. */
  summary: string;
  empty: boolean;
}

function toStringList(value: unknown): string[] {
  if (Array.isArray(value)) return value.map((item) => String(item));
  if (value === null || value === undefined || value === "") return [];
  return [String(value)];
}

/**
 * Turn a stored answer payload into readable lines plus stable option codes.
 * Matrix answers become "row: column" lines; rankings keep their order with
 * numbered lines and codes; choices show their labels and option ids.
 */
export function formatAnswerDisplay(answer: ExplorerAnswer | null | undefined): AnswerDisplay {
  if (!answer || answer.is_empty) {
    return { lines: [], codes: [], summary: "", empty: true };
  }
  const codes = Array.isArray(answer.option_ids) ? answer.option_ids.map(String) : [];
  const value = answer.value;
  if (answer.type === "matrix" && value && typeof value === "object" && !Array.isArray(value)) {
    const lines = Object.entries(value as Record<string, unknown>).map(
      ([row, column]) => `${row}: ${String(column)}`,
    );
    return { lines, codes, summary: lines.join("; "), empty: lines.length === 0 };
  }
  if (answer.type === "ranking") {
    const raw = Array.isArray(value) ? value : [];
    const labels = answer.display
      ? answer.display.split(" > ").map((part) => part.trim()).filter(Boolean)
      : toStringList(raw);
    const lines = labels.map((label, index) => `${index + 1}. ${label}`);
    return { lines, codes, summary: labels.join(" > "), empty: labels.length === 0 };
  }
  if (answer.type === "multiple_choice" || Array.isArray(value)) {
    const lines = answer.display
      ? answer.display.split(", ").map((part) => part.trim()).filter(Boolean)
      : toStringList(value);
    return { lines, codes, summary: lines.join(", "), empty: lines.length === 0 };
  }
  if (answer.type === "boolean") {
    const label = value === true ? "true" : value === false ? "false" : answer.display;
    return { lines: [label], codes, summary: label, empty: false };
  }
  const summary = answer.display || (value === null || value === undefined ? "" : String(value));
  return { lines: summary ? [summary] : [], codes, summary, empty: summary === "" };
}

/** Short label for a question column header in the responses table. */
export function shortQuestionLabel(text: string, max = 36): string {
  const clean = (text || "").trim();
  if (clean.length <= max) return clean;
  return clean.slice(0, max - 1).trimEnd() + "…";
}

/** Next sort state when a column header is clicked (toggle asc/desc, new column defaults asc). */
export function nextSort(
  current: { sort: string; order: "asc" | "desc" },
  column: string,
  defaultOrder: "asc" | "desc" = "asc",
): { sort: string; order: "asc" | "desc" } {
  if (current.sort === column) {
    return { sort: column, order: current.order === "asc" ? "desc" : "asc" };
  }
  return { sort: column, order: defaultOrder };
}
