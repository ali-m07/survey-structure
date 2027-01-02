const { chromium } = require("playwright");
const assert = require("node:assert/strict");
const origin = process.env.DESK_URL || "http://127.0.0.1:3018";
const labels = require("../src/i18n/locales/fa/survey.json");
const translations = require("../src/i18n/locales/fa/translations.json");

(async () => {
  const browser = await chromium.launch({ executablePath: process.env.CHROMIUM_PATH || undefined });
  try {
    for (const width of [1280, 390]) {
      const context = await browser.newContext({ viewport: { width, height: 850 }, reducedMotion: "reduce" });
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
      Object.assign(survey.sections[0].questions[0], {
        question_type: "single_choice",
        options: ["Strongly Agree", "Agree", "Neutral", "Disagree", "Strongly Disagree", "Not Enough Information"],
      });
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
      const screens = editor.locator('details[class*="screenEditor"]');
      await screens.locator("summary").click();
      await screens.locator('input[type="checkbox"]').check();
      await screens.locator("input:not([type=checkbox])").fill("Welcome to the survey");
      await screens.locator("textarea").fill("Please answer the two questions.");
      await screens.getByRole("button", { name: "پایان", exact: true }).click();
      await screens.locator("input:not([type=checkbox])").fill("Thank you for taking part");
      await screens.locator("textarea").fill("Your feedback helps us.");
      const popup = context.waitForEvent("page");
      await editor.getByRole("button", { name: labels.preview, exact: true }).click();
      const page = await popup;
      await page.waitForURL("**/surveys/8/preview");
      await page.getByRole("heading", { name: "Welcome to the survey" }).waitFor();
      await page.getByRole("button", { name: labels.startSurvey }).click();
      await page.locator("progress").waitFor();
      await page.locator("select").selectOption("en");
      await page.locator("section[lang=en]").waitFor();
      await page.locator("select").selectOption("fa");
      assert.equal(await page.locator("progress").getAttribute("value"), "0");
      const choices = page.locator('label[class*="choice"]');
      assert.equal(await choices.count(), 6);
      const first = await choices.nth(0).boundingBox(), second = await choices.nth(1).boundingBox();
      assert.equal(first.y === second.y, width > 700);
      assert.ok(first.height >= 44);
      await choices.nth(1).click();
      assert.ok(await choices.nth(1).locator("input").isChecked());
      const selectedColor = await choices.nth(1).evaluate(node => getComputedStyle(node).backgroundColor);
      await choices.nth(1).locator("input").press("ArrowDown");
      assert.ok(await choices.nth(2).locator("input").isChecked());
      assert.ok(await page.evaluate(() => document.documentElement.scrollWidth <= innerWidth + 1));
      await page.locator('progress[value="1"]').waitFor();
      await page.getByRole("button", { name: labels.next, exact: true }).click();
      await page.getByText("Question 2", { exact: true }).waitFor();
      await page.locator("textarea").fill("Second");
      await page.locator('progress[value="2"]').waitFor();
      await page.getByRole("button", { name: labels.finishPreview, exact: true }).click();
      await page.getByRole("heading", { name: "Thank you for taking part" }).waitFor();
      await page.getByText("Your feedback helps us.").waitFor();
      await page.getByRole("button", { name: labels.restart }).click();
      await page.getByRole("heading", { name: "Welcome to the survey" }).waitFor();
      assert.deepEqual(writes, ["/api/v1/survey/surveys/8/", "/api/v1/survey/surveys/8/"]);
      assert.equal(survey.settings.theme.mode, "one_question");
      assert.equal(survey.settings.welcome, true);
      survey.settings.partial_responses = { enabled: false };
      const publicPage = await context.newPage();
      await publicPage.goto(origin + "/survey/8");
      await publicPage.getByRole("heading", { name: "Welcome to the survey" }).waitFor();
      await publicPage.getByRole("button", { name: labels.startSurvey }).click();
      const publicChoices = publicPage.locator('label[class*="choice"]');
      await publicChoices.nth(1).click();
      assert.equal(await publicChoices.count(), 6);
      assert.equal(await publicChoices.nth(1).evaluate(node => getComputedStyle(node).backgroundColor),
        selectedColor);
      await publicPage.getByRole("button", { name: labels.next, exact: true }).click();
      await publicPage.locator("textarea").fill("Feedback");
      await publicPage.getByRole("button", { name: labels.submit, exact: true }).click();
      await publicPage.getByRole("heading", { name: "Thank you for taking part" }).waitFor();
      assert.equal(writes.filter(path => path.endsWith("/submit/")).length, 1);
      await publicPage.close();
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
    console.log("Screen customization, choice layout, keyboard input, preview, progress and translations passed");
  } finally { await browser.close(); }
})().catch(error => { console.error(error); process.exitCode = 1; });
