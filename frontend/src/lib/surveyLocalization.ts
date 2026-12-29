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
