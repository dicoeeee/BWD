import { expect, type Page } from "@playwright/test";
import type { Schema } from "../src/api/client";
import { button, graph, headers, live, settled } from "./kb_support";
import { capture, layout, test } from "./runtime";

const main = "ci-self-healing";
const local = main + "-local";
const wb = "/api/v1/workbench";
const skill = (p: Page) => p.getByLabel("选择 Skill");
const row = (p: Page, id: string) => p.locator("tbody tr").filter({ has: p.locator("td:first-child").getByText(id, { exact: true }) });
const choose = (p: Page) => p.getByLabel("选择建议");
const diff = (p: Page) => p.locator('[data-component="git-diff-view"]');
const dialog = (p: Page) => p.getByRole("dialog");
const shot = (page: Page, slot: string) =>
  capture(page, slot, "../artifacts/acceptance/15-web-workbench/rework-2");
const response = (page: Page, path: string) => page.waitForResponse(r =>
  new URL(r.url()).pathname === wb + path && r.request().method() === "POST");

test("15 · 模式库 · 分析周、主分类、状态、真实空结果及嵌入", async ({ page }) => {
  await page.goto("/workbench?tab=patterns");
  await expect(row(page, "PAT-DEMO-004")).toContainText("持续");
  for (const label of ["复发", "已解决", "未见改善"]) await expect(page.locator("tbody")).toContainText(label);
  await expect(page.getByTitle("知识图谱").first()).toBeVisible();
  await shot(page, "01-main-light");
  await page.getByTitle("切换深色").click();
  await expect(page.locator("html")).toHaveAttribute("data-theme", "dark");
  await shot(page, "02-main-dark");
  await page.getByTitle("切换浅色").click();
  await page.getByLabel("主分类").selectOption("build/toolchain");
  await expect(row(page, "PAT-DEMO-001")).toHaveCount(0);
  await page.getByLabel("模式状态").selectOption("persistent");
  await expect(row(page, "PAT-DEMO-004")).toBeVisible();
  await button(page, "重置").click();
  await page.getByLabel("搜索模式").fill("PAT-NOT-FOUND");
  const empty = page.waitForResponse(r => r.url().includes("q=PAT-NOT-FOUND"));
  await button(page, "搜索").click();
  expect(await (await empty).json()).toEqual([]);
  await expect(page.getByText("没有匹配的问题模式")).toBeVisible();
  await shot(page, "05-empty-state");
  await page.goto("/workbench?tab=patterns&embed=1");
  await expect(row(page, "PAT-DEMO-001")).toBeVisible();
  await expect(page.locator("header, aside")).toHaveCount(0);
  await shot(page, "06-embed-mode");
});

test("15 · 同为十次的相反趋势、只读汇总、图谱往返", async ({ page }) => {
  await page.goto("/workbench?tab=patterns");
  await skill(page).selectOption(local);
  for (const [id, counts] of [["up", [1, 2, 3, 4]], ["down", [4, 3, 2, 1]]] as const) {
    const spark = row(page, "PAT-local-" + id).getByRole("img");
    await expect(spark).toBeVisible();
    const label = await spark.getAttribute("aria-label");
    expect(label?.match(/\d+ \/ 5/g)).toEqual(counts.map(c => c + " / 5"));
    const ys = await spark.locator("circle").evaluateAll(list => list.map(el => Number(el.getAttribute("cy"))));
    expect(ys).toHaveLength(4);
    expect(ys[0] > ys[3]).toBe(id === "up");
    await expect(row(page, "PAT-local-" + id)).toContainText("10");
  }
  await skill(page).selectOption("all");
  await expect(row(page, "PAT-local-down")).toContainText(local);
  await expect(row(page, "PAT-DEMO-002")).toContainText(main);
  await expect(page.getByTitle("软合并")).toHaveCount(0);
  await expect(page.getByTitle("忽略")).toHaveCount(0);
  await button(page, "Skill 管理").click();
  await expect(page.getByText(/请.*单个 Skill/)).toBeVisible();
  await page.goto("/workbench?tab=patterns&skill_id=all");
  const snapshot = await live(page);
  await row(page, "PAT-DEMO-002").getByTitle("知识图谱").click();
  const url = new URL(page.url());
  expect(url.pathname).toBe("/kb");
  expect(url.searchParams.get("node_ref")).toBe("pat:PAT-DEMO-002");
  expect(url.searchParams.get("snapshot_id")).toBe(snapshot.snapshot_id);
  await settled(page);
  await expect(graph(page)).toContainText("PAT-DEMO-002");
});

