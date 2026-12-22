import { expect } from "@playwright/test";
import { capture, test } from "./runtime";

const url = "/workbench?skill_id=ci-self-healing&tab=proposals&owner_skill=ci-self-healing&proposal_id=demo-11-profile&week_key=2026-W48";
const folder = "../artifacts/acceptance/17-workbench-improvements/rework-2";

test("17 · 从问题现象和案例判断工具链提案的证据缺口", async ({ page }) => {
  await page.goto(url);
  await expect(page.getByRole("heading", { name: "调整工具链失败的默认处置方式" })).toBeVisible();
  if (process.env.BWD_WB17_REPRO === "before") await capture(page, "before-proposal-review", folder);
  const problem = page.getByRole("region", { name: "问题现象" });
  await expect(problem).toContainText("ERR_PNPM_LOCKFILE_BREAKING_CHANGE");
  await expect(problem).toContainText("pnpm 8");
  const change = page.getByRole("region", { name: "拟议改动" });
  await expect(change).toContainText("build/toolchain");
  await expect(change).toContainText("按策略禁止自动修复");
  await expect(change).toContainText("按标准流程修复并验证");
  const basis = page.getByRole("region", { name: "修改理由与依据" });
  await expect(basis).toContainText("build/dependency-resolution");
  await expect(basis).toContainText("成功对照");
  const cases = page.getByRole("region", { name: "案例参考" });
  await expect(cases).toContainText("本轮未查询案例库");
  const example = cases.getByRole("link", { name: /Gradle 守护进程沿用了旧 JDK/ });
  await expect(example).toBeVisible();
  await expect(page.getByRole("button", { name: "采纳", exact: true })).toBeDisabled();
  await expect(page.getByLabel("确认引用这两个样本版本")).toHaveCount(0);
  for (const region of [problem, change, basis, cases]) await expect(region.getByRole("heading")).toBeInViewport();
  await expect(problem.getByRole("link")).toHaveAttribute("href", /task=demo-beta&focus_round=1/);
  await capture(page, "after-proposal-review", folder);
  const samples = page.getByRole("region", { name: "评测样本确认" });
  await samples.getByRole("button", { name: "查看受影响的评测样本" }).click();
  const confirmation = samples.getByLabel("确认引用这两个样本版本");
  await expect(confirmation).toHaveCount(48);
  await confirmation.first().check();
  await samples.getByLabel("候选版本").nth(1).fill("19");
  await samples.getByRole("button", { name: "收起样本" }).click();
  await expect(samples).toContainText("已确认 1 / 48");
  await expect(page.getByRole("button", { name: "采纳", exact: true })).toBeDisabled();
  await samples.getByRole("button", { name: "查看受影响的评测样本" }).click();
  await expect(confirmation.first()).toBeChecked();
  await expect(samples.getByLabel("候选版本").nth(1)).toHaveValue("19");
  await samples.getByRole("button", { name: "收起样本" }).click();
  await example.click();
  await expect(page).toHaveURL(/snapshot_id=.*node_ref=.*CASE-0003/);
  await expect(page.getByRole("heading", { name: "Gradle 守护进程沿用了旧 JDK" })).toBeVisible();
});

test("17 · 切换提案只显示该轮记载的案例和实际变更", async ({ page }) => {
  await page.goto(url);
  await page.getByLabel("选择建议").selectOption("demo-11-spec");
  const cases = page.getByRole("region", { name: "案例参考" });
  await expect(cases).toContainText("企业 Wiki · wiki-alpha · r1");
  await expect(cases).not.toContainText("本轮未查询案例库");
  await expect(page.getByRole("region", { name: "拟议改动" })).toContainText("SKILL.md");
  await expect(page.getByRole("region", { name: "修改理由与依据" })).not.toContainText("build/dependency-resolution");
  await page.getByRole("region", { name: "问题现象" }).getByRole("link").click();
  await expect(page).toHaveURL(/task=demo-alpha&focus_round=1/);
  await expect(page.getByTestId("round-1")).toBeVisible();
});
