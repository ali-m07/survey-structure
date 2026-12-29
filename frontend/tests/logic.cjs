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
