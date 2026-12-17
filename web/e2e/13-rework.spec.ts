import { expect, type Page } from "@playwright/test";
import type { Schema } from "../src/api/client";
import { humanRepository } from "../src/features/audit/repositories";
import { test, bundle, layout } from "./runtime";

async function compare(page: Page, name: string) {
  await page.evaluate(() => document.fonts.ready.then(() => undefined));
  await page.screenshot({ path: `${bundle}/after-${name}.png`, animations: "disabled" });
}

for (const [category, release, count] of [["分类待定", "rel-002", 6], ["history", "web-r1", 1]] as const) {
  test("P1-1 · week 46 drilldown " + category, async ({ page }) => {
    await page.goto("/overview?week_key=2026-W46&skill_id=ci-self-healing");
    await page.getByLabel("问题分类").selectOption(category);
    await page.getByLabel("发布版本").selectOption(release);
    await expect(page.locator(".page-head p")).toContainText(`共 ${count} 个自愈任务`);
    const reply = page.waitForResponse(r => new URL(r.url()).pathname === "/api/v1/audit/tasks");
    await page.getByText("查看任务").click();
    const r = await reply;
    const params = new URL(r.url()).searchParams;
    expect(params.get("date_from")).toBe("2026-11-09");
    expect(params.get("date_to")).toBe("2026-11-15");
    expect(params.get("release_id")).toBe(release);
    expect(params.get("primary_category")).toBe(category);
    expect(r.status()).toBe(200);
    const result: Schema["TaskPage"] = await r.json();
    console.log("W46", category, release, "weekly", count, "audit", result.total);
    await expect(page.locator(".panel-head")).toContainText(`共 ${result.total} 条`);
    await compare(page, category === "history" ? "history" : "unknown");
    expect(result.total).toEqual(count);
    await expect(page.locator("tbody tr")).toHaveCount(count);
    if (category === "history") {
      expect(result.items.map(t => t.healing_task_id)).toEqual(["web-stable"]);
      await page.getByLabel("主分类").fill("current");
      await page.getByRole("button", { name: "筛选" }).click();
      await expect(page.locator("tbody")).toContainText("web-change");
      await expect(page.locator("tbody tr")).toHaveCount(1);
    }
  });
}

async function human(page: Page, task: string) {
  await page.goto("/audit?task=" + task);
  await page.getByRole("button", { name: "人工 Diff" }).click();
  await expect(page.locator('[data-component="git-diff-view"], dialog pre:visible').first()).toBeVisible();
}

for (const grouped of [false, true]) {
  const sample = grouped ? "web-grouped" : "web-plain";
  test("P1-2 · full file boundaries and content " + sample, async ({ page }) => {
    await human(page, sample);
    const picker = page.getByLabel("变更文件");
    const files = [
      ["alpha-utils / notes.txt", "new-note", "old-note", "impostor.txt"],
      ["alpha-utils / added.txt", "added-only", "new-end"],
      ["alpha-utils / gone.txt", "deleted-only"],
    ];
    if (grouped) files.push(["alpha-core / notes.txt", "after-core", "before-core"]);
    const labels = await picker.locator("option").allTextContents();
    console.log(sample, "files", labels);
    await compare(page, sample);
    expect(labels).toHaveLength(files.length);
    expect(labels).toEqual(files.map(f => f[0]));
    const diff = page.locator('[data-component="git-diff-view"]');
    for (const [name, ...tokens] of files) {
      await picker.selectOption({ label: name });
      for (const token of tokens) await expect(diff).toContainText(token);
      for (const other of files.filter(f => f[0] !== name))
        for (const token of other.slice(1)) await expect(diff).not.toContainText(token);
    }
  });
}

test("P1-3 · MR in alpha-core with changes only in alpha-utils", async ({ page }) => {
  const response = page.waitForResponse(r => r.url().includes("/tasks/web-sibling?artifact=human_net_diff"));
  await human(page, "web-sibling");
  await expect(page.locator("dialog")).toContainText("alpha-core!web-sibling");
  await expect(page.locator('[data-component="git-diff-view"]')).toContainText("testRelease");
  await compare(page, "sibling");
  await expect(page.getByLabel("变更文件").locator("option")).toHaveText("alpha-utils / pom.xml");
  const { mr_backfill: mr }: Schema["TaskDetail"] = await (await response).json();
  expect(mr?.repo_id).toBe("alpha-core");
  expect(humanRepository({ ...mr!, human_modified_files: [] }, "pom.xml")).toBe("alpha-utils");
  expect(humanRepository({ ...mr!, repo_diff_ranges: [] }, "pom.xml")).toBe("alpha-utils");
  expect(humanRepository({ ...mr!, repo_diff_ranges: [], human_modified_files: [] }, "pom.xml")).toBeUndefined();
});

test("P1-4 · date filter stays inside audit workspace", async ({ page }) => {
  await page.goto("/audit?date_from=2026-11-09&date_to=2026-11-15");
  const dates = page.getByRole("button", { name: /2026-11-09 至 2026-11-15 UTC/ });
  await expect(dates).toBeVisible();
  await expect(page.locator("tbody tr")).toHaveCount(10);
  await compare(page, "dates");
  await layout(page);
  await dates.click();
  await expect(page).not.toHaveURL(/date_from|date_to/);
});

test("P1-4 · concurrent UUID releases preserve KB and deep links", async ({ page }) => {
  const response = page.waitForResponse(r => r.url().includes("/releases/active"));
  await page.goto("/overview?skill_id=all");
  const active: Schema["Active"] = await (await response).json();
  const ids = active.skills.filter(s => /^rel-[0-9a-f]{32}$/.test(s.release_id ?? ""));
  expect(ids.length).toBe(2);
  await expect(page.locator("canvas")).toBeVisible();
  await expect(page.locator(".versions a")).toHaveCount(3);
  await expect(page.locator(".versions > span")).toContainText(active.snapshot_id!.slice(0, 10));
  await compare(page, "releases");
  await layout(page);
  for (const s of ids) {
    const link = page.locator(`.versions a[href*="${s.release_id}"]`);
    await expect(link).toHaveAttribute("title", new RegExp(s.release_id!));
    await expect(link).toHaveAttribute("href",
      `/evaluation?tab=releases&release_id=${s.release_id}&skill_id=${s.skill_id}`);
  }
  await page.locator(`.versions a[href*="${ids[0].release_id}"]`).click();
  await expect(page.getByTestId("selected-release")).toHaveText(ids[0].release_id!);
  expect(new URL(page.url()).searchParams.get("release_id")).toBe(ids[0].release_id);
  expect(new URL(page.url()).searchParams.get("skill_id")).toBe(ids[0].skill_id);
});
