const assert = require("node:assert/strict");
const fs = require("node:fs");
const ts = require("typescript");
const source = fs.readFileSync(require.resolve("../src/lib/displayOrder.ts"), "utf8");
const mod = {};
new Function("exports", ts.transpileModule(source, {
  compilerOptions: { module: ts.ModuleKind.CommonJS, target: ts.ScriptTarget.ES2020 },
}).outputText)(mod);
const seed = "aaaaaaaa-aaaa-4aaa-aaaa-aaaaaaaaaaaa";
const ids = [1,2,3,4,5];
const sections = [{id:12, questions:ids.map(id => ({id,order:id,question_text:"Q"}))}];
assert.deepEqual(mod.displaySections(sections, seed)[0].questions.map(q => q.id), [2,3,4,1,5]);
assert.deepEqual(mod.shuffled(ids, seed + ":32"), [3,4,1,2,5]);
sections[0].questions[2].validation_rules = {routes:[{target:"end"}]};
assert.equal(mod.displaySections(sections, seed), sections);
assert.deepEqual(ids,[1,2,3,4,5]);
