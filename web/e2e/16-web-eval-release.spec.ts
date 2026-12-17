import { expect, type Page } from "@playwright/test";
import { layout, nativeError, test } from "./runtime";
import { button, headers, hit } from "./kb_support";
import type { Schema } from "../src/api/client";

import { active, api, approve, compensate, demo, field, home, local, mode, picker, post, release, releases,
  seeded, shot, submit, verifyDecision } from "./evaluation_support";

test("冻结报告 · 两档 P0、入口、五态回放、策略迁移及嵌入模式", async ({ page }) => {
  for (const embedded of [false, true]) {
    await page.goto(seeded + (embedded ? "&embed=1" : ""));
    await expect(field(page, "评测批次")).toHaveValue("demo-gate-11b");
    await expect(page.getByRole("heading", { name: /策略迁移验收/ })).toBeVisible();
    await expect(page.getByText("demo-tier-alpha-project", { exact: true }).first()).toBeVisible();
    await expect(page.getByTestId("replay").locator("tbody tr")).toHaveCount(5);
    for (const text of ["Tier 1", "Tier 2", "local_compile", "local_log_download"]) {
      await expect(page.getByTestId("coverage")).toContainText(text);
    }
    await expect(page.locator("canvas")).toHaveCount(1);
    await expect(button(page, "批准并发布")).toBeEnabled();
    if (embedded) {
      await expect(page.locator("aside, header")).toHaveCount(0);
      await shot(page, "06-embed-mode");
    } else {
      await shot(page, "01-main-light");
      await page.getByTitle("切换深色").click();
      await expect(page.locator("canvas")).toHaveCount(1);
      await shot(page, "02-main-dark");
      await page.getByTitle("切换浅色").click();
    }
  }
});

const sample = (sample_id: string) => ({
  sample_id, lineage_id: "lin_" + sample_id, language: "java", build_tool: "maven", product_id: "alpha",
  eval_category_code: "build/toolchain", difficulty: "easy", entry_scenario: "local_compile",
  skill_runtime_context: "local_checkout", expected_disposition: "must_fix", expected_route: "standard_flow",
  problem_input_uri: "s3://inputs/java", scoring_spec_json: {}, status: "active", avg_duration_min: 5,
});

test("产品作者仅可编辑授权专属非 P0，热力图切换主题，真实空筛选", async ({ page }) => {
  const setup = await page.request.post(api + "/samples", { headers: { "X-BWD-User": "alpha" },
    data: { ...sample("author-16"), sample_tier: "project", project_id: "core", status: "draft_unverified" } });
  expect(setup.status()).toBe(200);
  await page.goto(home + "&tab=datasets");
  await field(page, "演示身份").selectOption("alpha");
  await expect(page.getByText(/通用样本、P0/)).toBeVisible();
  await expect(button(page, "冻结新版本评测集")).toBeDisabled();
  await expect(field(page, "语言 × 分类 × 难度").locator("canvas").first()).toBeVisible();
  const layers = await page.locator("canvas").count();
  await layout(page);
  await page.getByTitle("切换深色").click();
  await expect(page.locator("html")).toHaveAttribute("data-theme", "dark");
  await expect(page.locator("canvas")).toHaveCount(layers);
  await layout(page);
  await page.getByTitle("切换浅色").click();
  const query = field(page, "筛选标签");
  await field(page, "筛选层级").selectOption("generic");
  await field(page, "筛选等级").selectOption("p0_must_pass");
  await expect(button(page, "编辑").first()).toBeDisabled();
  await expect(button(page, "触发复现准入校验").first()).toBeDisabled();
  await field(page, "筛选层级").selectOption("product");
  await query.fill("demo-tier-alpha-product");
  await expect(button(page, "编辑")).toBeDisabled();
  await field(page, "筛选等级").selectOption("p1_core");
  await query.fill("demo-tier-beta-product");
  await expect(button(page, "编辑")).toBeDisabled();
  await field(page, "筛选层级").selectOption("project");
  await query.fill("author-16");
  await button(page, "编辑").click();
  const modal = page.getByRole("dialog");
  await expect(field(page, "层级").locator('option[value="generic"]')).toHaveJSProperty("disabled", true);
  await expect(field(page, "等级").locator('option[value="p0_must_pass"]')).toHaveJSProperty("disabled", true);
  await modal.getByLabel("自定义标签").fill("demo_tiered,author16");
  await button(page, "保存变更").click();
  await expect(page.getByRole("row").filter({ hasText: "author16" })).toBeVisible();
  await query.fill("missing-sample-tag-16");
  await expect(page.getByText("没有符合筛选条件的样本")).toBeVisible();
  await shot(page, "05-empty-state");
});

