const assert = require("node:assert/strict");
const { chromium } = require(process.env.FADA_PLAYWRIGHT || "playwright");

const origin = process.env.FADA_TEST_ORIGIN || "http://localhost:14659";
const email = "reset-owner@example.invalid";
const token = "A".repeat(43);
const password = "Fada browser fixture new password";

(async () => {
  const browser = await chromium.launch({ executablePath: process.env.FADA_TEST_BROWSER });
  try {
    const page = await browser.newPage();
    const manual = process.env.FADA_RESET_MANUAL === "1";
    await page.goto(`${origin}/join/reset-password${manual ? "" : `#${token}`}`);
    if (manual) {
      await page.getByLabel("Mã trong email đặt lại mật khẩu").fill(token);
    }
    assert.equal(await page.locator('input[name="key"]').inputValue(), token);
    assert.equal(new URL(page.url()).hash, "");
    await page.getByLabel("Mật khẩu mới", { exact: true }).fill(password);
    const confirmation = page.getByLabel("Nhập lại mật khẩu mới", { exact: true });
    if (manual) {
      await confirmation.fill(`${password} mismatch`);
      assert.equal(await confirmation.evaluate(input => input.validationMessage), "Hai ô mật khẩu chưa giống nhau.");
    }
    await confirmation.fill(password);
    const post = page.waitForResponse(response => response.request().method() === "POST");
    await page.getByRole("button", { name: "Đặt lại mật khẩu" }).click();
    const response = await post;
    const header = await response.request().headerValue("origin");
    if (process.env.FADA_RESET_REPRO === "1") {
      assert.equal(header, "null");
      assert.equal(response.status(), 403);
      await page.getByRole("heading", { name: "Không thể gửi biểu mẫu" }).waitFor();
      console.log("Reproduced: browser sends Origin null and Portal rejects the reset form");
      return;
    }
    assert.equal(header, origin);
    if (process.env.FADA_RESET_EXPIRED === "1") {
      assert.equal(response.status(), 403);
      await page.getByText("Link đã hết hạn hoặc đã được dùng. Hãy yêu cầu link mới.").waitFor();
      console.log("PASS production browser submits the form and invalid tokens are rejected by token validation");
      return;
    }
    assert.equal(response.status(), 303);
    await page.getByText("Đã đặt lại mật khẩu. Hãy đăng nhập bằng mật khẩu mới.").waitFor();
    const login = async (value) => {
      const form = page.locator("form").filter({ has: page.locator('input[name="password"]') });
      await form.getByLabel("Email", { exact: true }).fill(email);
      await form.getByLabel("Mật khẩu", { exact: true }).fill(value);
      const submitted = page.waitForResponse(r => r.request().method() === "POST");
      await form.getByRole("button", { name: "Đăng nhập", exact: true }).click();
      return (await submitted).status();
    };
    assert.equal(await login("Fada browser fixture old password"), 403);
    await page.goto(`${origin}/join`);
    assert.equal(await login(password), 303);
    const session = await page.request.get(`${origin}/v1/fada/session`);
    assert.equal((await session.json()).role, "owner");
    assert.equal((await page.request.post(`${origin}/join/reset-password`, {
      headers: { Origin: origin }, form: { key: token, new: password, confirm: password },
    })).status(), 403);
    console.log("PASS browser resets Owner password, rejects old password and reused link, and signs in with the new password");
  } finally {
    await browser.close();
  }
})().catch(error => { console.error(error.message); process.exitCode = 1; });
