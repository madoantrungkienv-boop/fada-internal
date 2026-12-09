const { chromium } = require(process.env.FADA_PLAYWRIGHT || "playwright");
const assert = require("node:assert/strict");
const base = process.env.FADA_TEST_ORIGIN || "http://localhost:14647";

async function login(browser, role) {
  const context = await browser.newContext();
  const page = await context.newPage();
  await page.goto(base+"/join");
  const form = page.locator("form").filter({has:page.locator("[name=password]")});
  await form.getByLabel("Email",{exact:true}).fill(role+"@p0.test");
  await form.getByLabel("Mật khẩu",{exact:true}).fill("Isolated RBAC fixture 2026!");
  await form.getByRole("button",{name:"Đăng nhập",exact:true}).click();
  await page.waitForURL("**/work");
  return page;
}

(async()=>{
  const browser=await chromium.launch({headless:true,executablePath:process.env.FADA_TEST_BROWSER});
  try {
    const lead=await login(browser,"lead");
    const member=await login(browser,"a");
    await lead.getByRole("heading",{name:"Bảng công việc",exact:true}).waitFor();
    await lead.getByRole("heading",{name:"Quá hạn",exact:true}).waitFor();
    await lead.getByRole("heading",{name:"Chờ duyệt",exact:true}).first().waitFor();
    await member.getByRole("heading",{name:"Việc của tôi",exact:true}).waitFor();
    if(process.env.FADA_COMPANY_BROWSER){
      for(const label of ["Chat","Agent","Skill","Memory","Vault","Teams"]){
        await member.getByRole("navigation").getByRole("link",{name:label,exact:true}).waitFor();
      }
      await member.getByRole("navigation").getByRole("link",{name:"Memory",exact:true}).click();
      await member.getByRole("heading",{name:"Bộ nhớ cá nhân",exact:true}).waitFor();
      await member.getByLabel("Tiêu đề",{exact:true}).fill("Nháp riêng của Member");
      await member.getByLabel("Nội dung",{exact:true}).fill("Bộ nhớ thử nghiệm");
      await member.getByRole("button",{name:"Lưu",exact:true}).click();
      await member.getByRole("heading",{name:"Nháp riêng của Member",exact:true}).waitFor();
      await member.goto(base+"/work");
    }
    assert.equal(await member.getByText("Tạo và giao việc",{exact:true}).count(),0);

    await lead.getByText("Tạo và giao việc",{exact:true}).click();
    const title="Daily workspace " + Date.now();
    await lead.getByLabel("Tên công việc").fill(title);
    await lead.getByLabel("Brief và yêu cầu bàn giao").fill("Viết kết quả theo brief thử nghiệm");
    await lead.getByLabel("Người phụ trách").selectOption("a@p0.test");
    await lead.getByLabel("Hạn tại Việt Nam").fill("2025-01-01T10:00");
    await lead.getByRole("button",{name:"Giao việc",exact:true}).click();
    await lead.waitForURL("**/work/tasks/*");
    const task=lead.url();
    await lead.goto(base+"/work");
    await lead.getByRole("heading",{name:"Quá hạn",exact:true}).waitFor();
    await lead.getByRole("link",{name:new RegExp(title)}).first().waitFor();

    await member.goto(task);
    await member.getByRole("heading",{name:"Brief và tài liệu"}).waitFor();
    await member.getByText("Viết kết quả theo brief thử nghiệm").waitFor();
    await member.getByRole("button",{name:"Nhận việc",exact:true}).click();
    await member.getByText("Đang làm",{exact:true}).waitFor();
    await member.getByText("Kết nối model để dùng agent",{exact:true}).click();
    await member.getByLabel("Khóa OpenAI API").waitFor();
    await member.getByRole("button",{name:"Đăng nhập bằng OpenRouter"}).waitFor();
    await member.getByLabel("Kết quả hoặc link bàn giao").fill("Bản nộp thủ công");
    if(process.env.FADA_COMPANY_BROWSER){
      await member.getByRole("button",{name:"Lưu nháp",exact:true}).click();
      await member.getByText("Đã lưu.",{exact:true}).waitFor();
      await member.reload();
      assert.equal(await member.getByLabel("Kết quả hoặc link bàn giao").inputValue(),"Bản nộp thủ công");
    }
    await member.getByRole("button",{name:"Nộp kết quả",exact:true}).click();
    await member.getByText("Chờ duyệt",{exact:true}).waitFor();
    assert.equal(member.url(),task);

    await lead.reload();
    await lead.getByRole("button",{name:/^Chờ duyệt · /}).click();
    await lead.getByRole("link",{name:new RegExp(title)}).click();
    await lead.getByLabel("Nhận xét",{exact:true}).fill("Cập nhật tiêu đề");
    await lead.getByRole("button",{name:"Yêu cầu sửa"}).click();
    await lead.getByText("Cần sửa",{exact:true}).first().waitFor();
    await member.reload();
    await member.getByLabel("Kết quả hoặc link bàn giao").fill("Bản nộp thủ công đã sửa");
    await member.getByRole("button",{name:"Nộp kết quả",exact:true}).click();
    await member.getByText("Chờ duyệt",{exact:true}).waitFor();
    await lead.reload();
    await lead.getByRole("button",{name:"Duyệt kết quả"}).click();
    await lead.getByText("Đã duyệt",{exact:true}).first().waitFor();
    console.log("PASS Lead and Member daily workflow including manual submission without a model");
  } finally { await browser.close(); }
})().catch(error=>{ console.error(error.stack); process.exitCode=1; });
