import { expect, type Page } from "@playwright/test";
import { capture, nativeError, test } from "./runtime";
import { headers } from "./kb_support";

const main = "ci-self-healing";
const path = "/api/v1/workbench/patterns/PAT-WB17/evidence";
const board = "/workbench?skill_id="+main+"&week_key=2026-W30";
const task = (p: Page,id: string)=>p.locator('[data-task="'+id+'"]');
const screenshot = (p:Page,slot:string)=>capture(p,slot,"../artifacts/acceptance/17-workbench-improvements");
const rework = (page:Page,name:string) => capture(page,
  (process.env.BWD_WB17_REPRO === "before" ? "before-" : "after-") + name,
  "../artifacts/acceptance/17-workbench-improvements/rework-1");

test("17 · 从周报追到固定轮次并核实反例",async({page})=>{
  await page.goto("/overview?skill_id="+main+"&week_key=2026-W30&primary_category=build");
  await page.getByRole("link",{name:"本地验证通过，合并流水线仍然编译失败"}).click();
  await expect(page.getByText(/6 \/ 50 个有效任务命中/)).toBeVisible();
  await expect(page.getByText("2 条支持 · 0 条反驳 · 4 条待查")).toBeVisible();
  const entry=task(page,"WB17-02");
  await entry.locator("summary").first().click();
  await entry.getByLabel("引用轮次").selectOption("2");
  await expect(entry.getByText(/两侧均为 JDK 17/)).toBeVisible();
  await screenshot(page,"03-interactive-evidence");
  await entry.getByLabel("证据判断").selectOption("refutes");
  await entry.getByLabel("判断依据").fill("两侧 JDK 相同，失败来自缺失构件。");
  await entry.getByRole("button",{name:"保存判断"}).click();
  await expect(page.getByText("2 条支持 · 1 条反驳 · 3 条待查")).toBeVisible();
  await entry.locator("summary").filter({hasText:"判断记录 1"}).click();
  await screenshot(page,"04-interactive-review");
  await entry.getByRole("link",{name:"打开任务审计"}).click();
  await expect(page.getByTestId("round-2")).toBeVisible();
  await page.goBack();await page.getByRole("link",{name:"返回来源周报"}).click();
  await expect(page).toHaveURL(/week_key=2026-W30.*primary_category=build/);
  await expect(page.getByLabel("统计周")).toHaveValue("2026-W30");
  await expect(page.getByLabel("问题分类")).toHaveValue("build");
  await expect(page.getByRole("link",{name:"本地验证通过，合并流水线仍然编译失败"})).toBeVisible();
});

test("17 · 清单、主题、真实空态与嵌入",async({page})=>{
  await page.goto(board);
  const title=page.getByRole("button",{name:"本地验证通过，合并流水线仍然编译失败"});
  await expect(title).toBeVisible();
  await screenshot(page,"01-main-light");await page.getByTitle("切换深色").click();
  await screenshot(page,"02-main-dark");await page.getByTitle("切换浅色").click();
  await page.getByLabel("搜索改进").fill("不存在的改进工单-17");
  await expect(page.getByText("当前范围没有符合条件的改进")).toBeVisible();
  const archived = "ci-self-healing-legacy";
  const empty = page.waitForResponse(r=>new URL(r.url()).pathname==="/api/v1/workbench/improvements"
    && new URL(r.url()).searchParams.get("skill_id")===archived);
  await page.goto("/workbench?skill_id="+archived);
  expect((await (await empty).json()).items).toEqual([]);
  await expect(page.getByText("当前范围没有符合条件的改进")).toBeVisible();
  await expect(page.getByRole("button",{name:"发起改进"})).toHaveCount(0);
  await screenshot(page,"05-empty-state");
  await page.goto(board+"&embed=1");await expect(title).toBeVisible();
  await expect(page.locator("header,aside")).toHaveCount(0);
  await screenshot(page,"06-embed-mode");
});

test("17 · 竞争的证据核实保留输入，刷新后可继续",async({page})=>{
  await page.goto(board+"&tab=item&pattern_id=PAT-WB17");
  const entry=task(page,"WB17-03");await entry.locator("summary").first().click();
  await entry.getByLabel("证据判断").selectOption("refutes");
  await entry.getByLabel("判断依据").fill("独立复核");
  const data=await (await page.request.get(path+"?week_key=2026-W30",{headers})).json();
  const card=data.items.find((c:{card_id:string})=>c.card_id==="WB17-03");
  const url=path+"/WB17-03";
  const other=await page.request.post(url,{headers,data:{skill_id:main,expected_source:card.source_version,
    expected_revision:card.revision,verdict:"pending",round_no:1,note:"等待补齐原文"}});
  expect(other.status()).toBe(200);
  const conflict=nativeError(page,"POST",url,409);
  await entry.getByRole("button",{name:"保存判断"}).click();await conflict;
  await expect(entry.getByRole("alert")).toContainText("刷新");
  await entry.getByRole("button",{name:"刷新数据"}).click();
  await expect(entry.getByLabel("判断依据")).toHaveValue("独立复核");
  await entry.getByRole("button",{name:"保存判断"}).click();
  await expect(entry.getByText("已记录判断")).toBeVisible();
});

