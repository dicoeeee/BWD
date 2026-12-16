import { expect, type Page } from "@playwright/test";
import { test, layout, nativeError } from "./runtime";
import type { Schema } from "../src/api/client";
import { build, button, drawer, graph, headers, hit, live, publish, settled } from "./kb_support";

const candidate = process.env.KB_TEST_SNAPSHOT!;
const alpha = "bwd-kb-alpha:CASE-0001";
const shared = "bwd-kb-shared:CASE-0001";
const url = `/kb?node_ref=${alpha}&snapshot_id=${candidate}`;
const shot = async (page: Page, file: string) => {
  await layout(page);
  await page.screenshot({ path: `../artifacts/acceptance/14-web-kb-graph-wiki/rework-1/${file}.png`, animations: "disabled" });
};

test("G6 · stable canonical nodes, parallel declarations, themes and Skill isolation", async ({ page }) => {
  const reads: string[] = [];
  page.on("request", r => { if (r.url().includes("/kb/")) reads.push(r.url()); });
  const response = page.waitForResponse(r => r.url().endsWith("/kb/graph"));
  await page.goto(url);
  const data: Schema["Graph"] = await (await response).json();
  await settled(page);
  for (const id of [alpha, shared]) await expect(graph(page).locator(`[data-node-ref="${id}"]`)).toHaveCount(1);
  const parallel = data.edges.filter(e => e.src_ref === alpha && e.dst_ref === shared);
  expect(new Set(parallel.map(e => e.edge_id)).size).toBe(2);
  for (const edge of parallel) await expect(graph(page).locator(`[data-edge-id="${edge.edge_id}"]`)).toHaveCount(1);
  await shot(page, "01-main-light");
  const options = page.getByLabel("仓库筛选").locator("option");
  const repos = await options.allTextContents();
  const original = [...reads];
  await page.getByLabel("选择 Skill").selectOption("alpha-core-version");
  await expect(page.getByLabel("知识快照")).toHaveValue(candidate);
  await expect(options).toHaveText(repos);
  await page.getByTitle("切换深色").click();
  await settled(page);
  await shot(page, "02-main-dark");
  await page.getByTitle("切换浅色").click();
  await settled(page);
  expect(reads).toEqual(original);
  expect(reads.some(r => r.includes("/tools/"))).toBe(false);
  const edge = parallel.find(e => e.edge_type === "CONFLICTS_WITH")!;
  const point = await graph(page).locator(`[data-edge-id="${edge.edge_id}"]`).evaluate(el =>
    ({ x: Number(el.getAttribute("data-x")), y: Number(el.getAttribute("data-y")) }));
  await graph(page).locator("canvas").click({ position: point });
  const pop = page.getByRole("region", { name: "关系属性" });
  await expect(pop).toContainText("relations/cross_links.yaml");
  await expect(pop).toContainText(edge.blob_sha);
  await hit(page, alpha);
  await expect(drawer(page)).toContainText("根因机制");
  await expect(drawer(page).locator('canvas')).toBeVisible();
  await settled(page);
  await expect(pop).toBeVisible();
  await shot(page, "03-interactive-graph-edge-and-drawer");
});

test("Renamed vocabulary, merged original pattern anchor, next hop and embed", async ({ page }) => {
  await page.goto(url + "&embed=1");
  await settled(page);
  await expect(page.locator("aside, header")).toHaveCount(0);
  await shot(page, "06-embed-mode");
  await hit(page, "vocab:tech:jdk:17");
  await expect(drawer(page)).toContainText("OpenJDK 17");
  await expect(drawer(page)).toContainText("jdk17");
  await button(page, "关闭详情").click();
  await hit(page, "pat:PAT-DEMO-002");
  await expect(drawer(page)).toContainText("Java 21");
  await expect(drawer(page)).toContainText("12");
  await expect(drawer(page).getByRole("link")).toHaveAttribute("href", /pattern_id=PAT-DEMO-002/);
  await button(page, "关闭详情").click();
  const more = page.waitForResponse(r => r.url().endsWith("/kb/graph") && r.request().postDataJSON().hops === 2);
  await hit(page, alpha, true);
  const expanded: Schema["Graph"] = await (await more).json();
  await settled(page);
  await expect(graph(page).locator("[data-node-ref]")).toHaveCount(expanded.nodes.length);
  await page.getByTitle("展开画布").click();
  await expect(graph(page).locator("canvas")).toHaveAttribute("width", /1[34]\d\d/);
  await layout(page);
  await page.screenshot({ path: "../.local_runtime/t14/two-hops.png" });
  await page.goto(`/kb?node_ref=pat:PAT-DEMO-002&snapshot_id=${candidate}`);
  await settled(page);
  await expect(graph(page)).toContainText("PAT-DEMO-002");
  await page.getByLabel("布局").selectOption("dagre");
  await settled(page);
  await button(page, "案例").click();
  await expect(graph(page).locator(`[data-node-ref="${alpha}"]`)).toHaveCount(0);
  await button(page, "案例").click();
  await settled(page);
  await expect(graph(page).locator(`[data-node-ref="${alpha}"]`)).toHaveCount(1);
});

