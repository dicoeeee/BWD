import { expect, type Page } from "@playwright/test";
import type { Schema } from "../src/api/client";
import { layout, nativeError, test } from "./runtime";
import { button, headers } from "./kb_support";
import { api, evidence16, field, picker, post, submit } from "./evaluation_support";

const batches = api + "/batches";
const first = "demo-eval-012", second = "demo-eval-045", removed = "demo-tier-alpha-product";

async function setActive(page: Page, id: string, active: boolean) {
  const result = await page.request.patch(api + "/samples/" + id, { headers, data: {
    status: active ? "active" : "suspect_defect", expected_status: active ? "suspect_defect" : "active",
    expected_sample_version: 1,
  } });
  expect(result.status(), await result.text()).toBe(200);
  expect(await result.json()).toMatchObject({ sample_version: 1, sample_grade: "p0_must_pass" });
}

const workload = (p: Schema["PreviewResponse"]) => [
  p.required_generic_p0, p.required_scoped_p0, p.paired_runs, p.total_executions,
  p.estimated_container_hours, p.available_concurrency, p.estimated_p95_minutes, p.p95_estimation_basis,
];

for (const swap of [false, true]) test("提交前 P0 " + (swap ? "等时换题" : "减少") + "，409 后核对新计划再提交", async ({ page }) => {
  test.setTimeout(60000);
  const id = swap ? first : removed;
  const disabled = new Set<string>();
  try {
    if (swap) {
      await setActive(page, second, false);
      disabled.add(second);
    }
    const original = await picker(page);
    const before = original.result;
    expect(before.planned_samples.some(s => s.sample_id === id)).toBe(true);
    if (swap) expect(before.planned_samples.some(s => s.sample_id === second)).toBe(false);
    await setActive(page, id, false);
    disabled.add(id);
    if (swap) {
      await setActive(page, second, true);
      disabled.delete(second);
    }
    const conflict = nativeError(page, "POST", batches, 409);
    const refresh = post(page, api + "/samples/query");
    await button(page, "提交评测").click();
    const rejected = await conflict;
    expect((await rejected.json()).code).toBe("EVAL_PLAN_CHANGED");
    const attempt = rejected.request().postDataJSON();
    expect(attempt.expected_plan_sha256).toBe(before.plan_sha256);
    const response = await refresh;
    expect(response.status()).toBe(200);
    expect(response.request().postDataJSON()).toEqual(original.body);
    const result: Schema["PreviewResponse"] = await response.json();
    expect(result.plan_sha256).not.toBe(before.plan_sha256);
    const current = result.planned_samples.map(s => s.sample_id);
    expect(current).not.toContain(id);
    const alert = page.getByRole("alert");
    await expect(alert).toContainText("本次未派发");
    await expect(alert).toContainText("移除 " + id);
    if (swap) {
      expect(workload(result)).toEqual(workload(before));
      expect(current).toContain(second);
      await expect(alert).toContainText("新增 " + second);
    } else {
      expect(workload(before).slice(0, 4)).toEqual([2, 21, 31, 62]);
      expect(workload(result).slice(0, 4)).toEqual([2, 20, 30, 60]);
    }
    await expect(field(page, "容量预估")).toContainText(result.estimated_container_hours.toFixed(2));
    await expect(field(page, "自定义标签")).toHaveValue("demo_tiered");
    await expect(field(page, "重复次数")).toHaveValue("2");
    await expect(button(page, "提交评测")).toBeDisabled();
    const listing: Schema["BatchManifest"][] = await (await page.request.get(batches, { headers })).json();
    expect(listing.some(b => b.batch_run_id === attempt.batch_run_id)).toBe(false);
    console.log("Rejected before freeze", attempt.batch_run_id, workload(before), "→", workload(result),
      "removed", id, "added", swap ? second : "none");
    await layout(page);
    await page.screenshot({ path: evidence16 + (swap ? "/after-swap.png" : "/after-reduced.png"), animations: "disabled" });
    await button(page, "确认新计划").click();
    await expect(alert).toHaveCount(0);
    const { b } = await submit(page, { result, body: original.body });
    expect(b.batch_run_id).not.toBe(attempt.batch_run_id);
    const detail: Schema["BatchDetail"] = await (await page.request.get(batches + "/" + b.batch_run_id, { headers })).json();
    const executed = detail.runs.map(r => [r.sample_id, r.arm, r.actual_sample_version, r.repeat_idx]);
    const planned = result.planned_samples.flatMap(s => Array.from({ length: s.repeats }, (_, i) => [
      [s.sample_id, "baseline", s.baseline_sample_version, i + 1],
      [s.sample_id, "candidate", s.candidate_sample_version, i + 1],
    ]).flat());
    expect(executed.sort()).toEqual(planned.sort());
    console.log("Confirmed and matched both arms", b.batch_run_id, executed.length);
  } finally {
    for (const sample of disabled) await setActive(page, sample, true);
  }
});

test("冻结后 P0 改变，原请求重试使用存档计划与原运行 UUID", async ({ page }) => {
  test.setTimeout(60000);
  const plan = await picker(page);
  const { body, b } = await submit(page, plan);
  const read = async (): Promise<Schema["BatchDetail"]> =>
    (await page.request.get(batches + "/" + b.batch_run_id, { headers })).json();
  const original = await read();
  await setActive(page, second, false);
  try {
    const replay = await page.request.post(batches, { headers, data: body });
    expect(replay.status(), await replay.text()).toBe(200);
    const retried = await read();
    expect(retried.frozen_samples).toEqual(plan.result.planned_samples);
    expect(retried.runs).toHaveLength(62);
    expect(retried.runs.map(r => r.run_uuid).sort()).toEqual(original.runs.map(r => r.run_uuid).sort());
    console.log("Replayed frozen batch", b.batch_run_id, "62 identical UUIDs");
  } finally {
    await setActive(page, second, true);
  }
});
