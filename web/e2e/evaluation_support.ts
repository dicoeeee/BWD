import { expect, type Page } from "@playwright/test";
import { capture } from "./runtime";
import { button, headers } from "./kb_support";
import type { Schema } from "../src/api/client";

export const local = "ci-self-healing-local";
export const home = "/evaluation?skill_id=" + local;
export const seeded = home + "&batch_run_id=demo-gate-11b";
export const api = "/api/v1/eval";
export const releases = "/api/v1/releases";
export const field = (p: Page, name: string) => p.getByLabel(name, { exact: true });
export const post = (p: Page, path: string) => p.waitForResponse(r => r.url().endsWith(path) && r.request().method() === "POST");
export const evidence16 = "../artifacts/acceptance/16-web-eval-release/rework-2";
export const shot = (p: Page, slot: string) => capture(p, slot, evidence16);
export const approve = (p: Page) => button(p, "批准并发布");
export const active = async (p: Page): Promise<Schema["Active"]> =>
  (await p.request.get(releases + "/active", { headers })).json();
export async function picker(page: Page, version = "ds-v2.0", standard = true, tag = "demo_tiered") {
  await page.goto("/evaluation");
  // Report binds its default batch by replacing the URL. Let both navigations
  // finish before sending the next action, including after the Skill change.
  await expect(field(page, "评测批次")).toBeVisible();
  await field(page, "选择 Skill").selectOption(local);
  await expect(page).toHaveURL(url => url.searchParams.get("skill_id") === local &&
    !!url.searchParams.get("batch_run_id"));
  await expect(field(page, "评测批次")).toHaveValue(new URL(page.url()).searchParams.get("batch_run_id")!);
  await button(page, "新建对比评测").click();
  await expect(field(page, "目标 Skill")).toHaveValue(local);
  await expect(field(page, "主优化目标").locator("option[value=delivery_reliability]")).toHaveJSProperty("disabled", true);
  if (!standard) await page.getByLabel("标准发布").uncheck();
  await field(page, "冻结评测集").selectOption(version);
  await field(page, "候选版本").selectOption({ index: 1 });
  await field(page, "样本等级").selectOption("p1_core");
  await field(page, "语言").fill("java");
  if (tag === "gate_demo_review") {
    // Keep the efficiency target on the approved migration as well as the two rule hits.
    await button(page, "添加规则组").click();
    await field(page, "问题分类").last().fill("build/local-mismatch");
  }
  const plan = page.waitForResponse(r => r.url().endsWith(api + "/samples/query") &&
    r.request().postDataJSON().rules[0]?.filters?.custom_tags === tag &&
    r.request().postDataJSON().rules[0]?.repeats === 2);
  await field(page, "自定义标签").first().fill(tag);
  await field(page, "重复次数").first().fill("2");
  const response = await plan;
  expect(response.status(), await response.text()).toBe(200);
  const result: Schema["PreviewResponse"] = await response.json();
  await expect(button(page, "提交评测")).toBeEnabled();
  expect(result.total_executions).toBe(result.paired_runs * 2);
  expect(result.required_generic_p0).toBe(standard ? 2 : 0);
  expect(result.required_scoped_p0).toBe(standard ? result.deduped_samples.filter(s =>
    s.sample_tier !== "generic" && s.is_must_pass).length : 0);
  const capacity = field(page, "容量预估");
  for (const value of [result.p95_estimation_basis, result.estimated_container_hours.toFixed(2),
    result.paired_runs, result.total_executions, result.available_concurrency, result.estimated_p95_minutes])
    await expect(capacity).toContainText(String(value));
  return { result, body: response.request().postDataJSON() };
}

export async function submit(page: Page, plan: Awaited<ReturnType<typeof picker>>, retry = false) {
  const response = post(page, api + "/batches");
  const begin = Date.now();
  await button(page, retry ? "重试原批次" : "提交评测").click();
  const r = await response;
  const duration = Date.now() - begin;
  expect(r.status(), await r.text()).toBe(200);
  const b: Schema["BatchManifest"] = await r.json();
  const body = r.request().postDataJSON();
  for (const key of ["skill_id", "is_standard_release", "optimization_goal", "dataset_version", "rules", "policy_migrations"]) {
    expect(body[key]).toEqual(plan.body[key]);
  }
  expect(body.expected_plan_sha256).toMatch(/^[0-9a-f]{64}$/);
  expect(body.expected_plan_sha256).toBe(plan.result.plan_sha256);
  expect(b.frozen_samples).toEqual(plan.result.planned_samples);
  expect(b.tag_query_rules).toEqual(body.rules);
  expect(b.skill_id).toBe(local);
  expect(b.dataset_version).toBe(body.dataset_version);
  expect(b.is_standard_release).toBe(body.is_standard_release);
  expect(body.policy_migrations).toHaveLength(1);
  expect(b.frozen_samples.map(s => [s.sample_id, s.repeats])).toEqual(plan.result.deduped_samples.map(s => [s.sample_id, s.repeats]));
  for (const key of ["paired_runs", "total_executions", "estimated_container_hours", "available_concurrency",
    "estimated_p95_minutes", "p95_estimation_basis"] as const) expect(b[key]).toBe(plan.result[key]);
  const tiers = b.gate_report_json!.tier_breakdown!;
  expect(tiers.generic.required).toBe(plan.result.required_generic_p0);
  expect(tiers.scoped.required).toBe(plan.result.required_scoped_p0);
  await expect(field(page, "评测批次")).toHaveValue(b.batch_run_id);
  console.log("Batch", b.batch_run_id, b.gate_status, duration, "ms", b.paired_runs, b.total_executions,
    b.estimated_container_hours, b.p95_estimation_basis, tiers);
  return { b, duration, body };
}

