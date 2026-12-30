const assert = require("node:assert/strict");
const { randomUUID } = require("node:crypto");
const fs = require("node:fs");
const path = require("node:path");
const { chromium } = require("playwright");
const labels = require("../src/i18n/locales/en/survey.json");

const output = path.resolve(__dirname, "../../logs/browser");
const { E2E_USERNAME, E2E_PASSWORD, E2E_BASE_URL, E2E_CHANNEL } = process.env;
const types = [
  "nps", "text", "email", "number", "single_choice", "multiple_choice",
  "boolean", "rating", "scale", "matrix", "ranking", "date",
];
let step = "start";

async function exercise(page, id, readSurvey) {
  const editor = "/en/surveys/" + id + "/edit";
  await page.goto(editor);
  const button = name => page.getByRole("button", { name, exact: true });
  const summary = name => page.locator("summary").filter({ hasText: name });
  const select = name => page.locator("article label").filter({ hasText: name }).locator("select");
  const add = async type => {
    step = "create " + type;
    const more = page.locator("aside > details").first();
    if (!await more.evaluate(node => node.open)) await more.locator("summary").first().click();
    const tool = page.locator("aside").getByRole("button", {
      name: labels["type_" + type], exact: true,
    });
    const [response] = await Promise.all([
      page.waitForResponse(r => r.url().endsWith("/questions/") && r.request().method() === "POST"),
      tool.click(),
    ]);
    assert.equal(response.status(), 201, step);
    const preview = page.locator("[data-question-preview=" + type + "]");
    await preview.locator("input, textarea, select, button").first().waitFor({state:"attached"});
    return preview;
  };
  const nps = await add("nps");
  assert.equal(await nps.getByRole("radio").count(), 11);
  const score = nps.getByRole("radio", {name:"3", exact:true});
  await score.press("Space");
  assert(await score.isChecked(), "NPS keyboard selection");
  const first = (await readSurvey()).sections[0].questions[0];
  await add("text");
  step = "save condition";
  await summary(labels.logic).click();
  await select(/^Show conditionally based/).selectOption(String(first.id));
  await select(/^Condition/).selectOption("less_than");
  await select(/^Value/).selectOption("7");
  await button("Save settings and logic").click();
  await button("Save all changes").click();
  await page.waitForFunction(() => !document.querySelector("fieldset[disabled]"));
  const second = async () => (await readSurvey()).sections[0].questions[1];
  assert.deepEqual((await second()).validation_rules.display_if, {
    question: first.id, operator: "less_than", value: 7,
  });

  step = "save rich text";
  await summary("Formatted question (HTML)").press("Enter");
  await page.getByRole("tab", { name: "HTML", exact: true }).click();
  await page.getByLabel("HTML source", {exact:true}).fill(
    '<h3>What should <strong>improve?</strong></h3><script>window.__unsafe=1</script>'
  );
  await page.getByRole("button", { name: "Apply", exact: true }).click();
  await page.waitForFunction(() => !document.querySelector("fieldset[disabled]"));
  await button("Save all changes").click();
  await page.waitForFunction(() => !document.querySelector("fieldset[disabled]"));
  await page.locator("[data-question-preview=text] h3 strong").waitFor();
  assert.doesNotMatch((await second()).question_html, /<script/i);
  assert(!await page.evaluate(() => window.__unsafe));
  step = "respondent branching";
  await button("Preview").click();
  const heading = page.locator("h3").filter({hasText:"What should improve?"});
  const choose = value => page.locator("label").filter({hasText:value}).click();
  await choose(/^\s*3\s*$/);
  await heading.waitFor();
  await choose(/^\s*9\s*$/);
  await heading.waitFor({state:"hidden"});
  await button("Edit").click();
  for (const type of types.slice(2)) await add(type);
  assert.deepEqual((await readSurvey()).sections[0].questions.map(q => q.question_type), types);

  step = "bulk import";
  await summary(labels.creationTools).click();
  await summary("Import a question list").press("Enter");
  const lines = Array.from({length:30}, (_, i) => "Import " + (i + 1) + "?");
  await page.getByLabel("Question list", {exact:true}).fill(
    lines.map((line,i) => (i + 1) + ". " + line).join("\n")
  );
  await page.getByRole("heading", {name:"Review 30 questions"}).waitFor();
  const [bulk] = await Promise.all([
    page.waitForResponse(r => r.url().includes("/bulk-questions/") && r.request().method() === "POST"),
    button("Add 30 questions").click(),
  ]);
  assert.equal(bulk.status(), 201);
  const saved = (await readSurvey()).sections[0].questions;
  assert.equal(saved[0].id, first.id);
  assert.deepEqual(saved.slice(types.length).map(q => q.question_text), lines);
  step = "JSON question and choice import";
  const json = page.getByLabel("Question list", {exact:true});
  await page.waitForFunction(field => field.value === "", await json.elementHandle());
  await json.fill('{"questions":[{"question":"Choose","type":"radio","options":["A","B"]}]}');
  const [imported] = await Promise.all([
    page.waitForResponse(r => r.url().includes("/bulk-questions/") && r.request().method() === "POST"),
    button("Add 1 questions").click(),
  ]);
  assert.equal(imported.status(), 201);
  const choice = (await readSurvey()).sections[0].questions.at(-1);
  assert.equal(choice.question_type, "single_choice");
  assert.deepEqual(choice.options, ["A","B"]);
  await summary("Paste options").click();
  await page.getByLabel("One option per line or a JSON array").fill('["C","D"]');
  const [changed] = await Promise.all([
    page.waitForResponse(r => r.url().endsWith("/questions/"+choice.id+"/") && r.request().method() === "PATCH"),
    button("Append options").click(),
  ]);
  assert.equal(changed.status(), 200);
  const updated = (await readSurvey()).sections[0].questions.at(-1);
  assert.deepEqual(updated.options, ["A","B","C","D"]);
  assert.deepEqual(updated.option_ids.slice(0,2), choice.option_ids);
  step = "move into a new section";
  const [moved] = await Promise.all([
    page.waitForResponse(r => r.url().endsWith("/move-section/")),
    select(/^Move to/).selectOption("new"),
  ]);
  assert.equal(moved.status(), 200);
  const destination = (await readSurvey()).sections.at(-1);
  assert.equal(destination.questions[0].id, choice.id);
  step = "translate question and option";
  await page.getByRole("link", {name:"Translations", exact:true}).click();
  // Counts prefetch all locales. Wait for the editable sheet, not a network event.
  await page.getByLabel("Translate into").selectOption("fr");
  await page.locator('textarea[lang="fr"]').first().waitFor();
  const translation = original => page.locator("label").filter({
    has:page.locator("bdi").filter({hasText:original}),
  }).locator("textarea");
  await translation(/^Choose$/).fill("Choisissez");
  await translation(/^C$/).last().fill("Troisième");
  await button("Save translations").click();
  await page.getByText("Saved", {exact:true}).waitFor();
  const [download] = await Promise.all([page.waitForEvent("download"), button("Download Excel").click()]);
  assert.match(download.suggestedFilename(), /fr.xlsx$/);
  await page.locator('input[type=file]').setInputFiles(await download.path());
  await page.waitForFunction(() => !document.querySelector("fieldset[disabled]"));
  assert.equal(await translation(/^Choose$/).inputValue(), "Choisissez");
  step = "preview organization invitations";
  await page.goto("/en/surveys/"+id+"?view=publish");
  await summary("Directory and HTML invitations").click();
  await page.locator("select:has(option[value=entra])").selectOption("entra");
  await page.getByLabel(/HTML message/).fill("<strong>Invitation</strong>");
  await button("Preview message").click();
  await page.frameLocator("iframe[title='Preview message']").locator("strong").waitFor();
  for (const lang of ["fa","en","fr"]) {
    for (const width of [390,1440]) {
      step = lang + "-" + width;
      await page.setViewportSize({width,height:900});
      await page.goto(editor.replace("/en/", "/" + lang + "/"), {waitUntil:"networkidle"});
      await page.locator("[data-question-preview=nps]").waitFor();
      await page.evaluate(() => document.fonts.ready);
      assert.equal(await page.locator("html").getAttribute("lang"),lang);
      assert.equal(await page.locator("main").getAttribute("dir"),lang === "fa" ? "rtl":"ltr");
      assert(await page.evaluate(() => document.documentElement.scrollWidth <= innerWidth), "Horizontal overflow");
      const outline = page.locator("aside details").filter({hasText:lines.at(-1)});
      assert.equal(await outline.evaluate(node => node.open),width > 650);
      if (width === 390) {
        await outline.locator("summary").press("Enter");
        await outline.getByRole("button").filter({hasText:lines.at(-1)}).press("Enter");
        await page.locator("[data-question-preview=text]").waitFor();
        await outline.locator("summary").filter({hasText:lines.at(-1)}).waitFor();
      }
      await page.screenshot({path:path.join(output, step + ".png")});
      console.log("Passed", step);
    }
  }
}