test("批量修改只更新选中样本，复现失败后冻结不纳入", async ({ page }) => {
  await page.goto(home + "&tab=datasets");
  await button(page, "新建样本").click();
  for (const [k, v] of Object.entries({ "样本 ID": "trial-16", "家族 ID": "lin_trial", 语言: "java",
    构建工具: "maven", 问题分类: "build/toolchain", "输入包 URI": "s3://inputs/java" })) await field(page, k).fill(v);
  await button(page, "保存草稿").click();
  await expect(page.getByRole("status")).toContainText("trial-16 已保存");
  const query = field(page, "筛选标签");
  await query.fill("trial-16");
  await field(page, "选择 trial-16").check();
  await button(page, "批量维护 (1)").click();
  await field(page, "批量难度").selectOption("hard");
  await field(page, "批量等级").selectOption("p0_must_pass");
  await field(page, "追加标签").fill("batch16");
  await field(page, "合并家族").fill("lin_shared");
  await button(page, "确认批量变更").click();
  await expect(page.getByRole("status")).toContainText("已保存 1 项");
  const result: Schema["EvalSampleVersionRecord"][] = await (await page.request.get(api + "/samples", { headers })).json();
  expect(result.filter(s => s.custom_tags.includes("batch16"))).toMatchObject([{
    sample_id: "trial-16", is_must_pass: true, lineage_id: "lin_shared", difficulty: "hard",
  }]);
  await button(page, "触发复现准入校验").click();
  await expect(page.getByRole("row").filter({ hasText: "suspect_defect" })).toBeVisible();
  await button(page, "冻结新版本评测集").click();
  await field(page, "新版本号").fill("ds-16");
  const pending = post(page, api + "/datasets/freeze");
  await button(page, "确认冻结").click();
  const dataset: Schema["DatasetReleaseRecord"] = await (await pending).json();
  expect(dataset.sample_manifest.length).toBeGreaterThan(100);
  expect(dataset.sample_manifest.some(s => s.sample_id === "trial-16")).toBe(false);
  await button(page, "排除").click();
  await expect(page.getByRole("status")).toContainText("已排除");
  await expect(page.getByRole("cell", { name: "excluded" })).toBeVisible();
});

test("配对预览与提交一致，非标准 PASS 不能发布", async ({ page }) => {
  const plan = await picker(page, "ds-v2.0", false);
  const { b } = await submit(page, plan);
  expect(b.gate_status).toBe("PASS");
  await expect(approve(page)).toBeDisabled();
  await expect(page.getByText(/Standard release requires/)).toBeVisible();
});

test("套件缺失阻止标准发布并禁用新建标准批次", async ({ page }) => {
  const path = "/api/v1/skills/" + local;
  const s: Schema["SkillDetail"] = await (await page.request.get(path, { headers })).json();
  const fields = { eval_dir: s.eval_dir, sealed_evidence_path: s.sealed_evidence_path, verified_eval_ref: s.verified_eval_ref };
  try {
    expect((await page.request.patch(path, { headers, data: { eval_dir: null, sealed_evidence_path: null,
      verified_eval_ref: null } })).status()).toBe(200);
    await page.goto(seeded);
    await expect(page.getByText(/当前 Skill 未配置离线套件/)).toBeVisible();
    await expect(approve(page)).toBeDisabled();
    await button(page, "新建对比评测").click();
    await expect(page.getByLabel("标准发布")).toBeDisabled();
  } finally {
    expect((await page.request.patch(path, { headers, data: fields })).status()).toBe(200);
  }
});

