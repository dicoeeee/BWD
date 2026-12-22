import { useQuery } from "@tanstack/react-query";
import { ArrowLeft, ClipboardCheck, Settings2 } from "lucide-react";
import { Link } from "react-router";
import { SkillSelector } from "@/components/skill/SkillSelector";
import { Button, Empty, Failure, Loading } from "@/components/ui/controls";
import { Workspace, useFilters, useWorkspace } from "@/lib/scope";
import { Discussion } from "./Discussion";
import { DraftReview } from "./DraftReview";
import { Config } from "./Config";
import { Improvements } from "./Improvements";
import { Patterns } from "./Patterns";
import { ProblemEvidence } from "./ProblemEvidence";
import { Proposals } from "./Proposals";
import { Sampling } from "./Sampling";

const titles: Record<string,string> = {"draft-review":"草案进入正式评审",discussion:"总工研判",list:"改进清单",item:"问题与证据",patterns:"模式管理",proposals:"方案评审",config:"Skill 管理",sampling:"抽查分析"};

export default function Workbench() {
  const workspace = useWorkspace();
  const { api, caller, skill, visible } = workspace;
  const { params, update } = useFilters();
  const selected = params.get("tab") || (params.has("proposal_id") ? "proposals" : params.has("pattern_id") ? "item" : "list");
  const tab = selected==="item" && !params.has("pattern_id") ? "list" :
    selected==="patterns" && params.has("pattern_id") && !params.has("manage") && (skill!=="all"||params.has("owner_skill")) ? "item" :
    Object.hasOwn(titles, selected) ? selected : "list";
  const all = skill === "all";
  const owner = all ? params.get("owner_skill") || "" : skill;
  const aggregateProposal=all && ["proposals","discussion","draft-review"].includes(tab) && visible.some(s=>s.skill_id===owner);
  const detail = useQuery({
    queryKey: ["wb", caller, owner, "detail"], queryFn: () => api.skill(owner), enabled: !all||aggregateProposal,
  });
  const info = detail.data;
  const canWrite = !!info?.is_bwd_reviewer && info.status === "active" && !all;
  const week = params.get("week_key");
  const followsEvidence = !all && (tab==="list" || tab==="item");
  const source = useQuery({queryKey:["improvements",caller,owner,undefined],
    queryFn:()=>api.improvements(owner),enabled:followsEvidence && !week});
  const queueWeek = week || (followsEvidence ? source.data?.week_key : null) || null;
  const hasQueue = !all && (tab==="sampling" || (followsEvidence && !!queueWeek));
  const sample = useQuery({queryKey:["wb",caller,skill,"audit",queueWeek],
    queryFn:()=>api.samples(skill,queueWeek),enabled:hasQueue});
  const pending = hasQueue ? sample.data?.items.filter(c=>c.human_audit_accurate===null).length : undefined;
  const navigate = (next: string) => update({tab:next, pattern_id:null,proposal_id:null,turn_id:null,owner_skill:null,offset:null,manage:null,section:null,audit_card:null,evidence_card:null,evidence_round:null,q:null,
    ...(next==="sampling" && queueWeek ? {week_key:queueWeek} : {})});
  const weekly = params.get("from") === "weekly" ? new URLSearchParams(params.get("weekly_query") || "") : null;
  const readOnly = <Empty>此操作需要指定 Skill，请选择单个 Skill 后继续。{params.get("embed")==="1" && <SkillSelector aggregate />}</Empty>;
  return <>
    <div className="page-head"><div><h1>{titles[tab]}</h1><p>{tab==="list" ? "跟踪构建问题、核实证据和待处理的改动。" : skill}</p></div>
      <div className="flex flex-wrap items-center gap-2">
        {all && <span className="badge neutral">全部 Skill · 只读</span>}
        {all && owner && visible.some(s=>s.skill_id===owner) && <Button onClick={()=>update({skill_id:owner,owner_skill:null})}>切换到 {owner}</Button>}
        {info?.status==="archived" && <span className="badge neutral">已归档</span>}
        {weekly && <Link className="btn" to={"/overview?"+weekly}>返回来源周报</Link>}
        {tab!=="list" && <Button onClick={()=>navigate("list")}><ArrowLeft size={14}/>改进清单</Button>}
        <Button disabled={followsEvidence && !week && source.isPending} onClick={()=>navigate("sampling")}><ClipboardCheck size={14}/>抽查分析{pending!==undefined && <small>待评 {pending}</small>}</Button>
        <Button onClick={()=>navigate("config")}><Settings2 size={14}/>Skill 管理</Button>
      </div></div>
    {(!all||aggregateProposal) && detail.error ? <Failure error={detail.error} retry={detail.refetch}/> : (!all||aggregateProposal) && !info ? <Loading/> :
      tab==="list" ? <Improvements canCreate={canWrite && !!info?.eval_dir}/> :
      tab==="patterns" ? <Patterns reviewer={canWrite}/> :
      tab==="item" && params.get("pattern_id") && visible.some(s=>s.skill_id===owner) ?
        <ProblemEvidence key={owner+":"+params.get("pattern_id")} owner={owner} pattern={params.get("pattern_id")!} writable={canWrite}
          audit={hasQueue ? sample.data : undefined}/> :
      tab==="draft-review" && info && (!all || aggregateProposal) ? <DraftReview key={[owner,caller,params.get("turn_id")].join(":")}
        owner={owner} turn={params.get("turn_id")||""} writable={canWrite}/> :
      tab==="discussion" && info && (!all || aggregateProposal) ? <Discussion
        key={JSON.stringify([owner,caller,params.get("pattern_id"),params.get("proposal_id"),week])}
        owner={owner} writable={canWrite}/> :
      aggregateProposal && info ? <Workspace.Provider value={{...workspace,skill:owner}}><Proposals info={{...info,is_bwd_reviewer:false}}/></Workspace.Provider> :
      all || !info ? readOnly :
      tab==="proposals" ? <Proposals info={info}/> :
      tab==="config" ? <Config info={info}/> :
      tab==="sampling" ? <Sampling reviewer={info.is_bwd_reviewer}/> : <Empty>请选择一项改进</Empty>}
  </>;
}