test("15 · 冻结证据、条款、Profile 样本期望、Shiki 双主题与队列切换", async ({ page }) => {
  const pending = page.waitForResponse(r => r.url().includes(wb + "/proposals?"));
  await page.goto("/workbench?tab=proposals&proposal_id=demo-11-spec");
  const rows: Schema["ProposalView"][] = await (await pending).json();
  const spec = rows.find(p => p.proposal_id === "demo-11-spec")!;
  expect(spec.evidence_cards.length).toBeGreaterThan(0);
  await expect(page.getByText(/S8a · NEEDS_SPEC_REVIEW/)).toBeVisible();
  await expect(page.getByText(/冻结证据卡/)).toBeVisible();
  await expect(page.getByText("demo-alpha", { exact: true })).toBeVisible();
  await expect(diff(page)).toHaveAttribute("data-highlighter", "shiki");
  await expect(diff(page).locator('[style*="--diff-view-"]').first()).toBeAttached();
  await button(page, "分栏").click();
  await expect(button(page, "分栏")).toHaveAttribute("aria-pressed", "true");
  await expect(page.getByText(/MINI-002/)).toBeVisible();
  await expect(button(page, "采纳")).toBeDisabled();
  await page.getByLabel("确认条款 ENTRY-001").check();
  await expect(button(page, "采纳")).toBeEnabled();
  await shot(page, "03-interactive-proposal-diff-spec-review");
  await page.getByTitle("切换深色").click();
  await expect(diff(page)).toHaveAttribute("data-theme", "dark");
  await expect(diff(page)).toHaveAttribute("data-highlighter", "shiki");
  await button(page, "单栏").click();
  const approved = response(page, "/proposals/demo-11-spec/review");
  await button(page, "采纳").click();
  const decision = await approved;
  expect(decision.request().postDataJSON().confirmed_clause_ids).toEqual(["ENTRY-001"]);
  expect((await decision.json()).status).toBe("approved");
  await expect(page.locator(".badge", { hasText: "已采纳" })).toBeVisible();
  await choose(page).selectOption("demo-11-profile");
  const profile = rows.find(p => p.proposal_id === "demo-11-profile")!;
  await expect(page.getByText(/Profile 处置方式变更/)).toBeVisible();
  expect(profile.policy_migrations.length).toBeGreaterThan(0);
  await page.getByRole("button", { name: "查看受影响的评测样本" }).click();
  for (const id of profile.affected_eval_sample_ids) await expect(page.getByText(/受影响样本/)).toContainText(id);
  for (const [i, m] of profile.policy_migrations.entries()) {
    for (const value of [m.old_expected_disposition, m.new_expected_disposition, m.old_expected_route, m.new_expected_route])
      await expect(page.getByRole("region", { name: "评测样本确认" })).toContainText(value);
    await expect(page.getByLabel("基线版本").nth(i)).toHaveValue(String(m.baseline_sample_version));
    await expect(page.getByLabel("候选版本").nth(i)).toHaveValue(String(m.candidate_sample_version));
    await page.getByLabel("确认引用这两个样本版本").nth(i).check();
  }
  await expect(button(page, "采纳")).toBeEnabled();
  await page.getByLabel("候选版本").first().fill("99");
  await expect(button(page, "采纳")).toBeDisabled();
  await layout(page);
  await skill(page).selectOption(local);
  await expect(page.getByText("目标 Skill", { exact: false })).toContainText(local);
  await skill(page).selectOption("alpha-core-version");
  await expect(page.getByText(/无法运行 S8b/)).toBeVisible();
  await expect(page.getByRole("button", { name: /触发 S8b/ })).toBeDisabled();
  await skill(page).selectOption(main);
  await page.getByLabel("演示身份").selectOption("beta");
  await expect(choose(page).locator('option[value="demo-11-spec"]')).toHaveCount(0);
  await expect(choose(page).locator('option[value="demo-11-profile"]')).toHaveCount(1);
  await expect(button(page, "采纳")).toHaveCount(0);
  await expect(page.getByText("demo-alpha")).toHaveCount(0);
});