export async function mode(page: Page, failure: boolean) {
  await button(page, "MOCK MODE").click();
  const save = post(page, "/api/v1/dev/mock-faults");
  await field(page, "平台 A 故障模式").selectOption(failure ? "timeout_and_query_fails" : "normal");
  const result = await save;
  expect(result.status()).toBe(200);
  console.log("Top bar", await result.json());
  await page.keyboard.press("Escape");
}

export async function release(page: Page) {
  const created = post(page, releases);
  await approve(page).click();
  const response = await created;
  expect(response.status(), await response.text()).toBe(200);
  const row: Schema["ReleaseView"] = await response.json();
  await expect(page.getByTestId("selected-release")).toHaveText(row.release_id);
  console.log("Release", row.release_id, row.skill_id, row.batch_run_id, row.status);
  return row;
}

export async function verifyDecision(page: Page, row: Schema["ReleaseView"], choice = "pre") {
  await button(page, "人工确认").click();
  const modal = page.getByRole("dialog", { name: "待人工确认" });
  await expect(modal).toContainText("平台 A 查询失败");
  await expect(modal).toContainText(row.pending_operation!);
  await expect(modal).toContainText(row.skill_id!);
  const proof = row.precondition_receipt_json!;
  for (const [key, action] of [["pre", "rollback_compensate"], ["post", "complete_release"]]) {
    const goal = proof[key] as Record<string, string>;
    const card = page.getByTestId(action);
    for (const value of [goal.skill_version, goal.enterprise_bundle_sha256, goal.snapshot_id]) await expect(card).toContainText(value);
    await expect(card.getByRole("button")).toBeDisabled();
    console.log(row.pending_operation, action, goal);
  }
  const target = proof[choice] as Record<string, string>;
  await field(page, "人工核实版本").fill(target.skill_version);
  await field(page, "人工核实摘要").fill(target.enterprise_bundle_sha256);
  await page.getByLabel("已确认无在途请求").check();
  await expect(page.getByTestId(choice === "pre" ? "rollback_compensate" : "complete_release").getByRole("button")).toBeEnabled();
}

export async function compensate(page: Page, row: Schema["ReleaseView"]) {
  const path = releases + "/" + row.release_id + "/manual-confirm";
  const confirm = post(page, path);
  await page.getByTestId("rollback_compensate").getByRole("button").click();
  const response = await confirm;
  expect(response.status(), await response.text()).toBe(200);
  const result: Schema["ReleaseView"] = await response.json();
  expect(result.status).toBe("rolled_back_manual");
  expect(result.platform_a_receipt?.human_verified).toBe(true);
  await expect(page.getByRole("dialog")).toHaveCount(0);
  await expect(page.getByTestId("selected-release")).toHaveText(row.release_id);
  const replay = await page.request.post(path, { headers, data: response.request().postDataJSON() });
  expect(replay.status()).toBe(200);
  expect(await replay.json()).toEqual(result);
  console.log("Manual decision and replay", row.release_id, result.status, result.manual_decision_action);
  await mode(page, false);
}

export async function demo({ page }: { page: Page }) {
  const fast = await page.request.post("/api/v1/dev/mock-faults", { headers, data: { eval_fast_demo_mode: true } });
  expect((await fast.json()).eval_fast_demo_mode).toBe(true);
  const before = await active(page);
  for (let run = 0; run < 3; run++) {
    const { b, duration } = await submit(page, await picker(page));
    expect(b).toMatchObject({ gate_status: "PASS", paired_runs: 31, total_executions: 62 });
    expect(b.completed_at).toBeTruthy();
    console.log("Fast demo completed", b.batch_run_id, b.total_executions, duration, "ms");
    expect(duration).toBeLessThanOrEqual(3000);
  }
  await page.goto(seeded);
  await expect(approve(page)).toBeEnabled();
  await mode(page, true);
  const row = await release(page);
  expect(row.status).toBe("PENDING_MANUAL_CONFIRM");
  await verifyDecision(page, row);
  await compensate(page, row);
  expect(await active(page)).toEqual(before);
  const config = await page.request.get("/api/v1/dev/mock-faults", { headers });
  expect(await config.json()).toMatchObject({ eval_fast_demo_mode: true, platform_a_mode: "normal" });
}
