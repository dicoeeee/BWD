import { test as base, expect, type Page } from "@playwright/test";
import { controls } from "./controls";

export const bundle = "../artifacts/acceptance/13-web-shell-overview-audit/rework-1";

export const test = base.extend({
  page: async ({ page, baseURL }, use) => {
    const failures: string[] = [];
    let consoleErrors = 0, pageErrors = 0, serverErrors = 0, overflow = 0;
    page.on("console", message => {
      if (message.type() === "error") {
        consoleErrors++;
        failures.push(message.text());
      }
    });
    page.on("pageerror", error => { pageErrors++; failures.push(error.stack ?? error.message); });
    page.on("response", response => {
      if (response.status() >= 500) {
        serverErrors++;
        failures.push(`${response.status()} ${response.url()}`);
      }
    });
    page.on("request", request => {
      const url = new URL(request.url());
      if (url.protocol.startsWith("http") && url.origin !== baseURL) failures.push("external " + url.href);
    });
    await use(page);
    if (!page.isClosed()) {
      overflow = await page.evaluate(() => Math.max(0, document.documentElement.scrollWidth - innerWidth));
      await layout(page);
    }
    console.log(`raw console.error=${consoleErrors} / pageerror=${pageErrors} / 5xx=${serverErrors} / overflow=${overflow}`);
    expect(failures).toEqual([]);
    expect(overflow).toBe(0);
  },
});

export async function layout(page: Page) {
  await page.evaluate(() => document.fonts.ready.then(() => undefined));
  await controls(page);
  expect(await page.evaluate(() => document.documentElement.scrollWidth - innerWidth)).toBe(0);
  // Measure in a single frame. Route changes can unmount an indexed locator between awaits.
  const boxes = await page.locator("main, header, aside, .card, dialog[open], canvas:visible")
    .evaluateAll(elements => elements.map(el => {
      const { left, right, width, height } = el.getBoundingClientRect();
      return { tag: el.tagName, left, right, width, height };
    }));
  for (const rect of boxes) {
    expect(rect.left).toBeGreaterThanOrEqual(0);
    expect(rect.right).toBeLessThanOrEqual(1441);
    expect(rect.width).toBeGreaterThan(0);
    expect(rect.height).toBeGreaterThan(0);
    if (rect.tag === "CANVAS") {
      expect(rect.width).toBeGreaterThan(100);
      expect(rect.height).toBeGreaterThan(100);
    }
  }
}

export async function capture(page: Page, slot: string) {
  await layout(page);
  await page.screenshot({ path: `${bundle}/${slot}.png`, animations: "disabled" });
}
