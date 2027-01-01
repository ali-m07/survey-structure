const { chromium } = require("playwright");
const assert = require("node:assert/strict");
const messages = locale => require("../src/i18n/locales/" + locale + "/app.json");

async function verify(browser, locale, width) {
  const page = await browser.newPage({ viewport: { width, height: 900 } });
  const strings = messages(locale);
  const errors = [];
  page.on("pageerror", e => errors.push(e.message));
  await page.addInitScript(() => localStorage.setItem("token", "local-gallery-fixture"));
  await page.route("**/api/v1/survey/**", async route => {
    const pathname = new URL(route.request().url()).pathname;
    const headers = { "access-control-allow-origin": new URL(process.env.GALLERY_URL).origin,
      "access-control-allow-credentials": "true", "access-control-allow-headers": "authorization, content-type, x-tenant-id" };
    if (route.request().method() === "OPTIONS") return route.fulfill({ headers, status: 204 });
    let json;
    if (pathname.endsWith("/auth/me/")) json = { user: { id: 1, username: "QA" }, tenants: [{ tenant_id: "Studio", role: "admin" }] };
    else if (pathname.endsWith("/spaces/")) json = [{ id: 1, name: "Research", role: "admin" }];
    else if (pathname.endsWith("/surveys/")) json = Array.from({length: 10}, (_, i) => ({
      id: i+1, title: (locale === "fa" ? "تجربه کارکنان" : "Team feedback") + " " + (i+1),
      description: i === 0 ? "First round" : "", status: i % 2 ? "active" : "draft",
      submission_count: i * 17, space: i > 4 ? 1 : null, created_by_id: "1"
    }));
    else throw new Error("Unexpected API request " + pathname);
    return route.fulfill({ headers, json });
  });
  const prefix = locale === "fa" ? "" : "/" + locale;
  await page.goto(process.env.GALLERY_URL + prefix + "/surveys", { waitUntil: "domcontentloaded", timeout: 60000 });
  const cards = page.locator("article");
  await cards.first().waitFor({ timeout: 15000 });
  assert.equal(await cards.count(), 8);
  const noOverflow = async () => assert.ok(await page.evaluate(() =>
    document.documentElement.scrollWidth <= innerWidth + 1), locale + " overflow at " + width);
  await noOverflow();
  if (process.env.GALLERY_SCREENSHOT && locale === "fa") await page.screenshot({path: process.env.GALLERY_SCREENSHOT + width + ".png"});
  await page.getByRole("button", { name: strings["surveys.layout.list"] }).click();
  await noOverflow();
  await page.getByRole("group", { name: strings["surveys.statusFilter"] })
    .getByRole("button", { name: new RegExp(strings["status.active"]) }).click();
  assert.equal(await cards.count(), 5);
  await page.getByRole("searchbox").fill("First round");
  assert.equal(await cards.count(), 0);
  await page.getByRole("button", {name: strings["surveys.clearFilters"]}).click();
  assert.equal(await cards.count(), 8);
  assert.match(await cards.first().locator("h2 a").getAttribute("href"), /surveys\/1\/edit$/);
  assert.deepEqual(errors, []);
  await page.close();
  console.log("Gallery passed", locale, width);
}

(async () => {
  assert.ok(process.env.GALLERY_URL, "Set GALLERY_URL to a local Next server without a trailing slash");
  const browser = await chromium.launch({ executablePath: process.env.CHROMIUM_PATH || undefined });
  try {
    for (const locale of ["fa","en","fr"]) for (const width of [1370,390]) await verify(browser, locale, width);
  } finally { await browser.close(); }
})().catch(error => { console.error(error); process.exitCode = 1; });
