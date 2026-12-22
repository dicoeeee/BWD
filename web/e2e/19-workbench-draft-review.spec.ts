import { expect, type Page } from "@playwright/test";
import { headers } from "./kb_support";
import { capture, nativeError, test } from "./runtime";
import type { Schema } from "../src/api/client";

const dest = "../artifacts/acceptance/19-workbench-draft-review";
const skill = "ci-self-healing", week = "2026-W48", api = "/api/v1/workbench";
const scope = {skill_id:skill, week_key:week};
const address = (tab: string, extras: Record<string,string>) =>
  "/workbench?"+new URLSearchParams({...scope, tab, owner_skill:skill, ...extras});

async function newProposal(page: Page) {
  const existing: Schema["ProposalView"][] = await (await page.request.get(api+"/proposals",{headers,params:scope})).json();
  const base=existing.find(p=>p.proposal_id==="demo-11-guide")!;
  const saved=await page.request.post(api+"/proposals",{headers,data:{...scope,target_repo:base.target_repo,
    target_files:base.target_files,base_version:base.base_version,git_diff_text:base.git_diff_text,
    revision_reason:"旧模块工具链兼容性复核",change_rationale:"最初拟对所有模块统一调整",evidence_card_ids:base.evidence_cards.map(c=>c.card_id)}});
  expect(saved.ok(),await saved.text()).toBeTruthy();
  return await saved.json() as Schema["ProposalView"];
}
async function send(page: Page, p: Schema["ProposalView"], kind:"draft"|"constraint", text:string) {
  const path=api+"/discussions/proposal/"+p.proposal_id;
  const current=await (await page.request.get(path,{headers,params:scope})).json() as Schema["DiscussionView"];
  const state=await page.request.post(path+"/turns",{headers,params:scope,data:{kind,text,
    expected_version:current.evidence_version,client_id:crypto.randomUUID(),
    references:current.references.map(r=>r.ref).slice(0,3)}});
  expect(state.ok(),await state.text()).toBeTruthy();
  const submitted=await state.json() as Schema["TurnView"];
  await expect.poll(async()=>{
    const view=await (await page.request.get(path,{headers,params:scope})).json() as Schema["DiscussionView"];
    return view.turns.find(t=>t.turn_id===submitted.turn_id)?.state;
  },{timeout:25000}).toBe("completed");
  return submitted.turn_id;
}
test("19 · 比较两份草案，保留原版并按新回执进入正式评审", async({page})=>{
  test.setTimeout(90000);
  const p=await newProposal(page);
  const url=address("proposals",{proposal_id:p.proposal_id,section:"drafts"});
  await page.goto(url);
  const chooser=page.getByRole("region",{name:"可选研判草案"});
  await expect(chooser).toContainText("这项讨论还没有已完成的草案。");
  await chooser.evaluate(el=>el.scrollIntoView({block:"center"}));
  await capture(page,"05-empty-state",dest);
  await send(page,p,"draft","草案一，先核对全部旧模块");
  await send(page,p,"constraint","只有带 legacy-compat 标记的旧模块保留 Java 11");
  const selected=await send(page,p,"draft","草案二，只修改满足兼容条件的模块");
  await page.reload();
  await expect(chooser.getByRole("button",{name:"对比这份草案"})).toHaveCount(2);
  await chooser.getByRole("button",{name:"对比这份草案"}).first().click();
  await expect(page).toHaveURL(new RegExp(selected));
  const diff=page.getByRole("region",{name:"方案改动对比"});
  await expect(diff.locator('[data-component="git-diff-view"]')).toContainText("Java 11");
  await expect(page.getByRole("region",{name:"草案依据"})).toContainText("legacy-compat");
  await capture(page,"01-main-light",dest);
  await page.getByTitle("切换深色").click();
  await capture(page,"02-main-dark",dest);
  await page.getByTitle("切换浅色").click();
  await diff.getByRole("button",{name:"现有方案对基线"}).click();
  await expect(diff.locator('[data-component="git-diff-view"]')).toContainText("补充案例查询");
  await capture(page,"03-interactive-comparison",dest);
  await diff.getByRole("button",{name:"相对现有方案"}).click();
  await page.getByRole("button",{name:"带入正式评审并预检"}).click();
  const receipt=page.getByRole("region",{name:"已生成正式修订"});
  await expect(receipt).toContainText("已生成正式修订 v2",{timeout:20000});
  await expect(receipt).toContainText("s8-");
  await receipt.evaluate(el=>el.scrollIntoView({block:"center"}));
  await capture(page,"04-interactive-receipt",dest);
  await page.getByRole("button",{name:"进入正式方案评审"}).click();
  await expect(page.getByText("当前修订 v2",{exact:true})).toBeVisible();
  const reasons=page.getByRole("region",{name:"修改理由与依据"});
  for (const claim of ["所选草案的 Agent 研判","只有带 legacy-compat 标记的旧模块保留 Java 11","原方案提交时的说明","最初拟对所有模块统一调整"]) {
    await expect(reasons).toContainText(claim);
  }
  await page.getByRole("button",{name:"正式修订历史"}).click();
  const history=page.getByRole("region",{name:"正式修订历史"});
  await expect(history).toContainText("修订 v1");
  await expect(history).toContainText("修订 v2");
  await history.getByRole("button",{name:"查看所选草案与来源轮次"}).click();
  await page.getByRole("button",{name:"查看来源轮次"}).click();
  await expect(page.locator("#turn-"+selected)).toBeInViewport();
  await page.goto(address("draft-review",{turn_id:selected,embed:"1"}));
  await expect(diff.locator('[data-component="git-diff-view"]').or(diff.getByText("两份方案的文件内容一致。"))).toBeVisible();
  await expect(page.locator("aside,header")).toHaveCount(0);
  await capture(page,"06-embed-mode",dest);

  const third=await send(page,p,"draft","按相同条件补充第三版");
  const next=api+"/drafts/"+third;
  const preview=await (await page.request.get(next,{headers,params:scope})).json() as Schema["DraftPreview"];
  const applied=await page.request.post(next+"/apply",{headers,params:scope,data:preview.expected});
  expect(applied.ok(),await applied.text()).toBeTruthy();
  await page.goto(address("draft-review",{turn_id:selected}));
  await expect(page.getByRole("region",{name:"已生成正式修订"})).toContainText("这是历史修订，当前正式方案为 v3");
  await page.getByRole("button",{name:"查看当前正式修订 v3"}).click();
  await expect(page.getByText("当前修订 v3",{exact:true})).toBeVisible();
  await page.goto(address("proposals",{proposal_id:p.proposal_id,review_revision:"2"}));
  await expect(page.getByRole("alert")).toContainText("当前正式修订已是 v3");
  await expect(page.getByRole("button",{name:"采纳",exact:true})).toHaveCount(0);
  await page.getByRole("button",{name:"核对当前修订 v3"}).click();
  await expect(page.getByText("当前修订 v3",{exact:true})).toBeVisible();
});
test("19 · 已打开的旧稿遇到新约束，409 后刷新仍能读原稿",async({page})=>{
  test.setTimeout(70000);
  const p=await newProposal(page);
  const old=await send(page,p,"draft","先按现有资料修改");
  await page.goto(address("draft-review",{turn_id:old}));
  const apply=page.getByRole("button",{name:"带入正式评审并预检"});
  await expect(apply).toBeEnabled();
  await send(page,p,"constraint","补充运行时兼容 Java 11");
  const response=nativeError(page,"POST",api+"/drafts/"+old+"/apply?skill_id="+skill,409);
  await apply.click();
  await response;
  const alert=page.getByRole("alert");
  await expect(alert).toContainText("补充运行时兼容 Java 11");
  await alert.getByRole("button",{name:"刷新数据"}).click();
  await expect(alert).toHaveCount(0);
  await expect(page.getByText("这份草案需要重新核对")).toBeVisible();
  await expect(apply).toBeDisabled();
  await page.getByRole("button",{name:"查看来源轮次"}).click();
  await expect(page.locator("#turn-"+old)).toContainText("先按现有资料修改");
  await expect(page.getByRole("region",{name:"研判对话"})).toContainText("补充运行时兼容 Java 11");
});
