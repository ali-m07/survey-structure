// Isolated browser regression: node tests/exams.cjs (optional BROWSER_CHANNEL=msedge).
const assert = require("node:assert/strict");
const fs = require("node:fs");
const path = require("node:path");
const ts = require("typescript");
const { chromium } = require("playwright");

(async () => {
  const browser = await chromium.launch({ channel: process.env.BROWSER_CHANNEL || undefined });
  try {
    for (const name of ["exam","exams"]) { const page = await browser.newPage({ viewport: { width: 375, height: 720 } });
    page.setDefaultTimeout(5000);
    await page.setContent('<div id="root" dir="rtl"></div>');
    for (const name of ["react", "react-dom"]) {
      await page.addScriptTag({ path: path.resolve(__dirname, "../node_modules", name, "umd", name + ".development.js") });
    }
    const source = fs.readFileSync(path.resolve(__dirname, "../src/pages/"+name+".tsx"), "utf8");
    const { outputText } = ts.transpileModule(source, {
      compilerOptions: { esModuleInterop:true, target: ts.ScriptTarget.ES2020, module: ts.ModuleKind.CommonJS, jsx: ts.JsxEmit.React },
    });
    await page.evaluate(script => {
      const calls = window.calls = [];
      const item={id:1,topic:"City",question_text:"Capital of France?",points:"1",options:["Paris","London"]};
      const modules={
        "../components/SurveyTabs":()=>null,
        "next/router":{useRouter:()=>{
          const [query,setQuery]=React.useState({});
          return {query,replace:next=>setQuery(next.query)};
        }},
        react:React,"next/head":()=>null,"next/link":({children})=>children,
        "../hooks/useAuth":{useAuth:()=>({authenticated:true,tenant:"blue"})},
        "../i18n/LocaleProvider":{useLocale:()=>({locale:"en",direction:"ltr"})},
        "../styles/Billing.module.css":{},
        "../services/api":{SURVEY_API:"/api",apiClient:{
          get:async url=>{
            if(url.endsWith("surveys/"))return [{id:4,title:"Geography"}];
            if(url.endsWith("config/"))return {configured:true};
            return {count:0,results:[]};
          },
          request:async (...args)=>{
            calls.push(args);
            if(args[0].endsWith("/start/"))return {attempt_token:"private-1",items:[item],deadline_at:new Date(Date.now()+60000).toISOString()};
            if(args[0].endsWith("/result/"))return {score_visible:false};
            return {};
          }
        }}
      };
      const module={};
      new Function("exports","require",script)(module,name=>modules[name]);
      ReactDOM.createRoot(document.querySelector("#root")).render(React.createElement(module.default));
    },outputText);
    if(name==="exam"){
      await page.getByLabel("Exam ID").fill("4");
      await page.getByLabel("Candidate or invitation code").fill("guest");
      await page.getByRole("button",{name:"Start"}).click();
      await page.getByLabel("Paris").check();
      await page.getByText("Submit answers").click();
      await page.getByText("Results are pending.").waitFor();
      assert.deepEqual(await page.evaluate(()=>calls[1]),["/api/exams/attempts/private-1/submit/","POST",{answers:{"1":[0]},candidate_token:"guest"},true]);
    }else{
      await page.locator("select").first().selectOption("4");
      await page.getByText("Add question").click();
      await page.getByLabel("Topic",{exact:true}).fill("City");
      await page.getByLabel("Question",{exact:true}).fill("Capital?");
      await page.getByLabel(/One option/).fill("* Paris\nLondon");
      await page.locator("details").first().getByText("Save").click();
      await page.getByText("Saved",{exact:true}).waitFor();
      assert.deepEqual(await page.evaluate(()=>calls[0][2].items[0].correct),[0]);
    }
    await page.close();
    }
  }finally{await browser.close()}
})().catch(e=>{console.error(e);process.exitCode=1});
