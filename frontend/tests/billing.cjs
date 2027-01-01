// Isolated browser regression: node tests/billing.cjs (optional BROWSER_CHANNEL=msedge).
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
    const source = fs.readFileSync(path.resolve(__dirname, "../src/pages/billing.tsx"), "utf8");
    const { outputText } = ts.transpileModule(source, {
      compilerOptions: { esModuleInterop:true, target: ts.ScriptTarget.ES2020, module: ts.ModuleKind.CommonJS, jsx: ts.JsxEmit.React },
    });
    await page.evaluate(script => {
      const calls = window.calls = [];
      const account = {plan:"Standard",version:2,state:"active",current_period:"2026-12",terms:{currency:"USD",rates:{design:"12.00"}}};
      const modules = {
        react: React, "next/head":()=>null, "next/link":({children})=>children,
        "../hooks/useAuth":{useAuth:()=>({isAdmin:true,authenticated:true,tenant:"blue"})},
        "../i18n/LocaleProvider":{useLocale:()=>({locale:"en",direction:"ltr"})},
        "../styles/Billing.module.css":{},
        "../services/api":{SURVEY_API:"/api",apiClient:{
          get: async (url,h)=>{
            calls.push([url,h]);
            return {...account,can_manage:window.operator,invoice:{period:url.split("=")[1]||"2026-12",lines:[],balance:{USD:"12.00"}}};
          },
          post: async (...args)=>calls.push(args)
        }}
      };
      const component = {};
      new Function("exports","require",script)(component,name=>modules[name]);
      ReactDOM.createRoot(document.querySelector("#root")).render(React.createElement(component.default));
    },outputText);
    await page.getByText("12.00 USD").first().waitFor();
    assert.equal(await page.locator("summary").count(),0);
    await page.evaluate(()=>window.operator=true);
    await page.locator("input[type=month]").fill("2026-11");
    await page.getByText("Manage subscription").waitFor();
    assert.deepEqual(await page.evaluate(()=>calls[1]),["/api/billing/?period=2026-11",{"X-Tenant-ID":"blue"}]);
    await page.locator("input[type=month]").fill("2026-12");
    await page.getByText("Record service usage").click();
    page.on("dialog",d=>d.accept());
    await page.locator("[name=operation]").fill("job42");
    await page.locator("[name=operation]").press("Enter");
    await page.getByText("Saved.").waitFor();
    assert.deepEqual(await page.evaluate(()=>calls[3]),["/api/billing/services/",{resource:"design",operation:"job42"},{"X-Tenant-ID":"blue"}]);
  } finally {await browser.close()}
})().catch(e=>{console.error(e);process.exitCode=1});
