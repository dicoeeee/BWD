import { Suspense, useEffect, useState } from "react";
import { useMutation,useQuery,useQueryClient } from "@tanstack/react-query";
import { GitDiffPanel } from "@/components/diff/GitDiffPanel";
import { Button, Empty, Failure, Loading, Select } from "@/components/ui/controls";
import type { Schema } from "@/api/client";
import { useFilters, useWorkspace } from "@/lib/scope";
import { Conflict, decisionLabels } from "./shared";
import { KnowledgePicker,Source } from "./DiscussionSources";

const kinds = { question:"追问",constraint:"补充约束",draft:"起草修改",...decisionLabels };
const states = {queued:"等待 Agent",running:"Agent 正在研判",completed:"已完成",interrupted:"已中断"};
const modes = {new:"新会话",resumed:"已续接",rebuilt:"已从可见记录重建"};
type Ask = Schema["Ask"];
type Decide = Schema["Decide"];

function Turn({ t, skill, embed, retry }: {t:Schema["TurnView"];skill:string;embed:boolean;retry?:()=>void}) {
  const {update}=useFilters();
  return <article id={"turn-"+t.turn_id} className="space-y-2 border-t py-3">
    <div className="flex flex-wrap items-center gap-2 text-xs text-secondary"><strong>{t.actor} · {kinds[t.kind]}</strong>
      <time dateTime={t.created_at}>{new Date(t.created_at).toLocaleString()}</time>
      <span className={"badge "+(t.state==="interrupted"?"warn":"neutral")}>{states[t.state]}</span></div>
    <p className="whitespace-pre-wrap">{t.text}</p>{t.owner && <p>跟进人或对象　{t.owner}</p>}
    {t.answer && <div className="space-y-2 rounded-lg bg-subtle p-3"><strong>Agent 研判</strong>{t.model_name && <span className="ml-2 text-xs text-secondary">{t.model_name}</span>}
      <p className="whitespace-pre-wrap leading-relaxed">{t.answer}</p>
      <p className="text-xs text-secondary">{modes[t.continuity as keyof typeof modes]} · 轮次 <code>{t.turn_id.slice(0,10)}</code></p>
    </div>}
    {t.references.length>0 && <details className="text-xs"><summary className="cursor-pointer">本轮材料 · {t.references.length} 项，答复引用 {t.citations.length} 项</summary>
      <div className="mt-2 grid gap-2">{t.references.map(r=><div key={r.ref}>{t.citations.includes(r.ref) && <span className="text-brand">答复已引用</span>}
        <Source source={r} skill={skill} embed={embed}/></div>)}</div></details>}
    {t.diff && <details open className="rounded-lg border p-3"><summary className="cursor-pointer font-semibold">本轮草案 · {t.repo}</summary>
      <p className="my-2 text-xs text-secondary">基线 <code>{t.base.slice(0,12)}</code>　{t.paths.join("、")}</p>
      {t.constraints.length>0 && <div className="mb-2 rounded-md bg-subtle p-2 text-sm"><strong>起草时的人工约束</strong>
        <ul className="list-inside list-disc">{t.constraints.map((c,i)=><li key={i}>{c}</li>)}</ul></div>}
      {t.citations.length>0 && <p className="mb-2 text-xs text-secondary">本轮依据　{t.references.filter(r=>t.citations.includes(r.ref)).map(r=>r.label).join("、")}</p>}
      <Suspense fallback={<Loading/>}><GitDiffPanel text={t.diff} repoId={t.repo}/></Suspense>
      <Button className="mt-2" onClick={()=>update({tab:"draft-review",turn_id:t.turn_id,owner_skill:skill})}>核对草案与现有方案</Button></details>}
    {t.error && <div className="warn space-y-2 rounded-md p-2"><p>{t.error}</p>{t.kind==="constraint" && <p>人工约束已保存，后续草案会沿用。</p>}{retry && <Button onClick={retry}>重试本轮</Button>}</div>}
  </article>;
}

