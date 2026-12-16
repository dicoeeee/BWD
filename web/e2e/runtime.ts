import { test as base, expect, type Page } from "@playwright/test";
import { controls } from "./controls";

export const bundle = "../artifacts/acceptance/13-web-shell-overview-audit/rework-1";

const negative = new WeakMap<Page, { url: string; status: 404 | 409; method: string }>();

// Opt in for exactly one observed network failure. Never suppress a console event.
export async function nativeError(page: Page, method: "PUT" | "POST", path: string, status: 404 | 409) {
  const response = await page.waitForResponse(r => {
    const url = new URL(r.url());
    return url.pathname + url.search === path && r.request().method() === method && r.status() === status;
  });
  expect(response.request().resourceType()).toBe("fetch");
  expect(negative.has(page)).toBe(false);
  negative.set(page, { url: response.url(), method, status });
  console.log("Native fetch", method, path, status);
  return response;
}

export const test = base.extend({
  page: async ({ page, baseURL }, use) => {
    const failures: string[] = [];
    const consoleErrors: { url: string; text: string; args: number }[] = [];
    const clientErrors: { url: string; method: string; status: number }[] = [];
    let pageErrors = 0, serverErrors = 0, overflow = 0;
    page.on("console", message => {
      if (message.type() === "error") {
        consoleErrors.push({ url: message.location().url, text: message.text(), args: message.args().length });
      }
    });
    page.on("pageerror", error => { pageErrors++; failures.push(error.stack ?? error.message); });
    page.on("response", response => {
      if (response.status() >= 500) {
        serverErrors++;
        failures.push(`${response.status()} ${response.url()}`);
      } else if (response.status() >= 400) {
        clientErrors.push({ url: response.url(), method: response.request().method(), status: response.status() });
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
    console.log(`raw console.error=${consoleErrors.length} / pageerror=${pageErrors} / 5xx=${serverErrors} / overflow=${overflow}`);
    const expected = negative.get(page);
    if (expected) {
      console.log("raw console events", JSON.stringify(consoleErrors));
      expect(clientErrors).toEqual([expected]);
      const status = expected.status === 404 ? "404 (Not Found)" : "409 (Conflict)";
      expect(consoleErrors).toEqual([{
        url: expected.url, args: 0, text: "Failed to load resource: the server responded with a status of " + status,
      }]);
      console.log("expected native resource errors=1 / unexpected console.error=0");
    } else {
      expect(consoleErrors).toEqual([]);
    }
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
