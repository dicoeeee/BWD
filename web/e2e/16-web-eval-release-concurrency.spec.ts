import { expect, type Page } from "@playwright/test";
import type { Schema } from "../src/api/client";
import { layout, nativeError, test } from "./runtime";
import { build, button, headers, live, publish } from "./kb_support";
import { active, api, approve, evidence16, field, home, local, post, release, releases, seeded } from "./evaluation_support";

const samples = api + "/samples";
const datasets = home + "&tab=datasets";
const draft = (sample_id: string) => ({
  sample_id, lineage_id: "peer-" + sample_id, product_id: "alpha", language: "java", build_tool: "maven",
  eval_category_code: "build/toolchain", difficulty: "easy", entry_scenario: "local_compile",
  skill_runtime_context: "local_checkout", expected_disposition: "must_fix", expected_route: "standard_flow",
  problem_input_uri: "s3://inputs/java", scoring_spec_json: {}, status: "active", is_must_pass: true,
});

async function peerSample(page: Page, id: string, p0 = true) {
  const result = await page.request.post(samples, { headers, data: { ...draft(id), is_must_pass: p0 } });
  expect(result.status(), await result.text()).toBe(200);
  return await result.json() as Schema["EvalSampleVersionRecord"];
}

async function readSample(page: Page, key: string) {
  const rows: Schema["EvalSampleVersionRecord"][] = await (await page.request.get(samples, { headers })).json();
  return rows.find(r => r.sample_id === key);
}

test("默认报告遇到新 PASS 和发布 409，继续显示原批次及其拒绝原因", async ({ page }) => {
  await page.goto(home);
  const id = "demo-gate-11b", newer = "peer-pass-16", key = "late-p0-review16";
  const batch = field(page, "评测批次");
  await expect(batch).toHaveValue(id);
  await expect(approve(page)).toBeEnabled();
  const src: Schema["BatchDetail"] = await (await page.request.get(api + "/batches/" + id, { headers })).json();
  await peerSample(page, key);
  try {
    const dataset_version = "ds-review-new";
    const frozen = await page.request.post(api + "/datasets/freeze", { headers, data: { dataset_version } });
    expect(frozen.status()).toBe(200);
    const peer = await page.request.post(api + "/batches", { headers, data: {
      batch_run_id: newer, dataset_version, dataset_manifest_sha256: (await frozen.json()).manifest_sha256,
      skill_id: local, is_standard_release: true, baseline_snapshot_id: src.baseline_snapshot_id,
      baseline_skill_ref: src.baseline_skill_ref, candidate_skill_ref: src.candidate_skill_ref,
      s8b_receipt_id: src.s8b_receipt_id, optimization_goal: "efficiency", gate_rule_version: "v2", rules: src.tag_query_rules,
    } });
    expect((await peer.json()).gate_status).toBe("PASS");
    const failure = nativeError(page, "POST", releases, 409);
    await approve(page).click();
    expect((await failure).request().postDataJSON().batch_run_id).toBe(id);
    await expect(batch.locator("option").first()).toHaveAttribute("value", newer);
    await expect(batch).toHaveValue(id);
    await expect(page.getByRole("alert")).toContainText(key);
    await expect(page.locator("p").filter({ hasText: key })).toBeVisible();
    await expect(approve(page)).toBeDisabled();
    await batch.selectOption(newer);
    await expect(approve(page)).toBeEnabled();
    await expect(page.getByRole("alert")).toHaveCount(0);
  } finally {
    expect((await page.request.patch(samples + "/" + key, { headers, data: { status: "excluded" } })).status()).toBe(200);
  }
});

async function disable(page: Page, node: string) {
  const repo = "bwd-kb-alpha", path = "/api/v1/kb/items/" + repo + "/" + node;
  const initial = await live(page);
  const item = await (await page.request.get(path, { headers })).json();
  const saved = await page.request.put(path, { headers, data: {
    markdown: item.markdown.replace("ai_access: true", "ai_access: false"),
    branch: "candidate/disable-review-" + node, snapshot_id: initial.snapshot_id, expected_blob_sha: item.blob_sha,
  } });
  expect(saved.status(), await saved.text()).toBe(200);
  const next = await build(page, initial, repo, (await saved.json()).commit_sha);
  await publish(page, initial.snapshot_id, next.snapshot_id, {
    release_kind: "kb_emergency_disable", disabled_nodes: [repo + ":" + node],
  });
  return next.snapshot_id;
}

