// Run against an isolated, seeded API only. No mocked API responses.
const {chromium} = require("playwright");
const assert = require("node:assert/strict");
const labels = require("../src/i18n/locales/en/app.json");
const api = process.env.EVALUATION_DEMO_API;
const password = process.env.EVALUATION_DEMO_PASSWORD;
const baseURL = process.env.E2E_BASE_URL || "http://localhost:3000";
assert(/^http:\/\/127\.0\.0\.1:\d+$/.test(api) && password);
const label = key => labels["evaluation." + key];

async function run(pattern) {
  const browser = await chromium.launch({channel:process.env.E2E_CHANNEL || undefined});
  try {
    const users = {};
    async function login(person) {
      const page = await browser.newPage({baseURL});
      page.setDefaultTimeout(15000);
      page.on("dialog", dialog => dialog.accept("Repeat review"));
      page.on("pageerror", e => console.error(e.message));
      const auth = await page.request.post(api + "/api/v1/survey/auth/login/", {
        data:{username:"demo_" + person, password},
      });
      assert.equal(auth.status(), 200);
      const {token} = await auth.json();
      await page.addInitScript(token => localStorage.setItem("token", token), token);
      await page.route("**/api/**", route => {
        const url = new URL(route.request().url());
        return route.continue({url:api + url.pathname + url.search});
      });
      await page.goto("/en/evaluations");
      users[person] = page;
      return page;
    }
    const lead = await login("lead");
    const name = "Review " + pattern + " " + Date.now();
    const button = (parent, key) => parent.getByRole("button", {name:label(key), exact:true});
    const card = page => page.locator("article").filter({hasText:name});
    await lead.locator("header button[aria-expanded]").click();
    await lead.locator("input[name=name]").fill(name);
    const form = lead.locator("form").filter({has:lead.locator("input[name=name]")});
    const multi = pattern === "360";
    if (multi) {
      await form.locator("select").nth(1).selectOption("360");
      for (const [i, role] of ["peer", "report"].entries()) {
        for (const n of [1,2,3]) {
          await form.locator("fieldset").filter({has:lead.locator("input[type=checkbox]")}).nth(i)
            .getByLabel("demo_" + role + n,{exact:true}).check();
        }
      }
      await form.getByRole("button",{name:new RegExp(label("customize"))}).click();
      await form.locator("input[name^=competency]").fill("Planning");
      await form.locator("input[name^=self-]").fill("I plan");
      await form.locator("input[name^=other-]").fill("Plans");
    }
    for (const [index, person] of ["employee","manager","reviewer"].entries()) {
      await form.locator("select").nth(2+index).selectOption({label:"demo_"+person});
    }
    await button(form, "launch").click();
    await card(lead).waitFor();
    const ratings = [["employee",4],["manager",3]];
    if (multi) ratings.push(["peer1",4],["peer2",5],["peer3",3],["report1",3],["report2",3],["report3",3]);
    for (const [person,value] of ratings) {
      const page = await login(person);
      const task = page.locator("details").filter({hasText:name});
      await task.locator("summary").click();
      if (multi) await task.getByText(person === "employee" ? "I plan" : "Plans", {exact:true}).waitFor();
      await task.locator('input[value="' + value + '"]').check();
      await button(task, "submit").click();
      await task.waitFor({state:"detached"});
    }
    await lead.reload();
    await button(card(lead),"compute").click();
    await card(lead).getByText(label("computed"),{exact:false}).waitFor();
    const reviewer = await login("reviewer");
    await button(card(reviewer),"report").click();
    await button(card(reviewer),"approve").click();
    await button(card(reviewer),"approve").waitFor({state:"detached"});
    await lead.reload();
    await button(card(lead),"release").click();
    await button(card(lead),"revoke").waitFor();
    const employee = users.employee;
    await employee.reload();
    await button(card(employee),"report").click();
    const scores = card(employee).locator("dl").first().locator("dd");
    await scores.first().waitFor();
    assert.deepEqual(await scores.allTextContents(), multi ? ["4","3.3","0.7"] : ["4","3","1"]);
    await card(employee).getByLabel(label("goal")).fill("Weekly review");
    await button(card(employee),"add").click();
    await card(employee).getByText("Weekly review").waitFor();
    await employee.setViewportSize({width:390,height:840});
    assert(await employee.evaluate(()=>document.documentElement.scrollWidth <= innerWidth));
    await button(card(lead),"revoke").click();
    await button(card(lead),"revoke").waitFor({state:"detached"});
    await employee.reload();
    await card(employee).waitFor();
    assert.equal(await button(card(employee),"report").count(),0);
    console.log(pattern, "created, submitted, approved, released, scores verified, goal saved, revoked");
  } finally { await browser.close(); }
}
run(process.env.EVALUATION_PATTERN || "180").catch(error => {console.error(error);process.exitCode=1;});

