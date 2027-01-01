const { chromium } = require("playwright");
const assert = require("node:assert/strict");
const origin = process.env.DESK_URL || "http://127.0.0.1:3018";
const labels = require("../src/i18n/locales/fa/survey.json");
const translations = require("../src/i18n/locales/fa/translations.json");

(async () => {
  const browser = await chromium.launch({ executablePath: process.env.CHROMIUM_PATH || undefined });
  try {
    for (const width of [1280, 390]) {
      const context = await browser.newContext({ viewport: { width, height: 850 } });
      context.setDefaultTimeout(15000);
      await context.addInitScript(() => {
        if (location.protocol === "http:" || location.protocol === "https:") {
          localStorage.setItem("token", "preview-fixture");
        }
      });
      const errors = [];
      context.on("page", page => page.on("pageerror", error => errors.push(error.message)));
      const survey = {
        id: 8, title: "Test", can_edit: true, status: "draft", settings: { language: "fa" }, revision: 1,
        sections: [{ id: 4, title: "A", description: "", questions: [1, 2].map(id => ({
          id, section: 4, question_type: "text", question_text: "Question " + id,
          options: [], validation_rules: {}, is_required: false, order: id - 1,
        })) }],
      };
      const sheet = { title: "Test", version: "v1", rows: [
        { key: "survey.8.title", kind: "title", original: "Test", value: "Title" },
        { key: "question.1.question_text", kind: "question_text", original: "Question 1", value: "" },
      ] };
      const writes = [];
      await context.route("**/api/v1/survey/**", async route => {
        const req = route.request(), path = new URL(req.url()).pathname;
        const headers = {
          "access-control-allow-origin": origin, "access-control-allow-credentials": "true",
          "access-control-allow-headers": "authorization,content-type,x-tenant-id,if-match",
        };
        if (req.method() === "OPTIONS") return route.fulfill({ headers, status: 204 });
        let json = [];
        if (req.method() !== "GET") writes.push(path);
        if (path.endsWith("/auth/me/")) json = { user: { id: 1, username: "QA" }, tenants: [{ tenant_id: "Studio", role: "admin" }] };
        else if (path.endsWith("/surveys/8/")) {
          if (req.method() === "PATCH") Object.assign(survey, req.postDataJSON(), { revision: survey.revision + 1 });
          json = survey;
        } else if (path.endsWith("/sections/")) {
          json = { id: 5, ...req.postDataJSON(), questions: [] };
          survey.sections.push(json);
          survey.revision++;
        } else if (path.endsWith("/move-section/")) {
          const destination = req.postDataJSON().section;
          const question = survey.sections[0].questions.pop();
          question.section = destination;
          survey.sections[1].questions.push(question);
          survey.revision++;
          json = { section: destination };
        } else if (path.includes("/translations/")) {
          if (req.method() === "POST") {
            const { values } = req.postDataJSON();
            sheet.rows.forEach(row => row.value = values[row.key]);
          }
          json = sheet;
        }
        return route.fulfill({ headers, json });
      });
      const editor = await context.newPage();
      await editor.goto(origin + "/surveys/8/edit", { timeout: 120000 });
      const layout = editor.locator('[class*=pageControls] select').filter({ has: editor.locator('option[value="one_question"]') });
      const updated = editor.waitForResponse(response => response.request().method() === "PATCH");
      await layout.selectOption("one_question");
      await updated;
      await editor.waitForFunction(() => document.querySelector('[class*=pageControls] option[value="one_question"]')?.selected);
      const popup = context.waitForEvent("page");
      await editor.getByRole("button", { name: labels.preview, exact: true }).click();
      const page = await popup;
      await page.waitForURL("**/surveys/8/preview");
      await page.locator("progress").waitFor();
      await page.locator("select").selectOption("en");
      await page.locator("section[lang=en]").waitFor();
      await page.locator("select").selectOption("fa");
      assert.equal(await page.locator("progress").getAttribute("value"), "0");
      assert.equal(await page.locator("textarea").count(), 1);
      await page.locator("textarea").fill("First");
      await page.locator('progress[value="1"]').waitFor();
      await page.getByRole("button", { name: labels.next, exact: true }).click();
      await page.getByText("Question 2", { exact: true }).waitFor();
      await page.locator("textarea").fill("Second");
      await page.locator('progress[value="2"]').waitFor();
      await page.getByRole("button", { name: labels.submit, exact: true }).click();
      await page.getByText(labels.previewDone).waitFor();
      assert.deepEqual(writes, ["/api/v1/survey/surveys/8/"]);
      await editor.getByRole("button", {name: /افزودن صفحه/}).click();
      await editor.getByLabel("صفحهٔ فعلی").waitFor();
      await editor.waitForFunction(() => document.querySelector('[aria-label="صفحهٔ فعلی"]')?.value === "5");
      await editor.getByLabel("صفحهٔ فعلی").selectOption("4");
      await editor.locator('[class*="cardTarget"]').nth(1).locator("button").click();
      await editor.locator("#question-2 select").filter({has: editor.locator('option[value="5"]')}).selectOption("5");
      await editor.waitForFunction(() => document.querySelector('[aria-label="صفحهٔ فعلی"]')?.value === "5");
      assert.deepEqual(survey.sections.map(section => section.questions.map(q => q.id)), [[1], [2]]);
      await editor.goto(origin + "/surveys/8/translations");
      await editor.getByLabel(/فقط سؤال‌ها/).check();
      await editor.getByLabel(/فقط موارد بدون ترجمه/).check();
      await editor.locator("textarea").fill("Translated");
      await editor.getByRole("button", { name: translations.save }).click();
      await editor.getByText(translations.saved, { exact: true }).waitFor();
      assert.equal(sheet.rows[1].value, "Translated");
      assert.equal(sheet.rows[0].value, "Title");
      assert.deepEqual(errors, []);
      await context.close();
    }
    console.log("Preview tab, one-question mode, progress, no submission and translations passed");
  } finally { await browser.close(); }
})().catch(error => { console.error(error); process.exitCode = 1; });
