const { chromium } = require(process.env.FADA_PLAYWRIGHT || "playwright");
const assert = require("node:assert/strict");
const base = process.env.FADA_TEST_ORIGIN || "http://localhost:14632";
const fake = "obsolete-browser-token-fixture";

(async()=>{
  const browser=await chromium.launch({headless:true,executablePath:process.env.FADA_TEST_BROWSER});
  try {
    for(const [name,role] of [["Owner","owner"],["Lead","lead"],["Member A","a"],["Member B","b"]]) {
      const context=await browser.newContext({viewport:{width:1440,height:900}});
      const page=await context.newPage();
      const authorizations=[];
      const connectFrames=[];
      page.on("request",request=>{
        if(new URL(request.url()).origin===base && request.headers().authorization) authorizations.push(request.headers().authorization);
      });
      page.on("websocket",socket=>{
        socket.on("framesent",event=>{
          try {
            const frame=JSON.parse(String(event.payload));
            if(frame.method==="connect")connectFrames.push(frame.params);
          } catch { /* websocket heartbeat */ }
        });
      });
      await page.goto(base+"/join");
      await page.evaluate(value=>localStorage.setItem("goclaw:auth",JSON.stringify({state:{token:value,userId:"system"},version:0})),fake);
      const form=page.locator("form").filter({has:page.locator('[name="password"]')});
      await form.getByLabel("Email",{exact:true}).fill(role+"@p0.test");
      await form.getByLabel("Mật khẩu",{exact:true}).fill("Isolated RBAC fixture 2026!");
      await form.getByRole("button",{name:"Đăng nhập",exact:true}).click();
      await page.getByRole("heading",{level:1}).waitFor();
      await page.waitForURL("**/work");
      assert.equal(await page.locator('nav a[href="/work/members"]').count(),role==="owner"?1:0,`${name}: menu members`);
      assert.equal(await page.locator('nav a[href="/work/report"]').count(),role==="owner"||role==="lead"?1:0,`${name}: report menu`);
      assert.equal(await page.locator('main a[href="/work/tasks/'+"b".repeat(32)+'"]').count(),role==="owner"||role==="b"?1:0,`${name}: task visibility`);
      await page.goto(base+"/login");
      await page.waitForURL("**/work");
      await page.getByRole("heading",{level:1}).waitFor();
      assert.equal(await page.locator("input[name='token']").count(),0);
      assert.equal(await page.evaluate(value=>Object.values(localStorage).some(item=>item.includes(value)),fake),false);
      assert.equal(authorizations.length,0);
      assert.ok(connectFrames.length);
      assert.ok(connectFrames.every(payload=>!payload.token));
      if (process.env.FADA_REMINDER_FIXTURE) {
        const reference=process.env.FADA_REMINDER_FIXTURE;
        await page.goto(base+"/channels?view=company");
        const response=await page.request.get(base+"/v1/fada/integrations");
        assert.equal(response.status(),role==="owner"?200:403);
        if(role==="owner"){
          const row=page.getByText(reference,{exact:false});
          await row.waitFor();
          await page.getByLabel("ID tin nhắn Telegram").fill("123");
          await page.getByRole("button",{name:"Xác nhận đã thấy tin"}).click();
          await row.waitFor({state:"hidden"});
          assert.ok(!(await (await page.request.get(base+"/v1/fada/integrations")).json()).reminders.length);
          console.log("PASS UI Owner: reconciled a fixture receipt and removed it from the pending list");
        }
      }
      await context.close();
      console.log(`PASS UI ${name}: role menu, job visibility, no bearer or persisted token`);
    }
    const visitor=await browser.newPage();
    await visitor.goto(base+"/overview");
    await visitor.waitForURL("**/join");
    assert.equal(await visitor.locator("input[name='token']").count(),0);
    console.log("PASS UI visitor: GoClaw route redirects to Fada login");
  } finally {
    await browser.close();
  }
})().catch(error=>{console.error(error.stack);process.exitCode=1;});
