import { expect, type Page } from "@playwright/test";
import { test, layout, nativeError } from "./runtime";
import type { Schema } from "../src/api/client";
import { build, button, drawer, headers, hit, live, publish } from "./kb_support";

const alpha = "bwd-kb-alpha:CASE-0001";
const shared = "bwd-kb-shared:CASE-0001";

async function comparison(page: Page, name: string) {
  await layout(page);
  await page.screenshot({ path: `../artifacts/acceptance/14-web-kb-graph-wiki/rework-1/after-${name}.png`, animations: "disabled" });
}

test("409 · default online snapshot changes during refresh, only explicit adoption changes the draft base", async ({ page }) => {
  const repo = "bwd-kb-beta";
  const endpoint = "/api/v1/kb/items/" + repo + "/CASE-0001";
  const initial = await live(page);
  await page.goto("/kb?node_ref=" + repo + ":CASE-0001");
  await hit(page, repo + ":CASE-0001");
  await button(page, "编辑候选").click();
  expect(new URL(page.url()).searchParams.has("snapshot_id")).toBe(false);
  const editor = page.getByLabel("Git 原文");
  const draft = await editor.inputValue() + "\n用户未提交的核验说明\n";
  await editor.fill(draft);
  const peerEdit = async (path: string, disable = false) => {
    const item: Schema["Item"] = await (await page.request.get(path, { headers })).json();
    const peer = await page.request.put(path, { headers, data: {
      markdown: disable ? item.markdown.replace("ai_access: true", "ai_access: false") : item.markdown + "\n同事的新版本\n",
      branch: disable ? "candidate/disable-peer" : "candidate/kb",
      snapshot_id: initial.snapshot_id, expected_blob_sha: item.blob_sha,
    } });
    expect(peer.status()).toBe(200);
    return await peer.json() as Schema["GitCommitReceipt"];
  };
  const peer = await peerEdit(endpoint);
  const failed = nativeError(page, "PUT", endpoint, 409);
  await button(page, "提交至候选分支").click();
  const original = (await failed).request().postDataJSON();
  await expect(drawer(page)).toContainText("草稿已保留");
  await expect(page).toHaveURL(new RegExp("snapshot_id=" + initial.snapshot_id));
  const review = await build(page, initial, repo, peer.commit_sha);
  const disabled = await peerEdit(endpoint.replace("CASE-0001", "PIT-0001"), true);
  const next = await build(page, initial, repo, disabled.commit_sha);
  await publish(page, initial.snapshot_id, next.snapshot_id, {
    release_kind: "kb_emergency_disable", disabled_nodes: [repo + ":PIT-0001"],
  });
  const refreshed = page.waitForResponse(r => r.url().endsWith("/kb/snapshots"));
  await button(page, "刷新基线").click();
  expect((await refreshed).status()).toBe(200);
  await expect(page.getByLabel("知识快照").locator("option").filter({ hasText: "线上" })).toHaveAttribute("value", next.snapshot_id);
  await expect(drawer(page)).toBeVisible();
  await expect(editor).toHaveValue(draft);
  await expect(page.getByText(/核对原文 ·/)).toBeVisible();
  await comparison(page, "draft");
  const select = page.getByLabel("核对快照");
  for (const id of [next.snapshot_id, review.snapshot_id]) {
    await select.selectOption(id);
    await expect(select).toHaveValue(id);
    await expect(page.getByText(/核对原文 ·/)).toBeVisible();
    await expect(editor).toHaveValue(draft);
    await expect(drawer(page).getByText(/基线 blob/)).toContainText(original.expected_blob_sha);
  }
  await drawer(page).locator("summary").click();
  await expect(drawer(page)).toContainText("同事的新版本");
  await button(page, "已核对，采用此基线并保留草稿").click();
  await expect(editor).toHaveValue(draft);
  const saving = page.waitForResponse(r => r.request().method() === "PUT");
  await button(page, "提交至候选分支").click();
  const saved = await saving;
  expect(saved.request().postDataJSON()).toMatchObject({ snapshot_id: review.snapshot_id, expected_blob_sha: peer.blob_sha, markdown: draft });
  expect(saved.status()).toBe(200);
  await expect(drawer(page)).toContainText("已提交");
});

