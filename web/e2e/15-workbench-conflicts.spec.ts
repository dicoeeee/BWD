import { expect, type Page } from "@playwright/test";
import type { Schema } from "../src/api/client";
import { button, headers } from "./kb_support";
import { layout, nativeError, test } from "./runtime";

const main = "ci-self-healing";
const wb = "/api/v1/workbench";
const registry = "/api/v1/skills";
const shot = async (page: Page, name: string) => {
  await layout(page);
  await page.screenshot({
    path: "../artifacts/acceptance/15-web-workbench/rework-2/" + name + ".png",
    animations: "disabled",
  });
};

async function pending(page: Page, reason: string): Promise<Schema["ProposalView"]> {
  const config = await page.request.get(wb + "/configs", { headers, params: { skill_id: main } });
  const files: Schema["ConfigFile"][] = await config.json();
  const file = files.find(f => f.path === "case-source.md")!;
  const created = await page.request.post(wb + "/proposals", { headers, data: {
    skill_id: main, target_repo: file.target_repo, target_files: [file.path],
    base_version: file.base_version, revision_reason: reason,
  } });
  expect(created.status()).toBe(200);
  const p = await created.json();
  expect(p.status).toBe("pending_review");
  await page.goto("/workbench?tab=proposals&proposal_id=" + p.proposal_id);
  await expect(button(page, "采纳")).toBeEnabled();
  return p;
}

async function decide(page: Page, p: Schema["ProposalView"], action: "edit" | "approve") {
  const saved = page.waitForResponse(r => r.url().endsWith(wb + "/proposals/" + p.proposal_id + "/review"));
  await button(page, action === "edit" ? "重新运行 S8a" : "采纳").click();
  const response = await saved;
  expect(response.status(), await response.text()).toBe(200);
  const body = response.request().postDataJSON();
  expect(body).toMatchObject({ action, skill_id: main,
    expected_diff_sha256: p.diff_sha256, expected_s8a_receipt_id: p.s8a_receipt_id });
  if (action === "edit") expect(body.git_diff_text).toEqual(p.git_diff_text);
  const result: Schema["ProposalView"] = await response.json();
  expect(result.status).toBe(action === "edit" ? "pending_review" : "approved");
  return result;
}

test("15 · 409 抽检 · 重新归因后按同一卡刷新并提交新摘要", async ({ page }) => {
  const id = "trend-up-3-0";
  const skill_id = main + "-local";
  const read = () => page.waitForResponse(r => r.url().includes(wb + "/audit-sample?"));
  const first = read();
  await page.goto("/workbench?tab=sampling&skill_id=" + skill_id);
  const initial: Schema["AuditSample"] = await (await first).json();
  const card = initial.items.find(c => c.healing_task_id === id)!;
  expect(card.human_audit_accurate).toBeNull();
  await page.locator("button").filter({ hasText: id }).click();
  await expect(page.getByRole("link", { name: id })).toBeVisible();
  await page.getByLabel("抽检原因").fill("待核对旧证据");
  const replay = await page.request.post(wb + "/pipeline/run", { headers, data: { skill_id, week_key: "2026-W44" } });
  expect(replay.status(), await replay.text()).toBe(200);
  const path = wb + "/audit-sample/" + card.card_id;
  const rejected = nativeError(page, "POST", path, 409);
  await button(page, "归因有误").click();
  expect((await rejected).request().postDataJSON().expected_analysis_digest).toBe(card.analysis_digest);
  await expect(page.getByRole("alert")).toContainText("Attribution changed");
  await layout(page);
  const next = read();
  await button(page, "刷新数据").click();
  const current: Schema["AuditSample"] = await (await next).json();
  const refreshed = current.items.find(c => c.card_id === card.card_id)!;
  expect(refreshed.human_audit_accurate).toBeNull();
  expect(refreshed.analysis_digest).toBeTruthy();
  expect(refreshed.analysis_digest).not.toBe(card.analysis_digest);
  await expect(page.getByRole("link", { name: id })).toBeVisible();
  await expect(page.getByText("JDK 21 toolchain unavailable")).toBeVisible();
  await expect(page.getByLabel("抽检原因")).toHaveValue("");
  const retry = page.waitForResponse(r => r.url().endsWith(path));
  await button(page, "归因准确").click();
  const response = await retry;
  expect(response.status()).toBe(200);
  expect(response.request().postDataJSON()).toMatchObject({
    skill_id, expected_analysis_digest: refreshed.analysis_digest, human_audit_accurate: true,
  });
  await expect(page.getByText("已保存本次抽检")).toBeVisible();
  await shot(page, "after-grade");
  console.log("Audit same card, changed digest, retry", response.status());
});

