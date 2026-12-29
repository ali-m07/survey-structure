import { useState } from "react";
import { useTranslation } from "react-i18next";
import { traceSurvey } from "../lib/logic";
import type { Survey, Question, Condition } from "../types/survey";
import { QuestionAnswerInput } from "./SurveyRunner";

function sources(rule?: Condition): number[] {
  if (!rule) return [];
  if ("question" in rule) return [rule.question];
  return ("all" in rule ? rule.all : rule.any).flatMap(sources);
}

export default function FlowInspector({survey, select}: {
  survey: Survey;
  select: (q: Question) => void;
}) {
  const {t} = useTranslation("survey");
  const [open, setOpen] = useState(false);
  const [answers, setAnswers] = useState<Record<string, unknown>>({});
  const steps = open ? traceSurvey(survey, answers) : [];
  const index = new Map(steps.map(({question}, i) => [question.id, i]));
  return <details className="bg-white rounded-xl border p-4 mt-3 min-w-0"
    onToggle={event => setOpen(event.currentTarget.open)}>
    <summary className="font-bold cursor-pointer">{t("flow.title")}</summary>
    {open && <>
      <p className="my-3">{t("flow.help")}</p>
      <button type="button" className="border rounded-lg px-4 py-2" onClick={()=>setAnswers({})}>{t("flow.reset")}</button>
      <div className="max-h-[64vh] overflow-auto mt-3">
        {steps.map(({question:q,reason,target,routeIndex}, i) => {
          const r = q.validation_rules;
          const routes = r.routes || [];
          const page = survey.sections.find(s => s.id === q.section);
          const invalid = [...sources(r.display_if), ...sources(r.page_if)].some(id => (index.get(id) ?? Infinity) >= i)
            || routes.some(route => sources(route.when).some(id => (index.get(id) ?? Infinity) > i))
            || [...Object.values(r.jump_to || {}), ...routes.map(route => route.target)].some(id => id !== "end" && (index.get(id) ?? -1) <= i);
          return <div key={q.id} className="border-t py-3 space-y-2 break-words">
            {page?.questions[0]?.id === q.id && <h3 className="font-bold">{page.title}</h3>}
            <button type="button" id={"label-flow-"+q.id} className="underline text-start" onClick={()=>select(q)}>
              {i+1}. {q.question_text}
            </button>
            <p className="text-sm text-purple-900">{t("flow."+reason)}
              {routeIndex != null && " · "+t("flow.rule",{number:routeIndex+1})}
              {target != null && " → "+(target==="end"?t("flow.end"):(index.get(target) ?? -1)+1 || "?")}
            </p>
            {invalid && <button type="button" className="text-red-800 underline" onClick={()=>select(q)}>{t("flow.invalid")}</button>}
            {reason === "visible" && <QuestionAnswerInput q={q} inputId={"flow-"+q.id} value={answers[q.id]}
              onChange={v=>setAnswers(previous=>({...previous,[q.id]:v}))} />}
          </div>;
        })}
      </div>
    </>}
  </details>;
}
