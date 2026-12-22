import { expect } from "@playwright/test";
import { button, headers, live } from "./kb_support";
import { test } from "./runtime";
import type { Schema } from "../src/api/client";

const skill_id = "ci-self-healing";
const path = "/api/v1/workbench/proposals";

test("15 · 多入口 Skill 预检阻断后只能编辑复检或驳回", async ({ page }) => {
  const configs = await page.request.get("/api/v1/workbench/configs", { headers, params: { skill_id } });
  const files: Schema["ConfigFile"][] = await configs.json();
  const entry = files.find(f => f.path.endsWith("/SKILL.md"))!;
  const reply = await page.request.post(path, { headers, data: {
    skill_id, target_repo: entry.target_repo, target_files: [entry.path], base_version: entry.base_version,
    revision_reason: "校验入口约束",
    git_diff_text: [
      "--- a/" + entry.path, "+++ b/" + entry.path, "@@ -5,3 +5,3 @@", " ", "-# 构建排错", "+# MR-only", " ", "",
    ].join("\n"),
  } });
  const blocked: Schema["ProposalView"] = await reply.json();
  expect(blocked.status).toBe("s8a_blocked");
  await page.goto("/workbench?tab=proposals&proposal_id=" + blocked.proposal_id);
  await expect(page.getByText("S8a · s8a_blocked")).toBeVisible();
  await expect(button(page, "采纳")).toBeDisabled();
  await expect(button(page, "编辑后采纳")).toBeEnabled();
  await expect(button(page, "驳回")).toBeEnabled();
});

test("15 · KB 热修复标注来源 Skill，按生效快照读取基线并渲染 Diff", async ({ page }) => {
  const repo = "bwd-kb-shared";
  const pin = (await live(page)).repo_commits[repo].commit_sha;
  await page.goto("/workbench?tab=proposals");
  await button(page, "新建紧急热修复").click();
  const modal = page.getByRole("dialog");
  await modal.getByLabel("热修复文件").selectOption("-1");
  await modal.getByLabel("仓库", { exact: true }).fill(repo);
  await modal.getByLabel("目标文件").fill("cases/build/dependency-resolution/CASE-0001.md");
  await modal.getByLabel("基线版本").fill(pin);
  await modal.getByLabel("修订原因").fill("核实仓库协议");
  const rationale = "该案例缺少使用前提，值班人员无法判断是否适用于当前版本。";
  await modal.getByLabel("修改理由").fill(rationale);
  const saved = page.waitForResponse(r => r.url().endsWith(path) && r.request().method() === "POST");
  await button(page, "创建建议并运行 S8a").click();
  const result = await saved;
  expect(result.status(), await result.text()).toBe(200);
  const p: Schema["ProposalView"] = await result.json();
  expect(p).toMatchObject({ skill_id, target_repo: repo, base_version: pin, improvement_layer: "bwd_knowledge" });
  await expect(page.getByLabel("选择建议")).toHaveValue(p.proposal_id);
  await expect(page.getByText("来源 Skill", { exact: false })).toContainText(skill_id);
  await expect(page.getByRole("region", { name: "修改理由与依据" })).toContainText(rationale);
  await expect(page.getByRole("region", { name: "问题现象" })).toContainText("没有可核对的现场任务");
  await expect(page.getByRole("region", { name: "拟议改动" })).toContainText("核实仓库协议");
  await expect(page.locator('[data-component="git-diff-view"]')).toContainText("核实仓库协议");
});