test("15 · 409 采纳 · 并发编辑后刷新 Diff，用新回执采纳", async ({ page }) => {
  const p = await pending(page, "核实编译版本");
  const path = wb + "/proposals/" + p.proposal_id + "/review";
  const peer = await page.request.post(path, { headers, data: {
    action: "edit", skill_id: main, expected_diff_sha256: p.diff_sha256,
    expected_s8a_receipt_id: p.s8a_receipt_id,
    git_diff_text: p.git_diff_text.replace(p.title, "复核更新后的编译版本"),
  } });
  expect(peer.status()).toBe(200);
  const current: Schema["ProposalView"] = await peer.json();
  expect(current.diff_sha256).not.toBe(p.diff_sha256);
  expect(current.s8a_receipt_id).not.toBe(p.s8a_receipt_id);
  const rejected = nativeError(page, "POST", path, 409);
  await button(page, "采纳").click();
  expect((await rejected).request().postDataJSON()).toMatchObject({
    expected_s8a_receipt_id: p.s8a_receipt_id, expected_diff_sha256: p.diff_sha256,
  });
  await expect(page.getByRole("alert")).toContainText("提交冲突");
  await layout(page);
  await button(page, "刷新数据").click();
  await expect(page.locator('[data-component="git-diff-view"]')).toContainText("复核更新后的编译版本");
  await decide(page, current, "approve");
  await expect(button(page, "重新运行 S8a")).toBeVisible();
  await shot(page, "after-approval");
  console.log("Approval refreshed Diff and receipt, retry 200");
});

test("15 · 409 绑定 · 并发停用后旧表单只发变更字段，刷新重审保持停用", async ({ page }) => {
  const id = "demo-11b-version-repo";
  const target = "alpha-core-version";
  const path = registry + "/" + target + "/bindings/" + id;
  const read = page.waitForResponse(r => r.url().endsWith(registry + "/" + target + "/bindings"));
  await page.goto("/workbench?tab=config&skill_id=" + target);
  const list: Schema["BindingView"][] = await (await read).json();
  const original = list.find(row => row.binding_id === id)!;
  expect(original.status).toBe("active");
  await button(page, "编辑绑定").click();
  const input = page.getByLabel("仓库 ID", { exact: true });
  await input.fill("alpha-core-2");
  const peer = await page.request.patch(path, { headers, data: { status: "inactive" } });
  expect(peer.status()).toBe(200);
  const disabled: Schema["BindingView"] = await peer.json();
  const rejected = nativeError(page, "PATCH", path, 409);
  await button(page, "保存绑定").click();
  const body = (await rejected).request().postDataJSON();
  expect(body).toEqual({ repo_id: "alpha-core-2", expected_updated_at: original.updated_at });
  await expect(page.getByRole("alert")).toContainText("提交冲突");
  await shot(page, "binding-conflict");
  await button(page, "刷新数据").click();
  await expect(page.getByLabel("绑定状态")).toHaveValue("inactive");
  await expect(input).toHaveValue("alpha-core");
  await input.fill("alpha-core-2");
  const retry = page.waitForResponse(r => r.url().endsWith(path));
  await button(page, "保存绑定").click();
  const response = await retry;
  expect(response.status()).toBe(200);
  expect(response.request().postDataJSON()).toEqual({ repo_id: "alpha-core-2", expected_updated_at: disabled.updated_at });
  expect(await response.json()).toMatchObject({ repo_id: "alpha-core-2", status: "inactive" });
  await expect(page.getByRole("dialog")).toHaveCount(0);
  for (const repo of ["alpha-core", "alpha-core-2"]) {
    await page.getByLabel("产品", { exact: true }).fill("alpha");
    await page.getByLabel("项目", { exact: true }).fill("core");
    await page.getByLabel("仓库", { exact: true }).fill(repo);
    const winner = page.waitForResponse(r => r.url().includes(registry + "/resolve?"));
    await button(page, "解析测试").click();
    expect(await (await winner).json()).toMatchObject({ skill_id: main, scope_level: "project" });
    await expect(page.getByRole("status")).toContainText("demo-11b-version-project");
  }
  await shot(page, "after-binding");
  console.log("Binding stale PATCH", body, "retry 200 inactive, both repos resolve to project");
});

