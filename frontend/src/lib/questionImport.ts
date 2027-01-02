import { spreadsheetOptions } from "./csvImport";
import { QUESTION_CAPABILITIES, QUESTION_TYPES, Rules } from "../types/survey";

type Message = (key: string, values?: { number: number }) => string;

const aliases = new Map(Object.entries({
  radio: "single_choice", choice: "single_choice", single: "single_choice",
  singlechoice: "single_choice", dropdown: "single_choice", select: "single_choice",
  multiple: "multiple_choice", multiplechoice: "multiple_choice", checkbox: "multiple_choice",
  checkboxes: "multiple_choice", multiselect: "multiple_choice", likert: "scale",
  yes_no: "boolean", yesno: "boolean", textarea: "text",
}));

function record(value: unknown): value is Record<string, unknown> {
  return !!value && typeof value === "object" && !Array.isArray(value);
}

function decode(input: string, t: Message): unknown {
  try {
    return JSON.parse(input);
  } catch {
    throw Error(t("jsonSyntax"));
  }
}

function labels(raw: unknown, error: string): string[] {
  if (!Array.isArray(raw) || !raw.length) throw Error(error);
  const options = raw.map(item => {
    const value = record(item) ? item.label ?? item.text ?? item.value : item;
    if (typeof value !== "string" && typeof value !== "number") throw Error(error);
    const option = String(value).trim();
    if (!option) throw Error(error);
    return option;
  });
  if (new Set(options).size !== options.length) throw Error(error);
  return options;
}

export function parseOptions(input: string, t: Message) {
  const raw = /^[\[{]/.test(input.trim())
    ? decode(input, t)
    : spreadsheetOptions(input);
  return labels(record(raw) ? raw.options ?? raw.choices : raw, t("badLabels"));
}

export function parseQuestions(input: string, t: Message) {
  const text = input.trim();
  if (!text) return [];
  const raw = /^[\[{]/.test(text)
    ? decode(text, t)
    : text.split(/\r?\n/).map(line =>
        line.trim().replace(/^(?:[-*•]\s+|[0-9۰-۹٠-٩]+[.)،:]\s*)/, "")
      ).filter(Boolean);
  const rows = record(raw) ? raw.questions ?? [raw] : raw;
  if (!Array.isArray(rows)) throw Error(t("jsonArray"));
  if (rows.length < 1 || rows.length > 100) throw Error(t("limit"));

  return rows.map((row, i) => {
    const number = i + 1;
    const item = typeof row === "string" ? {text: row} : row;
    if (!record(item)) throw Error(t("invalidQuestion", {number}));
    const wording = item.question_text ?? item.question ?? item.text ?? item.title;
    if (typeof wording !== "string" || !wording.trim())
      throw Error(t("invalidQuestion", {number}));
    const choices = item.options ?? item.choices;
    const type = String(item.question_type ?? item.type ?? (choices ? "single_choice" : "text"))
      .trim().toLowerCase().replace(/[ -]+/g, "_");
    const question_type = aliases.get(type) ?? type;
    if (!QUESTION_TYPES.includes(question_type)) throw Error(t("invalidType", {number}));
    const rules = item.validation_rules ?? item.rules ?? {};
    const html = item.question_html ?? item.html ?? "";
    const required = item.is_required ?? item.required ?? false;
    if (!record(rules) || typeof html !== "string" || typeof required !== "boolean")
      throw Error(t("invalidSettings", {number}));
    const validation_rules: Rules = {...rules};
    if (type === "dropdown" || type === "select") validation_rules.presentation = "dropdown";
    const needsChoices = QUESTION_CAPABILITIES[question_type].options;
    const options = needsChoices || (Array.isArray(choices) && choices.length)
      ? labels(choices, t("invalidOptions", {number})) : [];
    if (!needsChoices && question_type !== "matrix" && options.length)
      throw Error(t("invalidOptions", {number}));
    return { question_text: wording.trim(), question_type, question_html: html,
      is_required: required, options, validation_rules };
  });
}
