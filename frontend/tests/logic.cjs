const assert = require("node:assert/strict");
const fs = require("node:fs");
const ts = require("typescript");
const fixtures = require("../../services/3-survey_engine_service/app/surveys/logic_cases.json");

// Run the same pure TypeScript evaluator bundled into the browser under Node 20.
const source = fs.readFileSync(require.resolve("../src/lib/logic.ts"), "utf8");
const { outputText } = ts.transpileModule(source, {
  compilerOptions: { module: ts.ModuleKind.CommonJS, target: ts.ScriptTarget.ES2020 },
});
const evaluator = {};
new Function("exports", outputText)(evaluator);
assert(fixtures.length > 0);
for (const { sections, answers, expected } of fixtures) {
  const survey = { sections: sections.map(questions => ({ questions })) };
  const actual = evaluator.activeQuestions(survey, answers).map(q => q.id);
  assert.deepEqual(actual, expected, JSON.stringify({ sections, answers }));
}

const when = { question: 1, operator: "equals", value: false };
const survey = { sections: [{ questions: [
  { id: 1, validation_rules: {
    routes: [{ when, target: 3 }, { when, target: "end" }],
    jump_to: { false: 4 },
  } },
  { id: 2 },
  { id: 3, validation_rules: { routes: [{ when, target: "end" }] } },
  { id: 4 },
] }] };
const trace = evaluator.traceSurvey(survey, { 1: false });
assert.deepEqual(trace.map(step => step.reason), ["visible", "skipped", "visible", "ended"]);
assert.equal(trace[0].routeIndex, 0);
assert.equal(trace[0].target, 3);
assert.equal(trace[2].target, "end");
console.log("Passed", fixtures.length, "shared scenarios and browser route trace");

const localization = {};
new Function("exports", ts.transpileModule(
  fs.readFileSync(require.resolve("../src/lib/surveyLocalization.ts"), "utf8"),
  { compilerOptions: { module: ts.ModuleKind.CommonJS, target: ts.ScriptTarget.ES2020 } },
).outputText)(localization);
const original = {
  ...survey, settings: { language: "fa", secondary_language: "en" },
  sections: [{ questions: survey.sections[0].questions.map(q => ({
    ...q, question_text: "انتخاب", translations: { en: { question_text: "Choose" } },
    options: ["الف", "ب"], option_ids: ["a", "b"], option_translations: { b: { en: "B" } },
  })) }],
};
for (const language of ["fa", "en"]) {
  const view = localization.surveyDisplay(original, language);
  assert.deepEqual(evaluator.traceSurvey(view.survey, { 1: false }).map(s => s.reason), trace.map(s => s.reason));
  const question = view.survey.sections[0].questions[0];
  const alternate = view.parallel.sections[0].questions[0];
  assert.equal(question.id, alternate.id);
  assert.deepEqual(question.options, alternate.options);
  assert.equal(question.question_text, language === "fa" ? "انتخاب" : "Choose");
  assert.notEqual(question.question_text, alternate.question_text);
  assert.equal(localization.optionLabelForLocale(question, 1, language), language === "fa" ? "ب" : "B");
}
assert.equal(localization.pairedLabel("ب", "fa", "B", "en"), "\u2067ب\u2069 / \u2066B\u2069");
assert.equal(localization.surveyDisplay({ ...original, settings: {} }).parallel, undefined);
