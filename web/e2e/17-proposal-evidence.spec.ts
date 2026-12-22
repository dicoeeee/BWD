import { expect } from "@playwright/test";
import { capture, test } from "./runtime";
import { headers } from "./kb_support";
import type { Schema } from "../src/api/client";
import { citedRound } from "../src/features/workbench/reviewEvidence";

const url = "/workbench?skill_id=ci-self-healing&tab=proposals&owner_skill=ci-self-healing&proposal_id=demo-11-profile&week_key=2026-W48";
const folder = "../artifacts/acceptance/17-workbench-improvements/rework-2";

test("17 · 从问题现象和案例判断工具链提案的证据缺口", async ({ page }) => {
  await page.goto(url);
  await expect(page.getByRole("heading", { name: "调整工具链失败的默认处置方式" })).toBeVisible();
  if (process.env.BWD_WB17_REPRO === "before") await capture(page, "before-proposal-review", folder);
  const problem = page.getByRole("region", { name: "问题现象" });
  await expect(problem).toContainText("ERR_PNPM_LOCKFILE_BREAKING_CHANGE");
  await expect(problem).toContainText("pnpm 8");
  await problem.getByText("查看现场处理记录", { exact: true }).click();
  await expect(problem.getByText("实际改动", { exact: true }).locator("..")).toContainText("candidate.diff");
  await expect(problem.getByText("处置依据", { exact: true }).locator("..")).toContainText("pnpm@9.15.0");
  await problem.getByText("查看现场处理记录", { exact: true }).click();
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

test("17 · 混合查库记录只将可识别的命中条目列为现场引用", async ({ page }) => {
  const path = "/api/v1/workbench/proposals";
  const rows: Schema["ProposalView"][] = await (await page.request.get(path, { headers, params: { skill_id: "ci-self-healing" } })).json();
  const profile = rows.find(row => row.proposal_id === "demo-11-profile")!;
  const alpha = rows.find(row => row.proposal_id === "demo-11-spec")!.evidence_cards[0];
  const beta = profile.evidence_cards[0];
  const saved = await page.request.post(path, { headers, data: {
    skill_id: profile.skill_id, target_repo: profile.target_repo, base_version: profile.base_version,
    target_files: profile.target_files, git_diff_text: profile.git_diff_text,
    revision_reason: "两项现场记录的范围核对", evidence_card_ids: [alpha.card_id, beta.card_id],
  } });
  expect(saved.status(), await saved.text()).toBe(200);
  const proposal: Schema["ProposalView"] = await saved.json();
  await page.goto(url.replace("demo-11-profile", proposal.proposal_id));
  await page.getByLabel("选择现场证据").selectOption(alpha.card_id);
  await page.getByLabel("选择引用轮次").selectOption({ label: "第 2 轮" });
  const cases = page.getByRole("region", { name: "案例参考" });
  const cited = cases.getByText("现场引用", { exact: true }).locator("..");
  await expect(cited).toContainText("wiki-build-policy · r3");
  await expect(cited).not.toContainText("kb-empty");
  await expect(cases).toContainText("未命中案例");
  await expect(cases).toContainText("仅记录来源");
  await expect(cases).toContainText("命中 2 条，未记录具体条目");
  const basis = page.getByRole("region", { name: "修改理由与依据" });
  await expect(basis.getByText(/本轮并存分类/)).toContainText("build/toolchain");
  await expect(basis).not.toContainText("本轮分类与拟改规则不符");
  await page.getByLabel("选择现场证据").selectOption(beta.card_id);
  await expect(basis).toContainText("本轮分类与拟改规则不符");
  await expect(cases).toContainText("本轮未查询案例库");
  await page.getByLabel("选择现场证据").selectOption(alpha.card_id);
  await expect(page.getByLabel("选择引用轮次")).toHaveValue("1");
});

test("17 · 可见证据变化后按卡片与轮次标识定位", () => {
  const a = { card_id: "a", round_numbers: [1, 4] }, b = { card_id: "b", round_numbers: [2, 4] };
  const selected = { cardId: "b", roundNo: 4 };
  expect(citedRound([b, a], selected)).toEqual({ card: b, roundNo: 4 });
  expect(citedRound([a], selected)).toEqual({ card: a, roundNo: 1 });
  expect(citedRound([{ ...b, round_numbers: [2] }], selected).roundNo).toBe(2);
  expect(citedRound([], selected).card).toBeUndefined();
});
