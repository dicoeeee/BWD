import { test as base, expect, type Page } from "@playwright/test";
import { BrowserErrors, type ConsoleError, type HttpError } from "./browser-errors";
import { controls } from "./controls";

export const bundle = "../artifacts/acceptance/13-web-shell-overview-audit/rework-1";

const errors = new WeakMap<Page, BrowserErrors>();

// Opt in for exactly one observed network failure. Never suppress a console event.
export async function nativeError(page: Page, method: "PUT" | "POST" | "PATCH", path: string, status: 404 | 409) {
  const url = errors.get(page)!.declare(method, path, status);
  const response = await page.waitForResponse(r =>
    r.url() === url && r.request().method() === method && r.status() === status);
  expect(response.request().resourceType()).toBe("fetch");
  console.log("Native fetch", method, url, status);
  return response;
}

export const test = base.extend({
  page: async ({ page, baseURL }, use) => {
    const guard = new BrowserErrors(baseURL!);
    errors.set(page, guard);
    const failures: string[] = [];
    const consoleErrors: ConsoleError[] = [];
    const clientErrors: HttpError[] = [];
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
        clientErrors.push({ url: response.url(), method: response.request().method(),
          status: response.status(), resource: response.request().resourceType() });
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
    if (clientErrors.length) console.log("raw HTTP 4xx", JSON.stringify(clientErrors));
    if (consoleErrors.length) console.log("raw console events", JSON.stringify(consoleErrors));
    guard.verify(clientErrors, consoleErrors);
    if (clientErrors.length) console.log("expected native resource errors=1 / unexpected console.error=0");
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

export async function capture(page: Page, slot: string, folder = bundle) {
  errors.get(page)!.officialScreenshot();
  await layout(page);
  expect(page.viewportSize()).toEqual({ width: 1440, height: 900 });
  await page.screenshot({ path: `${folder}/${slot}.png`, animations: "disabled" });
}