test("Human search · no budget, server filters, managed items and real empty state", async ({ page }) => {
  const tools: string[] = [];
  page.on("request", r => { if (r.url().includes("/kb/tools/")) tools.push(r.url()); });
  await page.goto(url);
  await settled(page);
  const submit = async (action: () => Promise<unknown>) => {
    const result = page.waitForResponse(r => r.url().endsWith("/kb/search"));
    await action();
    const response = await result;
    expect(response.status()).toBe(200);
    return (await response.json() as Schema["SearchResults"]).items;
  };
  for (const text of ["Maven", "Java 11", "目标版本", "编译器"]) {
    await page.getByLabel("检索内容").fill(text);
    expect((await submit(() => button(page, "检索").click())).length).toBeGreaterThan(0);
  }
  const filter = (name: string, value: string) => submit(() => page.getByLabel(name).selectOption(value));
  const product = await filter("仓库筛选", "bwd-kb-alpha");
  expect(product.every(c => c.node_ref.startsWith("bwd-kb-alpha:"))).toBe(true);
  const scoped = await filter("作用域筛选", "product");
  expect(scoped.length).toBeGreaterThan(0);
  expect(scoped.every(c => c.scope.level === "product")).toBe(true);
  for (const status of ["draft", "deprecated"]) {
    const result = await filter("状态筛选", status);
    expect(result.length).toBeGreaterThan(0);
    expect(result.every(c => c.status === status)).toBe(true);
    await expect(button(page, "查看条目详情")).toBeVisible();
  }
  await page.getByLabel("企业分类").fill("build/no-such-category");
  expect(await submit(() => button(page, "检索").click())).toHaveLength(0);
  await expect(page.getByText("没有符合条件的知识或案例")).toBeVisible();
  expect(tools).toEqual([]);
  await shot(page, "05-empty-state");
});

test("Git Markdown and filtered Agent preview stay separate across history and edits", async ({ page }) => {
  await page.goto(url);
  await hit(page, alpha);
  const panel = drawer(page);
  await button(page, "Agent 原文").click();
  await expect(panel).toContainText("只读");
  await expect(panel.locator("pre:visible")).not.toContainText("PIT-0002");
  await expect(panel.locator("pre:visible")).toContainText("HAS_PITFALL");
  await button(page, "历史 Diff").click();
  await button(page, "对比提交").click();
  await expect(panel.locator('[data-component="git-diff-view"]')).toContainText("PIT-0002");
  await button(page, "编辑候选").click();
  const source = page.getByLabel("Git 原文");
  const raw = await source.inputValue();
  expect(raw).toContain("PIT-0002");
  expect(raw).not.toContain("HAS_PITFALL");
  const updated = raw + "\n补充验证记录\n";
  await source.fill(updated);
  const receipt = page.waitForResponse(r => r.request().method() === "PUT");
  await button(page, "提交至候选分支").click();
  const response = await receipt;
  expect(response.status()).toBe(200);
  expect(response.request().postDataJSON().markdown).toBe(updated);
  await expect(panel).toContainText("已提交");
  await button(page, "历史 Diff").click();
  await button(page, "对比提交").click();
  await expect(panel.locator('[data-component="git-diff-view"]')).toContainText("补充验证记录");
  await button(page, "脱敏晋升").click();
  await page.getByLabel("脱敏 Markdown").fill(`---
id: CASE-PUBLIC-JDK
type: case
title: 兼容模块 Java 编译目标核查
summary: 对比工具链与模块的 release 声明
category: build/toolchain
scope: {level: stack_family, ref: java-maven}
status: published
ai_access: true
access_scope: internal-public
---
## 适用条件
未使用高版本 API 的兼容模块。
`);
  await button(page, "创建晋升 PR").click();
  await expect(page.getByRole("dialog", { name: "知识治理" })).toContainText("已创建 PR");
});