export function Discussion({owner,writable}:{owner:string; writable:boolean}) {
  const {params,update}=useFilters();
  const {api,caller}=useWorkspace();
  const cache=useQueryClient();
  const proposal=params.get("proposal_id"), pattern=params.get("pattern_id");
  const path={subject_kind:proposal?"proposal" as const:"pattern" as const,subject_id:proposal||pattern||""};
  const query={skill_id:owner,week_key:params.get("week_key")||undefined};
  const key=["discussion",caller,owner,path.subject_kind,path.subject_id,query.week_key];
  const data=useQuery({queryKey:key,queryFn:()=>api.discussion(path,query),enabled:!!path.subject_id,
    refetchInterval:q=>q.state.data?.turns.some(t=>t.state==="queued"||t.state==="running")?1200:false});
  const [kind,setKind]=useState<Ask["kind"]>("question");
  const [text,setText]=useState(""),[actionId,setActionId]=useState(()=>crypto.randomUUID());
  const [chosen,choose]=useState<string[]>();
  const [knowledge,setKnowledge]=useState<Schema["KbCitation"][]>([]);
  const [decision,setDecision]=useState<Decide["kind"]>("awaiting_evidence"),[reason,setReason]=useState(""),[assignee,assign]=useState("");
  const [decisionId,setDecisionId]=useState(()=>crypto.randomUUID());
  const refresh=async()=>{await Promise.all([cache.invalidateQueries({queryKey:key}),cache.invalidateQueries({queryKey:["improvements",caller]})]);};
  const send=useMutation({mutationFn:(input:Ask)=>api.ask(path,query,input),onSuccess:async()=>{setText("");setActionId(crypto.randomUUID());await refresh();}});
  const save=useMutation({mutationFn:(input:Decide)=>api.decideDiscussion(path,query,input),onSuccess:async d=>{
    cache.setQueryData(key,d);setDecisionId(crypto.randomUUID());setReason("");await refresh();
  }});
  const retry=useMutation({mutationFn:(id:string)=>api.retryDiscussion(path,query,id),onSuccess:refresh});
  const focus=params.get("turn_id");
  const loaded=data.isSuccess;
  useEffect(()=>{if(focus && loaded)document.getElementById("turn-"+focus)?.scrollIntoView({block:"center"});},[focus,loaded]);
  if(!path.subject_id)return <Empty>请先从问题或方案进入研判。</Empty>;
  if(data.error)return <Failure error={data.error} retry={data.refetch}/>;
  const d=data.data;
  if(!d)return <Loading/>;
  const selected=(chosen??[...d.references].sort((a,b)=>Number(b.batch_run_id===params.get("failure_batch") && !!b.batch_run_id)-Number(a.batch_run_id===params.get("failure_batch") && !!a.batch_run_id)).slice(0,3).map(r=>r.ref)).filter(id=>d.references.some(r=>r.ref===id));
  const embed=params.get("embed")==="1";
  const current=d.decision;
  return <div className="space-y-3 wrap-anywhere">
    <div className="flex flex-wrap items-center gap-2"><h2>{d.title}</h2>
      <span className={"badge "+(d.adapter==="icode"?"pass":"neutral")}>{d.adapter==="icode"?"iCode · ACP":"演示 Agent"}</span>
      <Button className="ml-auto" onClick={()=>update({tab:proposal?"proposals":"item"})}>{proposal?"返回方案评审":"返回问题与证据"}</Button>
    </div>
    {d.related_patterns.length>0 && <div className="flex flex-wrap gap-2">{d.related_patterns.map(id=><Button key={id}
      onClick={()=>update({tab:"discussion",pattern_id:id,proposal_id:null,owner_skill:owner})}>查看合并问题的讨论 · {id}</Button>)}</div>}
    <div className="grid items-start gap-4 xl:grid-cols-[minmax(0,1fr)_minmax(300px,35%)]">
      <section className="card min-w-0 space-y-3 p-4" aria-label="研判对话">
        <h2>研判对话</h2>
        {!d.turns.length && <p className="rounded-lg bg-subtle p-3 text-secondary">尚无讨论记录。可以先引用一条运行证据，请 Agent 说明它支持什么判断。</p>}
        {d.turns.map(t=><Turn key={t.turn_id} t={t} skill={owner} embed={embed}
          retry={writable && t.actor===caller && t.state==="interrupted" && d.turns.at(-1)?.turn_id===t.turn_id ? ()=>retry.mutate(t.turn_id):undefined}/>)}
        {retry.error && <Conflict error={retry.error} refresh={()=>{retry.reset();void refresh();}}/>}
        {writable ? <form className="space-y-2 border-t pt-3" onSubmit={e=>{e.preventDefault();send.mutate({kind,text:text.trim(),client_id:actionId,
          expected_version:d.evidence_version,references:selected,knowledge});}}>
          <Select aria-label="研判消息类型" value={kind} disabled={send.isPending} onChange={e=>setKind(e.target.value as Ask["kind"])}>
            <option value="question">追问 Agent</option><option value="constraint">补充人工约束</option><option value="draft" disabled={!d.paths.length}>请求修改草案</option></Select>
          <textarea aria-label="研判消息" className="block min-h-20 w-full rounded-lg border p-3" value={text} maxLength={6000} disabled={send.isPending}
            placeholder="想核实哪条证据？还有哪些模块或版本必须兼容？" onChange={e=>setText(e.target.value)}/>
          <div className="flex items-center justify-between gap-2"><span className="text-xs text-secondary">本轮选中 {selected.length+knowledge.length} 项材料</span>
            <Button type="submit" className="primary" disabled={!text.trim()||send.isPending}>发送给 Agent</Button></div>
          {send.error && <Conflict error={send.error} refresh={async()=>{await refresh();setActionId(crypto.randomUUID());send.reset();}}/>}
        </form>:<p className="text-xs text-secondary">当前视角仅可阅读研判记录。</p>}
      </section>
      <div className="min-w-0 space-y-3">
        <section className="card space-y-2 p-4" aria-label="本轮参考材料"><h2>本轮参考材料</h2>
          {d.references.length===0 && <p className="text-secondary">当前没有可引用的运行证据或方案改动。</p>}
          <div className="max-h-64 space-y-2 overflow-y-auto">{d.references.map(r=><div key={r.ref} className="flex items-start gap-2">
            {writable && <input type="checkbox" className="mt-2" aria-label={"引用 "+r.label} checked={selected.includes(r.ref)} disabled={send.isPending || (!selected.includes(r.ref)&&selected.length>=12)}
              onChange={e=>choose(e.target.checked?[...selected,r.ref]:selected.filter(id=>id!==r.ref))}/>}
            <div className="min-w-0 flex-1"><Source source={r} skill={owner} embed={embed}/></div></div>)}</div>
          {writable && <details><summary className="cursor-pointer text-sm">引用已发布的知识与案例</summary><KnowledgePicker projects={d.projects} chosen={knowledge} change={setKnowledge}/></details>}
        </section>
        <section className="card space-y-2 p-4" aria-label="人工处置"><h2>人工处置</h2>
          {current && <div className="rounded-md bg-subtle p-2"><strong>{decisionLabels[current.kind]}</strong> · {current.text}
            {current.owner && <p>跟进　{current.owner}</p>}{!current.current && <p>已有新证据，请重新核实。</p>}</div>}
          {writable && <form className="grid gap-2" onSubmit={e=>{e.preventDefault();save.mutate({kind:decision,text:reason.trim(),owner:["awaiting_evidence","external"].includes(decision)?assignee.trim()||null:null,client_id:decisionId,expected_version:d.evidence_version});}}>
            <Select aria-label="处置选择" value={decision} onChange={e=>setDecision(e.target.value as Decide["kind"])}>
              {Object.entries(decisionLabels).map(([k,v])=><option key={k} value={k}>{v}</option>)}</Select>
            <input aria-label="处置理由" className="field" value={reason} maxLength={6000} onChange={e=>setReason(e.target.value)} placeholder="记录理由或缺少的材料"/>
            {["awaiting_evidence","external"].includes(decision) && <input aria-label="跟进人或对象" className="field" value={assignee} maxLength={200} onChange={e=>assign(e.target.value)} placeholder="跟进人或外部团队"/>}
            <Button type="submit" disabled={save.isPending||!reason.trim()||(["awaiting_evidence","external"].includes(decision)&&!assignee.trim())}>保存处置</Button>
            {save.error && <Conflict error={save.error} refresh={async()=>{await refresh();setDecisionId(crypto.randomUUID());save.reset();}}/>}
          </form>}
        </section>
      </div>
    </div>
  </div>;
}