test("15 · 周抽检、复用指纹、显式摘要评分和跨 Skill 零已评", async ({ page }) => {
  const pending = page.waitForResponse(r => r.url().includes(wb + "/audit-sample?"));
  await page.goto("/workbench?tab=sampling");
  const queue: Schema["AuditSample"] = await (await pending).json();
  expect(queue.items.length).toBeGreaterThanOrEqual(15);
  expect(queue.items.length).toBeLessThanOrEqual(20);
  await expect(page.getByText(/归因与分类均准确才点准确/)).toBeVisible();
  await expect(page.getByText(/每周上限/)).toContainText(queue.weekly_audit_cap_mode);
  const card = queue.items.find(c => c.human_audit_accurate === null)!;
  await page.locator("button").filter({ hasText: card.healing_task_id }).first().click();
  await shot(page, "04-interactive-audit-sampling");
  await expect(button(page, "归因有误")).toBeDisabled();
  await page.getByLabel("抽检原因").fill("分类遗漏外验差异");
  for (const ok of [false, true]) {
    const saved = response(page, "/audit-sample/" + card.card_id);
    await button(page, ok ? "归因准确" : "归因有误").click();
    const result = await saved;
    expect(result.request().postDataJSON()).toMatchObject({
      skill_id: main, expected_analysis_digest: card.analysis_digest, human_audit_accurate: ok,
    });
    const updated: Schema["AuditSample"] = await result.json();
    await expect(page.getByText((updated.accuracy.rate! * 100).toFixed(1) + "%")).toBeVisible();
    await expect(page.getByText("已保存本次抽检")).toBeVisible();
  }
  await skill(page).selectOption(local);
  await expect(page.getByLabel("抽检周")).toHaveValue("2026-W44");
  await expect(page.getByText("尚未抽检")).toBeVisible();
  await page.locator("button").filter({ hasText: "trend-up-3-0" }).click();
  await expect(page.getByText("复用指纹")).toBeVisible();
  await expect(page.getByText("demo-alpha")).toHaveCount(0);
});

test("15 · 绑定优先级、配置切换、审核身份限制", async ({ page }) => {
  await page.goto("/workbench?tab=config");
  await expect(page.getByText("repo > project > product > global")).toBeVisible();
  await page.getByLabel("解析入口").selectOption("version_pipeline");
  for (const [scope, field, value] of [
    ["global", "", ""], ["product", "产品", "alpha"], ["project", "项目", "core"], ["repo", "仓库", "alpha-core"],
  ]) {
    if (field) await page.getByLabel(field, { exact: true }).fill(value);
    await button(page, "解析测试").click();
    const result = page.getByRole("status", { name: "绑定解析结果" });
    await expect(result).toContainText("demo-11b-version-" + scope);
    await expect(result).toContainText(scope === "repo" ? "alpha-core-version" : main);
  }
  for (const file of ["SKILL.md", "references/verification.md", "enterprise-policy.json", "enterprise_output_spec.json", "classification-profile.json"])
    await button(page, file).click();
  await expect(page.getByRole("columnheader", { name: "处置方式" })).toBeVisible();
  await expect(page.getByRole("cell", { name: "must_handoff_or_ban" })).toBeVisible();
  await layout(page);
  await skill(page).selectOption("alpha-core-version");
  await expect(page.locator("main pre")).toContainText("alpha-core-version");
  await expect(button(page, "发起定向修订")).toBeDisabled();
  await expect(page.getByText("alpha / core / alpha-core")).toBeVisible();
  await page.getByLabel("演示身份").selectOption("beta");
  await expect(skill(page)).toHaveValue(main);
  await expect(button(page, "SKILL.md")).toBeVisible();
  for (const name of ["注册 Skill", "更新配置", "新增绑定", "编辑绑定", "发起定向修订"]) {
    await expect(button(page, name)).toHaveCount(0);
  }
});

