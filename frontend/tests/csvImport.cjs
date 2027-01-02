const assert = require("node:assert/strict");
const fs = require("node:fs");
const ts = require("typescript");

function load(relative) {
  const source = fs.readFileSync(require.resolve(relative), "utf8");
  const { outputText } = ts.transpileModule(source, {
    compilerOptions: { module: ts.ModuleKind.CommonJS, target: ts.ScriptTarget.ES2020 },
  });
  return { outputText };
}

const surveyModule = load("../src/types/survey.ts");
const surveyExports = {};
new Function("exports", surveyModule.outputText)(surveyExports);

const csvModule = load("../src/lib/csvImport.ts");
const lib = {};
new Function("exports", "require", csvModule.outputText)(lib, (id) => {
  if (id.includes("types/survey")) return surveyExports;
  throw new Error("Unexpected import: " + id);
});

// Clipboard rows are all options, including the first one.
assert.deepEqual(lib.spreadsheetOptions("\ufeff  تهران \r\n\r\nتبریز\r\n"), ["تهران", "تبریز"]);
assert.deepEqual(lib.spreadsheetOptions('A, B\t1\r\n"South\nWest"\t2\n'), ["A, B · 1", "South West · 2"]);
assert.deepEqual(lib.spreadsheetOptions('A\rB\rC'), ["A", "B", "C"]);
assert.deepEqual(lib.spreadsheetOptions('\t\n  \n'), []);
assert.deepEqual(lib.spreadsheetOptions('"He said ""Hi"""\n2'), ['He said "Hi"', '2']);

// --- parseCsv ---------------------------------------------------------------
const basic = lib.parseCsv("question_text,type\nHello,text\n");
assert.deepEqual(basic.headers, ["question_text", "type"]);
assert.deepEqual(basic.rows, [["Hello", "text"]]);

// BOM + CRLF.
const bom = lib.parseCsv("\uFEFFquestion_text,question_type\r\nA,text\r\nB,single_choice\r\n");
assert.deepEqual(bom.headers, ["question_text", "question_type"]);
assert.equal(bom.rows.length, 2);
assert.deepEqual(bom.rows[0], ["A", "text"]);
assert.deepEqual(bom.rows[1], ["B", "single_choice"]);

// Escaped quotes and quoted multiline fields.
const multiline = lib.parseCsv(
  'question_text,question_html\n"What ""works""?",<p>line1</p>\n',
);
assert.equal(multiline.rows.length, 1);
assert.equal(multiline.rows[0][0], 'What "works"?');
assert.equal(multiline.rows[0][1], "<p>line1</p>");

const quotedMultiline = lib.parseCsv(
  'question_text,html\n"Line one\nline two",<p>x</p>\n',
);
assert.equal(quotedMultiline.rows.length, 1);
assert.equal(quotedMultiline.rows[0][0], "Line one\nline two");

// Persian and French text survive.
const intl = lib.parseCsv('question_text,translation_fr\nسؤال فارسی,Question française ?\n');
assert.equal(intl.rows[0][0], "سؤال فارسی");
assert.equal(intl.rows[0][1], "Question française ?");

// Empty input.
assert.deepEqual(lib.parseCsv(""), { headers: [], rows: [] });
assert.deepEqual(lib.parseCsv("   \n\n"), { headers: [], rows: [] });

// --- guessMapping -----------------------------------------------------------
const guessed = lib.guessMapping([
  "Question Text",
  "Type",
  "Choices",
  "Required",
  "Question HTML",
  "Page",
  "fa",
  "en",
  "fr",
]);
assert.equal(guessed.text, 0);
assert.equal(guessed.type, 1);
assert.equal(guessed.options, 2);
assert.equal(guessed.required, 3);
assert.equal(guessed.html, 4);
assert.equal(guessed.page, 5);
assert.equal(guessed.translation_fa, 6);
assert.equal(guessed.translation_en, 7);
assert.equal(guessed.translation_fr, 8);