test("Wiki cold start → emergency disable → real release validation", async ({ page }) => {
  const online = await live(page);
  const wiki = await build(page, online, "bwd-kb-alpha", process.env.KB_TEST_WIKI_PIN!);
  await publish(page, online.snapshot_id, wiki.snapshot_id, {
    release_kind: "kb_cold_start", wiki_batch_id: process.env.KB_TEST_COLD,
  });
  const ref = "bwd-kb-alpha:PIT-0001";
  await page.goto(`/kb?node_ref=${ref}`);
  await hit(page, ref);
  const active = await page.getByLabel("知识快照").inputValue();
  await button(page, "紧急停用").click();
  const target = page.waitForResponse(r => r.url().endsWith("/kb/snapshots/build"));
  await button(page, "生成停用快照").click();
  const snapshot: Schema["Snapshot"] = await (await target).json();
  expect(active).toBe(wiki.snapshot_id);
  expect(snapshot.is_active_release).toBe(false);
  expect(snapshot.snapshot_id).not.toBe(active);
  const link = page.getByRole("link", { name: /前往发布中心/ });
  await expect(link).toHaveAttribute("href", "/evaluation?tab=releases&action=kb_emergency_disable&snapshot_id=" + snapshot.snapshot_id);
  await link.click();
  await expect(page).toHaveURL(/evaluation\?tab=releases&action=kb_emergency_disable&snapshot_id=/);
  await publish(page, active, snapshot.snapshot_id, {
    release_kind: "kb_emergency_disable", disabled_nodes: [ref],
  });
});

test("Alpha · real candidate/wiki conflict, frozen source, read-only comparison and reject", async ({ page }) => {
  const reads: string[] = [];
  page.on("request", r => { if (/wiki-migrations\/[a-f0-9]+$/.test(r.url())) reads.push(r.url()); });
  await page.goto(`/kb?tab=wiki&product=alpha&batch_id=${process.env.KB_TEST_WIKI}`);
  await expect(page.getByText("人工修改冲突")).toBeVisible();
  await expect(button(page, "补写 Git")).toHaveCount(0);
  await expect(page.getByRole("checkbox")).toBeDisabled();
  expect(reads).toHaveLength(0);
  await button(page, "三栏审校").click();
  const review = page.getByRole("region", { name: "只读三栏审校" });
  await expect(review.locator('[data-component="git-diff-view"]')).toContainText("人工补充的验证步骤");
  await expect(review).toContainText("candidate/wiki");
  await expect(review).toContainText("blob_sha");
  await expect(review.locator("textarea,input,[contenteditable=true]")).toHaveCount(0);
  await expect(button(page, "批准条目")).toHaveCount(0);
  expect(reads).toHaveLength(1);
  await shot(page, "04-interactive-wiki-3col-conflict");
  await button(page, "退审").click();
  await expect(page.getByText("已退审")).toBeVisible();
  await expect(page.getByText("未达阈值 · 整批退回")).toBeVisible();
});

