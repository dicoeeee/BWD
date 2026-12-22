import { expect } from "@playwright/test";
import type { Schema } from "../src/api/client";
import { headers } from "./kb_support";
import { capture, nativeError, test } from "./runtime";

const folder = "../artifacts/acceptance/18-workbench-discussions";
const skill = "ci-self-healing", week = "2026-W48", base = "/api/v1/workbench";
const url = (id:string, tab="discussion") => `/workbench?skill_id=${skill}&tab=${tab}&proposal_id=${id}&week_key=${week}`;

test("18 · 逐轮核实、追加约束、查看草案并人工处置", async ({page})=>{
  await page.goto(url("demo-11-spec","proposals"));
  await page.getByRole("button",{name:"与 Agent 研判"}).click();
  const chat=page.getByRole("region",{name:"研判对话"});
  await expect(chat).toContainText("尚无讨论记录");
  await capture(page,"05-empty-state",folder);
  const write=async(kind:"question"|"constraint"|"draft",text:string)=>{
    await page.getByLabel("研判消息类型").selectOption(kind);
    await page.getByLabel("研判消息",{exact:true}).fill(text);
    await page.getByRole("button",{name:"发送给 Agent"}).click();
    const item=chat.locator("article").filter({has:page.getByText(text,{exact:true})});
    await expect(item.getByText("已完成",{exact:true})).toBeVisible({timeout:35000});
    return item;
  };
  const first=await write("question","哪份运行证据支持修改构建规则？");
  await expect(first).toContainText("Agent 研判");
  await first.locator("summary").filter({hasText:"本轮材料"}).click();
  await capture(page,"01-main-light",folder);
  await page.getByTitle("切换深色").click();
  await capture(page,"02-main-dark",folder);
  await page.getByTitle("切换浅色").click();
  await write("constraint","旧模块必须兼容 Java 11");
  await page.reload();
  await expect(chat.locator("article")).toHaveCount(2);
  const draft=await write("draft","比较两种方式，为指定文件起草一项可以核对的修改。");
  await expect(draft).toContainText("已续接");
  await expect(draft.locator('[data-component="git-diff-view"]')).toContainText("Java 11");
  const patch=draft.locator('[data-component="git-diff-view"]');
  await expect(draft.getByText("起草时的人工约束")).toBeVisible();
  await patch.evaluate(node=>node.scrollIntoView({block:"center",behavior:"instant"}));
  await expect(patch).toBeInViewport({ratio:0.75});
  await capture(page,"03-interactive-draft",folder);
  const disposition=page.getByRole("region",{name:"人工处置"});
  await disposition.getByLabel("处置理由").fill("还需对照旧模块的外验日志");
  await disposition.getByLabel("跟进人或对象").fill("构建组");
  await disposition.getByRole("button",{name:"保存处置"}).click();
  await expect(disposition).toContainText("还需对照旧模块的外验日志");
  await disposition.getByRole("heading",{name:"人工处置"}).evaluate(node=>node.scrollIntoView({block:"center",behavior:"instant"}));
  await expect(disposition.getByText(/跟进\s+构建组/)).toBeInViewport();
  await capture(page,"04-interactive-decision",folder);
  await page.goto(`/workbench?skill_id=${skill}&tab=list&week_key=${week}`);
  const listed=page.locator("article").filter({hasText:"还需对照旧模块的外验日志"});
  await expect(listed).toContainText("构建组");
  await page.goto(url("demo-11-spec")+"&embed=1");
  await expect(page.locator("aside,header")).toHaveCount(0);
  await expect(chat.locator("article")).toHaveCount(4);
  await expect(chat.locator('[data-component="git-diff-view"]')).toContainText("Java 11");
  await capture(page,"06-embed-mode",folder);
  await page.goto(`/workbench?skill_id=all&owner_skill=${skill}&tab=discussion&proposal_id=demo-11-spec&week_key=${week}`);
  await expect(chat).toContainText("旧模块必须兼容 Java 11");
  await expect(page.getByRole("button",{name:"发送给 Agent"})).toHaveCount(0);
});

test("18 · 过期材料返回真实 409，保留问题后按新版本重发",async({page})=>{
  const rows:Schema["ProposalView"][]=await (await page.request.get(base+"/proposals",{headers,params:{skill_id:skill}})).json();
  const original=rows.find(p=>p.proposal_id==="demo-11-spec")!;
  const saved=await page.request.post(base+"/proposals",{headers,data:{skill_id:skill,target_repo:original.target_repo,
    target_files:original.target_files,base_version:original.base_version,git_diff_text:original.git_diff_text,
    revision_reason:"独立研判的基线变动验证"}});
  expect(saved.ok(),await saved.text()).toBeTruthy();
  const p:Schema["ProposalView"]=await saved.json();
  await page.goto(url(p.proposal_id));
  const entry=page.getByLabel("研判消息",{exact:true});
  await entry.fill("按最新版本核对影响范围");
  const edited=await page.request.post(base+"/proposals/"+p.proposal_id+"/review",{headers,data:{skill_id:skill,action:"edit",
    expected_diff_sha256:p.diff_sha256,expected_s8a_receipt_id:p.s8a_receipt_id,git_diff_text:p.git_diff_text+"\n"}});
  expect(edited.ok(),await edited.text()).toBeTruthy();
  const response=nativeError(page,"POST",base+"/discussions/proposal/"+p.proposal_id+"/turns?skill_id="+skill+"&week_key="+week,409);
  await page.getByRole("button",{name:"发送给 Agent"}).click();
  await response;
  const alert=page.getByRole("alert");
  await expect(alert).toContainText("证据或目标基线已更新");
  await expect(entry).toHaveValue("按最新版本核对影响范围");
  await alert.getByRole("button",{name:"刷新数据"}).click();
  await expect(alert).toHaveCount(0);
  await page.getByRole("button",{name:"发送给 Agent"}).click();
  await expect(page.getByRole("region",{name:"研判对话"}).getByText("已完成",{exact:true})).toBeVisible({timeout:35000});
});
