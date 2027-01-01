const assert = require("node:assert/strict");
const { chromium } = require("playwright");
const origin = process.env.DESK_URL || "http://127.0.0.1:3018";
(async () => {
 const browser = await chromium.launch({ executablePath: process.env.CHROMIUM_PATH || undefined });
 try {
  for (const role of ["admin", "viewer"]) {
   const page = await browser.newPage({viewport:{width:role==="viewer"?390:1440,height:900}});
   await page.addInitScript(()=>localStorage.setItem("token","navigation-fixture"));
   const requests = [];
   await page.route("**/api/v1/survey/**", async route=>{
    const p = new URL(route.request().url()).pathname;
    requests.push(p);
    const headers={"access-control-allow-origin":origin,"access-control-allow-credentials":"true","access-control-allow-headers":"authorization,content-type,x-tenant-id"};
    if(route.request().method()==="OPTIONS")return route.fulfill({headers,status:204});
    await route.fulfill({headers,json:p.endsWith("/auth/me/")?{user:{id:1,username:"QA"},tenants:[{tenant_id:"Studio",role}]}:[]});
   });
   await page.goto(origin+"/workspace",{timeout:120000});
   await page.locator("aside nav a").first().waitFor({timeout:60000});
   await page.locator("aside nav button[aria-controls=workspace-extra]").click();
   for(const name of ["operations","field","studies","exams","billing","panel","ownership"]){
    const adminOnly=["billing","panel","ownership"].includes(name);
    assert.equal(await page.locator('aside a[href="/'+name+'"]').count(),adminOnly&&role==="viewer"?0:1,name);

   }
   if(role==="viewer"){
    await page.goto(origin+"/billing");
    await page.locator("main h1").first().waitFor();
    assert.ok(!requests.some(p=>p.endsWith("/billing/")));
   }
   await page.close();
  }
  console.log("Workspace navigation and viewer billing guard passed");
 }finally{await browser.close()}
})().catch(e=>{console.error(e);process.exitCode=1});

