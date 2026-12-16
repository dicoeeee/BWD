import assert from "node:assert/strict";
import { expect, type Page } from "@playwright/test";
import type { Schema } from "../src/api/client";
import { BrowserErrors } from "./browser-errors";
import { button, headers } from "./kb_support";
import { layout, test } from "./runtime";

const skill = "ci-self-healing";
const api = "/api/v1/skills/" + skill;
const dialog = (page: Page) => page.getByRole("dialog");

test("15 · 409 验收只允许预先声明的 fetch 和唯一匹配的原生日志", ({ baseURL }) => {
  const path = "/api/v1/workbench/s8b/verify?skill_id=example";
  const url = new URL(path, baseURL).href;
  const response = { method: "POST", url, status: 409, resource: "fetch" };
  const event = { url, args: 0, text: "Failed to load resource: the server responded with a status of 409 (Conflict)" };
  const guard = new BrowserErrors(baseURL!);
  guard.verify();
  assert.throws(() => guard.verify([response], [event]));
  guard.declare("POST", path, 409);
  assert.throws(() => guard.declare("POST", path, 409));
  assert.throws(() => guard.officialScreenshot());
  guard.verify([response], [event]);
  for (const responses of [[], [response, response], ...[
    { method: "PATCH" }, { url: url + "&extra=1" }, { status: 404 }, { resource: "xhr" },
  ].map(change => [{ ...response, ...change }])]) {
    assert.throws(() => guard.verify(responses, [event]));
  }
  for (const events of [[], [event, event], [event, { ...event, text: "application error", args: 1 }],
    [{ ...event, url: url + "&extra=1" }], [{ ...event, args: 1 }], [{ ...event, text: "409" }]]) {
    assert.throws(() => guard.verify([response], events));
  }
  const official = new BrowserErrors(baseURL!);
  official.officialScreenshot();
  assert.throws(() => official.declare("POST", path, 409));
});

test("15 · P1-1 注册和更新拒绝非法环境配置，修正后可以定向修订", async ({ page }) => {
  await page.goto("/workbench?tab=config");
  const writes: string[] = [];
  page.on("request", r => {
    if (r.url().includes("/api/v1/skills") && r.method() !== "GET") writes.push(r.url());
  });
  const before = await (await page.request.get(api, { headers })).json();
  for (const action of ["注册 Skill", "更新配置"]) {
    await button(page, action).click();
    const d = dialog(page);
    if (action === "注册 Skill") {
      for (const [key, value] of [["Skill ID", "env-test"], ["平台 A 名称", "env-test"], ["显示名", "运行配置"],
        ["Git 仓库 ID", "mini_skill_repo"], ["Skill 目录", "skills/ci-self-healing"]]) await d.getByLabel(key).fill(value);
      await d.getByLabel("mr_pipeline").check();
    }
    await d.getByText("离线套件、企业配置与适用范围").click();
    const input = d.getByLabel("运行配置 JSON");
    for (const bad of [{ "A=B": "v" }, { MODE: "a\0b" }, { RETRIES: 3 }]) {
      await input.fill(JSON.stringify(bad));
      await button(page, "保存 Skill").click();
      await expect(d.getByRole("alert")).toContainText("运行配置");
      expect(writes).toEqual([]);
    }
    if (action === "注册 Skill") await d.getByTitle("关闭").click();
  }
  await expect(dialog(page).getByRole("alert")).toContainText("字符串");
  await layout(page);
  await page.screenshot({ path: "../artifacts/acceptance/15-web-workbench/rework-2/after-settings.png" });
  expect(await (await page.request.get(api, { headers })).json()).toEqual(before);
  await dialog(page).getByLabel("运行配置 JSON").fill('{"RETRIES":"3"}');
  const saved = page.waitForResponse(r => r.url().endsWith(api) && r.request().method() === "PATCH");
  await button(page, "保存 Skill").click();
  expect((await (await saved).json()).runtime_config_json).toEqual({ RETRIES: "3" });
  await expect(dialog(page)).toHaveCount(0);
  expect(writes).toHaveLength(1);
  await button(page, "case-source.md").click();
  await button(page, "发起定向修订").click();
  await dialog(page).getByLabel("修订原因").fill("修正运行配置后核对工具链");
  const created = page.waitForResponse(r => r.url().endsWith("/workbench/proposals") && r.request().method() === "POST");
  await button(page, "创建建议并运行 S8a").click();
  const result = await created;
  expect(result.status()).toBe(200);
  const p: Schema["ProposalView"] = await result.json();
  expect(p.status).toBe("pending_review");
  await expect(page.getByLabel("选择建议")).toHaveValue(p.proposal_id);
  console.log("Invalid config writes=0, corrected config → proposal", p.status, result.status());
});

test("15 · P1-3 已采纳待合并建议可驳回，终态禁止继续复审", async ({ page }) => {
  const files: Schema["ConfigFile"][] = await (await page.request.get("/api/v1/workbench/configs", { headers })).json();
  const file = files.find(f => f.path === "case-source.md")!;
  const url = "/api/v1/workbench/proposals";
  const created = await page.request.post(url, { headers, data: {
    skill_id: skill, target_repo: file.target_repo, target_files: [file.path], base_version: file.base_version,
    revision_reason: "重新核实工具链后驳回",
  } });
  expect(created.status()).toBe(200);
  const { proposal_id: id } = await created.json();
  await page.goto("/workbench?tab=proposals&proposal_id=" + id);
  const next = () => page.waitForResponse(r => r.url().endsWith(url + "/" + id + "/review"));
  const approve = next();
  await button(page, "采纳").click();
  const approved = await (await approve).json();
  expect(approved.status).toBe("approved");
  await expect(button(page, "重新运行 S8a")).toBeEnabled();
  const reject = next();
  await button(page, "驳回").click();
  const decision = await reject;
  expect(decision.request().postDataJSON()).toMatchObject({ action: "reject",
    expected_s8a_receipt_id: approved.s8a_receipt_id, expected_diff_sha256: approved.diff_sha256 });
  expect((await decision.json()).status).toBe("rejected");
  await expect(page.locator(".badge", { hasText: "已驳回" })).toBeVisible();
  await expect(button(page, "重新运行 S8a")).toHaveCount(0);
  await expect(button(page, "驳回")).toHaveCount(0);
});
