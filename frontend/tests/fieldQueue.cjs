const assert = require("node:assert/strict");
const fs = require("node:fs");
const path = require("node:path");
const ts = require("typescript");
const { chromium } = require("playwright");
(async () => {
  const browser = await chromium.launch({channel:process.env.BROWSER_CHANNEL || undefined});
  try {
    const page = await browser.newPage();
    await page.route("http://localhost:3111/**", route => route.fulfill({body:"test",contentType:"text/html"}));
    await page.goto("http://localhost:3111/");
    const source = fs.readFileSync(path.resolve(__dirname,"../src/lib/fieldQueue.ts"),"utf8");
    const script = ts.transpileModule(source,{compilerOptions:{target:ts.ScriptTarget.ES2020,module:ts.ModuleKind.CommonJS}}).outputText;
    const result = await page.evaluate(async script => {
      let state = "disabled";
      const calls = [];
      const apiClient = {request:async (url,method,data,isPublic) => {
        if (!isPublic) throw Error("wrong credentials");
        if (method==="GET" && url==="/public/surveys/1/offline/?token=hidden%2Ftoken") {
          return {id:1,settings:{offline:state!=="disabled", sensitive:state==="sensitive", exam:state==="exam"},
            offline:{revision:1,ticket:"ticket-123",ttl_seconds:86400}};
        }
        if (url!=="/public/surveys/1/sync/") throw Error(url);
        calls.push(data);
        if (state==="conflict") throw {status:409};
        return {id:4,status:state};
      }};
      function load() {
        const q = {};
        new Function("exports","require",script)(q,()=>({apiClient,SURVEY_API:""}));
        return q;
      }
      const q = load();
      for (state of ["disabled","sensitive","exam"]) {
        const ok = await q.prepare(1,"hidden/token").then(()=>true,()=>false);
        if (ok) throw Error("allowed "+state);
      }
      state = "active";
      const pack = await q.prepare(1,"hidden/token");
      const recovered = await load().restorePackage();
      if (recovered?.token !== pack.token || recovered?.survey.id !== 1) throw Error("missing package");
      await q.enqueue(recovered,[{question:1,answer_value:"private answer"}],"fa");
      if (await q.restorePackage()) throw Error("package not cleared");
      const read = () => new Promise(resolve=>{
        const req = indexedDB.open("survey-field-v1");
        req.onsuccess=()=>{
          const db=req.result;
          const rows=db.transaction("queue").objectStore("queue").getAll();
          rows.onsuccess=()=>{db.close();resolve(rows.result);};
        };
      });
      const rows = await read();
      if (!rows.some(row=>row instanceof CryptoKey && !row.extractable)) throw Error("no non-exportable key");
      const encoded = rows.find(row=>row.data instanceof ArrayBuffer);
      if (!encoded || /private answer|hidden|ticket-123/.test(new TextDecoder().decode(encoded.data))) throw Error("plaintext");
      const again=load();
      for (state of ["conflict","pending"]) {
        if (await again.syncPending().then(()=>true,()=>false)) throw Error("expected sync failure");
        if ((await again.pending()).length!==1) throw Error("lost retry");
      }
      state="completed";
      await again.syncPending();
      if ((await again.pending()).length!==0) throw Error("receipt not applied");
      await again.forgetDevice();
      if ((await read()).length!==0) throw Error("device data remains");
      return calls;
    },script);
    assert.equal(result.length,3);
    assert.equal(result[0].token,"hidden/token");
    assert.equal(result[0].ticket,"ticket-123");
    assert.deepEqual(result[0],result[2]);
    console.log("Encrypted offline queue passed");
  } finally {await browser.close();}
})().catch(error=>{console.error(error);process.exitCode=1;});
