const assert = require("node:assert/strict");
const fs = require("node:fs");
const ts = require("typescript");

function load(relative) {
  const source = fs.readFileSync(require.resolve(relative), "utf8");
  const { outputText } = ts.transpileModule(source, {
    compilerOptions: { module: ts.ModuleKind.CommonJS, target: ts.ScriptTarget.ES2020 },
  });
  return outputText;
}

const surveyExports = {};
new Function("exports", load("../src/types/survey.ts"))(surveyExports);

const lib = {};
new Function("exports", "require", load("../src/lib/proposalDiagnostics.ts"))(lib, (id) => {
  if (id.includes("types/survey")) return surveyExports;
  throw new Error("Unexpected import: " + id);
});

const question = (text, type = "text") => ({
  question_text: text,
  question_type: type,
  is_required: false,
  options: [],
  validation_rules: {},
});
const proposal = (...questions) => ({
  title: "Proposal",
  description: "",
  sections: [{ title: "Questions", questions }],
});
const codes = (value, existing) =>
  new Set(lib.diagnoseProposal(value, existing).warnings.map((warning) => warning.code));

// Each diagnostic code has a deterministic fixture.
assert.ok(codes(proposal(question("Feedback?"))).has("ambiguous"));
assert.ok(codes(proposal(question("Don't you agree the tool is useful?"))).has("leading"));
assert.ok(
  codes(proposal(question("How useful was the tool?"), question("How useful was the tool?"))).has("duplicate"),
);
assert.ok(codes(proposal(question("How useful was the tool?", "voice"))).has("unsupported_type"));
assert.ok(codes(proposal(question("How " + "very ".repeat(200) + "useful?"))).has("too_long"));
assert.ok(codes(proposal(question("Was the tool useful and was training clear?"))).has("double_barreled"));
assert.ok(codes(proposal(question("Is the tool useful? Is training clear?"))).has("double_barreled"));

// Existing survey questions are flagged as duplicates.
const clean = proposal(question("How satisfied are you with the onboarding?"));
assert.equal(codes(clean).size, 0);
assert.ok(codes(clean, ["How satisfied are you with the onboarding?"]).has("duplicate"));

// Warning shape and summary.
const result = lib.diagnoseProposal(
  proposal(question("Okay?"), question("Don't you agree this works well for everyone?")),
);
assert.equal(result.summary.total, 2);
assert.equal(result.summary.warnings, result.warnings.length);
assert.equal(result.warnings[0].question_index, 0);
assert.equal(result.warnings[0].message_key, "diagnostics." + result.warnings[0].code);
assert.ok(result.summary.by_code.leading >= 1);

// normalizeProposal accepts the full object, a sections object, and arrays.
assert.deepEqual(lib.normalizeProposal(clean), clean);
assert.equal(lib.normalizeProposal({ sections: clean.sections }).sections.length, 1);
assert.equal(lib.normalizeProposal([question("How clear was the session?")]).sections[0].questions.length, 1);
assert.equal(lib.normalizeProposal({ proposal: clean }).title, "Proposal");
assert.equal(lib.normalizeProposal(null), null);
assert.equal(lib.normalizeProposal({ nope: true }), null);

// reorderItem swaps neighbours and is a no-op at the edges.
const ordered = proposal(question("First?"), question("Second?"), question("Third?"));
const moved = lib.reorderItem(ordered, 0, 0, 1);
assert.deepEqual(
  moved.sections[0].questions.map((q) => q.question_text),
  ["Second?", "First?", "Third?"],
);
assert.equal(lib.reorderItem(ordered, 0, 0, -1), ordered);
assert.equal(lib.reorderItem(ordered, 0, 2, 1), ordered);
assert.deepEqual(
  ordered.sections[0].questions.map((q) => q.question_text),
  ["First?", "Second?", "Third?"],
);
assert.deepEqual(
  lib.removeItem(ordered, 0, 1).sections[0].questions.map((q) => q.question_text),
  ["First?", "Third?"],
);

console.log("Passed proposal diagnostics fixtures");
