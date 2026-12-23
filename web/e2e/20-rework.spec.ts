import { expect, type Page } from "@playwright/test";
import { capture, nativeError, test } from "./runtime";
import { headers } from "./kb_support";
import type { Schema } from "../src/api/client";

const dest="../artifacts/acceptance/20-evaluation-rework";
const base="/api/v1/eval/batches/";
const skill="ci-self-healing-local";
const id=(example:string)=>"demo-20-plugin-"+example;
const report=(key:string,embed=false)=>"/evaluation?"+new URLSearchParams({skill_id:skill,tab:"gate",batch_run_id:key,...(embed?{embed:"1"}:{})});
const panel=(page:Page)=>page.getByRole("region",{name:"评测后的处理"});
async function edit(page:Page) {
  const section=panel(page);
  await section.getByRole("button",{name:"退回修改",exact:true}).click();
  await section.getByRole("checkbox",{name:/构建插件的集成测试规则/}).check();
  await section.getByRole("checkbox",{name:/带回样本/}).first().check();
  await section.getByLabel("退回原因").fill("构建插件只执行了单元测试。请补回必过的集成测试，并保留已有日志。");
}
test("20 · 从失败样本退回相关提案，回原事项研判",async({page})=>{
  test.setTimeout(90000);
  const key=id("block"),section=panel(page);
  await page.goto("/workbench?"+new URLSearchParams({skill_id:skill,week_key:"2026-W48"}));
  const item=page.locator("article").filter({has:page.getByText("构建插件的集成测试规则 · block",{exact:true})});
  await item.getByRole("link",{name:"查看失败样本"}).click();
  await expect(page).toHaveURL(new RegExp(key));
  await expect(section.getByRole("heading",{name:"核对失败样本"})).toBeVisible();
  await expect(section).toContainText("必过样本");
  await section.scrollIntoViewIfNeeded();
  await capture(page,"01-main-light",dest);
  await page.getByTitle("切换深色").click();
  await section.scrollIntoViewIfNeeded();
  await capture(page,"02-main-dark",dest);
  await page.getByTitle("切换浅色").click();
  await edit(page);
  await section.getByRole("button",{name:"确认退回所选提案"}).scrollIntoViewIfNeeded();
  await capture(page,"03-interactive-selection",dest);
  await section.getByRole("button",{name:"确认退回所选提案"}).click();
  await expect(section.getByRole("heading",{name:"已退回修改"})).toBeVisible({timeout:20000});
  await section.scrollIntoViewIfNeeded();
  await capture(page,"04-interactive-return",dest);
  await page.goto(report(key,true));
  await expect(section.getByRole("link",{name:/回到研判/})).toHaveCount(1);
  await expect(page.locator("aside,header")).toHaveCount(0);
  await section.scrollIntoViewIfNeeded();
  await capture(page,"06-embed-mode",dest);
  await section.getByRole("link",{name:/回到研判/}).click();
  const discussion=page.getByRole("region",{name:"研判对话"});
  await expect(page.getByRole("heading",{name:/构建插件的集成测试规则/})).toBeVisible();
  await expect(page.getByRole("checkbox",{name:/引用 失败样本/}).first()).toBeChecked();
  await page.getByLabel("研判消息",{exact:true}).fill("这条失败样本漏了哪一类测试？");
  await page.getByRole("button",{name:"发送给 Agent",exact:true}).click();
  await expect(discussion).toContainText("演示研判",{timeout:20000});
  const formalId=new URL(page.url()).searchParams.get("proposal_id")!;
  await page.goto("/workbench?"+new URLSearchParams({skill_id:skill,tab:"proposals",owner_skill:skill,proposal_id:formalId,week_key:"2026-W48"}));
  await expect(page.getByRole("button",{name:"采纳",exact:true})).toBeDisabled();
  await page.getByText("候选、对比评测与发布记录",{exact:true}).click();
  const history=page.locator("details").filter({has:page.getByText("候选、对比评测与发布记录",{exact:true})});
  await expect(history).toContainText("已退回修改");
  await history.getByRole("link",{name:new RegExp(key)}).click();
  await expect(panel(page)).toContainText("旧候选已停止准入");

});

test("20 · 证据不足可重评原候选并保留旧报告",async({page})=>{
  test.setTimeout(90000);
  const key=id("missing");
  await page.goto(report(key));
  const section=panel(page);
  await expect(section).toContainText("补充证据后重评");
  await section.getByRole("button",{name:"重新评测同一候选"}).click();
  await expect(page).toHaveURL(/batch_run_id=retry-/,{timeout:30000});
  await page.getByText("候选返工记录",{exact:true}).click();
  await expect(page.getByText("此候选没有退回记录。")).toBeVisible();
  await page.getByText("此候选没有退回记录。").scrollIntoViewIfNeeded();
  await capture(page,"05-empty-state",dest);
  await page.getByRole("link",{name:"查看上次评测"}).click();
  await expect(section).toContainText("补充证据后重评");
  await section.getByRole("button",{name:"查看重新评测的报告"}).click();
  await expect(page).toHaveURL(/batch_run_id=retry-/);
});

test("20 · 另一窗口已退回候选，过期提交返回 409 并恢复",async({page})=>{
  test.setTimeout(75000);
  const key=id("concurrent");
  await page.goto(report(key));
  await edit(page);
  const data:Schema["ReworkOptions"]=await(await page.request.get(base+key+"/rework",{headers})).json();
  const target=data.proposals!.find(p=>p.title.startsWith("构建插件"))!;
  const accepted=await page.request.post(base+key+"/return",{headers,data:{s8b_receipt_id:data.s8b_receipt_id,reason:"另一窗口已确认需修复插件",run_ids:[data.failures![0].run_uuid],proposals:[{proposal_id:target.proposal_id,revision:target.revision,s8a_receipt_id:target.s8a_receipt_id}]}});
  expect(accepted.ok(),await accepted.text()).toBeTruthy();
  const response=nativeError(page,"POST",base+key+"/return",409);
  await panel(page).getByRole("button",{name:"确认退回所选提案"}).click();
  await response;
  await expect(page.getByRole("alert")).toContainText("已有退回记录");
  await page.getByRole("button",{name:"刷新处理状态"}).click();
  await expect(panel(page)).toContainText("另一窗口已确认需修复插件");
  await expect(panel(page).getByRole("button",{name:"确认退回所选提案"})).toHaveCount(0);
});
