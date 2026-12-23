import { expect, type Page } from "@playwright/test";
import type { Schema } from "../src/api/client";
import { createServer } from "vite";
import { test, capture, layout } from "./runtime";

const weekly = "/api/v1/workbench/overview/weekly";
const audit = "/api/v1/audit/tasks";
const faults = "/api/v1/dev/mock-faults";
const main = "ci-self-healing";
const privateId = "alpha-core-version";
const reviewer = { "X-BWD-User": "reviewer" };
const skill = (page: Page) => page.getByRole("combobox", { name: "选择 Skill" });
const diff = (page: Page) => page.locator('[data-component="git-diff-view"]');
const param = (page: Page, key: string) => new URL(page.url()).searchParams.get(key);

async function chart(page: Page) {
  await expect(page.locator("canvas")).toHaveCount(1);
  await expect(page.locator("canvas")).toBeVisible();
  await layout(page);
}

test("weekly overview and visible Skill selector · theme, navigation and release", async ({ page }) => {
  await page.goto("/overview");
  await expect(page.getByRole("heading", { name: "总览与周报" })).toBeVisible();
  await expect(skill(page)).toHaveValue(main);
  expect(param(page, "skill_id")).toBe(main);
  await expect(page.locator("nav a")).toHaveCount(5);
  await expect(page.locator("aside")).toHaveCSS("width", "228px");
  await expect(page.locator("header")).toHaveCSS("height", "48px");
  await expect(page.getByLabel("统计周")).toHaveValue("2026-W48");
  await expect(page.getByTestId("outer_success")).toContainText("76 / 96");
  await expect(page.getByTestId("multi_round_outer_success")).toContainText("10 / 10");
  await expect(page.getByTestId("round1_outer_fail")).toContainText("15 / 96");
  await expect(page.getByTestId("round1_local_pass_outer_fail")).toContainText("10 / 96");
  await expect(page.locator('[role="img"]')).toHaveAttribute("aria-label", /LOCAL_PASS_OUTER_FAIL@round1 × 10/);
  await expect(page.getByText("119 条")).toBeVisible();
  await expect(page.locator("header")).toContainText("KB kb-");
  await chart(page);
  await capture(page, "01-main-light");
  await page.getByTitle("切换深色").click();
  await page.reload();
  await expect(page.locator("html")).toHaveAttribute("data-theme", "dark");
  await expect(page.locator("header a")).toHaveText("rel-004");
  await chart(page);
  await capture(page, "02-main-dark");
  await page.getByTitle("切换浅色").click();
  await page.getByText("按分类").click();
  await expect(page.locator('[role="img"]')).toHaveAttribute("aria-label", /build\/toolchain/);
  await page.getByTitle("收起导航").click();
  await expect(page.locator("aside")).toHaveCSS("width", "60px");
  await chart(page);
  await page.getByTitle("展开导航").click();
  await page.locator("header a").click();
  await expect(page).toHaveURL(/\/evaluation\?tab=releases&release_id=rel-004/);
  await expect(page.getByTestId("selected-release")).toHaveText("rel-004");
  await expect(skill(page).locator('option[value="all"]')).toHaveCount(0);
});

test("Skill, category and release filter · latest visible week and zero denominator", async ({ page }) => {
  await page.goto("/overview");
  await skill(page).selectOption(privateId);
  await expect(page.getByLabel("统计周")).toHaveValue("2026-W46");
  expect(param(page, "skill_id")).toBe(privateId);
  await expect(page.getByTestId("multi_round_outer_success")).toContainText("—0 / 0");
  await skill(page).selectOption(main);
  await page.getByLabel("问题分类").selectOption("build/toolchain");
  await expect(page.getByTestId("round1_local_pass_outer_fail")).toContainText("6 / ");
  const result = page.waitForResponse(r => r.url().includes(weekly) && r.url().includes("release_id=rel-004"));
  await page.getByLabel("发布版本").selectOption("rel-004");
  const filtered: Schema["Overview"] = await (await result).json();
  expect(filtered.task_count).toBeGreaterThan(0);
  expect(filtered.task_count).toBeLessThan(96);
  await expect(page.getByTestId("outer_success")).toContainText("/ " + filtered.task_count);
  await chart(page);
  await capture(page, "03-interactive-overview-filtered");
  await page.getByRole("button", { name: "重置" }).click();
  await expect(page.getByTestId("outer_success")).toContainText("76 / 96");
});

