// Isolated browser regression: node tests/reportSharing.cjs (optional BROWSER_CHANNEL=msedge).
const assert = require("node:assert/strict");
const fs = require("node:fs");
const path = require("node:path");
const ts = require("typescript");
const { chromium } = require("playwright");

(async () => {
  const browser = await chromium.launch({ channel: process.env.BROWSER_CHANNEL || undefined });
  try {
    const page = await browser.newPage({ viewport: { width: 375, height: 720 } });
    page.setDefaultTimeout(5000);
    await page.setContent('<div id="root" dir="rtl"></div>');
    for (const name of ["react", "react-dom"]) {
      await page.addScriptTag({ path: path.resolve(__dirname, "../node_modules", name, "umd", name + ".development.js") });
    }
    const source = fs.readFileSync(path.resolve(__dirname, "../src/components/ReportSharing.tsx"), "utf8");
    const { outputText } = ts.transpileModule(source, {
      compilerOptions: { target: ts.ScriptTarget.ES2020, module: ts.ModuleKind.CommonJS, jsx: ts.JsxEmit.React },
    });
    await page.evaluate(script => {
      const calls = window.calls = [];
      const apiClient = {
        get: async url => {
          calls.push(url);
          const params = new URL(url, "https://example.test").searchParams;
          const older = params.has("before");
          const rows = [{ id: older ? 1 : 21, release_at: "2026-12-01", expires_at: "2027-01-30", revoked_at: null }];
          return { results: params.get("state") === "expired" ? [] : rows,
            next_before: older ? null : 21, as_of: "2027-01-01" };
        },
        delete: async url => calls.push(url),
      };
      const modules = {
        react: React,
        "react-i18next": { useTranslation: () => ({ t: key => key, i18n: { language: "fa" } }) },
        "../services/api": { apiClient },
      };
      const component = {};
      new Function("exports", "require", script)(component, name => modules[name]);
      ReactDOM.createRoot(document.querySelector("#root")).render(React.createElement(component.default, { base: "/one" }));
    }, outputText);
    await page.locator("summary").click();
    await page.getByRole("button", { name: "لینک‌های قدیمی‌تر" }).click();
    await page.getByRole("button", { name: "reportShare.revoke #1", exact: true }).click();
    await page.getByText("لغوشده", { exact: true }).filter({ visible: true }).first().waitFor();
    await page.getByRole("combobox").selectOption("expired");
    await page.getByText("لینکی با این وضعیت وجود ندارد.").waitFor();
    assert.deepEqual(await page.evaluate(() => window.calls), [
      "/one/report-shares/?state=all&limit=20",
      "/one/report-shares/?state=all&limit=20&before=21",
      "/one/report-shares/1/",
      "/one/report-shares/?state=expired&limit=20",
    ]);
    console.log("Report sharing pagination, revoke and filter passed.");
  } finally {
    await browser.close();
  }
})().catch(error => { console.error(error); process.exitCode = 1; });
