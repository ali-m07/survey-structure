const assert = require("node:assert/strict");
const fs = require("node:fs");
const ts = require("typescript");

// Run the pure TypeScript helper bundled into the browser under Node.
const source = fs.readFileSync(require.resolve("../src/lib/responseExplorer.ts"), "utf8");
const { outputText } = ts.transpileModule(source, {
  compilerOptions: { module: ts.ModuleKind.CommonJS, target: ts.ScriptTarget.ES2020 },
});
const lib = {};
new Function("exports", outputText)(lib);

const {
  filtersToQuery,
  queryToFilters,
  normalizeFilterState,
  filtersToSavedPayload,
  formatAnswerDisplay,
  nextSort,
  shortQuestionLabel,
  EMPTY_FILTERS,
} = lib;

// 1. Round-trip: filters -> query -> filters.
const filters = {
  start: "2026-01-01",
  end: "2026-01-31",
  language: "fa",
  participant: "",
  predicates: [
    { questionId: 5, operator: "equals", value: "Apple|Banana" },
    { questionId: 6, operator: "gte", value: "4" },
    { questionId: 7, operator: "contains", value: "note" },
    { questionId: 8, operator: "answered", value: "" },
    { questionId: 9, operator: "empty", value: "" },
  ],
};
const query = filtersToQuery(filters);
assert.equal(
  query,
  "start=2026-01-01&end=2026-01-31&language=fa&q.5=Apple&q.5=Banana&q.6__gte=4&q.7__contains=note&q.8__answered=1&q.9__empty=1",
);
const parsed = queryToFilters(`?${query}&page=2&sort=q.5&order=desc&format=csv`);
assert.equal(parsed.start, "2026-01-01");
assert.equal(parsed.end, "2026-01-31");
assert.equal(parsed.language, "fa");
assert.equal(parsed.predicates.length, 5);
assert.deepEqual(parsed.predicates[0], { questionId: 5, operator: "equals", value: "Apple|Banana" });
assert.deepEqual(parsed.predicates[1], { questionId: 6, operator: "gte", value: "4" });
assert.deepEqual(parsed.predicates[3], { questionId: 8, operator: "answered", value: "1" });

// 2. Empty filters produce an empty query.
assert.equal(filtersToQuery(EMPTY_FILTERS), "");
assert.deepEqual(normalizeFilterState(EMPTY_FILTERS), {
  start: "",
  end: "",
  language: "",
  participant: "",
  predicates: [],
});

// 3. Saved-view normalized payload matches the backend contract and round-trips.
const payload = filtersToSavedPayload(filters);
assert.equal(payload.language, "fa");
assert.equal(payload.start, "2026-01-01");
assert.equal(payload.end, "2026-01-31");
assert.equal(payload.participant, null);
assert.deepEqual(payload.predicates[0], { question_id: 5, operator: "equals", value: ["Apple", "Banana"] });
assert.deepEqual(payload.predicates[1], { question_id: 6, operator: "gte", value: [4] });
assert.deepEqual(payload.predicates[2], { question_id: 7, operator: "contains", value: ["note"] });
assert.deepEqual(payload.predicates[3], { question_id: 8, operator: "answered", value: true });
const reloaded = normalizeFilterState(payload);
assert.equal(reloaded.language, "fa");
assert.deepEqual(reloaded.predicates[0], { questionId: 5, operator: "equals", value: "Apple|Banana" });
assert.deepEqual(reloaded.predicates[3], { questionId: 8, operator: "answered", value: "true" });

// 4. Unknown shapes and bad values are normalized away.
assert.deepEqual(normalizeFilterState({ language: "de", predicates: [{ questionId: "x", operator: "equals", value: "a" }] }), {
  start: "",
  end: "",
  language: "",
  participant: "",
  predicates: [],
});
assert.equal(filtersToQuery({ predicates: [{ questionId: 5, operator: "equals", value: "  " }] }), "");

// 5. formatAnswerDisplay: choice, multi, matrix, ranking, boolean, empty.
const choice = formatAnswerDisplay({
  question_id: 1,
  text: "Fruit",
  type: "single_choice",
  value: "Apple",
  display: "Apple",
  option_ids: ["id-apple"],
  is_empty: false,
});
assert.equal(choice.summary, "Apple");
assert.deepEqual(choice.codes, ["id-apple"]);
assert.equal(choice.empty, false);

const multi = formatAnswerDisplay({
  question_id: 2,
  text: "Tools",
  type: "multiple_choice",
  value: ["Excel", "Python"],
  display: "Excel, Python",
  option_ids: ["id-excel", "id-python"],
  is_empty: false,
});
assert.deepEqual(multi.lines, ["Excel", "Python"]);
assert.equal(multi.summary, "Excel, Python");

const matrix = formatAnswerDisplay({
  question_id: 3,
  text: "Aspects",
  type: "matrix",
  value: { Speed: "Good", Support: "Poor" },
  display: "Speed: Good; Support: Poor",
  option_ids: [],
  is_empty: false,
});
assert.deepEqual(matrix.lines, ["Speed: Good", "Support: Poor"]);
assert.equal(matrix.summary, "Speed: Good; Support: Poor");

const ranking = formatAnswerDisplay({
  question_id: 4,
  text: "Rank",
  type: "ranking",
  value: ["Email", "Chat", "Phone"],
  display: "Email > Chat > Phone",
  option_ids: ["id-email", "id-chat", "id-phone"],
  is_empty: false,
});
assert.deepEqual(ranking.lines, ["1. Email", "2. Chat", "3. Phone"]);
assert.equal(ranking.summary, "Email > Chat > Phone");
assert.deepEqual(ranking.codes, ["id-email", "id-chat", "id-phone"]);

const empty = formatAnswerDisplay({
  question_id: 5,
  text: "Comment",
  type: "text",
  value: null,
  display: "",
  option_ids: [],
  is_empty: true,
});
assert.equal(empty.empty, true);
assert.equal(empty.summary, "");

const boolean = formatAnswerDisplay({
  question_id: 6,
  text: "Agree?",
  type: "boolean",
  value: true,
  display: "true",
  option_ids: [],
  is_empty: false,
});
assert.equal(boolean.summary, "true");

// 6. Table helpers.
assert.equal(shortQuestionLabel("Short question"), "Short question");
assert.ok(shortQuestionLabel("x".repeat(80), 20).length <= 20);
assert.deepEqual(nextSort({ sort: "submitted_at", order: "desc" }, "q.5", "asc"), { sort: "q.5", order: "asc" });
assert.deepEqual(nextSort({ sort: "q.5", order: "asc" }, "q.5"), { sort: "q.5", order: "desc" });

console.log("Passed response explorer helper scenarios");