test("仅回滚 Skill 时 KB 被推进，拒绝旧确认并按新快照重新确认", async ({ page }) => {
  await page.goto(seeded);
  const row = await release(page);
  expect(row.status).toBe("completed");
  const k1 = await disable(page, "PIT-0001");
  await page.goto(home + "&tab=releases&release_id=" + row.release_id);
  const check = page.getByLabel(/已确认兼容/), rollback = button(page, "一键回滚");
  await check.check();
  const k2 = await disable(page, "PIT-0002");
  expect(k1).not.toBe(k2);
  await expect(page.getByText(/已确认兼容/)).toContainText(k1);
  const before = await active(page);
  const path = releases + "/" + row.release_id + "/rollback";
  const rejected = nativeError(page, "POST", path, 409);
  await rollback.click();
  expect((await rejected).request().postDataJSON().expected_snapshot_id).toBe(k1);
  await expect(page.getByRole("alert")).toContainText("409");
  await expect(page.getByText(/已确认兼容/)).toContainText(k2);
  await expect(check).not.toBeChecked();
  await expect(rollback).toBeDisabled();
  expect(await active(page)).toEqual(before);
  await check.check();
  const saved = post(page, path);
  await rollback.click();
  const result = await saved;
  expect(result.request().postDataJSON().expected_snapshot_id).toBe(k2);
  const record = await result.json();
  expect(record).toMatchObject({ status: "completed", target_snapshot_id: k2,
    precondition_receipt_json: { kb_preserved: true } });
  await expect(page.getByTestId("selected-release")).toHaveText(record.release_id);
  expect((await active(page)).snapshot_id).toBe(k2);
});

test("仅追加标签与并发替换合并，不复活已删除的标签", async ({ page }) => {
  const id = "partial-a", path = samples + "/" + id;
  await page.goto(datasets);
  await field(page, "筛选标签").fill(id);
  await field(page, "选择 " + id).check();
  await button(page, "批量维护 (1)").click();
  await field(page, "追加标签").fill("newtag,other-reviewer");
  expect((await page.request.patch(path, { headers, data: { custom_tags: ["other-reviewer"] } })).status()).toBe(200);
  const saved = page.waitForResponse(r => r.url().endsWith(path) && r.request().method() === "PATCH");
  await button(page, "确认批量变更").click();
  await expect(page.getByRole("status")).toContainText("已保存 1 项");
  expect((await (await saved).json()).custom_tags).toEqual(["other-reviewer", "newtag"]);
  await expect(page.getByRole("row").filter({ hasText: id })).toContainText("other-reviewer · newtag");
});

test("同名 P0 抢先创建，409 后保留草稿，换 ID 可保存", async ({ page }) => {
  const id = "duplicate-16";
  await page.goto(datasets);
  await button(page, "新建样本").click();
  for (const [name, value] of Object.entries({ "样本 ID": id, "家族 ID": "author-16", 语言: "java",
    构建工具: "maven", 问题分类: "build/toolchain", "输入包 URI": "s3://inputs/java" })) await field(page, name).fill(value);
  const previous = await peerSample(page, id);
  const failure = nativeError(page, "POST", samples + "?create_only=true", 409);
  await button(page, "保存草稿").click();
  await failure;
  await expect(page.getByRole("dialog").getByRole("alert")).toContainText("409");
  await expect(field(page, "家族 ID")).toHaveValue("author-16");
  expect(await readSample(page, id)).toEqual(previous);
  await field(page, "样本 ID").fill("fresh-16");
  await button(page, "保存草稿").click();
  await expect(page.getByRole("status")).toContainText("fresh-16 已保存 · v1");
});