test("17 · 跨 Skill 可回看问题和人工提案，写判断前明确选择所属 Skill",async({page})=>{
  const aggregate="/workbench?skill_id=all&week_key=2026-W30";
  await page.goto(aggregate);
  await page.getByRole("button",{name:"本地验证通过，合并流水线仍然编译失败"}).click();
  const card=task(page,"WB17-00");
  await card.locator("summary").first().click();
  await expect(card.getByText("待核对的归因",{exact:false})).toBeVisible();
  await card.getByLabel("引用轮次").selectOption("2");
  await expect(card.getByRole("button",{name:"保存判断"})).toHaveCount(0);
  await page.getByRole("button",{name:"切换到 "+main}).click();
  await expect(page).toHaveURL(/skill_id=ci-self-healing/);
  await expect(card.getByLabel("引用轮次")).toHaveValue("2");
  await expect(card.getByRole("button",{name:"保存判断"})).toBeVisible();
  await page.goto(aggregate);
  const response=await page.request.get("/api/v1/workbench/improvements?skill_id="+main+"&week_key=2026-W30",{headers});
  expect(response.ok()).toBeTruthy();
  const items: import("../src/api/client").Schema["ImprovementList"]["items"]=(await response.json()).items;
  const manual=items.find(i=>!i.pattern_id && i.proposals.length);
  expect(manual).toBeTruthy();
  await page.getByRole("button",{name:manual!.title,exact:true}).first().click();
  await expect(page.getByRole("heading",{name:manual!.title,exact:true})).toBeVisible();
  await expect(page.getByRole("main").getByText("全部 Skill · 只读",{exact:true})).toBeVisible();
  await expect(page.getByRole("button",{name:"新建紧急热修复"})).toHaveCount(0);
  await expect(page.getByRole("button",{name:/触发 S8b/})).toBeDisabled();
});

test("17 · 证据核实和抽检分别计数，已抽中的任务可直达原卡",async({page})=>{
  await page.goto(board+"&tab=item&pattern_id=PAT-WB17");
  await expect(page.getByRole("button",{name:/抽查分析.*待评 1/})).toBeVisible();
  const entry=task(page,"WB17-02");
  await entry.locator("summary").first().click();
  await entry.getByRole("button",{name:"打开这张抽检卡"}).click();
  await expect(page.getByRole("button",{name:/WB17-02/,pressed:true})).toBeVisible();
  await expect(page.getByText("准确 0 / 已评 0")).toBeVisible();
  await page.reload();
  await expect(page.getByRole("button",{name:/WB17-02/,pressed:true})).toBeVisible();
});

test("17 · 脱离原问题的任务保留冻结判断，当前命中仍然为零",async({page})=>{
  await page.goto(board+"&tab=item&pattern_id=PAT-WB17-PAST");
  await expect(page.getByText(/0 \/ 50 个有效任务命中/)).toBeVisible();
  await expect(page.getByText("这个统计周没有命中任务")).toBeVisible();
  if(process.env.BWD_WB17_REPRO === "before") await rework(page,"original-history");
  await page.getByText("本周历史判断",{exact:true}).click();
  const archive=page.getByRole("link",{name:"WB17-49 · 查看第 1 轮审计"});
  await expect(archive).toBeVisible();
  await page.getByText("判断记录 1 · 反驳 · reviewer").click();
  await expect(page.getByText(/归档轮次显示下载已完成/)).toBeVisible();
  if(process.env.BWD_WB17_REPRO !== "before") await rework(page,"original-history");
  await archive.click();
  await expect(page.getByTestId("round-1")).toBeVisible();
});

test("17 · 同事已反驳时只补说明会沿用当前判断",async({page})=>{
  await page.goto(board+"&tab=item&pattern_id=PAT-WB17");
  const first=task(page,"WB17-04"), second=task(page,"WB17-05");
  await expect(second.locator("summary").first()).toContainText("待核实");
  const data=await (await page.request.get(path+"?week_key=2026-W30",{headers})).json();
  const before=data.items.find((c:{card_id:string})=>c.card_id==="WB17-05");
  const peer=await page.request.post(path+"/WB17-05",{headers,data:{skill_id:main,
    expected_source:before.source_version,expected_revision:before.revision,round_no:2,
    verdict:"refutes",note:"已核对另一台构建机的外验记录"}});
  expect(peer.status()).toBe(200);
  await first.locator("summary").first().click();
  await first.getByLabel("判断依据").fill("第一条仍待核实");
  await first.getByRole("button",{name:"保存判断"}).click();
  await expect(first.getByText("已记录判断")).toBeVisible();
  await expect(second.locator("summary").first()).toContainText("反驳");
  await second.locator("summary").first().click();
  await second.getByLabel("判断依据").fill("补充说明：外验记录来自同一次构建");
  await rework(page,"concurrent-verdict");
  await expect(second.getByLabel("证据判断")).toHaveValue("refutes");
  const saved=page.waitForResponse(r=>new URL(r.url()).pathname===path+"/WB17-05" && r.request().method()==="POST");
  await second.getByRole("button",{name:"保存判断"}).click();
  expect((await (await saved).json()).verdict).toBe("refutes");
});

test("17 · 新的清单统计周没有抽样时不沿用上周待评数",async({page})=>{
  const local=main+"-local";
  const previous=await (await page.request.get("/api/v1/workbench/audit-sample?skill_id="+local+"&week_key=2026-W44",{headers})).json();
  expect(previous.items.some((card:{human_audit_accurate:boolean|null})=>card.human_audit_accurate===null)).toBeTruthy();
  await page.goto("/workbench?skill_id="+local);
  await expect(page.getByLabel("证据统计周")).toHaveValue("2026-W45");
  const shortcut=page.getByRole("button",{name:/抽查分析.*待评/});
  await expect(shortcut).toBeVisible();
  await rework(page,"default-week");
  await expect(shortcut).toContainText("待评 0");
  await shortcut.click();
  await expect(page.getByLabel("抽检周")).toHaveValue("2026-W45");
  await expect(page.getByText("本周没有可见的抽检任务")).toBeVisible();
  await page.getByLabel("抽检周").selectOption("2026-W44");
  await expect(page.getByRole("heading",{name:/抽检队列/})).toBeVisible();
});
