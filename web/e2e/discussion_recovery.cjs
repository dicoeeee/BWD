// The opt-in real acceptance uses this browser to retry the interrupted fourth turn.
const { chromium, expect } = require("@playwright/test");

(async () => {
  const browser = await chromium.launch();
  try {
    const page = await browser.newPage({ viewport: { width: 1440, height: 900 } });
    const errors = { console: 0, page: 0, http: 0, overflow: 0 };
    page.on("console", msg => { if (msg.type() === "error") errors.console++; });
    page.on("pageerror", () => { errors.page++; });
    page.on("response", response => { if (response.status() >= 400) errors.http++; });
    await page.goto(process.argv[2]);
    const turns = page.getByRole("region", { name: "研判对话" }).locator("article");
    await expect(turns).toHaveCount(4);
    const last = turns.last();
    await expect(last).toContainText("已中断");
    await last.getByRole("button", { name: "重试本轮" }).click();
    await expect(last).toContainText("已从可见记录重建", { timeout: 210000 });
    await expect(last).toContainText("11");
    await page.reload();
    await expect(turns).toHaveCount(4);
    await expect(last).toContainText("已从可见记录重建");
    errors.overflow = await page.evaluate(() => document.documentElement.scrollWidth - innerWidth);
    expect(errors).toEqual({ console: 0, page: 0, http: 0, overflow: 0 });
    process.stdout.write(JSON.stringify({ turns: 4, retried_in_browser: true, errors }));
  } finally {
    await browser.close();
  }
})().catch(error => { console.error(error); process.exitCode = 1; });