test("15 · 定向修订、编辑重跑、紧急热修复、同 Skill 双建议 S8b", async ({ page }) => {
  test.setTimeout(90000);
  await page.goto("/workbench?tab=config");
  await button(page, "case-source.md").click();
  await button(page, "发起定向修订").click();
  const create = async (title: string) => {
    await dialog(page).getByLabel("修订原因").fill(title);
    const sent = response(page, "/proposals");
    await button(page, "创建建议并运行 S8a").click();
    const result = await sent;
    expect(result.status(), await result.text()).toBe(200);
    const p: Schema["ProposalView"] = await result.json();
    await expect(choose(page)).toHaveValue(p.proposal_id);
    await expect(page.getByRole("heading", { name: title })).toBeVisible();
    expect(p.skill_id).toBe(main);
    expect(new URL(page.url()).searchParams.get("proposal_id")).toBe(p.proposal_id);
    return p;
  };
  const first = await create("核对本地工具链");
  expect(first.status).toBe("pending_review");
  const review = async (p: Schema["ProposalView"], name: string, action: string) => {
    const saved = response(page, "/proposals/" + p.proposal_id + "/review");
    await button(page, name).click();
    const reply = await saved;
    expect(reply.status(), await reply.text()).toBe(200);
    expect(reply.request().postDataJSON()).toMatchObject({ action, skill_id: main,
      expected_diff_sha256: p.diff_sha256, expected_s8a_receipt_id: p.s8a_receipt_id });
    return await reply.json() as Schema["ProposalView"];
  };
  await button(page, "编辑后采纳").click();
  await page.getByLabel("编辑 Git Diff").fill(first.git_diff_text.replace("核对本地工具链", "核对本地编译工具链"));
  const edited = await review(first, "保存并重跑 S8a", "edit");
  expect(edited.s8a_receipt_id).not.toEqual(first.s8a_receipt_id);
  expect(edited.diff_sha256).not.toEqual(first.diff_sha256);
  await expect(diff(page)).toContainText("核对本地编译工具链");
  for (const stale of [{ expected_diff_sha256: first.diff_sha256 }, { expected_s8a_receipt_id: first.s8a_receipt_id }]) {
    const reply = await page.request.post(wb + "/proposals/" + first.proposal_id + "/review", { headers, data: {
      action: "approve", skill_id: main, expected_diff_sha256: edited.diff_sha256,
      expected_s8a_receipt_id: edited.s8a_receipt_id, ...stale,
    } });
    expect(reply.status()).toBe(409);
    console.log("Rejected stale approval", Object.keys(stale), reply.status());
  }
  expect((await review(edited, "采纳", "approve")).status).toBe("approved");
  await button(page, "新建紧急热修复").click();
  await dialog(page).getByLabel("热修复文件").selectOption({ label: "enterprise-configs / enterprise-policy.json" });
  const second = await create("禁止跳过版本核对");
  expect((await review(second, "采纳", "approve")).status).toBe("approved");
  const verify = page.getByRole("button", { name: /触发 S8b/ });
  const ids = [first.proposal_id, second.proposal_id].sort();
  await page.getByRole("checkbox", { name: new RegExp(ids[0]) }).check();
  await skill(page).selectOption(local);
  await expect(verify).toBeDisabled();
  await expect(page.getByRole("checkbox", { name: new RegExp(ids[0]) })).toHaveCount(0);
  const other: Schema["ProposalView"][] = await (await page.request.get(wb + "/proposals?skill_id=" + local, { headers })).json();
  const rejected = await page.request.post(wb + "/s8b/verify", { headers, data: {
    skill_id: main, proposal_ids: [ids[0], other[0].proposal_id],
  } });
  expect(rejected.status()).toBe(409);
  expect(await rejected.text()).toContain("mix Skills");
  await skill(page).selectOption(main);
  await expect(verify).toBeDisabled();
  await choose(page).selectOption(ids[0]);
  const linked = page.locator("details").filter({has:page.getByText("候选、对比评测与发布记录",{exact:true})});
  await linked.locator("summary").click();
  await expect(linked.getByText("当前改动暂无可见的合并验证回执。")).toBeVisible();
  for (const id of ids) await page.getByRole("checkbox", { name: new RegExp(id) }).check();
  const receipt = response(page, "/s8b/verify");
  await verify.click();
  const r = await receipt;
  expect(r.status(), await r.text()).toBe(200);
  expect(r.request().postDataJSON().proposal_ids.sort()).toEqual(ids);
  const candidate: Schema["Candidate"] = await r.json();
  expect(candidate.proposal_ids.sort()).toEqual(ids);
  const verification = page.locator("section").filter({has:page.getByRole("heading",{name:"合并验证",exact:true})});
  await expect(verification.getByText(candidate.candidate_tag, { exact: true })).toBeVisible();
  const plan = linked.getByRole("link",{name:"查看候选评测计划"});
  if(process.env.BWD_WB17_REPRO !== "before") await expect(plan).toBeVisible();
  await linked.scrollIntoViewIfNeeded();
  await capture(page,(process.env.BWD_WB17_REPRO === "before" ? "before-" : "after-")+"candidate-receipt",
    "../artifacts/acceptance/17-workbench-improvements/rework-1");
  await expect(plan).toHaveAttribute("href",new RegExp("s8b_receipt_id="+candidate.receipt_id));
  await expect(page.getByText(ids.join("、"), { exact: true })).toBeVisible();
  console.log("S8b request = receipt", candidate.proposal_ids);
  await choose(page).selectOption("demo-11-guide");
  const rejection = response(page, "/proposals/demo-11-guide/review");
  await button(page, "驳回").click();
  expect((await (await rejection).json()).status).toBe("rejected");
  await expect(page.locator(".badge", { hasText: "已驳回" })).toBeVisible();
});

