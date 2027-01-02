/**
 * Pure CSV import helpers for the bulk question wizard. DOM-free so
 * tests/csvImport.cjs can run them under Node.
 */
import { QUESTION_CAPABILITIES, QUESTION_TYPES, type Rules } from "../types/survey";

export type CsvTable = { headers: string[]; rows: string[][] };

/** RFC-4180 parse: quoted fields, escaped quotes, CRLF/LF, BOM, multiline. */
function readRows(input: string, separator: "," | "\t"): string[][] {
  let text = input;
  if (text.charCodeAt(0) === 0xfeff) text = text.slice(1);
  const rows: string[][] = [];
  let row: string[] = [];
  let field = "";
  let inQuotes = false;
  let i = 0;
  const pushField = () => {
    row.push(field);
    field = "";
  };
  const pushRow = () => {
    pushField();
    rows.push(row);
    row = [];
  };
  while (i < text.length) {
    const ch = text[i];
    if (inQuotes) {
      if (ch === '"') {
        if (text[i + 1] === '"') {
          field += '"';
          i += 2;
          continue;
        }
        inQuotes = false;
        i += 1;
        continue;
      }
      field += ch;
      i += 1;
      continue;
    }
    if (ch === '"' && field === "") {
      inQuotes = true;
      i += 1;
      continue;
    }
    if (ch === separator) {
      pushField();
      i += 1;
      continue;
    }
    if (ch === "\r") {
      if (text[i + 1] === "\n") i += 1;
      pushRow();
      i += 1;
      continue;
    }
    if (ch === "\n") {
      pushRow();
      i += 1;
      continue;
    }
    field += ch;
    i += 1;
  }
  if (field !== "" || row.length > 0) {
    pushField();
    rows.push(row);
  }
  // Drop fully empty trailing rows.
  while (rows.length && rows[rows.length - 1].every((cell) => cell.trim() === "")) {
    rows.pop();
  }
  return rows;
}

/** Spreadsheet clipboards use tabs. Keep the first row as data, not a header. */
export function spreadsheetOptions(input: string): string[] {
  return readRows(input, "\t")
    .map(row => row.map(cell => cell.trim().replace(/[\r\n]+/g, " ")).filter(Boolean).join(" · "))
    .filter(Boolean);
}

export function parseCsv(input: string): CsvTable {
  const rows = readRows(input, ",");
  if (!rows.length) return { headers: [], rows: [] };
  const headers = rows[0].map((cell) => cell.trim());
  const body = rows.slice(1).map((cells) => {
    const padded = cells.slice(0, headers.length);
    while (padded.length < headers.length) padded.push("");
    return padded;
  });
  return { headers, rows: body };
}

export type CsvMapping = Partial<{
  text: number;
  type: number;
  options: number;
  required: number;
  html: number;
  page: number;
  translation_fa: number;
  translation_en: number;
  translation_fr: number;
}>;

const ALIASES: Record<keyof CsvMapping, string[]> = {
  text: ["question", "question_text", "text", "wording", "label", "سؤال", "متن", "متن سؤال"],
  type: ["type", "question_type", "kind", "نوع", "نوع سؤال"],
  options: ["options", "choices", "option", "choice", "گزینه‌ها", "گزینه ها", "گزینه", "réponses", "choix"],
  required: ["required", "is_required", "mandatory", "اجباری", "الزامی", "obligatoire"],
  html: ["html", "question_html", "rich_html"],
  page: ["page", "section", "section_title", "صفحه", "بخش"],
  translation_fa: ["fa", "persian", "translation_fa", "question_fa", "فارسی", "ترجمه فارسی"],
  translation_en: ["en", "english", "translation_en", "question_en", "انگلیسی"],
  translation_fr: ["fr", "french", "translation_fr", "question_fr", "français", "francais", "فرانسه"],
};

const normalizeHeader = (value: string) =>
  value
    .replace(/^\uFEFF/, "")
    .trim()
    .toLowerCase()
    .replace(/[\s-]+/g, "_")
    .replace(/[()]/g, "");

const TRANSLATION_KEYS = new Set<keyof CsvMapping>([
  "translation_fa",
  "translation_en",
  "translation_fr",
]);

