const assert = require("node:assert/strict");
const { chromium } = require("playwright");
const origin = process.env.DESK_URL || "http://127.0.0.1:3018";

async function verify(browser, width) {
  const page = await browser.newPage({ viewport: { width, height: 900 }, reducedMotion: "reduce" });
  page.setDefaultTimeout(15000);
  const errors = [];
  page.on("pageerror", error => errors.push(error.message));
  await page.addInitScript(() => localStorage.setItem("token", "layout-fixture"));
  const question = {
    id: 1, section: 4, question_type: "single_choice", question_text: "Original", order: 0,
    is_required: false, options: ["Alpha", "Beta", "Gamma"], option_ids: ["a", "b", "c"],
    option_translations: { b: { fr: "Deuxième" } }, validation_rules: { allow_other: true },
  };
  const survey = {
    id: 8, revision: 1, status: "draft", can_edit: true, settings: { language: "en" },
    title: "Test", sections: [{ id: 4, title: "A", description: "", questions: [question] }],
  };
  const headers = {
    "access-control-allow-origin": origin, "access-control-allow-credentials": "true",
    "access-control-allow-headers": "authorization,content-type,x-tenant-id,if-match",
  };
  await page.route("**/api/v1/survey/**", async route => {
    const req = route.request(), path = new URL(req.url()).pathname;
    if (req.method() === "OPTIONS") return route.fulfill({ headers, status: 204 });
    let json = [];
    if (path.endsWith("/auth/me/")) json = { user: { id: 1, username: "QA" }, tenants: [{ tenant_id: "Studio", role: "admin" }] };
    else if (path.endsWith("/surveys/8/")) json = survey;
    else if (path.endsWith("/questions/1/")) {
      Object.assign(question, req.postDataJSON());
      survey.revision++;
      json = { ...question, revision: survey.revision };
    }
    return route.fulfill({ headers, json });
  });
  const saved = () => page.waitForResponse(response => response.url().endsWith("/questions/1/") && response.request().method() === "PATCH");
  await page.goto(origin + "/surveys/8/edit", { timeout: 120000 });
  const editor = page.locator("#question-1");
  const preview = page.locator("[data-question-preview]");
  const rows = editor.locator('[class*="optionRow"]');
  await rows.nth(2).waitFor();
  const previewBox = await preview.boundingBox(), editorBox = await editor.boundingBox();
  if (width > 1000) assert.ok(previewBox.x + previewBox.width <= editorBox.x);
  else assert.ok(previewBox.y >= editorBox.y + editorBox.height);
  const wording = editor.locator("textarea").first();
  await wording.fill("Live question");
  await preview.getByText("Live question", { exact: true }).waitFor();
  assert.equal(question.question_text, "Original");
  const savedText = saved();
  await wording.blur();
  await savedText;
  const option = rows.nth(1).locator("input");
  await option.fill("New beta");
  await preview.getByText("New beta", { exact: true }).waitFor();
  assert.equal(question.options[1], "Beta");
  const savedOption = saved();
  await option.blur();
  await savedOption;
  const changed = saved();
  if (width > 1000) {
    await rows.nth(0).scrollIntoViewIfNeeded();
    const box = await rows.nth(0).boundingBox();
    await rows.nth(1).locator('[draggable="true"]').dragTo(rows.nth(0), { targetPosition: { x: box.width / 2, y: 5 } });
  } else {
    await rows.nth(1).getByRole("button", { name: /بالا بردن/ }).press("Enter");
  }
  await changed;
  assert.deepEqual(question.options, ["New beta", "Alpha", "Gamma"]);
  assert.deepEqual(question.option_ids, ["b", "a", "c"]);
  assert.equal(question.option_translations.b.fr, "Deuxième");
  for (const [label, columns] of [["یک ستون", 1], ["دو ستون", 2]]) {
    const response = saved();
    await editor.getByRole("button", { name: label, exact: true }).click();
    await response;
    const choices = preview.locator('[data-columns="' + columns + '"] label');
    const a = await choices.nth(0).boundingBox(), b = await choices.nth(1).boundingBox();
    assert.equal(a.y === b.y, columns === 2);
    assert.equal(question.validation_rules.allow_other, true);
    assert.equal(question.validation_rules.option_columns, columns);
  }
  await page.reload();
  await preview.locator('[data-columns="2"]').waitFor();
  assert.equal(await rows.first().locator("input").inputValue(), "New beta");
  await page.goto(origin + "/surveys/8/preview");
  await page.locator('section[lang="en"] [data-columns="2"]').waitFor();
  await page.goto(origin + "/survey/8");
  await page.locator('[data-columns="2"]').waitFor();
  assert.ok(await page.locator('[data-columns="2"]').getByText("New beta").isVisible());
  assert.ok(await page.evaluate(() => document.documentElement.scrollWidth <= innerWidth + 1));
  assert.deepEqual(errors, []);
  await page.close();
}

(async () => {
  const browser = await chromium.launch({ executablePath: process.env.CHROMIUM_PATH || undefined });
  try {
    for (const width of [1440, 390]) await verify(browser, width);
    console.log("Live preview, option reorder, translations, layout and reload passed");
  } finally { await browser.close(); }
})().catch(error => { console.error(error); process.exitCode = 1; });
