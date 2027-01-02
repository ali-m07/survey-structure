const assert = require("node:assert/strict");
const { chromium } = require("playwright");
const origin = process.env.DESK_URL || "http://127.0.0.1:3018";
const labels = require("../src/i18n/locales/fa/survey.json");

async function verify(browser, width) {
  const page = await browser.newPage({ viewport: { width, height: 900 }, reducedMotion: "reduce" });
  page.setDefaultTimeout(15000);
  const errors = [];
  page.on("pageerror", error => errors.push(error.message));
  await page.addInitScript(() => localStorage.setItem("token", "matrix-fixture"));
  const survey = {
    id: 8, revision: 1, status: "draft", can_edit: true, settings: { language: "fa", partial_responses: { enabled: false } },
    title: "Test", sections: [{ id: 4, title: "A", description: "", questions: [] }],
  };
  const headers = {
    "access-control-allow-origin": origin, "access-control-allow-credentials": "true",
    "access-control-allow-headers": "authorization,content-type,x-tenant-id,if-match",
  };
  let question, submission;
  await page.route("**/api/v1/survey/**", async route => {
    const req = route.request(), path = new URL(req.url()).pathname;
    if (req.method() === "OPTIONS") return route.fulfill({ headers, status: 204 });
    let json = [];
    if (path.endsWith("/auth/me/")) json = { user: { id: 1, username: "QA" }, tenants: [{ tenant_id: "Studio", role: "admin" }] };
    else if (path.endsWith("/surveys/8/")) json = survey;
    else if (path.endsWith("/questions/")) {
      question = { ...req.postDataJSON(), id: 1 };
      survey.sections[0].questions.push(question);
      json = question;
    } else if (path.endsWith("/questions/1/")) {
      Object.assign(question, req.postDataJSON());
      survey.revision++;
      json = { ...question, revision: survey.revision };
    } else if (path.endsWith("/submit/")) {
      submission = req.postDataJSON();
      json = { id: 1 };
    }
    return route.fulfill({ headers, json });
  });
  const saved = () => page.waitForResponse(response => response.url().endsWith("/questions/1/") && response.request().method() === "PATCH");
  await page.goto(origin + "/surveys/8/edit", { timeout: 120000 });
  await page.getByRole("group", { name: labels.addQuestion }).getByRole("button", { name: labels.type_matrix }).click();
  const editor = page.locator("#question-1");
  const rows = editor.locator('[data-axis="rows"]');
  const columns = editor.locator('[data-axis="columns"]');
  await rows.waitFor();
  assert.equal(question.question_type, "matrix");
  assert.equal(question.validation_rules.columns.length, 5);
  const preset = editor.locator('select:has(option[value="agreement5"])');
  const configured = saved();
  await preset.selectOption("agreement3");
  await configured;
  assert.equal(question.validation_rules.columns.length, 3);

  async function paste(axis, text) {
    await axis.locator("summary").click();
    await axis.locator("textarea").fill(text);
    const response = saved();
    await axis.getByRole("button", { name: "جایگزینی فهرست" }).click();
    await response;
    await axis.locator("summary").click();
  }
  const first = rows.locator("input").first();
  const imported = saved();
  await first.evaluate(input => {
    input.select();
    const clipboardData = new DataTransfer();
    clipboardData.setData("text/plain", "خدمات\r\nتحویل");
    input.dispatchEvent(new ClipboardEvent("paste", { bubbles: true, cancelable: true, clipboardData }));
  });
  await imported;
  assert.deepEqual(question.validation_rules.rows.slice(0, 2), ["خدمات", "تحویل"]);
  await paste(rows, "کیفیت\r\n\r\nسرعت\r\nپشتیبانی\r\n");
  await paste(columns, "ضعیف\r\nمتوسط\r\nعالی\r\n");
  assert.deepEqual(question.validation_rules.rows, ["کیفیت", "سرعت", "پشتیبانی"]);
  assert.deepEqual(question.validation_rules.columns, ["ضعیف", "متوسط", "عالی"]);
  for (const axis of [rows, columns]) {
    const items = axis.locator('[class*="optionRow"]');
    const changed = saved();
    if (width > 800) {
      await items.first().scrollIntoViewIfNeeded();
      const box = await items.first().boundingBox();
      await items.nth(1).locator('[draggable="true"]').dragTo(items.first(), {
        targetPosition: { x: box.width / 2, y: 5 },
      });
    } else {
      await items.nth(1).getByRole("button", { name: /بالا بردن/ }).press("Enter");
    }
    await changed;
  }
  assert.deepEqual(question.validation_rules.rows, ["سرعت", "کیفیت", "پشتیبانی"]);
  assert.deepEqual(question.validation_rules.columns, ["متوسط", "ضعیف", "عالی"]);
  const preview = page.locator("[data-question-preview] table");
  assert.equal(await preview.locator("tbody tr").count(), 3);
  assert.equal(await preview.locator('input[type="radio"]').count(), 9);
  await page.reload();
  await rows.locator("input").first().waitFor();
  assert.equal(await rows.locator("input").first().inputValue(), "سرعت");
  await page.goto(origin + "/survey/8");
  const table = page.locator("form table");
  await table.waitFor();
  assert.equal(await table.locator("thead").isVisible(), width > 800);
  await table.getByRole("radio", { name: "سرعت · متوسط" }).check();
  await table.getByRole("radio", { name: "سرعت · عالی" }).check();
  await table.getByRole("radio", { name: "کیفیت · ضعیف" }).check();
  await table.getByRole("radio", { name: "پشتیبانی · متوسط" }).check();
  assert.equal(await table.locator("input:checked").count(), 3);
  assert.ok(await page.evaluate(() => document.documentElement.scrollWidth <= innerWidth + 1));
  await page.locator('button[type="submit"]').click();
  await page.getByRole("heading", { name: labels.submitted }).waitFor();
  assert.deepEqual(submission.answers[0].answer_value, { "سرعت": "عالی", "کیفیت": "ضعیف", "پشتیبانی": "متوسط" });
  assert.deepEqual(errors, []);
  await page.close();
}

(async () => {
  const browser = await chromium.launch({ executablePath: process.env.CHROMIUM_PATH || undefined });
  try {
    for (const width of [1440, 390]) await verify(browser, width);
    console.log("Likert matrix creation, Excel paste, ordering, reload and answers passed");
  } finally { await browser.close(); }
})().catch(error => { console.error(error); process.exitCode = 1; });
