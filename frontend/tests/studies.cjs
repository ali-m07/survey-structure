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
    const sources = ["components/Desk", "pages/studies"].map(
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
      class ApiError extends Error {
        status = 404;
      }
      const apiClient = {
        get: async () => [{ id: 3, title: "Test" }],
        post: async (url, data) => {
          calls.push([url, data]);
          if (window.disabled) throw new ApiError();
          const method = url.split("/").at(-2);
          return {
            method,
            version: "v1",
            assumptions: "Test",
            ...(method === "maxdiff"
              ? { blocks: [["A", "C"]] }
              : method === "conjoint"
                ? {
                    tasks: [
                      { profiles: [{ a: "B" }, { a: "C" }], holdout: false },
                    ],
                  }
                : {}),
          };
        },
      };
      const modules = {
        react: { ...React, default: React },
        "next/link": { default: "a" },
        "../hooks/useAuth": {
          useAuth: () => ({ authenticated: true, tenant: "demo" }),
        },
        "../i18n/LocaleProvider": {
          useLocale: () => ({ locale: "en", direction: "ltr" }),
        },
        "../services/api": { apiClient, SURVEY_API: "/api", ApiError },
      };
      const load = (script) => {
        const out = {};
        new Function("exports", "require", script)(out, (n) =>
          n.endsWith("css") ? { default: {} } : modules[n],
        );
        return out;
      };
      modules["../components/Desk"] = load(scripts[0]);
      ReactDOM.createRoot(document.querySelector("#root")).render(
        React.createElement(load(scripts[1]).default),
      );
    }, sources);
    page.setDefaultTimeout(8000);
    await page.getByLabel("Survey").selectOption("3");
    const click = (name) =>
      page.getByRole("button", { name, exact: true }).click();
    const latest = () => page.evaluate(() => calls.at(-1));
    for (const method of [
      "concept",
      "gabor",
      "westendorp",
      "maxdiff",
      "conjoint",
    ]) {
      await page.getByLabel("Method").selectOption(method);
      if (["maxdiff", "conjoint"].includes(method)) {
        await click("Generate design");
        await page
          .getByLabel("One line per choice")
          .fill(method === "maxdiff" ? "0,A,C" : "0,1");
        await click("Run");
        const data = (await latest())[1];
        assert.equal(data.version, "v1");
        assert.deepEqual(
          data.answers,
          method === "maxdiff"
            ? [{ block: 0, best: "A", worst: "C" }]
            : [{ task: 0, choice: 1 }],
        );
      } else await click("Run");
      assert.equal((await latest())[0], "/api/studies/3/" + method + "/");
    }
    await page.getByLabel("Method").selectOption("concept");
    await page.evaluate(() => {
      window.disabled = true;
    });
    await click("Run");
    await page.getByText("Method disabled or survey unavailable.").waitFor();
    console.log("Studies UI passed");
  } finally {
    await browser.close();
  }
})().catch((e) => {
  console.error(e);
  process.exitCode = 1;
});
