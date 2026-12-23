import { useQuery } from "@tanstack/react-query";
import { ArrowRight, FilePlus2, Search } from "lucide-react";
import { useState } from "react";
import { Link } from "react-router";
import type { Schema } from "@/api/client";
import { Button, Empty, Failure, Loading, Select } from "@/components/ui/controls";
import { useFilters, useWorkspace } from "@/lib/scope";
import { Manual } from "./Manual";
import { decisionLabels, layers } from "./shared";

type Item = Schema["ImprovementItem"];
type Proposal = Schema["ProposalLink"];

function nextStep(item: Item) {
  const active = item.proposals.find(p => ["pending_review", "NEEDS_SPEC_REVIEW", "s8a_blocked", "draft"].includes(p.status));
  const candidate = item.proposals.find(p => ["approved", "s8b_verified"].includes(p.status));
  const failed=item.proposals.find(p=>p.evaluation_status==="BLOCK" && p.evaluation_batch_id);
  if(failed) return {rank:0,label:"评测阻断",action:"查看失败样本",proposal:failed,batch:failed.evaluation_batch_id};
  const returned=item.proposals.find(p=>p.needs_rework);
  if(returned) return {rank:0,label:"待返工",action:"研判退回原因",proposal:returned};
  const report=item.proposals.find(p=>p.evaluation_batch_id);
  if (active) return { rank: 0, label: "待评审", action: "评审方案", proposal: active };
  const decision = item.discussion_decision;
  if (decision && decision.current && decision.kind !== "reopen")
    return { rank: 3, label: decisionLabels[decision.kind], action: "查看研判" };
  if (item.status === "regressed" || item.status === "not_improved")
    return { rank: 1, label: item.status === "regressed" ? "问题复发" : "未见改善", action: "核对证据" };
  if(report) return {rank:2,label:report.evaluation_status==="INCONCLUSIVE"?"待补评测证据":report.evaluation_status==="PENDING_REVIEW"?"评测待复核":report.evaluation_status==="PASS"?"评测通过":"评测执行中",
    action:"查看评测报告",proposal:report,batch:report.evaluation_batch_id};
  if (candidate) return { rank: 2, label: candidate.status === "approved" ? "待合并验证" : "待评测", action: "查看候选", proposal: candidate };
  if (item.status === "released_observing" || item.status === "resolved" || item.release_id)
    return { rank: 3, label: item.status === "resolved" ? "已改善" : "上线观察中", action: "查看上线记录" };
  if (item.status === "ignored" || (!item.pattern_id && item.proposals[0]?.status === "rejected"))
    return { rank: 4, label: item.status === "ignored" ? "已忽略" : "已驳回", action: "查看决定" };
  if (!item.pattern_id && item.proposals[0]?.status === "released")
    return { rank: 3, label: "已发布", action: "查看方案", proposal: item.proposals[0] };
  return { rank: 1, label: "待研判", action: "核对证据" };
}