test("Shared Agent preview · one product at a time, global card and editor", async ({ page }) => {
  const snapshot_id = process.env.KB_TEST_PREVIEW!;
  const tools: string[] = [];
  page.on("request", r => { if (r.url().includes("/kb/tools/")) tools.push(r.url()); });
  await page.goto(`/kb?node_ref=${shared}&snapshot_id=${snapshot_id}`);
  await hit(page, shared);
  const panel = drawer(page);
  const raw = page.getByLabel("Git 原文");
  await button(page, "编辑候选").click();
  const original = await raw.inputValue();
  await button(page, "Agent 原文").click();
  const preview = panel.locator("pre:visible");
  await comparison(page, "preview");
  await expect(preview).not.toContainText("CONFLICTS_WITH");
  const product = panel.getByLabel("Agent 产品视角");
  await expect(product).toHaveValue("");
  for (const id of ["alpha", "beta"]) {
    await product.selectOption(id);
    const reference = await page.request.post("/api/v1/kb/tools/read", { headers, data: {
      snapshot_id, node_ref: shared, product: id, run_id: "preview-reference", failure_object_key: id,
    } });
    expect(reference.status()).toBe(200);
    const expected = (await reference.json()).rendered_markdown;
    expect(expected).toContain("CONFLICTS_WITH · bwd-kb-" + id + ":CASE-0001");
    await expect.poll(() => preview.textContent()).toBe(expected);
    await expect(preview).not.toContainText(id === "alpha" ? "bwd-kb-beta:" : "bwd-kb-alpha:");
  }
  await page.getByLabel("选择 Skill").selectOption("alpha-core-version");
  await expect(product).toHaveValue("beta");
  await product.selectOption("");
  await expect(preview).not.toContainText("CONFLICTS_WITH");
  await button(page, "结构化卡片").click();
  for (const ref of [alpha, "bwd-kb-beta:CASE-0001"]) {
    await expect(panel.locator(`[data-node-ref="${ref}"]`)).toHaveCount(1);
  }
  await button(page, "编辑候选").click();
  await expect(raw).toHaveValue(original);
  expect(tools).toEqual([]);
});

test("Wiki 409 · approved but unwritten row offers independent retry with the frozen SHA", async ({ page }) => {
  const id = process.env.KB_TEST_RETRY!;
  const path = "/api/v1/kb/wiki-migrations/" + id + "/decision";
  const decisions: string[] = [];
  page.on("request", r => { if (r.url().endsWith("/decision")) decisions.push(new URL(r.url()).pathname); });
  await page.goto(`/kb?tab=wiki&product=alpha&batch_id=${process.env.KB_TEST_RETRY_BATCH}`);
  await expect(page.getByText("抽检通过", { exact: true })).toBeVisible();
  await page.getByRole("checkbox", { disabled: false }).check();
  const failed = nativeError(page, "POST", path, 409);
  await button(page, "逐条批准（1）").click();
  const first = (await failed).request().postDataJSON();
  expect(first.expected_blob_sha).toMatch(/^[a-f0-9]{40}$/);
  await expect(page.getByText(/批准成功 0 · 409 冲突 1/)).toBeVisible();
  await expect(page.getByText("条目已批准", { exact: true })).toHaveCount(2);
  await expect(page.locator("td code.text-pass")).toHaveCount(1);
  await comparison(page, "wiki");
  const summary = page.getByRole("status").filter({ hasText: "409" });
  await expect(summary).toContainText("已批准，待补写");
  await expect(summary.getByRole("button", { name: /补写/ })).toBeEnabled();
  const row = page.locator("tr").filter({ hasText: "待补写" });
  await expect(row.getByRole("checkbox")).toBeDisabled();
  await expect(row.getByRole("button", { name: "补写 Git" })).toBeEnabled();
  await page.reload();
  const writing = page.waitForResponse(r => r.url().endsWith(path));
  await row.getByRole("button", { name: "补写 Git" }).click();
  const retried = await writing;
  expect(retried.request().postDataJSON()).toEqual(first);
  expect(retried.status()).toBe(200);
  expect((await retried.json()).last_applied_commit).toBeTruthy();
  await expect(page.locator("td code.text-pass")).toHaveCount(2);
  await expect(button(page, "补写 Git")).toHaveCount(0);
  expect(decisions).toEqual([path, path]);
});