const persianGuessed = lib.guessMapping(["متن سؤال", "نوع", "گزینه‌ها", "اجباری", "صفحه"]);
assert.equal(persianGuessed.text, 0);
assert.equal(persianGuessed.type, 1);
assert.equal(persianGuessed.options, 2);
assert.equal(persianGuessed.required, 3);
assert.equal(persianGuessed.page, 4);

// --- required values (incl. Persian digits) ---------------------------------
assert.equal(lib.parseRequired("true"), true);
assert.equal(lib.parseRequired("1"), true);
assert.equal(lib.parseRequired("yes"), true);
assert.equal(lib.parseRequired("بله"), true);
assert.equal(lib.parseRequired("oui"), true);
assert.equal(lib.parseRequired("false"), false);
assert.equal(lib.parseRequired("0"), false);
assert.equal(lib.parseRequired("خیر"), false);
assert.equal(lib.parseRequired("non"), false);
assert.equal(lib.parseRequired("۱"), true);
assert.equal(lib.parseRequired("۰"), false);

// --- splitOptions -----------------------------------------------------------
assert.deepEqual(lib.splitOptions("A|B|C"), ["A", "B", "C"]);
assert.deepEqual(lib.splitOptions("A;B;C"), ["A", "B", "C"]);
assert.deepEqual(lib.splitOptions("A|B;C"), ["A", "B;C"]);
assert.deepEqual(lib.splitOptions(" only "), ["only"]);
assert.deepEqual(lib.splitOptions("A||A|B"), ["A", "B"]);

// --- buildQuestionsFromCsv --------------------------------------------------
const t = (key, values) => `${key}${values ? ":" + JSON.stringify(values) : ""}`;
const rows = [
  ["What works well?", "single_choice", "Speed|Support|Design", "yes", "", "Feedback", "Qu'est-ce qui fonctionne bien ?"],
  ["نظرسنجی درباره تجربه", "text", "", "بله", "<h3>تجربه</h3>", "تجربه", "Décrivez votre expérience"],
  ["Rate our service", "rating", "", "oui", "<p>از ۱ تا ۵</p>", "Feedback", "Évaluez notre service"],
  ["Missing options row", "single_choice", "", "no", "", "Feedback", ""],
  ["Unknown type row", "bogus_type", "", "no", "", "Feedback", ""],
  ["What works well?", "text", "", "no", "", "Feedback", ""],
];
const mapping = { text: 0, type: 1, options: 2, required: 3, html: 4, page: 5, translation_fr: 6 };
const built = lib.buildQuestionsFromCsv(rows, mapping, [], t);
assert.equal(built.questions.length, 4, "4 valid rows");
assert.equal(built.errors.length, 2);
assert.equal(built.errors[0].row, 5, "row index is 1-based including header");
assert.ok(built.errors[0].message.startsWith("csvErrorMissingOptions"));
assert.equal(built.errors[1].row, 6);
assert.ok(built.errors[1].message.startsWith("csvErrorInvalidType"));
assert.equal(built.warnings.length, 1);
assert.equal(built.warnings[0].row, 7);
assert.ok(built.warnings[0].message.startsWith("csvWarnDuplicate"));

assert.equal(built.questions[0].question_type, "single_choice");
assert.deepEqual(built.questions[0].options, ["Speed", "Support", "Design"]);
assert.equal(built.questions[0].is_required, true);
assert.equal(built.questions[0].section, "Feedback");
assert.equal(built.questions[0].translations.fr, "Qu'est-ce qui fonctionne bien ?");
assert.equal(built.questions[1].question_text, "نظرسنجی درباره تجربه");
assert.equal(built.questions[1].is_required, true);
assert.equal(built.questions[1].question_html, "<h3>تجربه</h3>");
assert.equal(built.questions[1].section, "تجربه");
assert.equal(built.questions[2].question_type, "rating");
assert.deepEqual(built.questions[2].options, []);

