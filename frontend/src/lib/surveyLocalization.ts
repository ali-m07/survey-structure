import type {
  ContentTranslation,
  Question,
  Section,
  Survey,
  SurveyLocale,
} from "../types/survey";

function translatedFields<T extends { translations?: Partial<Record<SurveyLocale, ContentTranslation>> }>(
  source: T,
  locale: SurveyLocale,
): T {
  const translation = source.translations?.[locale];
  if (!translation) return source;

  const result = { ...source };
  for (const [field, value] of Object.entries(translation)) {
    if (["title", "description", "question_text", "question_html"].includes(field) && typeof value === "string" && value.trim()) {
      (result as Record<string, unknown>)[field] = value;
    }
  }
  return result;
}

export function surveyForLocale(survey: Survey, locale: SurveyLocale): Survey {
  const localized = translatedFields(survey, locale);
  return {
    ...localized,
    settings: { ...survey.settings, language: locale },
    sections: survey.sections.map((section) => {
      const localizedSection = translatedFields(section, locale) as Section;
      return {
        ...localizedSection,
        questions: section.questions.map((question) => {
          const translated = translatedFields(question, locale) as Question;
          const fields = question.translations?.[locale];
          if (fields?.question_text && !fields.question_html)
            return { ...translated, question_html: "" };
          return translated;
        }),
      };
    }),
  };
}

export function optionLabelForLocale(
  question: Question,
  optionIndex: number,
  locale: SurveyLocale,
): string {
  const option = question.options[optionIndex] ?? "";
  const optionId = question.option_ids?.[optionIndex];
  const translated = optionId
    ? question.option_translations?.[optionId]?.[locale]
    : undefined;
  return translated?.trim() || option;
}

export function surveyDisplay(source: Survey, requested?: SurveyLocale) {
  const base: SurveyLocale = source.settings?.language || "fa";
  const configured: SurveyLocale | undefined = source.settings?.secondary_language;
  const primary = requested || base;
  const secondary = configured && configured !== base
    ? (primary === configured ? base : configured)
    : undefined;
  return {
    primary,
    secondary,
    survey: surveyForLocale(source, primary),
    parallel: secondary ? surveyForLocale(source, secondary) : undefined,
  };
}

// Native option elements only accept text. Isolate each script, including punctuation.
export function pairedLabel(value: string, primary: SurveyLocale, alternate?: string, secondary?: SurveyLocale) {
  if (!secondary || !alternate || alternate === value) return value;
  const isolate = (text: string, locale: SurveyLocale) =>
    (locale === "fa" ? "\u2067" : "\u2066") + text + "\u2069";
  return isolate(value, primary) + " / " + isolate(alternate, secondary);
}
