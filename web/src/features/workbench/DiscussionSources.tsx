import { useState } from "react";
import { useQuery } from "@tanstack/react-query";
import type { Schema } from "@/api/client";
import { Button, Failure, Loading, Select } from "@/components/ui/controls";
import { useWorkspace } from "@/lib/scope";

type Ref = Schema["DiscussionRef"];
type Citation = Schema["KbCitation"];

export function Source({ source, skill, embed }: { source:Ref; skill:string; embed:boolean }) {
  const params = new URLSearchParams({skill_id:skill});
  let page = "/kb";
  if (embed) params.set("embed","1");
  if (source.batch_run_id) {
    page="/evaluation"; params.set("tab","gate"); params.set("batch_run_id",source.batch_run_id); if(source.run_uuid)params.set("focus_run",source.run_uuid);
  } else if (source.task_id) {
    page = "/audit";
    params.set("task",source.task_id);
    if (source.round_no) params.set("focus_round",String(source.round_no));
  } else if (source.proposal_id) {
    page = "/workbench";
    params.set("tab","proposals"); params.set("proposal_id",source.proposal_id);
  } else if (source.node_ref && source.snapshot_id) {
    params.set("view","source"); params.set("node_ref",source.node_ref); params.set("snapshot_id",source.snapshot_id);
  }
  return <details className="rounded-lg border p-2 text-xs">
    <summary className="cursor-pointer font-medium">{source.label}</summary>
    <p className="my-2 whitespace-pre-wrap leading-5">{source.text}</p>
    <code title={source.version}>{source.version.slice(0,12)}</code>　<a className="text-brand underline" href={page+"?"+params}>{source.batch_run_id?"核对这次评测执行":source.card_id?"核对引用的任务轮次":"核对原始记录"}</a>
  </details>;
}

export function KnowledgePicker({ projects, chosen, change }: { projects:string[]; chosen:Citation[]; change:(v:Citation[])=>void }) {
  const {caller, api}=useWorkspace();
  const [project, setProject]=useState(projects[0]??"");
  const [input,setInput]=useState("");
  const [query,search]=useState("");
  const [product, scope]=project.split("/");
  const snapshots=useQuery({queryKey:["snapshots",caller],queryFn:api.snapshots,enabled:!!query});
  const snap=snapshots.data?.find(s=>s.is_active_release && s.build_status==="ready");
  const body: Schema["HumanSearch"]={query,product,project:scope,snapshot_id:snap?.snapshot_id,ai_access:true,status:"published",limit:5,hops:1};
  const hits=useQuery({queryKey:["kb-search",caller,body],queryFn:({signal})=>api.search(body,signal),enabled:!!(snap && query && project)});
  return <div className="mt-2 space-y-2">
    {projects.length ? <><Select aria-label="知识引用项目" value={project} onChange={e=>{setProject(e.target.value);search("");}}>
      {projects.map(p=><option key={p}>{p}</option>)}</Select>
      <div className="flex gap-2"><input aria-label="查找可给 Agent 的知识" className="field min-w-0 flex-1" value={input} onChange={e=>setInput(e.target.value)} placeholder="案例标题或关键词"/>
        <Button disabled={!input.trim()} onClick={()=>search(input.trim())}>查找</Button></div></> :
      <p className="text-secondary">本事项没有可关联知识的项目证据。</p>}
    {snapshots.error ? <Failure error={snapshots.error}/> : hits.error ? <Failure error={hits.error}/> :
      query && (snapshots.isLoading || hits.isLoading) ? <Loading/> : query && !hits.data?.items.length && <p>没有可引用的已发布条目。</p>}
    {hits.data?.items.map(item=><Button key={item.node_ref} disabled={chosen.length>=5 || chosen.some(c=>c.node_ref===item.node_ref && c.snapshot_id===item.snapshot_id)}
      onClick={()=>change([...chosen,{product,project:scope,snapshot_id:item.snapshot_id,node_ref:item.node_ref}])}>{item.title} · 加入引用</Button>)}
    {chosen.map((c,i)=><Button key={i} onClick={()=>change(chosen.filter((_,n)=>i!==n))}>移除 {c.node_ref}</Button>)}
  </div>;
}
