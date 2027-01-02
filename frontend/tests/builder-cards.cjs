const { chromium } = require("playwright");
const assert = require("node:assert/strict");
const origin = process.env.DESK_URL || "http://127.0.0.1:3018";

(async () => {
  const browser = await chromium.launch({ executablePath: process.env.CHROMIUM_PATH || undefined });
  try {
    for (const width of [1280, 390]) {
      const page = await browser.newPage({ viewport: { width, height: 850 } });
      const errors = [];
      page.on("pageerror", error => errors.push(error.message));
      page.setDefaultTimeout(15000);
      await page.addInitScript(() => localStorage.setItem("token", "fixture"));
      const questions = [1, 2, 3].map(id => ({
        id, question_type: "text", question_text: "Question " + id, options: [],
        validation_rules: {}, is_required: false, order: id - 1, section: 4,
      }));
      const scale = require("../src/i18n/locales/fa/survey.json").studio;
      Object.assign(questions[0], {
        question_type: "scale",
        options: ["stronglyDisagree", "disagree", "neitherAgreeNorDisagree", "agree", "stronglyAgree"].map(key => scale[key]),
        option_ids: ["a", "b", "c", "d", "e"], option_translations: {},
      });
      Object.assign(questions[1], { question_type: "single_choice", options: ["Yes", "No", "Maybe"] });
      const survey = {
        id: 8, can_edit: true, title: "Test", status: "draft", revision: 1, settings: {},
        sections: [{ id: 4, title: "Section", description: "", questions }, { id: 5, title: "Other", description: "", questions: [] }],
      };
      let imported = false;
      let generated = false;
      await page.route("**/api/v1/survey/**", async route => {
        const request = route.request();
        const path = new URL(request.url()).pathname;
        const headers = {
          "access-control-allow-origin": origin, "access-control-allow-credentials": "true",
          "access-control-allow-headers": "authorization,content-type,x-tenant-id,if-match",
        };
        if (request.method() === "OPTIONS") return route.fulfill({ headers, status: 204 });
        let json = [];
        if (path.endsWith("/auth/me/")) {
          json = { user: { id: 1, username: "QA" }, tenants: [{ tenant_id: "Studio", role: "admin" }] };
        } else if (path.endsWith("/surveys/8/")) json = survey;
        else if (path.endsWith("/surveys/")) json = [survey];
        else if (path.endsWith("/config/")) json = { configured: false };
        else if (path.endsWith("/invitations/")) json = {
          admin: false, providers: { ad: {directory: false, mail: false}, entra: {directory: false, mail: false} }, delivery: {}, eligible: 0,
        };
        else if (path.endsWith("/delivery-events/")) json = { count: 0, counts: { bounced: 0, complained: 0, sent: 0, dropped: 0 }, results: [] };
        else if (path.endsWith("/tracking/")) json = {
          campaigns: [], states: {}, count: 0, total: imported ? 2 : 0, results: [],
          unlinked: imported && !generated ? 2 : 0,
          completion_rate: null, denominator: 0, excluded: 0,
        };
        else if (path.endsWith("/import/")) {
          assert.ok(request.postDataBuffer().includes("two@example.com"));
          imported = true;
          json = { created: 2, existing: 0, duplicates: 0, invalid: 0, invalid_rows: [] };
        } else if (path.endsWith("/generate-links/")) {
          assert.ok(imported);
          generated = true;
          json = { created: 2 };
        } else if (path.endsWith("/import/preview/")) {
          assert.ok(request.postDataBuffer().includes("one@example.com"));
          json = { total_rows: 2, new: 2, existing: 0, duplicates: 0, invalid: 0, invalid_rows: [], sample: [] };
        } else if (path.endsWith("/move-section/")) {
          survey.sections[1].questions = survey.sections[0].questions.filter(q => q.id === 2);
          survey.sections[0].questions = survey.sections[0].questions.filter(q => q.id !== 2);
          survey.revision++;
          json = { section: 5, revision: survey.revision };
        } else if (path.endsWith("/questions/2/")) {
          Object.assign(questions[1], request.postDataJSON());
          json = questions[1];
        } else if (path.endsWith("/questions/1/")) {
          Object.assign(questions[0], request.postDataJSON());
          json = questions[0];
        } else if (path.endsWith("/reorder/")) {
          const order = request.postDataJSON().questions;
          for (const section of survey.sections) {
            section.questions = order[section.id].map(id => questions.find(q => q.id === id));
          }
          survey.revision++;
          json = survey;
        }
        return route.fulfill({ headers, json });
      });
      await page.goto(origin + "/surveys/8/edit", { timeout: 120000 });
      const cards = page.locator('[class*="cardTarget"]');
      await cards.nth(2).waitFor();
      const preset = page.locator("#question-1 select").filter({ has: page.locator('option[value="agreement5"]') });
      await preset.selectOption("agreement3");
      await page.locator("#question-1 [class*=optionRow]").nth(2).waitFor();
      assert.equal(await page.locator("#question-1 [class*=optionRow]").count(), 3);
      await cards.nth(1).locator("button").click();
      await page.locator("#question-2").waitFor();
      assert.equal(await page.locator("article[id^=question-]").count(), 1);
      const logic = page.locator('#question-2 details').filter({has: page.locator('[class*="branchTable"]')});
      await logic.locator("summary").first().click();
      const branches = logic.locator('[class*="branchTable"]');
      await branches.locator("summary").click();
      const destinations = branches.locator("select");
      assert.equal(await destinations.count(), 3);
      await destinations.first().selectOption("3");
      const saved = page.waitForResponse(response => response.url().endsWith("/questions/2/"));
      await logic.getByRole("button", {name: require("../src/i18n/locales/fa/survey.json").saveLogic}).click();
      await saved;
      assert.equal(questions[1].validation_rules.jump_to.Yes, 3);
      await logic.locator("summary").first().click();
      const reordered = page.waitForResponse(response => response.url().endsWith("/reorder/"));
      if (width > 700) {
        const target = cards.nth(0);
        await page.waitForTimeout(650);
        await target.scrollIntoViewIfNeeded();
        const box = await target.boundingBox();
        await cards.nth(1).locator('[class*="cardGrip"][draggable="true"]').dragTo(target, {
          targetPosition: { x: box.width / 2, y: 8 },
        });
      } else {
        await page.locator("#question-2 button").first().click();
      }
      await reordered;
      await page.waitForFunction(() => document.querySelector('[class*="cardTarget"] article')?.id === "question-2");
      assert.deepEqual(survey.sections[0].questions.map(q => q.id), [2, 1, 3]);
      await page.reload();
      await cards.nth(0).locator("#question-2").waitFor();
      await page.locator("#question-2 select").filter({has: page.locator('option[value="5"]')}).selectOption("5");
      await page.locator("#question-2 select").filter({has: page.locator('option[value="5"]')}).waitFor();
      await page.waitForFunction(() => document.querySelector('#question-2 select option[value="5"]')?.selected);
      assert.deepEqual(survey.sections[1].questions.map(q => q.id), [2]);
      const undo = page.getByRole("button", {name: scale.undo, exact: true});
      if (width > 700) await undo.click();
      else {
        await page.locator("#question-2").click({position: {x: 5, y: 5}});
        await page.keyboard.press("Control+z");
      }
      await page.waitForFunction(() => document.querySelector('#question-2 select option[value="4"]')?.selected);
      assert.deepEqual(survey.sections[0].questions.map(q => q.id), [2, 1, 3]);
      assert.equal(survey.sections[1].questions.length, 0);
      await page.locator('a[href="/exams?survey=8"]').click();
      await page.locator('a[aria-current="page"][href="/exams?survey=8"]').waitFor();
      await page.locator('a[href="/surveys/8?view=invitations"]').click();
      await page.locator('a[aria-current="page"][href="/surveys/8?view=invitations"]').waitFor();
      await page.getByRole("button", {name: "چسباندن ایمیل‌ها"}).click();
      await page.locator('textarea[dir="ltr"]').fill("one@example.com\ntwo@example.com");
      const preview = page.waitForResponse(response => response.url().includes("/import/preview/"));
      await page.getByRole("button", {name: "بررسی ایمیل‌ها", exact: true}).click();
      await preview;
      await page.locator('strong[role="status"]').waitFor();
      await page.getByRole("button", {name: "افزودن مخاطبان", exact: true}).click();
      await page.getByRole("button", {name: /ساخت لینک‌ها/}).click();
      await page.getByRole("button", {name: /دانلود همهٔ لینک‌ها/}).waitFor();
      await page.waitForFunction(() => Array.from(document.querySelectorAll("button")).some(
        button => button.textContent.includes("دانلود همهٔ لینک‌ها") && !button.disabled
      ));
      assert.ok(generated);
      assert.ok(await page.evaluate(() => document.documentElement.scrollWidth <= innerWidth + 1));
      await page.goto(origin + "/analytics");
      const nav = page.locator('nav').filter({ has: page.locator('a[href="/ai-insights"]') });
      await nav.locator('a[href="/ai-insights"]').click();
      await page.waitForURL("**/ai-insights");
      await nav.locator('[aria-current="page"][href="/ai-insights"]').waitFor();
      assert.ok(await page.evaluate(() => document.documentElement.scrollWidth <= innerWidth + 1));
      await nav.locator('a[href="/analytics"]').click();
      await page.waitForURL("**/analytics");
      await nav.locator('[aria-current="page"][href="/analytics"]').waitFor();
      assert.deepEqual(errors, []);
      await page.close();
    }
    console.log("Scale, reorder, section transfer, undo, exam, personal links and insights navigation passed");
  } finally { await browser.close(); }
})().catch(error => { console.error(error); process.exitCode = 1; });