test("all uses the same UTC week, sums counts before division and includes archived history", async ({ page }) => {
  const seen: URL[] = [];
  page.on("request", req => { if (req.url().includes(weekly)) seen.push(new URL(req.url())); });
  await page.goto("/overview?skill_id=all");
  await expect(page.getByTestId("outer_success")).toContainText("76 / 96");
  expect(seen.some(u => u.searchParams.get("skill_id") === privateId &&
    u.searchParams.get("week_key") === "2026-W48")).toBe(true);
  await page.getByLabel("统计周").selectOption("2026-W46");
  const ids = await skill(page).locator("option").evaluateAll(opts => opts.slice(1).map(o => (o as HTMLOptionElement).value));
  let n = 0, d = 0;
  const rates: number[] = [];
  for (const id of ids) {
    const response = await page.request.get(weekly, { headers: reviewer, params: { skill_id: id, week_key: "2026-W46" } });
    expect(response.ok()).toBeTruthy();
    const { kpis }: Schema["Overview"] = await response.json();
    n += kpis.outer_success.numerator;
    d += kpis.outer_success.denominator;
    if (kpis.outer_success.rate !== null) rates.push(kpis.outer_success.rate);
  }
  expect(n / d).not.toEqual(rates.reduce((a, b) => a + b) / rates.length);
  await expect(page.getByTestId("outer_success")).toContainText(`${n} / ${d}`);
  await expect(page.getByTestId("outer_success")).toContainText((100 * n / d).toFixed(1) + "%");
  expect(seen.every(u => u.searchParams.get("skill_id") !== "all")).toBe(true);
  console.log("UTC W46 · all outer_success", n, "/", d, "individual rates", rates);
});

test("server paginated task audit · reset, tagged filters, real empty", async ({ page }) => {
  await page.goto("/audit");
  await expect(page.getByRole("heading", { name: "任务与证据审计" })).toBeVisible();
  await expect(page.getByRole("table")).toBeVisible();
  const next = page.waitForResponse(r => r.url().includes(audit) && r.url().includes("offset=10"));
  await page.getByTitle("下一页").click();
  expect((await (await next).json()).offset).toBe(10);
  await expect(page.locator("tbody tr")).toHaveCount(10);
  await page.getByLabel("产品 ID").fill("alpha");
  await page.getByLabel("发布 ID").fill("rel-002");
  await page.getByLabel("信号标签", { exact: false }).fill("LOCAL_PASS_OUTER_FAIL@round1");
  const query = page.waitForResponse(r => r.url().includes(audit) && r.url().includes("signal_tag="));
  await page.getByRole("button", { name: "筛选" }).click();
  const response = await query;
  const result: Schema["TaskPage"] = await response.json();
  expect(result.offset).toBe(0);
  expect(result.total).toBeGreaterThan(0);
  expect(result.items.every(t => t.signal_tags.includes("LOCAL_PASS_OUTER_FAIL@round1")
    && t.product_id === "alpha" && t.release_id === "rel-002")).toBeTruthy();
  await page.getByRole("button", { name: "重置" }).click();
  await expect(page).not.toHaveURL(/release_id=/);
  await expect(page.getByLabel("发布 ID")).toHaveValue("");
  await page.getByLabel("发布 ID").fill("rel-999");
  await expect(page.getByLabel("发布 ID")).toHaveValue("rel-999");
  const empty = page.waitForResponse(r => r.url().includes(audit) && r.url().includes("rel-999"));
  await page.getByRole("button", { name: "筛选" }).click();
  const reply = await empty;
  expect(reply.status()).toBe(200);
  expect((await reply.json()).total).toBe(0);
  await expect(page.getByText("没有符合条件的任务")).toBeVisible();
  await capture(page, "05-empty-state");
});