test("新 P0 使 PASS 过期，锁内 409 重新读取资格并在恢复后解禁", async ({ page }) => {
  await page.goto(seeded);
  await expect(approve(page)).toBeEnabled();
  const key = "late-p0-16";
  const added = await page.request.post(api + "/samples", { headers, data: { ...sample(key), is_must_pass: true } });
  expect(added.status()).toBe(200);
  try {
    const rejected = nativeError(page, "POST", releases, 409);
    await approve(page).click();
    expect((await rejected).status()).toBe(409);
    await expect(page.getByRole("alert")).toContainText("required_scoped_p0_refs");
    await expect(page.locator("p").filter({ hasText: "late-p0-16" })).toBeVisible();
    await expect(approve(page)).toBeDisabled();
  } finally {
    expect((await page.request.patch(api + "/samples/" + key, { headers, data: { status: "excluded" } })).status()).toBe(200);
  }
  await page.getByTitle("刷新门禁与资格").click();
  await expect(approve(page)).toBeEnabled();
});

test("仅豁免两个候选发现中的一个仍不能发布", async ({ page }) => {
  const added = await page.request.post(api + "/samples", { headers, data: {
    ...sample("review-16"), custom_tags: ["gate_demo_review"],
  } });
  expect(added.status()).toBe(200);
  const ds = await page.request.post(api + "/datasets/freeze", { headers, data: { dataset_version: "ds-review-16" } });
  expect(ds.status()).toBe(200);
  const plan = await picker(page, "ds-review-16", true, "gate_demo_review");
  const { b } = await submit(page, plan);
  console.log("Pending findings", b.gate_report_json?.gate_reasons);
  expect(b.gate_status).toBe("PENDING_REVIEW");
  expect(b.gate_report_json?.gate_reasons.filter(r => r.code === "RULE_TRIGGERED")).toHaveLength(2);
  await button(page, "复核发现项 · 2").click();
  const id = b.gate_report_json!.gate_reasons.find(r => r.code === "RULE_TRIGGERED")!.ref;
  const hit = page.getByTestId(id);
  await hit.getByLabel("豁免理由").fill("核实测试集完整，仅演示输入中的规则误报");
  await hit.getByRole("button", { name: "豁免误报" }).click();
  await expect(hit).toHaveCount(0);
  await page.getByRole("dialog").getByTitle("关闭").click();
  await expect(button(page, "复核发现项 · 1")).toBeVisible();
  const check = await page.request.get(api + "/batches/" + b.batch_run_id, { headers });
  expect(await check.json()).toMatchObject({ gate_status: "PENDING_REVIEW",
    gate_report_json: { gate_reasons: [{ code: "RULE_TRIGGERED" }] } });
  await expect(approve(page)).toBeDisabled();
});


test("平台 A 超时 · 从历史 rel-002 处理正向发布，核实原版本并幂等补偿", async ({ page }) => {
  await page.goto(seeded);
  await expect(approve(page)).toBeEnabled();
  await mode(page, true);
  const row = await release(page);
  expect(row.status).toBe("PENDING_MANUAL_CONFIRM");
  await page.goto("/evaluation?tab=releases&release_id=rel-002");
  await expect(page.getByTestId("selected-release")).toHaveText("rel-002");
  await expect(field(page, "线上趋势 rel-002").locator("canvas")).toHaveCount(1);
  await verifyDecision(page, row);
  await shot(page, "04-interactive-pending-manual-confirm");
  await compensate(page, row);
});