test("15 · 跨 Skill 合并拒绝、忽略和同 Skill 软合并保留源 ID", async ({ page }) => {
  await page.goto("/workbench?tab=patterns");
  const source = row(page, "PAT-DEMO-004");
  await source.getByTitle("忽略").click();
  await expect(source).toContainText("已忽略");
  await source.getByTitle("恢复").click();
  await expect(source).toContainText("持续");
  await source.getByTitle("软合并").click();
  await expect(dialog(page).locator('option[value="PAT-local-up"]')).toHaveCount(0);
  const request = { skill_id: main, source_pattern_id: "PAT-DEMO-004", target_pattern_id: "PAT-local-up" };
  expect((await page.request.post(wb + "/patterns/merge", { headers, data: request })).status()).toBe(409);
  await dialog(page).getByLabel("目标模式").selectOption("PAT-DEMO-005");
  await layout(page);
  const saved = response(page, "/patterns/merge");
  await button(page, "确认合并").click();
  expect((await (await saved).json()).pattern_id).toBe("PAT-DEMO-005");
  await expect(dialog(page)).toHaveCount(0);
  await expect(source).toContainText("已并入");
  await expect(source.getByTitle("知识图谱")).toHaveAttribute("href", /node_ref=pat:PAT-DEMO-004/);
});

test("15 · 注册、更新、启停绑定及归档", async ({ page }) => {
  const id = "review-demo";
  await page.goto("/workbench?tab=config");
  await button(page, "注册 Skill").click();
  const d = dialog(page);
  for (const [key, value] of [["Skill ID", id], ["平台 A 名称", id], ["显示名", "演示 Skill"],
    ["Git 仓库 ID", "mini_skill_repo"], ["Skill 目录", "skills/ci-self-healing"]]) await d.getByLabel(key).fill(value);
  await d.getByLabel("mr_pipeline").check();
  await layout(page);
  await button(page, "保存 Skill").click();
  await expect(d).toHaveCount(0);
  await skill(page).selectOption(id);
  await button(page, "更新配置").click();
  await d.getByLabel("显示名").fill("演示修订");
  await button(page, "保存 Skill").click();
  await expect(row(page, id)).toContainText("演示修订");
  await button(page, "新增绑定").click();
  await d.getByLabel("绑定级别").selectOption("product");
  await d.getByLabel("产品 ID").fill("alpha");
  await button(page, "保存绑定").click();
  await button(page, "编辑绑定").click();
  await d.getByLabel("绑定状态").selectOption("inactive");
  await button(page, "保存绑定").click();
  await expect(page.getByText("inactive", { exact: true })).toBeVisible();
  await button(page, "归档 Skill").click();
  await button(page, "确认归档").click();
  await expect(row(page, id)).toContainText("archived");
});