test("Scoped shared pitfall · readable by Alpha does not grant a non-reviewer emergency access", async ({ page }) => {
  const ref = "bwd-kb-shared:PIT-0005";
  await page.goto("/kb?node_ref=" + ref);
  await page.getByLabel("演示身份").selectOption("alpha");
  await hit(page, ref);
  await button(page, "Agent 原文").click();
  await expect(drawer(page).locator("pre:visible")).toContainText("access_scope: product:alpha");
  await expect(button(page, "紧急停用")).toHaveCount(0);
});

test("Scoped shared pitfall · empty public preview still permits reviewer disable and release", async ({ page }) => {
  const ref = "bwd-kb-shared:PIT-0005";
  const online = await live(page);
  const url = "/kb?node_ref=" + ref;
  const disable = button(page, "紧急停用");
  await page.goto(url + "&snapshot_id=" + process.env.KB_TEST_SNAPSHOT);
  await hit(page, ref);
  await expect(button(page, "Agent 原文")).toBeVisible();
  await expect(disable).toHaveCount(0);
  await page.goto(url);
  await hit(page, ref);
  await expect(page.getByLabel("知识快照")).toHaveValue(online.snapshot_id);
  await expect(button(page, "Agent 原文")).toBeVisible();
  const card = await disable.count();
  await button(page, "Agent 原文").click();
  const panel = drawer(page);
  const preview = panel.locator("pre:visible");
  const product = panel.getByLabel("Agent 产品视角");
  await expect(product).toHaveValue("");
  await expect(preview).toContainText("对 Agent 不可见");
  const publicOnly = await disable.count();
  await layout(page);
  await page.screenshot({ path: "../artifacts/acceptance/14-web-kb-graph-wiki/rework-2/after-public.png", animations: "disabled" });
  await product.selectOption("alpha");
  const reference = await page.request.post("/api/v1/kb/tools/read", { headers, data: {
    snapshot_id: online.snapshot_id, node_ref: ref, product: "alpha",
    run_id: "scoped-pitfall", failure_object_key: ref,
  } });
  expect(reference.status()).toBe(200);
  const original = (await reference.json()).rendered_markdown;
  expect(original).toContain("access_scope: product:alpha");
  await expect.poll(() => preview.textContent()).toBe(original);
  const counts = { card, publicOnly, alpha: await disable.count() };
  console.log(ref, "Alpha Agent read", reference.status(), "emergency controls", counts);
  expect(counts).toEqual({ card: 1, publicOnly: 1, alpha: 1 });
  await disable.click();
  await page.getByLabel("停用方式").selectOption("status");
  const edited = page.waitForResponse(r => r.request().method() === "PUT");
  const built = page.waitForResponse(r => r.url().endsWith("/kb/snapshots/build"));
  await button(page, "生成停用快照").click();
  const response = await edited;
  expect(response.status()).toBe(200);
  expect(response.request().postDataJSON().markdown).toContain("status: deprecated");
  const target = await built;
  expect(target.status()).toBe(200);
  const snapshot: Schema["Snapshot"] = await target.json();
  await expect(page.getByRole("link", { name: /前往发布中心/ })).toHaveAttribute("href",
    "/evaluation?tab=releases&action=kb_emergency_disable&snapshot_id=" + snapshot.snapshot_id);
  await publish(page, online.snapshot_id, snapshot.snapshot_id, {
    release_kind: "kb_emergency_disable", disabled_nodes: [ref],
  });
});
