import { useEffect, useState } from "react";
import { themeCssVars, type Theme } from "../lib/theme";
import { Question } from "../types/survey";
import QuestionContent from "./QuestionContent";
import { QuestionAnswerInput } from "./SurveyRunner";

export default function QuestionAnswerPreview({
  question,
  theme,
  language,
}: {
  question: Question;
  theme?: Theme;
  language?: "fa" | "en" | "fr";
}) {
  const [value, setValue] = useState<any>();
  useEffect(() => setValue(undefined), [question.id, question.question_type]);
  useEffect(() => {
    setValue((current: unknown) => {
      const keep = (entry: string) => entry === "__porsnama_none__"
        ? question.validation_rules?.allow_none
        : !entry.startsWith("__porsnama_other__:") || question.validation_rules?.allow_other;
      if (Array.isArray(current)) return current.filter(keep);
      if (typeof current === "string" && !keep(current)) return undefined;
      return current;
    });
  }, [question.validation_rules?.allow_other, question.validation_rules?.allow_none]);
  return (
    <div className="space-y-4" dir={language === "fa" ? "rtl" : language ? "ltr" : undefined}
      lang={language} style={theme ? themeCssVars(theme) : undefined} data-question-preview={question.question_type}>
      <div id={`label-preview-${question.id}`} className="font-semibold">
        <QuestionContent
          text={question.question_text}
          html={question.question_html}
        />
        {question.validation_rules?.secondary_text && (
          <div dir='auto' className='mt-2 whitespace-pre-wrap break-words font-medium text-[#663877]'>
            {question.validation_rules.secondary_text}
          </div>
        )}
        {question.is_required && <span className="text-red-700"> *</span>}
      </div>
      <QuestionAnswerInput
        q={question}
        primary={language}
        value={value}
        onChange={setValue}
        inputId={`preview-${question.id}`}
      />
    </div>
  );
}
