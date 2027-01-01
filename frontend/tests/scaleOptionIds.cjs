const assert = require("node:assert/strict");
const fs = require("node:fs");
const ts = require("typescript");

const lib = {};
const result = ts.transpileModule(fs.readFileSync("src/lib/scaleOptionIds.ts", "utf8"), {
  compilerOptions: { module: ts.ModuleKind.CommonJS, target: ts.ScriptTarget.ES2020 },
});
new Function("exports", result.outputText)(lib);
const oldKeys = ["stronglyDisagree", "disagree", "neitherAgreeNorDisagree", "agree", "stronglyAgree"];
const ids = ["a", "b", "c", "d", "e"];
const short = ["disagree", "neutral", "agree"];
const generated = () => { throw Error("expected to reuse a stable ID"); };
const reduced = lib.scaleOptionIds(oldKeys, ids, oldKeys, short, short, generated);
assert.deepEqual(reduced, ["b", "c", "d"]);
let next = 0;
const fresh = () => "new" + ++next;
assert.deepEqual(lib.scaleOptionIds(short, reduced, short, oldKeys, oldKeys, fresh),
  ["new1", "b", "c", "d", "new2"]);
assert.deepEqual(lib.scaleOptionIds(["Neutral"], ["a"], ["neutral"], ["Neutral"], ["satisfactionNeutral"], fresh), ["new3"]);
assert.deepEqual(lib.scaleOptionIds(["agree"], ["x"], undefined, short, short, fresh), ["new4", "new5", "x"]);
for (const lang of ["fa", "en", "fr"]) {
  assert.ok(require("../src/i18n/locales/" + lang + "/builderExtras.json").customScale);
}
console.log("Scale presets: stable IDs, custom reuse and localized controls passed");