/** Guess column indices from header names; unmatched fields are undefined. */
export function guessMapping(headers: string[]): CsvMapping {
  const normalized = headers.map(normalizeHeader);
  const mapping: CsvMapping = {};
  for (const key of Object.keys(ALIASES) as (keyof CsvMapping)[]) {
    const aliases = ALIASES[key].map(normalizeHeader);
    let index = normalized.findIndex((header) => aliases.includes(header));
    if (index === -1 && !TRANSLATION_KEYS.has(key)) {
      index = normalized.findIndex((header) =>
        header.length >= 3 &&
        aliases.some(
          (alias) => alias.length >= 3 && (header.startsWith(alias) || alias.startsWith(header)),
        ),
      );
    }
    if (index !== -1) mapping[key] = index;
  }
  return mapping;
}

/** Type aliases shared with the paste/JSON importer. */
const TYPE_ALIASES: Record<string, string> = {
  radio: "single_choice",
  choice: "single_choice",
  single: "single_choice",
  singlechoice: "single_choice",
  dropdown: "single_choice",
  select: "single_choice",
  multiple: "multiple_choice",
  multiplechoice: "multiple_choice",
  checkbox: "multiple_choice",
  checkboxes: "multiple_choice",
  multiselect: "multiple_choice",
  likert: "scale",
  yes_no: "boolean",
  yesno: "boolean",
  textarea: "text",
};

export function normalizeType(raw: string): string {
  const value = raw.trim().toLowerCase().replace(/[ -]+/g, "_");
  if (!value) return "text";
  return TYPE_ALIASES[value] ?? value;
}

/** Convert Persian/Arabic-Indic digits to ASCII so ۱/۰ behave like 1/0. */
function asciiDigits(value: string): string {
  return value.replace(/[۰-۹٠-٩]/g, (digit) => {
    const code = digit.charCodeAt(0);
    const base = code >= 0x06f0 ? 0x06f0 : 0x0660;
    return String(code - base);
  });
}

const TRUE_VALUES = new Set(["true", "1", "yes", "y", "بله", "بلی", "آری", "oui", "o"]);
const FALSE_VALUES = new Set(["false", "0", "no", "n", "خیر", "نه", "non"]);

export function parseRequired(raw: string): boolean {
  const value = asciiDigits(raw.trim().toLowerCase());
  if (!value) return false;
  if (TRUE_VALUES.has(value)) return true;
  if (FALSE_VALUES.has(value)) return false;
  return false;
}

export function isValidRequired(raw: string): boolean {
  const value = asciiDigits(raw.trim().toLowerCase());
  return !value || TRUE_VALUES.has(value) || FALSE_VALUES.has(value);
}

/** Split an options cell by `|`, falling back to `;` when no pipe exists. */
export function splitOptions(cell: string): string[] {
  const text = cell.trim();
  if (!text) return [];
  const separator = text.includes("|") ? "|" : text.includes(";") ? ";" : null;
  const parts = separator ? text.split(separator) : [text];
  const seen = new Set<string>();
  const options: string[] = [];
  for (const part of parts) {
    const value = part.trim();
    if (!value || seen.has(value)) continue;
    seen.add(value);
    options.push(value);
  }
  return options;
}

export type BulkQuestion = {
  question_text: string;
  question_type: string;
  question_html: string;
  is_required: boolean;
  options: string[];
  validation_rules: Rules;
  /** Section title derived from the page column; empty means the current section. */
  section: string;
  /** Localized question_text translations keyed by locale. */
  translations: Partial<Record<"fa" | "en" | "fr", string>>;
};

export type CsvRowError = { row: number; message: string };
export type CsvRowWarning = { row: number; message: string };

type Translator = (key: string, values?: Record<string, unknown>) => string;

export type CsvBuildResult = {
  questions: BulkQuestion[];
  errors: CsvRowError[];
  warnings: CsvRowWarning[];
};

/**
 * Convert CSV rows into bulk-questions payloads. Rows are validated and the
 * resulting questions are returned in CSV order. `sectionNames` lists existing
 * section titles; page values matching them (case-insensitive) reuse that
 * section, other values become a new section title.
 */