test("15 · 409 S8b · 基线变化后原 Diff 重跑 S8a，重新采纳再合并", async ({ page }) => {
  const p = await pending(page, "基线更新后复核案例来源");
  const approved = await decide(page, p, "approve");
  const id = p.proposal_id;
  const select = page.getByRole("checkbox", { name: new RegExp(id) });
  await expect(select).toBeVisible();
  await button(page, "Skill 管理").click();
  await button(page, "更新配置").click();
  await page.getByText("离线套件、企业配置与适用范围").click();
  await page.getByLabel("运行配置 JSON").fill('{"MODE":"updated"}');
  await button(page, "保存 Skill").click();
  await expect(page.getByRole("dialog")).toHaveCount(0);
  await page.goto("/workbench?tab=proposals&proposal_id=" + id);
  await select.check();
  const path = wb + "/s8b/verify";
  const verify = page.getByRole("button", { name: /触发 S8b/ });
  const rejected = nativeError(page, "POST", path, 409);
  await verify.click();
  expect((await rejected).request().postDataJSON()).toEqual({ skill_id: main, proposal_ids: [id] });
  await expect(page.getByRole("alert")).toContainText("Verified baseline changed since S8a approval");
  await shot(page, "s8b-conflict");
  const refresh = page.waitForResponse(r => r.url().includes(wb + "/proposals?"));
  await button(page, "刷新数据").click();
  const list: Schema["ProposalView"][] = await (await refresh).json();
  expect(list.find(row => row.proposal_id === id)?.status).toBe("approved");
  await expect(button(page, "采纳")).toHaveCount(0);
  await expect(button(page, "驳回")).toBeEnabled();
  const edited = await decide(page, approved, "edit");
  expect(edited.s8a_receipt_id).not.toBe(approved.s8a_receipt_id);
  expect(edited.diff_sha256).toBe(approved.diff_sha256);
  await expect(select).toHaveCount(0);
  await expect(verify).toBeDisabled();
  await decide(page, edited, "approve");
  await select.check();
  const retry = page.waitForResponse(r => r.url().endsWith(path));
  await verify.click();
  const response = await retry;
  expect(response.status(), await response.text()).toBe(200);
  const candidate: Schema["Candidate"] = await response.json();
  expect(candidate.proposal_ids).toEqual([id]);
  await expect(page.getByText(candidate.candidate_tag, { exact: true })).toBeVisible();
  await expect(button(page, "重新运行 S8a")).toHaveCount(0);
  await expect(button(page, "驳回")).toHaveCount(0);
  await shot(page, "after-s8b");
  console.log("S8b recovered via S8a recheck and reapproval", candidate.proposal_ids, response.status());
});