test("demo-alpha · four layers, round-specific Markdown and human diff", async ({ page }) => {
  const evidence: URL[] = [];
  page.on("request", r => { if (r.url().includes("artifact=")) evidence.push(new URL(r.url())); });
  await page.goto("/audit");
  await page.getByLabel("任务 ID", { exact: true }).fill("demo-alpha");
  await page.getByText("查看证据").click();
  const drawer = page.getByRole("dialog");
  await expect(drawer).toHaveCSS("width", "660px");
  await expect(drawer).toContainText("legacy_default");
  await expect(page.getByTestId("round-1")).toContainText("demo-alpha-1");
  await expect(page.getByTestId("round-2")).toContainText("timeout_30m");
  await expect(page.getByTestId("round-2")).toContainText("本轮无报告");
  await expect(drawer.getByText("analysis-fix.md", { exact: true })).toHaveCount(1);
  await page.getByRole("button", { name: "analysis-fix.md" }).click();
  await expect(drawer.locator("article h1")).toContainText("CI 自愈诊断");
  await page.getByRole("button", { name: "纯文本" }).click();
  await expect(drawer.getByText(/^# CI 自愈诊断/)).toBeVisible();
  await page.getByRole("button", { name: "analysis-fix.md" }).click();
  await expect(drawer).toContainText("alpha-core!42");
  await page.getByRole("button", { name: "人工 Diff" }).click();
  await expect(diff(page)).toContainText("testRelease");
  await expect(diff(page)).toHaveAttribute("data-highlighter", "shiki");
  expect(evidence.map(u => [u.searchParams.get("artifact"), u.searchParams.get("round_no")]))
    .toEqual([["report", "1"], ["human_net_diff", null]]);
  await capture(page, "04-interactive-audit-drawer");
  await page.keyboard.press("Escape");
  await expect(page).not.toHaveURL(/[?&]task=/);
  await expect(page.locator('dialog[aria-label="任务证据"]')).not.toBeAttached();
});

test("cold browser · local Shiki, same path across repositories, Split/Unified, dark theme", async ({ page }) => {
  await page.goto("/audit?task=web-repos");
  await page.getByRole("button", { name: "人工 Diff" }).click();
  await expect(diff(page)).toHaveAttribute("data-highlighter", "shiki");
  await expect(diff(page).locator('[style*="--diff-view-"]').first()).toBeAttached();
  await expect(diff(page)).toContainText("11");
  await page.context().grantPermissions(["clipboard-read", "clipboard-write"]);
  await page.getByTitle("复制路径").click();
  await expect.poll(() => page.evaluate(() => navigator.clipboard.readText())).toBe("pom.xml");
  const files = page.getByLabel("变更文件");
  await expect(files.locator("option")).toHaveCount(2);
  await files.selectOption({ label: "alpha-utils / pom.xml" });
  await expect(diff(page)).toContainText("21");
  await page.getByText("分栏", { exact: true }).click();
  await expect(diff(page)).toContainText("21");
  await files.selectOption({ label: "alpha-core / pom.xml" });
  await expect(diff(page)).toContainText("11");
  await expect(diff(page)).not.toContainText("21");
  await page.getByText("单栏", { exact: true }).click();
  await page.getByTitle("关闭抽屉").click();
  await page.getByTitle("切换深色").click();
  await page.goto("/audit?task=web-repos");
  await page.getByRole("button", { name: "人工 Diff" }).click();
  await expect(diff(page)).toHaveAttribute("data-theme", "dark");
});

test("embed overview and audit · query, drawer, scroll continuity and actual attempts", async ({ page }) => {
  await page.goto("/overview?embed=1");
  await chart(page);
  await expect(page.locator("aside, header")).toHaveCount(0);
  await expect(page.locator("main")).toHaveCSS("padding", "16px");
  await capture(page, "06-embed-mode");
  await page.getByText("查看任务").click();
  await expect(page.locator("tbody tr")).toHaveCount(10);
  await expect(page.locator("aside, header")).toHaveCount(0);
  const first = page.locator("tbody button").first();
  const id = await first.innerText();
  const request = page.waitForResponse(r => r.url().includes(audit + "/" + id));
  await page.evaluate(() => window.scrollTo(0, 80));
  const y = await page.evaluate(() => window.scrollY);
  expect(y).toBeGreaterThan(0);
  await first.click();
  const task: Schema["TaskDetail"] = await (await request).json();
  expect(task.attempts.length + task.classifications.length).toBeGreaterThan(0);
  for (const r of task.rounds) {
    const panel = page.getByTestId("round-" + r.round_no);
    for (const a of task.attempts.filter(a => a.invocation_id === r.invocation_id))
      await expect(panel).toContainText("尝试 " + a.attempt_idx);
    for (const c of task.classifications.filter(c => c.round_no === r.round_no))
      await expect(panel).toContainText(c.primary_category);
  }
  await page.getByTitle("关闭抽屉").click();
  expect(await page.evaluate(() => window.scrollY)).toEqual(y);
  await page.getByTitle("下一页").click();
  await expect(page).toHaveURL(/offset=10/);
  expect(param(page, "embed")).toBe("1");
  expect(param(page, "skill_id")).toBe(main);
});

test("audit switches Skill, version_pipeline without MR, server truncates long report at 16 KiB", async ({ page }) => {
  await page.goto("/audit");
  await page.getByTitle("下一页").click();
  await skill(page).selectOption(privateId);
  await expect(page.locator("tbody")).toContainText("ba_explicit");
  expect(param(page, "skill_id")).toBe(privateId);
  expect(param(page, "offset")).toBeNull();
  await page.getByLabel("入口场景").selectOption("version_pipeline");
  await page.getByText("web-version", { exact: true }).click();
  await expect(page.getByText("版本流水线不适用 MR 回补")).toBeVisible();
  await expect(page.getByText("人工 Diff")).toHaveCount(0);
  const report = page.waitForResponse(r => r.url().includes("artifact=report"));
  await page.getByRole("button", { name: "analysis-fix.md" }).click();
  const preview = (await (await report).json()).artifact_preview;
  expect(preview.truncated).toBe(true);
  expect(preview.text.length).toBe(16384);
  await expect(page.getByText(/已截断/)).toBeVisible();
});

test("aggregate audit and combined server filters", async ({ page }) => {
  await page.goto("/audit?skill_id=all");
  await page.getByLabel("案例来源").selectOption("corp_wiki");
  await expect(page).toHaveURL(/case_source_type=corp_wiki/);
  await page.getByLabel("外验状态").selectOption("failed");
  await expect(page).toHaveURL(/outer_final_status=failed/);
  await page.getByLabel("主分类").fill("build/toolchain");
  const wanted = page.waitForResponse(r => r.url().includes(audit) && r.url().includes("primary_category="));
  await page.getByRole("button", { name: "筛选" }).click();
  const response = await wanted;
  expect(response.status()).toBe(200);
  const params = new URL(response.url()).searchParams;
  expect(params.get("skill_id")).toBeNull();
  expect(params.get("case_source_type")).toBe("corp_wiki");
  expect(params.get("primary_category")).toBe("build/toolchain");
  expect(params.get("outer_final_status")).toBe("failed");
  expect(params.get("offset")).toBe("0");
  expect(param(page, "skill_id")).toBe("all");
});

test("changing caller removes private Skills and invalidates private results", async ({ page }) => {
  await page.goto("/audit?skill_id=" + privateId);
  await expect(page.locator("tbody")).toContainText(privateId);
  await page.getByLabel("演示身份").selectOption("beta");
  await expect(skill(page)).toHaveValue(main);
  await expect(skill(page).locator(`option[value="${privateId}"]`)).toHaveCount(0);
  await expect(page.locator("tbody")).not.toContainText(privateId);
  await expect(page.locator("tbody")).toContainText("beta / web");
});

test("live HTTP 403 · server-rendered Audit shows access error, never empty", async ({ baseURL, page }) => {
  const vite = await createServer({
    server: { middlewareMode: true, hmr: false, watch: null }, optimizeDeps: { noDiscovery: true },
  });
  try {
    const { forbiddenAudit } = await vite.ssrLoadModule("/e2e/access.tsx");
    await page.setContent(await forbiddenAudit(baseURL));
  } finally {
    await vite.close();
  }
  await expect(page.getByRole("alert")).toContainText("403");
  await expect(page.getByText("没有符合条件的任务")).toHaveCount(0);
});

test("mock mode reads on demand and modifies only platform_a_mode", async ({ page }) => {
  const changes: string[] = [];
  page.on("request", r => { if (r.url().endsWith(faults)) changes.push(r.method()); });
  await page.goto("/overview");
  await chart(page);
  expect(changes).toEqual([]);
  await page.request.post(faults, { headers: reviewer, data: { eval_fast_demo_mode: true } });
  await page.getByText("MOCK MODE").click();
  await expect(page.getByText(/快速评测/)).toContainText("开启");
  const update = page.waitForResponse(r => r.url().endsWith(faults) && r.request().method() === "POST");
  await page.getByLabel("平台 A 故障模式").selectOption("timeout_and_query_fails");
  const result = await update;
  expect(result.request().postDataJSON()).toEqual({ platform_a_mode: "timeout_and_query_fails" });
  expect(await result.json()).toMatchObject({ eval_fast_demo_mode: true, platform_a_mode: "timeout_and_query_fails" });
  await page.getByLabel("平台 A 故障模式").selectOption("normal");
  await expect(page.getByLabel("平台 A 故障模式")).toHaveValue("normal");
  expect(changes).toEqual(["GET", "POST", "POST"]);
});

test("disabled mock switch never probes dev routes or supplies a demo identity", async ({ page }) => {
  // Only this non-screenshot scenario simulates readiness and SSO.
  const calls: string[] = [];
  await page.route("**/readyz", async route => {
    const response = await route.fetch();
    await route.fulfill({ response, json: { ...await response.json(), mock_faults_enabled: false } });
  });
  await page.route("**/api/**", async route => {
    const request = route.request();
    calls.push(request.url());
    expect(request.headers()["x-bwd-user"]).toBeUndefined();
    await route.continue({ headers: { ...request.headers(), ...reviewer } });
  });
  await page.goto("/overview");
  await chart(page);
  await expect(page.getByText("MOCK MODE")).toHaveCount(0);
  await expect(page.getByLabel("演示身份")).toHaveCount(0);
  expect(calls.some(url => url.endsWith(faults))).toBe(false);
});
