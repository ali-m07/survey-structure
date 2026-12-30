const assert = require("node:assert/strict");
const fs = require("node:fs");
const ts = require("typescript");

const source = fs.readFileSync(require.resolve("../src/lib/richText.ts"), "utf8");
const { outputText } = ts.transpileModule(source, {
  compilerOptions: { module: ts.ModuleKind.CommonJS, target: ts.ScriptTarget.ES2020 },
});
const lib = {};
new Function("exports", outputText)(lib);

// Stripped constructs detection.
assert.deepEqual(lib.strippedConstructs("<script>alert(1)</script>"), ["script"]);
assert.ok(lib.strippedConstructs('<p onclick="x()">hi</p>').includes("handler"));
assert.ok(lib.strippedConstructs('<a href="javascript:alert(1)">x</a>').includes("javascriptUrl"));
assert.deepEqual(lib.strippedConstructs("<iframe src='https://x'></iframe>"), ["iframe"]);
assert.ok(lib.strippedConstructs("<object data='x'></object>").includes("object"));
assert.ok(lib.strippedConstructs("<embed src='x'>").includes("embed"));
assert.ok(lib.strippedConstructs("<img src='x.png'>").includes("img"));
assert.deepEqual(lib.strippedConstructs("plain text, no tags"), []);

// Allowed formatting must NOT be flagged.
const allowed = [
  "<p>Hello <strong>world</strong></p>",
  "<em>emphasis</em> and <u>underline</u> and <s>strike</s>",
  "<h2>Title</h2><h3>Sub</h3><h4>Small</h4>",
  "<ul><li>One</li><li>Two</li></ul><ol><li>First</li></ol>",
  '<table><thead><tr><th scope="col">A</th></tr></thead><tbody><tr><td colspan="2">B</td></tr></tbody></table>',
  '<p style="color:#c00;background-color:#eee;text-align:center">Styled</p>',
  '<p dir="rtl"><a href="https://example.com" rel="noopener noreferrer">Link</a></p>',
  "<blockquote>Quote</blockquote><pre><code>code()</code></pre><hr>",
  "<p>Sub<sub>2</sub> and super<sup>3</sup></p>",
];
for (const html of allowed) {
  assert.deepEqual(lib.strippedConstructs(html), [], html);
}

// Escaping.
assert.equal(lib.escapePlainText("a < b & c > d"), "a &lt; b &amp; c &gt; d");
assert.equal(lib.escapePlainText('say "hi"'), "say &quot;hi&quot;");
assert.equal(lib.escapePlainText("سؤال فارسی"), "سؤال فارسی");

// Normalization / diff.
assert.equal(lib.normalizeForSanitizerCompare("  <p>x</p>\r\n"), "<p>x</p>");
assert.equal(lib.sanitizerRemovedContent("<p>a</p>", "<p>a</p>"), false);
assert.equal(lib.sanitizerRemovedContent("<p>a</p><script>x</script>", "<p>a</p>"), true);

// Link validation.
assert.equal(lib.normalizeLinkUrl("https://example.com"), "https://example.com");
assert.equal(lib.normalizeLinkUrl("http://example.com/a"), "http://example.com/a");
assert.equal(lib.normalizeLinkUrl("javascript:alert(1)"), null);
assert.equal(lib.normalizeLinkUrl("www.example.com"), "https://www.example.com");

console.log("Passed richText helpers:", allowed.length, "allowed samples, stripped constructs and escaping");
