import { useEffect, useState } from "react";
import { Link } from "react-router";
import { useMutation, useQuery } from "@tanstack/react-query";
import { CornerDownLeft, RotateCcw } from "lucide-react";
import { Button, Empty, Failure, Loading } from "@/components/ui/controls";
import type { Schema } from "@/api/client";
import { useFilters, useWorkspace } from "@/lib/scope";
import { useReleaseRefresh } from "./common";

type Batch = Schema["BatchDetail"];
type Options = Schema["ReworkOptions"];
const verdicts: Record<string,string> = {
  capability_fail:"能力验证失败", inconclusive:"执行证据不足", sample_defect:"样本材料有缺口",
  pending_violation_review:"等待人工复核",
};

export function CandidateRework({ batch }: { batch: Batch }) {
  const {api,caller}=useWorkspace();
  const {params,update}=useFilters();
  const refresh=useReleaseRefresh();
  const [editing,setEditing]=useState(false);
  const [selected,setSelected]=useState<string[]>([]);
  const [runs,setRuns]=useState<string[]>([]);
  const [reason,setReason]=useState("");
  const query=useQuery({queryKey:["ev",caller,"rework",batch.batch_run_id,batch.gate_status],
    queryFn:()=>api.reworkOptions(batch.batch_run_id),staleTime:0});
  const receipt=batch.s8b_receipt_id;
  const retry=useMutation({mutationFn:()=>api.retryCandidate(batch.batch_run_id,{s8b_receipt_id:receipt!}),
    onSuccess:async next=>{await refresh();update({batch_run_id:next.batch_run_id,action:null});}});
  const withdraw=useMutation({mutationFn:(data:Options)=>api.returnCandidate(batch.batch_run_id,{
    s8b_receipt_id:receipt!,reason:reason.trim(),run_ids:runs,
    proposals:(data.proposals??[]).filter(p=>selected.includes(p.proposal_id)).map(({proposal_id,revision,s8a_receipt_id})=>({proposal_id,revision,s8a_receipt_id})),
  }),onSuccess:async()=>{setEditing(false);await refresh();}});
  const focus=params.get("focus_run");
  useEffect(()=>{
    if(focus && query.data)document.getElementById("eval-run-"+focus)?.scrollIntoView({block:"center"});
  },[focus,query.data]);
  if(query.error)return <Failure error={query.error} retry={query.refetch}/>;
  if(!query.data)return <Loading/>;
  const data=query.data;
  const old=data.returned;
  const proofs=data.failures??[];
  const failure=withdraw.error??retry.error;
  const busy=withdraw.isPending||retry.isPending;
  const toggle=(list:string[],key:string)=>list.includes(key)?list.filter(v=>v!==key):[...list,key];
  function report(id:string){update({batch_run_id:id,action:null});}
  function discussion(id:string) {
    const search=new URLSearchParams({skill_id:batch.skill_id!,owner_skill:batch.skill_id!,tab:"discussion",proposal_id:id,
      failure_batch:old?.batch_run_id??batch.batch_run_id});
    const week=data.proposals?.find(p=>p.proposal_id===id)?.week_key;
    if(week)search.set("week_key",week);
    if(params.get("embed")==="1")search.set("embed","1");
    return "/workbench?"+search;
  }
  return <section className="card space-y-3 p-5" aria-label="评测后的处理">
    <div className="flex flex-wrap items-center gap-3">
      <h2>{old?"已退回修改":batch.gate_status==="INCONCLUSIVE"?"补充证据后重评":"核对失败样本"}</h2>
      {old && <span className="badge warn">旧候选已停止准入</span>}
    </div>
    {data.message && <p className="text-sm text-secondary">{data.message}</p>}
    {batch.retry_of_batch_id && <Button onClick={()=>report(batch.retry_of_batch_id!)}>查看上次评测</Button>}
    {data.retry_batch_id && <Button onClick={()=>report(data.retry_batch_id!)}>查看重新评测的报告</Button>}
    {data.latest_batch_id && data.latest_batch_id!==batch.batch_run_id && data.latest_batch_id!==data.retry_batch_id &&
      <Button onClick={()=>report(data.latest_batch_id!)}>查看该候选最新评测</Button>}
    {data.can_resume && <Button disabled={busy||!!failure} onClick={()=>retry.mutate()}>恢复本次评测提交</Button>}
    {data.release_id && <Button onClick={()=>update({tab:"releases",release_id:data.release_id!,timeline:null})}>核实发布记录</Button>}
    {old ? <div className="space-y-2 border-t pt-3">
      <p><strong>退回原因　</strong>{old.reason}</p>
      <p className="text-sm text-secondary">{old.actor} · {new Date(old.created_at).toLocaleString()}</p>
      {old.failures.map(t=><p key={t.run_uuid} id={"eval-run-"+t.run_uuid} className={focus===t.run_uuid?"rounded bg-subtle p-2":""}><code>{t.sample_id}</code> v{t.sample_version} · {t.detail}</p>)}
      {old.proposals.map(p=><Link className="btn" key={p.proposal_id} to={discussion(p.proposal_id)}>
        <CornerDownLeft size={15}/>回到研判 · {data.proposals?.find(q=>q.proposal_id===p.proposal_id)?.title??p.proposal_id}
      </Link>)}
    </div> : <>
      {!!proofs.length && <div className="space-y-2" aria-label="候选侧失败样本">{proofs.map(t=><label key={t.run_uuid} id={"eval-run-"+t.run_uuid}
        className={"flex items-start gap-3 rounded-lg border p-3 "+(focus===t.run_uuid?"bg-subtle":"")}>
        {editing && <input type="checkbox" aria-label={"带回样本 "+t.sample_id} checked={runs.includes(t.run_uuid)}
          onChange={()=>setRuns(toggle(runs,t.run_uuid))}/>}
        <span className="min-w-0"><strong>{t.sample_id}</strong> <span className="text-xs text-secondary">v{t.sample_version} · 第 {t.repeat_idx} 次{t.must_pass?" · 必过样本":""}</span>
          <span className="mt-1 block text-sm">{verdicts[t.verdict]??t.verdict} · {t.detail}</span></span>
      </label>)}</div>}
      {!proofs.length && <Empty>当前报告没有可带入研判的失败样本。</Empty>}
      {data.can_retry && <Button className="primary" disabled={busy||!!failure} onClick={()=>retry.mutate()}><RotateCcw size={15}/>重新评测同一候选</Button>}
      {data.can_return && !editing && <Button onClick={()=>{setEditing(true);if(proofs.length===1)setRuns([proofs[0].run_uuid]);}}>退回修改</Button>}
      {editing && data.can_return && <div className="space-y-3 border-t pt-3">
        <fieldset className="space-y-2"><legend className="font-semibold">选择需要修改的提案</legend>
          {data.proposals?.map(p=><label key={p.proposal_id} className="flex items-start gap-2 text-sm">
            <input type="checkbox" checked={selected.includes(p.proposal_id)} onChange={()=>setSelected(toggle(selected,p.proposal_id))}/>
            <span>{p.title} · {p.revision?"v"+p.revision:"早期修订"}<span className="block text-xs text-secondary">{p.target_files.join("、")}</span></span>
          </label>)}</fieldset>
        <label className="block text-sm font-medium">退回原因<textarea className="mt-1 w-full rounded-md border p-2" rows={2}
          value={reason} maxLength={1600} onChange={e=>setReason(e.target.value)}/></label>
        <p className="text-xs text-secondary">提交后，旧候选将退出评测与发布选择。仅勾选的提案需要重新修改和采纳。</p>
        <div className="flex gap-2"><Button className="primary" disabled={busy||!!failure||!selected.length||!proofs.some(t=>runs.includes(t.run_uuid)&&t.verdict==="capability_fail")||!reason.trim()}
          onClick={()=>withdraw.mutate(data)}>确认退回所选提案</Button><Button disabled={busy} onClick={()=>setEditing(false)}>取消</Button></div>
      </div>}
    </>}
    {failure && <div role="alert" className="warn rounded-lg p-3"><p>{failure.message}</p>
      <Button onClick={async()=>{await refresh();withdraw.reset();retry.reset();setEditing(false);}}>刷新处理状态</Button></div>}
  </section>;
}