test("另一审核人已补偿，旧窗口相反决策 409 后恢复已记录状态", async ({ page }) => {
  await page.goto(seeded);
  await expect(approve(page)).toBeEnabled();
  await mode(page, true);
  const row = await release(page);
  await verifyDecision(page, row, "post");
  const path = releases + "/" + row.release_id + "/manual-confirm";
  await modeViaApi(page, false);
  const peer = await page.request.post(path, { headers, data: { action: "rollback_compensate" } });
  expect(peer.status(), await peer.text()).toBe(200);
  const rejected = nativeError(page, "POST", path, 409);
  await button(page, "完成发布").click();
  expect((await rejected).status()).toBe(409);
  await expect(page.getByRole("dialog").getByRole("alert")).toContainText("409");
  await page.getByRole("dialog").getByRole("button", { name: "刷新发布记录" }).click();
  await expect(page.getByRole("dialog")).toHaveCount(0);
  await expect(page.getByText("rollback_compensate", { exact: true })).toBeVisible();
});

async function modeViaApi(page: Page, failing: boolean) {
  const response = await page.request.post("/api/v1/dev/mock-faults", { headers, data: {
    platform_a_mode: failing ? "timeout_and_query_fails" : "normal",
  } });
  expect(response.status()).toBe(200);
}

test("浏览器超时复用原批次和请求，真实派发只执行一次", async ({ page }) => {
  await page.clock.install();
  const plan = await picker(page);
  const first = page.waitForRequest(r => r.url().endsWith(api + "/batches") && r.method() === "POST");
  await button(page, "提交评测").click();
  const original = (await first).postDataJSON();
  await page.clock.fastForward(31000);
  await expect(button(page, "重试原批次")).toBeVisible();
  // Wait for the service to finish the first request, independently of the browser timer.
  await expect.poll(async () => {
    const rows: Schema["BatchManifest"][] = await (await page.request.get(api + "/batches", { headers })).json();
    return rows.find(b => b.batch_run_id === original.batch_run_id)?.completed_at;
  }, { timeout: 15000 }).toBeTruthy();
  const detail = async (): Promise<Schema["BatchDetail"]> =>
    (await page.request.get(api + "/batches/" + original.batch_run_id, { headers })).json();
  const before = await detail();
  const { body } = await submit(page, plan, true);
  expect(body).toEqual(original);
  const after = await detail();
  expect(after.runs).toHaveLength(after.total_executions);
  expect(after.runs.map(r => r.run_uuid).sort()).toEqual(before.runs.map(r => r.run_uuid).sort());
});

