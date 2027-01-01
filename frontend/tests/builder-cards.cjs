const { chromium } = require("playwright");
const assert = require("node:assert/strict");
const origin = process.env.DESK_URL || "http://127.0.0.1:3018";

(async () => {
  const browser = await chromium.launch({ executablePath: process.env.CHROMIUM_PATH || undefined });
  try {
    for (const width of [1280, 390]) {
      const page = await browser.newPage({ viewport: { width, height: 850 } });
      page.setDefaultTimeout(15000);
      await page.addInitScript(() => localStorage.setItem("token", "fixture"));
      const questions = [1, 2, 3].map(id => ({
        id, question_type: "text", question_text: "Question " + id, options: [],
        validation_rules: {}, is_required: false, order: id - 1, section: 4,
      }));
      const survey = {
        id: 8, can_edit: true, title: "Test", status: "draft", revision: 1, settings: {},
        sections: [{ id: 4, title: "Section", description: "", questions }],
      };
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
        else if (path.endsWith("/reorder/")) {
          const order = request.postDataJSON().questions["4"];
          survey.sections[0].questions = order.map(id => questions.find(q => q.id === id));
          survey.revision++;
          json = survey;
        }
        return route.fulfill({ headers, json });
      });
      await page.goto(origin + "/surveys/8/edit", { timeout: 120000 });
      const cards = page.locator('[class*="cardTarget"]');
      await cards.nth(2).waitFor();
      await cards.nth(1).locator("button").click();
      await page.locator("#question-2").waitFor();
      assert.equal(await page.locator("article[id^=question-]").count(), 1);
      const reordered = page.waitForResponse(response => response.url().endsWith("/reorder/"));
      if (width > 700) {
        const target = cards.nth(0);
        await page.waitForTimeout(650);
        await target.scrollIntoViewIfNeeded();
        const box = await target.boundingBox();
        await cards.nth(1).locator('[draggable="true"]').dragTo(target, {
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
      await page.goto(origin + "/analytics");
      const nav = page.locator('nav').filter({ has: page.locator('a[href="/ai-insights"]') });
      await nav.locator('a[href="/ai-insights"]').click();
      await page.waitForURL("**/ai-insights");
      await nav.locator('[aria-current="page"][href="/ai-insights"]').waitFor();
      assert.ok(await page.evaluate(() => document.documentElement.scrollWidth <= innerWidth + 1));
      await nav.locator('a[href="/analytics"]').click();
      await page.waitForURL("**/analytics");
      await nav.locator('[aria-current="page"][href="/analytics"]').waitFor();
      await page.close();
    }
    console.log("Desktop drag, mobile controls, reload and insights navigation passed");
  } finally { await browser.close(); }
})().catch(error => { console.error(error); process.exitCode = 1; });