async function run() {
  assert(E2E_USERNAME && E2E_PASSWORD, "Provide E2E_USERNAME and E2E_PASSWORD for an isolated editor account");
  const browser = await chromium.launch({channel:E2E_CHANNEL || undefined});
  try {
    const page = await browser.newPage({baseURL:E2E_BASE_URL || "http://localhost:3000"});
    const errors = [];
    page.on("pageerror", e => errors.push(e.message));
    step = "login";
    await page.goto("/en/login");
    await page.locator("[name=username]").fill(E2E_USERNAME);
    await page.locator("[name=password]").fill(E2E_PASSWORD);
    await page.locator("form > button.pn-button").click();
    await page.waitForURL(/workspace/);
    const headers = await page.evaluate(() => ({
      Authorization:"Token " + localStorage.token, "X-Tenant-ID":localStorage.tenant,
    }));
    const api = "/api/v1/survey/surveys/";
    step = "create disposable draft";
    const title = "Browser regression " + randomUUID();
    const draft = await page.request.post(api,{headers,data:{title, settings:{language:"en"}}});
    assert.equal(draft.status(),201);
    const created = await draft.json();
    assert.equal(created.title,title);
    assert(Number.isSafeInteger(created.id));
    const url = api + created.id + "/";
    const readSurvey = async () => {
      const r = await page.request.get(url,{headers});
      assert.equal(r.status(),200);
      return r.json();
    };
    try {
      await exercise(page,created.id,readSurvey);
      assert.deepEqual(errors,[]);
    } catch (error) {
      await page.screenshot({path:path.join(output,"failure.png"),fullPage:true}).catch(() => {});
      throw error;
    } finally {
      const removed = await page.request.delete(url,{headers});
      if (removed.status() !== 204) {
        console.error("Could not remove temporary draft",created.id,removed.status());
        process.exitCode = 1;
      }
    }
  } finally {
    await browser.close();
  }
}

fs.mkdirSync(output,{recursive:true});
run().catch(error => {
  const message = step + "\n" + error.stack;
  fs.writeFileSync(path.join(output,"failure.txt"),message);
  console.error(message);
  process.exitCode = 1;
});