export function buildQuestionsFromCsv(
  rows: string[][],
  mapping: CsvMapping,
  sectionNames: string[],
  t: Translator,
): CsvBuildResult {
  const questions: BulkQuestion[] = [];
  const errors: CsvRowError[] = [];
  const warnings: CsvRowWarning[] = [];
  const seen = new Map<string, number>();
  const existing = new Map(
    sectionNames.map((name) => [name.trim().toLocaleLowerCase(), name.trim()]),
  );
  const cell = (row: string[], key: keyof CsvMapping) => {
    const index = mapping[key];
    return typeof index === "number" ? (row[index] ?? "") : "";
  };
  rows.forEach((row, i) => {
    const rowNumber = i + 2; // 1-based, header is row 1
    const text = cell(row, "text").trim();
    if (!text) {
      if (row.some((value) => value.trim() !== "")) {
        errors.push({ row: rowNumber, message: t("csvErrorMissingText") });
      }
      return;
    }
    const rawType = cell(row, "type").trim();
    const question_type = normalizeType(rawType);
    if (!QUESTION_TYPES.includes(question_type)) {
      errors.push({ row: rowNumber, message: t("csvErrorInvalidType", { type: rawType }) });
      return;
    }
    const rawRequired = cell(row, "required");
    if (!isValidRequired(rawRequired)) {
      errors.push({ row: rowNumber, message: t("csvErrorInvalidRequired") });
      return;
    }
    const is_required = parseRequired(rawRequired);
    const rawOptions = cell(row, "options");
    const needsOptions = QUESTION_CAPABILITIES[question_type]?.options === true;
    let options = needsOptions ? splitOptions(rawOptions) : [];
    if (needsOptions && !options.length) {
      errors.push({ row: rowNumber, message: t("csvErrorMissingOptions") });
      return;
    }
    if (!needsOptions && rawOptions.trim() && question_type !== "matrix") {
      warnings.push({ row: rowNumber, message: t("csvWarnIgnoredOptions") });
      options = [];
    }
    const html = cell(row, "html").trim();
    const key = text.toLocaleLowerCase();
    if (seen.has(key)) {
      warnings.push({ row: rowNumber, message: t("csvWarnDuplicate", { row: seen.get(key) }) });
    } else {
      seen.set(key, rowNumber);
    }
    const rawPage = cell(row, "page").trim();
    if (rawPage.length > 255) {
      errors.push({ row: rowNumber, message: t("csvErrorPageTooLong") });
      return;
    }
    const section = rawPage ? existing.get(rawPage.toLocaleLowerCase()) ?? rawPage : "";
    const translations: BulkQuestion["translations"] = {};
    for (const locale of ["fa", "en", "fr"] as const) {
      const value = cell(row, `translation_${locale}`).trim();
      if (value) translations[locale] = value;
    }
    const rules: Rules = {};
    questions.push({
      question_text: text,
      question_type,
      question_html: html,
      is_required,
      options,
      validation_rules: rules,
      section,
      translations,
    });
  });
  return { questions, errors, warnings };
}

/** Page/section values found in the CSV, preserving first-seen order. */
export function pagesFromRows(rows: string[][], mapping: CsvMapping): string[] {
  const index = mapping.page;
  if (typeof index !== "number") return [];
  const pages: string[] = [];
  for (const row of rows) {
    const value = (row[index] ?? "").trim();
    if (value && !pages.includes(value)) pages.push(value);
  }
  return pages;
}

function csvCell(value: string): string {
  if (/[",\r\n]/.test(value)) return '"' + value.replace(/"/g, '""') + '"';
  return value;
}

/** UTF-8 BOM sample CSV with quoted multiline HTML and Persian/French text. */
export function sampleCsv(): string {
  const rows = [
    ["question_text", "question_type", "options", "required", "question_html", "page", "translation_fr"],
    [
      "What works well?",
      "single_choice",
      "Speed|Support|Design",
      "yes",
      "",
      "Feedback",
      "Qu'est-ce qui fonctionne bien ?",
    ],
    [
      "نظرسنجی درباره تجربه",
      "text",
      "",
      "بله",
      '<h3>تجربه خود را بنویسید</h3>\n<p style="color:#2f5d50">لطفاً <strong>مفصل</strong> توضیح دهید.</p>',
      "تجربه",
      "Décrivez votre expérience",
    ],
    [
      "Rate our service",
      "rating",
      "",
      "oui",
      "<p>از ۱ تا ۵</p>",
      "Feedback",
      "Évaluez notre service",
    ],
  ];
  return "\uFEFF" + rows.map((row) => row.map(csvCell).join(",")).join("\r\n") + "\r\n";
}
