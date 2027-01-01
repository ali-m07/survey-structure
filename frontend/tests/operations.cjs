const { chromium } = require("playwright");
const assert = require("node:assert/strict");
const origin = process.env.DESK_URL || "http://127.0.0.1:3018";
(async () => {
  const browser = await chromium.launch({
    executablePath: process.env.CHROMIUM_PATH || undefined,
  });
  try {
    const page = await browser.newPage({
      viewport: { width: 390, height: 844 },
    });
    const errors = [];
    page.on("pageerror", (e) => errors.push(e.message));
    await page.addInitScript(() => localStorage.setItem("token", "desk-test"));
    let row;
    await page.route("**/api/v1/survey/**", async (route) => {
      const r = route.request(),
        p = new URL(r.url()).pathname;
      const headers = {
        "access-control-allow-origin": origin,
        "access-control-allow-credentials": "true",
        "access-control-allow-headers":
          "authorization,content-type,x-tenant-id",
      };
      if (r.method() === "OPTIONS")
        return route.fulfill({ headers, status: 204 });
      let json;
      if (p.endsWith("/auth/me/"))
        json = {
          user: { id: 1, username: "QA" },
          tenants: [{ tenant_id: "Studio", role: "admin" }],
        };
      else if (p.endsWith("/surveys/")) json = [{ id: 8, title: "Survey" }];
      else if (p.endsWith("/cases/") && r.method() === "GET")
        json = { results: [] };
      else if (p.endsWith("/cases/")) {
        row = {
          ...r.postDataJSON(),
          id: 2,
          version: 1,
          status: "pending",
          stage: 0,
          pending: [2],
          tracking: "private",
          history: [],
          attachments: [],
        };
        json = row;
      } else if (p.endsWith("/cases/2/")) {
        const data = r.postDataJSON();
        assert.deepEqual(data, { action: "note", version: 1, note: "checked" });
        json = {
          ...row,
          version: 2,
          history: [{ version: 2, actor_id: 1, action: "note", detail: data }],
        };
      } else throw Error(p);
      return route.fulfill({ headers, json });
    });
    await page.goto(origin + "/operations", { timeout: 120000 });
    await page.getByRole("button", { name: "پرونده جدید" }).click();
    await page.locator("form select").selectOption("8");
    for (const [k, v] of Object.entries({
      subject: "QA case",
      deadline: "2099-01-01T10:10",
      title0: "Review",
      users0: "2، 4",
    }))
      await page.locator("[name=" + k + "]").fill(v);
    await page.getByRole("button", { name: "ثبت پرونده" }).click();
    await page.locator("[name=note]").fill("checked");
    assert.deepEqual(row.stages, [
      { title: "Review", reviewers: [2, 4], quorum: 1 },
    ]);
    await page.getByRole("button", { name: "ثبت اقدام" }).click();
    await page.locator("p").filter({ hasText: "checked" }).waitFor();
    assert.ok(
      await page.evaluate(
        () => document.documentElement.scrollWidth <= innerWidth + 1,
      ),
    );
    assert.deepEqual(errors, []);
    console.log("Case creation, review and mobile layout passed");
  } finally {
    await browser.close();
  }
})().catch((e) => {
  console.error(e);
  process.exitCode = 1;
});