export function Improvements({ canCreate }: { canCreate: boolean }) {
  const { skill, api, caller } = useWorkspace();
  const { params, update } = useFilters();
  const week = params.get("week_key") || undefined;
  const filter = params.get("progress") || "";
  const search = params.get("find") || "";
  const [creating, setCreating] = useState(false);
  const query = useQuery({ queryKey: ["improvements", caller, skill, week], queryFn: () => api.improvements(skill, week) });
  if (query.error) return <Failure error={query.error} retry={query.refetch} />;
  if (!query.data) return <Loading />;
  const data = query.data;
  const ranked = data.items.map(item => ({ item, next: nextStep(item), projects:item.affected_projects ?? [] }))
    .sort((a,b) => a.next.rank-b.next.rank || b.item.hits-a.item.hits || a.item.title.localeCompare(b.item.title));
  const shown = ranked.filter(({item,next}) => (!filter || next.label === filter) && (!search || item.title.toLowerCase().includes(search.toLowerCase())));
  const open = (item: Item, proposal?: Proposal, section?: string) => {
    const selected = proposal ?? (!item.pattern_id ? item.proposals[0] : undefined);
    update({ tab: selected ? "proposals" : "item", owner_skill: item.skill_id,
      pattern_id: item.pattern_id, proposal_id: selected?.proposal_id ?? null,
      offset: null, section: section || null, evidence_card:null, evidence_round:null, week_key: data.week_key || null });
  };
  const discuss = (item:Item) => update({tab:"discussion",owner_skill:item.skill_id,pattern_id:item.pattern_id,
    proposal_id:item.pattern_id?null:item.proposals[0]?.proposal_id || null,week_key:data.week_key});
  return <>
    <div className="flex flex-wrap items-center gap-2">
      <label className="field"><Search size={15} /><input aria-label="搜索改进" value={search} placeholder="搜索问题标题"
        onChange={e => update({find:e.target.value || null}, true)} className="min-w-0 outline-none" /></label>
      <Select aria-label="进展" value={filter} onChange={e => update({progress:e.target.value || null})}>
        <option value="">所有进展</option>{[...new Set(ranked.map(r => r.next.label).concat(filter || []))].map(s => <option key={s}>{s}</option>)}
      </Select>
      <Select aria-label="证据统计周" value={data.week_key ?? ""} onChange={e => update({week_key:e.target.value})}>
        {!data.week_key && <option value="">暂无统计周</option>}
        {[...new Set([...(data.week_key ? [data.week_key] : []), ...data.available_weeks])].map(w => <option key={w}>{w}</option>)}
      </Select>
      <span className="text-xs text-secondary">{shown.length} 项</span>
      {canCreate && <Button className="primary ml-auto" onClick={() => setCreating(true)}><FilePlus2 size={15} />发起改进</Button>}
    </div>
    {creating && <Manual close={() => setCreating(false)} />}
    <section className="card divide-y">
      {!shown.length && <Empty>当前范围没有符合条件的改进</Empty>}
      {shown.map(({item,next,projects}) => <article key={JSON.stringify([item.skill_id, item.pattern_id, item.pattern_id ? null : item.proposals[0]?.proposal_id])}
        className="flex flex-wrap items-center gap-4 px-5 py-4">
        <div className="min-w-48 flex-1">
          <button className="text-left font-semibold text-primary hover:text-brand" onClick={() => open(item)}>{item.title}</button>
          <p className="mt-1 text-sm text-secondary">{item.pattern_id ?
            (item.eligible_tasks ? `本周 ${item.hits} / ${item.eligible_tasks} 个有效任务命中 · ${item.supports} 条支持 · ${item.refutes} 条反驳 · ${item.pending} 条待查` : "本周暂无有效任务") : "人工发起 · 无关联问题模式"}</p>
          <p className="mt-1 text-xs text-secondary">{[layers[item.layer] || item.layer,
            ...projects.slice(0,3),projects.length>3 ? `共 ${projects.length} 个项目` : "",
            !item.pattern_id && item.proposals[0]?.target_repo,skill==="all" && item.skill_id].filter(Boolean).join(" · ")}</p>
        </div>
        {item.discussion_decision && <span className="text-xs text-secondary">{item.discussion_decision.current ?
          decisionLabels[item.discussion_decision.kind] : "有新证据，待研判"} · {item.discussion_decision.text}
          {item.discussion_decision.owner && <> · 跟进　{item.discussion_decision.owner}</>}</span>}
        {next.action!=="查看研判" && <Button onClick={()=>discuss(item)}>研判问题</Button>}
        <span className={`badge ${next.rank === 0 ? "info" : next.rank === 1 ? "warn" : "neutral"}`}>{next.label}</span>
        {next.batch ? <Link className="btn" to={"/evaluation?"+new URLSearchParams({skill_id:item.skill_id,tab:"gate",batch_run_id:next.batch,
          ...(params.get("embed")==="1"?{embed:"1"}:{})})}>{next.action}<ArrowRight size={14}/></Link> :
          next.action==="研判退回原因" && next.proposal ? <Button onClick={()=>update({tab:"discussion",owner_skill:item.skill_id,proposal_id:next.proposal.proposal_id,pattern_id:null})}>{next.action}<ArrowRight size={14}/></Button> :
          next.action==="查看上线记录" && item.release_id ? <Link className="btn" to={"/evaluation?"+new URLSearchParams({
          skill_id:item.skill_id,tab:"releases",release_id:item.release_id,...(params.get("embed")==="1"?{embed:"1"}:{})
        })}>{next.action}<ArrowRight size={14}/></Link> :
          <Button onClick={() => next.action==="查看研判" ? discuss(item) : open(item, next.proposal, next.action === "查看候选" ? "candidate" : undefined)}>{next.action}<ArrowRight size={14} /></Button>}
      </article>)}
    </section>
  </>;
}