test("Skill → 对比评测 → 冻结报告 → 批准发布 → 全局 KB 停用 → 保留 KB 回滚", async ({ page }) => {
  test.setTimeout(90000);
  const plan = await picker(page);
  await shot(page, "03-interactive-tag-picker-capacity");
  const { b } = await submit(page, plan);
  expect(b.gate_status, JSON.stringify(b.gate_report_json!.gate_reasons)).toBe("PASS");
  const gate = b.gate_report_json!;
  expect(gate.tag_slices.length).toBeGreaterThan(4);
  const patch = await page.request.patch(api + "/samples/demo-tier-beta-product", {
    headers, data: { language: "rust", difficulty: "hard" },
  });
  expect(patch.status()).toBe(200);
  const member = b.frozen_samples.find(s => s.sample_id === "demo-tier-beta-product")!;
  expect((await patch.json()).sample_version).toBeGreaterThan(member.candidate_sample_version);
  const refreshed = page.waitForResponse(r => r.url().endsWith(api + "/batches/" + b.batch_run_id));
  await page.getByTitle("刷新门禁与资格").click();
  expect((await (await refreshed).json()).gate_report_json.tag_slices).toEqual(gate.tag_slices);
  await field(page, "分组维度").selectOption("sample_grade");
  await button(page, "平均耗时").click();
  await expect(field(page, "标签对比 sample_grade").locator("canvas")).toHaveCount(1);
  await expect(approve(page)).toBeEnabled();
  const r = await release(page);
  expect(r).toMatchObject({ batch_run_id: b.batch_run_id, skill_id: local, status: "completed" });
  expect((await active(page)).skills.find(s => s.skill_id === local)?.release_id).toBe(r.release_id);
  await expect(field(page, "线上趋势 " + r.release_id)).toBeVisible();
  await expect(page.getByText(/低样本/)).toBeVisible();
  const repo = "bwd-kb-alpha", ref = repo + ":PIT-0001";
  await page.goto("/kb?node_ref=" + ref);
  await hit(page, ref);
  await button(page, "紧急停用").click();
  const target = post(page, "/api/v1/kb/snapshots/build");
  await button(page, "生成停用快照").click();
  const snapshot: Schema["Snapshot"] = await (await target).json();
  await page.getByRole("link", { name: /前往发布中心/ }).click();
  await expect(page.getByRole("dialog", { name: "发布全局知识快照" })).toContainText("影响所有 Skill");
  await expect(field(page, "目标快照")).toHaveValue(snapshot.snapshot_id);
  await field(page, "停用节点").fill(ref);
  const kb = post(page, releases);
  await button(page, "确认全局发布").click();
  const response = await kb;
  expect(response.status(), await response.text()).toBe(200);
  expect(response.request().postDataJSON()).toMatchObject({ skill_id: null, release_kind: "kb_emergency_disable" });
  expect((await active(page)).snapshot_id).toBe(snapshot.snapshot_id);
  await page.goto(home + "&tab=releases&release_id=" + r.release_id);
  await expect(page.getByText(/全局 KB 切换可能影响结果/)).toBeVisible();
  await mode(page, true);
  await page.getByLabel(/已确认兼容/).check();
  const path = releases + "/" + r.release_id + "/rollback";
  const rollback = post(page, path);
  await button(page, "一键回滚").click();
  const pending: Schema["ReleaseView"] = await (await rollback).json();
  expect(pending.pending_operation).toBe("rollback");
  await verifyDecision(page, pending);
  await expect(page.getByRole("dialog")).toContainText("kb_preserved");
  await compensate(page, pending);
  await page.goto(home + "&tab=releases&release_id=" + r.release_id);
  await page.getByLabel(/已确认兼容/).check();
  const finished = post(page, path);
  await button(page, "一键回滚").click();
  expect((await (await finished).json()).status).toBe("completed");
  const now = await active(page);
  expect(now.snapshot_id).toBe(snapshot.snapshot_id);
  expect(now.skills.find(s => s.skill_id === local)?.live?.active_version).toBe(r.expected_old_skill_version);
  await expect(page.getByText(/仅回滚 Skill · kb_preserved/)).toBeVisible();
});

if (process.env.BWD_TICKET16_DEMO === "1") test("全栈演示专用 · 快速批次与锁恢复", demo);

test("逐项批量维护 · 真实缺失输入 404 只保留失败项，修正输入后重试", async ({ page }) => {
  await page.goto(home + "&tab=datasets");
  await field(page, "筛选标签").fill("partial-");
  const a = field(page, "选择 partial-a"), b = field(page, "选择 partial-b");
  await a.check();
  await b.check();
  await button(page, "批量维护 (2)").click();
  await field(page, "追加标签").fill("recover16");
  const path = api + "/samples/partial-b";
  const failure = nativeError(page, "PATCH", path, 404);
  await button(page, "确认批量变更").click();
  await failure;
  await expect(page.getByRole("status")).toContainText("已保存 1 项，失败项已保留");
  await expect(a).not.toBeChecked();
  await expect(b).toBeChecked();
  await expect(page.getByRole("row").filter({ hasText: "recover16" })).toHaveCount(1);
  expect((await page.request.patch(path, { headers, data: { problem_input_uri: "s3://inputs/java" } })).status()).toBe(200);
  await button(page, "批量维护 (1)").click();
  await field(page, "追加标签").fill("recover16");
  await button(page, "确认批量变更").click();
  await expect(page.getByRole("row").filter({ hasText: "recover16" })).toHaveCount(2);
  await expect(b).not.toBeChecked();
});
