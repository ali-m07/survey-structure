// Isolated browser regression: node tests/ownership.cjs (optional BROWSER_CHANNEL=msedge).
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
    const source = fs.readFileSync(path.resolve(__dirname, "../src/pages/ownership.tsx"), "utf8");
    const { outputText } = ts.transpileModule(source, {
      compilerOptions: { target: ts.ScriptTarget.ES2020, module: ts.ModuleKind.CommonJS, jsx: ts.JsxEmit.React },
    });
    await page.evaluate(script => {
      const calls = window.calls = [];
      let conflict = true;
      const apiClient = {
        get: async (url, headers) => {
          if (headers["X-Tenant-ID"] !== "org") throw Error("wrong tenant");
          if (url.endsWith("/owner-candidates/")) return {candidates:[{user_id:9, username:"Robin"}]};
          if (url.includes("unowned/?page=")) return {count:1, results:[{id:2,title:"Support",space:null}]};
          throw Error(url);
        },
        post: async (url, body) => {
          calls.push({url, body});
          if (url.endsWith("/preview/")) return {
            survey:{current_owner:null,space:null},change:{new_owner:{username:"Robin"},new_space:{name:"Team"}},
            warnings:["owner_lacks_space_access"],version:"a".repeat(64),preview_expires_at:new Date().toISOString(),
            impact:{submission_count:3,participant_count:3,invitation_links_active:0,webhook_count:0,template_links:0,scheduled_jobs:0},
          };
          if (conflict) {conflict = false; throw {status:409};}
          return {};
        },
      };
      const modules = {
        react:React, "next/link":{default:"a"}, "next/head":{default:()=>null},
        "../hooks/useAuth":{useAuth:()=>({isAdmin:true, tenant:"org"})},
        "../components/SpacePanel":{useSpaces:()=>({spaces:[{id:4,name:"Team",role:"admin"}]})},
        "../i18n/LocaleProvider":{useLocale:()=>({locale:"fa", direction:"rtl"})},
        "../services/api":{apiClient,SURVEY_API:"/api/v1/survey"},
      };
      const component = {};
      new Function("exports","require",script)(component, name => modules[name]);
      ReactDOM.createRoot(document.querySelector("#root")).render(React.createElement(component.default));
    }, outputText);
    const button = name => page.getByRole("button",{name});
    await button(/Support/).click();
    await page.getByRole("combobox").first().selectOption("9");
    await page.getByRole("combobox").last().selectOption("4");
    assert(await button("پیش‌نمایش انتقال").isDisabled());
    await page.getByRole("textbox").fill("  reassignment  ");
    await button("پیش‌نمایش انتقال").click();
    await page.getByText(/دسترسی ویرایش ندارد/).waitFor();
    await button("تأیید انتقال").click();
    await page.getByText(/منقضی شده/).waitFor();
    assert.equal(await button("تأیید انتقال").count(),0);
    await button("پیش‌نمایش انتقال").click();
    await button("تأیید انتقال").click();
    await page.getByText(/مالکیت به‌روزرسانی/).waitFor();
    const calls = await page.evaluate(()=>window.calls);
    const base = "/api/v1/survey/surveys/2/ownership/";
    const body = {owner:{user_id:9},space:{id:4},reason:"reassignment"};
    assert.deepEqual(calls.slice(2), [{url:base+"preview/",body},{url:base+"commit/",body:{...body,version:"a".repeat(64)}}]);
    console.log("Ownership passed");
  } finally {await browser.close();}
})().catch(error => {console.error(error);process.exitCode=1;});