test("单项修改遇到版本冲突时保留编辑内容，回读后可重新编辑", async ({ page }) => {
  const id = "edit-16", path = samples + "/" + id;
  await peerSample(page, id, false);
  await page.goto(datasets);
  await field(page, "筛选标签").fill(id);
  await button(page, "编辑").click();
  await field(page, "语言").fill("cpp");
  const newer = await page.request.patch(path, { headers, data: { language: "go" } });
  expect(newer.status()).toBe(200);
  const failure = nativeError(page, "PATCH", path, 409);
  await button(page, "保存变更").click();
  expect((await failure).request().postDataJSON().expected_sample_version).toBe(1);
  await expect(page.getByRole("alert")).toContainText("409");
  await expect(field(page, "语言")).toHaveValue("cpp");
  expect(await readSample(page, id)).toEqual(await newer.json());
  await button(page, "关闭").click();
  await expect(page.getByRole("row").filter({ hasText: id })).toContainText("go");
  await button(page, "编辑").click();
  await expect(field(page, "语言")).toHaveValue("go");
  await field(page, "语言").fill("cpp");
  const heat = page.waitForResponse(r => r.url().endsWith(samples + "/heatmap") && r.request().method() === "GET");
  await button(page, "保存变更").click();
  expect((await heat).status()).toBe(200);
  await expect(page.getByRole("status")).toContainText("已保存 · v3");
  // The toast precedes the list and heatmap refetch. Measure the current canvas only.
  const updated = page.getByRole("row").filter({ hasText: id });
  await expect(updated).toContainText("v3");
  await expect(updated).toContainText("cpp");
  expect(await readSample(page, id)).toMatchObject({ sample_version: 3, language: "cpp" });
  const layers = field(page, "语言 × 分类 × 难度").locator("canvas");
  await expect.poll(() => layers.evaluateAll(nodes => nodes.length > 0 && nodes.every(node => {
    const box = node.getBoundingClientRect();
    return node.isConnected && box.width > 100 && box.height > 100;
  }))).toBe(true);
  await layout(page);
});

test("批量改难度和追加标签遇到版本冲突，整项保留，重审后合并", async ({ page }) => {
  const id = "mixed-16", path = samples + "/" + id;
  await peerSample(page, id, false);
  await page.goto(datasets);
  await field(page, "筛选标签").fill(id);
  const selected = field(page, "选择 " + id);
  await selected.check();
  async function prepare() {
    await button(page, "批量维护 (1)").click();
    await field(page, "追加标签").fill("mine");
    await field(page, "批量难度").selectOption("hard");
  }
  await prepare();
  const newer = await page.request.patch(path, { headers, data: { custom_tags: ["peer"], difficulty: "medium" } });
  expect(newer.status()).toBe(200);
  const failure = nativeError(page, "PATCH", path, 409);
  await button(page, "确认批量变更").click();
  expect((await failure).request().postDataJSON().expected_sample_version).toBe(1);
  await expect(page.getByRole("status")).toContainText("写入冲突");
  await expect(selected).toBeChecked();
  await expect(page.getByRole("row").filter({ hasText: id })).toContainText("medium");
  expect(await readSample(page, id)).toEqual(await newer.json());
  await prepare();
  await button(page, "确认批量变更").click();
  await expect(page.getByRole("status")).toContainText("已保存 1 项");
  await expect(selected).not.toBeChecked();
  expect(await readSample(page, id)).toMatchObject({ difficulty: "hard", sample_version: 3, custom_tags: ["peer", "mine"] });
});

test("同版本状态变化，排除冲突后刷新列表清除旧告警", async ({ page }) => {
  const id = "partial-a", path = samples + "/" + id;
  const old = await page.request.patch(path, { headers, data: { status: "suspect_defect" } });
  expect(old.status()).toBe(200);
  const version = (await old.json()).sample_version;
  await page.goto(datasets);
  await field(page, "筛选标签").fill(id);
  await expect(button(page, "排除")).toBeEnabled();
  const peer = await page.request.patch(path, { headers, data: { status: "active" } });
  const live = await peer.json();
  expect(live).toMatchObject({ status: "active", sample_version: version });
  const conflict = nativeError(page, "PATCH", path, 409);
  await button(page, "排除").click();
  expect((await conflict).request().postDataJSON()).toMatchObject({ expected_status: "suspect_defect" });
  await expect(page.getByRole("alert")).toContainText("409");
  await button(page, "重试").click();
  await expect(page.getByRole("row").filter({ hasText: id })).toContainText("active");
  expect(await readSample(page, id)).toEqual(live);
  await expect(button(page, "排除")).toHaveCount(0);
  await expect(page.getByRole("alert")).toHaveCount(0);
  await layout(page);
  await page.screenshot({ path: evidence16 + "/after-exclusion.png", animations: "disabled" });
});
