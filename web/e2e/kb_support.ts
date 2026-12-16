import { expect, type Page } from "@playwright/test";
import { layout } from "./runtime";
import type { Schema } from "../src/api/client";

export const graph = (p: Page) => p.getByTestId("main-graph");
export const drawer = (p: Page) => p.getByRole("dialog", { name: "节点详情" });
export const button = (p: Page, name: string) => p.getByRole("button", { name, exact: true });
export async function settled(page: Page) {
  await page.evaluate(() => document.fonts.ready.then(() => undefined));
  await expect(graph(page).locator('[data-settled="true"]')).toBeVisible();
  await expect(graph(page).locator("canvas")).toHaveCount(1);
  await expect(graph(page).locator("[data-node-ref]").first()).toBeAttached();
  await layout(page);
}

export async function hit(page: Page, ref: string, twice = false) {
  await settled(page);
  const node = graph(page).locator(`[data-node-ref="${ref}"]`);
  const position = await node.evaluate(el => ({ x: Number(el.getAttribute("data-x")), y: Number(el.getAttribute("data-y")) }));
  await graph(page).locator("canvas").click({ position, clickCount: twice ? 2 : 1 });
}

export const headers = { "X-BWD-User": "reviewer" };

export async function live(page: Page) {
  const snapshots: Schema["Snapshot"][] = await (await page.request.get("/api/v1/kb/snapshots", { headers })).json();
  return snapshots.find(s => s.is_active_release)!;
}

export async function build(page: Page, snapshot: Schema["Snapshot"], repo: string, sha: string) {
  const pins = Object.fromEntries(Object.entries(snapshot.repo_commits).map(([key, pin]) => [key, pin.commit_sha]));
  const result = await page.request.post("/api/v1/kb/snapshots/build", { headers, data: { repo_commits: { ...pins, [repo]: sha } } });
  expect(result.status()).toBe(200);
  return await result.json() as Schema["Snapshot"];
}

export async function publish(page: Page, from: string, to: string, fields: Partial<Schema["Publish"]>) {
  const result = await page.request.post("/api/v1/releases", { headers,
    data: { expected_old_snapshot_id: from, target_snapshot_id: to, ...fields } });
  console.log("Release", fields.release_kind, result.status(), from, "→", to);
  expect(result.status(), await result.text()).toBe(200);
  expect((await live(page)).snapshot_id).toBe(to);
}
