import { useMutation, useQuery, useQueryClient } from "@tanstack/react-query";
import { useState } from "react";
import { Link } from "react-router";
import type { Schema } from "@/api/client";
import { Button, Empty, Failure, Loading, Select } from "@/components/ui/controls";
import { useFilters, useWorkspace } from "@/lib/scope";
import { Conflict } from "./shared";
import { CandidateHistory } from "./CandidateHistory";

type Entry = Schema["TaskEvidence"];
const verdicts = { supports: "支持", refutes: "反驳", pending: "待核实" };
function Round({ record }: { record: Schema["EvidenceRound"] }) {
  return <div className="space-y-1 rounded bg-subtle p-3 text-xs wrap-anywhere">
    <code>{record.invocation_id}</code>
    {record.outer_status && <p>外验 {record.outer_status}　{record.outer_run}</p>}
    {Object.entries(record.sections).map(([k,text]) => <p className="whitespace-pre-wrap" key={k}>{k}　{text}</p>)}
    {Object.entries(record.artifacts).map(([kind,uri]) => <p key={kind}>{kind}　<code>{uri}</code></p>)}
  </div>;
}

function EvidenceRow({ entry, owner, pattern, writable, auditWeek }: {
  entry: Entry; owner: string; pattern: string; writable: boolean; auditWeek?: string;
}) {
  const { caller, api } = useWorkspace();
  const { params, update } = useFilters();
  const cache = useQueryClient();
  const expanded = params.get("evidence_card") === entry.card_id;
  const requested = expanded ? Number(params.get("evidence_round")) : 0;
  const round = entry.rounds.some(r=>r.round_no===requested) ? requested : entry.rounds[0]?.round_no ?? 0;
  const [value, setValue] = useState<Schema["EvidenceVerdict"]>(entry.verdict);
  const [note, setNote] = useState("");
  const [basis, setBasis] = useState<Pick<Entry,"source_version"|"revision"> | null>(null);
  const startEdit=()=>{if(!basis)setBasis({source_version:entry.source_version,revision:entry.revision});setMessage("");};
  const [message, setMessage] = useState("");
  const selected = entry.rounds.find(r => r.round_no === round);
  const refresh = async () => {
    await Promise.all([cache.invalidateQueries({queryKey:["problem-evidence",caller]}),
      cache.invalidateQueries({queryKey:["improvements",caller]})]);
  };
  const save = useMutation({ mutationFn: () => api.decideEvidence(pattern,entry.card_id,{
    skill_id:owner, round_no:round, verdict:value, note:note.trim(), expected_source:(basis??entry).source_version, expected_revision:(basis??entry).revision,
  }), onSuccess: async () => { await refresh(); setBasis(null);setNote("");setMessage("已记录判断"); } });
  const task = new URLSearchParams({skill_id:owner,task:entry.task_id,focus_round:String(round)});
  if(params.get("embed")==="1")task.set("embed","1");
  return <details className="border-t p-4" data-task={entry.task_id} open={expanded}>
    <summary className="cursor-pointer" onClick={e=>{
      e.preventDefault();
      update({evidence_card:expanded ? null : entry.card_id,evidence_round:null},true);
    }}><strong>{entry.task_id}</strong>　<span className="badge neutral">{verdicts[entry.verdict]}</span>　{entry.rounds.length} 轮</summary>
    {expanded && <div className="mt-3 space-y-3">
      <p>待核对的归因　{entry.root_cause}</p>
      <div className="flex flex-wrap items-center gap-3"><Select aria-label="引用轮次" value={round} onChange={e=>{startEdit();update({evidence_round:e.target.value},true);}}>
        {entry.rounds.map(r=><option key={r.round_no} value={r.round_no}>第 {r.round_no} 轮</option>)}</Select>
        <Link className="text-brand" to={"/audit?"+task}>打开任务审计</Link>
        {auditWeek && <Button onClick={()=>update({tab:"sampling",audit_card:entry.card_id,week_key:auditWeek})}>打开这张抽检卡</Button>}</div>
      {selected && <Round record={selected}/>}
      {writable && selected && <form className="flex flex-wrap items-center gap-2" onSubmit={e=>{e.preventDefault();save.mutate();}}>
        <Select aria-label="证据判断" value={value} onChange={e=>{startEdit();setValue(e.target.value as Schema["EvidenceVerdict"]);}}>
          {Object.entries(verdicts).map(([k,v])=><option value={k} key={k}>{v}</option>)}</Select>
        <input className="field min-w-0 flex-1" aria-label="判断依据" maxLength={1600} placeholder="这条记录支持或反驳了什么？" value={note} onChange={e=>{startEdit();setNote(e.target.value);}} />
        <Button type="submit" disabled={!note.trim()||save.isPending||save.isError}>保存判断</Button>
      </form>}
      {save.error && <Conflict error={save.error} refresh={()=>{void refresh().then(()=>{setBasis(null);save.reset();});}}/>}
      <span role="status">{message}</span>
      {entry.history.map(h=><details key={h.revision} className="rounded border p-2">
        <summary>判断记录 {h.revision} · {verdicts[h.verdict]} · {h.reviewed_by}</summary>
        <p>{h.judgement} · {h.note}</p><p>原问题 <code>{h.pattern_id}</code> · 当时引用的第 {h.round.round_no} 轮　<code>{h.source_version}</code></p><Round record={h.round}/>
      </details>)}
    </div>}
  </details>;
}

