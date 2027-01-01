const assert = require("node:assert/strict");
const fs = require("node:fs");
const path = require("node:path");
const ts = require("typescript");
const { chromium } = require("playwright");
(async () => {
  const browser = await chromium.launch({
    executablePath: process.env.BROWSER_PATH,
    channel: process.env.BROWSER_CHANNEL || undefined,
  });
  try {
    const page = await browser.newPage({
      viewport: { width: 375, height: 720 },
    });
    page.setDefaultTimeout(8000);
    page.on("pageerror", console.error);
    await page.setContent('<div id="root"></div>');
    for (const name of ["react", "react-dom"])
      await page.addScriptTag({
        path: path.resolve(
          __dirname,
          "../node_modules",
          name,
          "umd",
          name + ".development.js",
        ),
      });
    const sources = [
      "components/PanelUI",
      "pages/panel",
      "pages/panel-member",
    ].map(
      (file) =>
        ts.transpileModule(
          fs.readFileSync(
            path.resolve(__dirname, "../src", file + ".tsx"),
            "utf8",
          ),
          {
            compilerOptions: {
              target: ts.ScriptTarget.ES2020,
              module: ts.ModuleKind.CommonJS,
              jsx: ts.JsxEmit.React,
            },
          },
        ).outputText,
    );
    await page.evaluate((scripts) => {
      const calls = (window.calls = []);
      const row = {
        id: 1,
        email: "member@example.com",
        consented_at: "2026-01-01",
        profile: {},
        ledger: [],
        history: [
          {
            id: 7,
            participant__survey_id: 3,
            participant__completed_at: "2026-01-01",
          },
        ],
      };
      const apiClient = {
        get: async (url) =>
          url.includes("?")
            ? [row]
            : url.includes("members")
              ? row
              : [{ id: 3, status: "active", title: "Survey" }],
        post: async (url, data) => {
          calls.push([url, data]);
          return {
            id: 2,
            member_token: "secret",
            available: { all: 1 },
            invitations: [{ member_id: 1, participant_id: 5, token: "abc" }],
          };
        },
        patch: async (url, data) => {
          calls.push([url, data]);
          return { ...row, ...data };
        },
        request: async (url, method, data, anon) =>
          calls.push([url, data, anon]),
      };
      const modules = {
        react: { ...React, default: React },
        "next/head": { default: () => null },
        "../hooks/useAuth": {
          useAuth: () => ({ authenticated: true, tenant: "demo" }),
        },
        "../i18n/LocaleProvider": {
          useLocale: () => ({ locale: "en", direction: "ltr" }),
        },
        "../services/api": { apiClient, SURVEY_API: "/api" },
      };
      const load = (script) => {
        const out = {};
        new Function("exports", "require", script)(out, (n) =>
          n.endsWith("css") ? { default: {} } : modules[n],
        );
        return out;
      };
      modules["../components/PanelUI"] = load(scripts[0]);
      const root = ReactDOM.createRoot(document.querySelector("#root"));
      window.show = (i) =>
        root.render(React.createElement(load(scripts[i]).default));
      window.show(1);
    }, sources);
    const click = (name) =>
      page.getByRole("button", { name, exact: true }).click();
    await page.getByText("member@example.com").click();
    await page.getByLabel("Manage member").selectOption("award-7");
    await page.getByLabel("Points", { exact: true }).fill("10");
    await page.getByLabel("Reason").fill("Complete");
    await click("Confirm");
    assert.deepEqual(await page.evaluate(() => calls[0]), [
      "/api/panel/members/1/points/",
      { reason: "Complete", invitation_id: 7, amount: 10 },
    ]);
    await click("Invite member");
    await page.getByLabel("Email", { exact: true }).fill("new@example.com");
    await page.getByLabel("Consent version").fill("v1");
    await click("Create private code");
    assert.equal(await page.getByLabel("Private code").inputValue(), "secret");
    await click("Sampling");
    await page.getByLabel("Active survey").selectOption("3");
    await click("Preview");
    await click("Create private links");
    await page.getByText("Download links CSV").waitFor();
    assert.deepEqual(
      await page.evaluate(() => calls.slice(-2).map((c) => c[1].preview)),
      [true, false],
    );
    await page.evaluate(() => show(2));
    await page.getByLabel("Private code").fill("secret");
    await page.getByLabel("Consent version").fill("v1");
    await page.getByRole("checkbox").check();
    await click("Confirm");
    await page.getByRole("status").waitFor();
    assert.deepEqual(await page.evaluate(() => calls.at(-1)), [
      "/api/panel/self/",
      {
        member_token: "secret",
        action: "join",
        consent: true,
        consent_version: "v1",
        profile: {},
      },
      true,
    ]);
    console.log("Panel UI passed");
  } finally {
    await browser.close();
  }
})().catch((e) => {
  console.error(e);
  process.exitCode = 1;
});