test("Beta · approved batch, sequential review and Git receipts, start next product import", async ({ page }) => {
  await page.goto(`/kb?tab=wiki&product=beta&batch_id=${process.env.KB_TEST_BULK}`);
  const enabled = page.locator('input[type="checkbox"]:enabled');
  await expect(page.getByText("已抽检 1 / 2")).toBeVisible();
  await expect(enabled).toHaveCount(0);
  await expect(page.getByText("条目已批准", { exact: true })).toHaveCount(1);
  await expect(page.locator("td code.text-pass")).toHaveCount(0);
  const sample = page.locator("tr").filter({ hasText: "样本" }).filter({ hasText: "待审核" });
  await sample.getByRole("button", { name: "三栏审校" }).click();
  await expect(page.getByText("该路径尚无文件")).toBeVisible();
  await button(page, "批准条目").click();
  await expect(page.getByText("抽检通过", { exact: true })).toBeVisible();
  await expect(page.locator("td code.text-pass")).toHaveCount(2);
  await expect(enabled).toHaveCount(2);
  const events: string[] = [];
  page.on("request", r => { if (r.url().endsWith("/decision")) events.push("post"); });
  page.on("response", r => { if (r.url().endsWith("/decision")) events.push(String(r.status())); });
  await enabled.nth(0).check();
  await enabled.nth(1).check();
  await button(page, "逐条批准（2）").click();
  await expect(page.getByText(/批准成功 2 · 409 冲突 0/)).toBeVisible();
  expect(events).toEqual(["post", "200", "post", "200"]);
  await expect(page.locator("td code.text-pass")).toHaveCount(4);
  const batch = page.waitForResponse(r => r.url().endsWith("/wiki-migrations/batches"));
  await button(page, "发起迁移").click();
  expect((await batch).status()).toBe(202);
  await expect(page.getByText("导入中")).toBeVisible();
});

test("A delayed request for the previous snapshot cannot replace the current graph", async ({ page }) => {
  let release!: () => void;
  const wait = new Promise<void>(resolve => { release = resolve; });
  let delivered!: () => void;
  const finished = new Promise<void>(resolve => { delivered = resolve; });
  let received!: () => void;
  const started = new Promise<void>(resolve => { received = resolve; });
  await page.route("**/kb/graph", async route => {
    if (route.request().postDataJSON().snapshot_id !== candidate) return route.continue();
    received();
    await wait;
    await route.continue();
    delivered();
  });
  await page.goto(url);
  await started;
  const online = page.getByLabel("知识快照").locator("option").filter({ hasText: "线上" });
  await page.getByLabel("知识快照").selectOption((await online.getAttribute("value"))!);
  try { await settled(page); } finally { release(); }
  await finished;
  await expect(graph(page)).toContainText("Java 17 · vocab:tech:jdk:17");
  await expect(graph(page).locator(`[data-node-ref="${shared}"]`)).toHaveCount(0);
});

test("Optimistic Git 409 from a competing write preserves draft through refresh", async ({ page }) => {
  const endpoint = "/api/v1/kb/items/bwd-kb-alpha/KNW-0001";
  const conflict = nativeError(page, "PUT", endpoint, 409);
  await page.goto(url.replace("CASE-0001", "KNW-0001"));
  await hit(page, "bwd-kb-alpha:KNW-0001");
  await button(page, "编辑候选").click();
  const editor = page.getByLabel("Git 原文");
  const draft = await editor.inputValue() + "\n保留未提交内容\n";
  await editor.fill(draft);
  const item: Schema["Item"] = await (await page.request.get(endpoint + "?snapshot_id=" + candidate, { headers })).json();
  const other = await page.request.put(endpoint, { headers, data: {
    snapshot_id: candidate, markdown: item.markdown + "\n另一位编辑\n", expected_blob_sha: item.blob_sha,
  } });
  expect(other.status()).toBe(200);
  await button(page, "提交至候选分支").click();
  await expect(drawer(page).getByRole("alert")).toContainText("草稿已保留");
  await conflict;
  await button(page, "刷新基线").click();
  await expect(page.getByText(/核对原文 ·/)).toBeVisible();
  await expect(editor).toHaveValue(draft);
  await expect(button(page, "重试提交")).toBeEnabled();
});

test("Unlinked PAT anchor keeps its ID without implying a visible case", async ({ page }) => {
  const missing = nativeError(page, "POST", "/api/v1/kb/graph", 404);
  await page.goto("/kb?node_ref=pat:PAT-UNLINKED");
  await expect(page.getByText(/没有可见的关联案例/)).toBeVisible();
  await expect(graph(page)).toContainText("pat:PAT-UNLINKED");
  await missing;
});