export function ProblemEvidence({owner, pattern, writable, audit}: {
  owner:string; pattern:string; writable:boolean; audit?: Schema["AuditSample"];
}) {
  const {api,caller}=useWorkspace();
  const {params,update}=useFilters();
  const week=params.get("week_key")||undefined;
  const offset=Math.max(0, Number(params.get("offset"))||0);
  const evidence=useQuery({queryKey:["problem-evidence",caller,owner,pattern,week,offset],
    queryFn:()=>api.workbenchEvidence(pattern,owner,week,offset)});
  const list=useQuery({queryKey:["improvements",caller,owner,week],queryFn:()=>api.improvements(owner,week)});
  if(evidence.error)return <Failure error={evidence.error} retry={evidence.refetch}/>;
  if(!evidence.data)return <Loading/>;
  const d=evidence.data,row=list.data?.items.find(i=>i.pattern_id===d.pattern_id);
  return <div className="space-y-4">
    <section className="card space-y-2 p-4">
      <h2>{d.title}</h2><p className="text-secondary">{d.week_key||"暂无统计周"} · {owner} · {d.hits} / {d.eligible_tasks} 个有效任务命中</p>
      <p>{d.supports} 条支持 · {d.refutes} 条反驳 · {d.pending} 条待查</p>
      <div className="flex flex-wrap gap-2">
        {row?.proposals.map(p=><Button key={p.proposal_id} onClick={()=>update({tab:"proposals",proposal_id:p.proposal_id})}>查看方案 · {p.title}</Button>)}
        {row?.release_id && <Link className="btn" to={"/evaluation?"+new URLSearchParams({skill_id:owner,tab:"releases",release_id:row.release_id,...(params.get("embed")==="1"?{embed:"1"}:{})})}>查看生效发布</Link>}
        <Button onClick={()=>update({tab:"patterns",pattern_id:d.pattern_id,manage:"1"})}>模式管理与知识图谱</Button>
      </div>{list.error && <Failure error={list.error} retry={list.refetch}/>}
    </section>
    {!!row?.proposals.length && <CandidateHistory owner={owner} proposals={row.proposals.map(p=>p.proposal_id)}/>}
    <section className="card"><div className="panel-head"><h2>命中任务与核实记录</h2></div>
      {!d.items.length && <Empty>这个统计周没有命中任务</Empty>}
      {d.items.map(entry=><EvidenceRow key={entry.card_id} entry={entry} owner={owner} pattern={d.pattern_id} writable={writable}
        auditWeek={audit?.items.some(c=>c.card_id===entry.card_id) ? audit.week_key || undefined : undefined}/>)}
      {(d.hits>10||offset>0) && <div className="flex items-center gap-3 border-t p-3">
        <Button disabled={!offset} onClick={()=>update({offset:String(Math.max(0,offset-10))})}>上一页</Button>
        <span>{offset+1}–{Math.min(offset+10,d.hits)} / {d.hits}</span>
        <Button disabled={offset+10>=d.hits} onClick={()=>update({offset:String(offset+10)})}>下一页</Button>
      </div>}
    </section>
  </div>;
}
