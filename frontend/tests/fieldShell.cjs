const assert = require("node:assert/strict");
const http = require("node:http");
const fs = require("node:fs");
const path = require("node:path");
const ts = require("typescript");
const {chromium} = require("playwright");

(async () => {
  const browser = await chromium.launch({channel:process.env.BROWSER_CHANNEL || undefined});
  const server = http.createServer((req,res)=>{
    if (req.url==="/field-sw.js") {
      res.setHeader("Content-Type","text/javascript");
      res.end(fs.readFileSync(path.resolve(__dirname,"../public/field-sw.js")));
    } else if (req.url==="/_next/static/main.js") {
      res.setHeader("Content-Type","text/javascript");
      res.end('document.title="ready"');
    } else {
      res.setHeader("Content-Type","text/html");
      res.end('<body>'+(req.headers.cookie ? "private" : "clean")+'<script src="/_next/static/main.js"></script></body>');
    }
  });
  try {
    await new Promise(resolve=>server.listen(0,"127.0.0.1",resolve));
    const page = await browser.newPage();
    const base = "http://127.0.0.1:"+server.address().port;
    await page.goto(base+"/en/field");
    const source=fs.readFileSync(path.resolve(__dirname,"../src/lib/fieldShell.ts"),"utf8");
    const script=ts.transpileModule(source,{compilerOptions:{target:ts.ScriptTarget.ES2020,module:ts.ModuleKind.CommonJS}}).outputText;
    await page.evaluate(async script=>{
      document.cookie="private=yes; path=/";
      const shell={};
      new Function("exports",script)(shell);
      await shell.cacheFieldShell();
      await fetch("/api/private");
    },script);
    // Chromium can keep service-worker networking alive after CDP disables page traffic.
    server.close();
    server.closeAllConnections();
    await page.context().setOffline(true);
    await page.reload({timeout:30000});
    assert.equal(await page.title(),"ready");
    assert.equal(await page.locator("body").innerText(),"clean");
    const paths = await page.evaluate(async () => (await (await caches.open("survey-shell-v1:/en/field")).keys()).map(r=>new URL(r.url).pathname));
    assert.deepEqual(paths.sort(),["/_next/static/main.js","/en/field"]);
    console.log("Offline field shell passed");
  } finally {await browser.close();server.close();}
})().catch(err=>{console.error(err);process.exitCode=1;});