// Existing section names are matched case-insensitively.
const mapped = lib.buildQuestionsFromCsv(
  [["Q1", "text", "", "", "", "feedback", ""]],
  { text: 0, type: 1, options: 2, required: 3, html: 4, page: 5 },
  ["Feedback", "Other"],
  t,
);
assert.equal(mapped.questions[0].section, "Feedback");

// --- 30-row mixed CSV -------------------------------------------------------
const header = "question_text,question_type,options,required,question_html,page";
const mixedRows = [header];
const pages = ["Page A", "Page B", "Page C"];
for (let i = 1; i <= 30; i += 1) {
  const page = pages[i % 3];
  if (i % 4 === 0) {
    mixedRows.push(`Choice ${i},single_choice,"One|Two|Three",yes,<p>Pick <strong>one</strong></p>,${page}`);
  } else if (i % 4 === 1) {
    mixedRows.push(`Open ${i},text,,no,,${page}`);
  } else if (i % 4 === 2) {
    mixedRows.push(`Rate ${i},rating,,yes,,${page}`);
  } else {
    mixedRows.push(`Multi ${i},multiple_choice,"A;B",no,,${page}`);
  }
}
const mixed = lib.parseCsv(mixedRows.join("\r\n"));
assert.equal(mixed.rows.length, 30);
const mixedMapping = lib.guessMapping(mixed.headers);
assert.equal(mixedMapping.text, 0);
assert.equal(mixedMapping.type, 1);
assert.equal(mixedMapping.options, 2);
assert.equal(mixedMapping.required, 3);
assert.equal(mixedMapping.html, 4);
assert.equal(mixedMapping.page, 5);
const mixedBuilt = lib.buildQuestionsFromCsv(mixed.rows, mixedMapping, [], t);
assert.equal(mixedBuilt.questions.length, 30);
assert.equal(mixedBuilt.errors.length, 0);
assert.equal(mixedBuilt.warnings.length, 0);
assert.equal(mixedBuilt.questions[0].question_type, "text");
assert.equal(mixedBuilt.questions[1].question_type, "rating");
assert.equal(mixedBuilt.questions[2].question_type, "multiple_choice");
assert.deepEqual(mixedBuilt.questions[2].options, ["A", "B"]);
assert.equal(mixedBuilt.questions[3].question_type, "single_choice");
assert.deepEqual(mixedBuilt.questions[3].options, ["One", "Two", "Three"]);
assert.equal(mixedBuilt.questions[3].question_html, "<p>Pick <strong>one</strong></p>");
assert.equal(mixedBuilt.questions[3].section, "Page B");
assert.deepEqual(lib.pagesFromRows(mixed.rows, mixedMapping), ["Page B", "Page C", "Page A"]);

// --- sampleCsv round-trips --------------------------------------------------
const sample = lib.sampleCsv();
assert.equal(sample.charCodeAt(0), 0xfeff);
const parsedSample = lib.parseCsv(sample);
assert.equal(parsedSample.headers.length, 7);
assert.equal(parsedSample.rows.length, 3);
assert.equal(parsedSample.rows[1][4], '<h3>تجربه خود را بنویسید</h3>\n<p style="color:#2f5d50">لطفاً <strong>مفصل</strong> توضیح دهید.</p>');
const sampleBuilt = lib.buildQuestionsFromCsv(parsedSample.rows, lib.guessMapping(parsedSample.headers), [], t);
assert.equal(sampleBuilt.errors.length, 0);
assert.equal(sampleBuilt.questions.length, 3);
assert.equal(sampleBuilt.questions[1].question_text, "نظرسنجی درباره تجربه");
assert.equal(sampleBuilt.questions[2].question_type, "rating");
assert.equal(sampleBuilt.questions[2].is_required, true);

console.log("Passed csvImport helpers: parsing, mapping, validation and 30-row mixed CSV");
