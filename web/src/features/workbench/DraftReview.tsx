import { Suspense, useState } from "react";
import { useMutation, useQuery, useQueryClient } from "@tanstack/react-query";
import { ArrowLeft, FileDiff } from "lucide-react";
import { GitDiffPanel } from "@/components/diff/GitDiffPanel";
import { Button, Empty, Failure, Loading } from "@/components/ui/controls";
import type { Schema } from "@/api/client";
import { useFilters, useWorkspace } from "@/lib/scope";
import { Source } from "./DiscussionSources";
import { Conflict } from "./shared";

type Mode = "change" | "draft" | "current";
const labels: Record<Mode, string> = {
  change: "相对现有方案", draft: "草案对基线", current: "现有方案对基线",
};
function Patch({text, repo}: {text: string; repo: string}) {
  return <Suspense fallback={<Loading/>}><GitDiffPanel text={text} repoId={repo}/></Suspense>;
}

export function DraftReview({owner, turn, writable}: {owner: string; turn: string; writable: boolean}) {
  const { api, caller } = useWorkspace();
  const { params, update } = useFilters();
  const cache = useQueryClient();
  const key = ["draft-preview", caller, owner, turn];
  const query = useQuery({queryKey: key, queryFn: () => api.draftPreview(owner,turn), enabled: !!turn});
  const [mode, setMode] = useState<Mode>("change");
  const enter = useMutation({
    mutationFn: async (target: {id:string; revision:number}) => {
      await cache.fetchQuery({queryKey:["wb",caller,owner,"proposals"],queryFn:()=>api.proposals(owner),staleTime:0});
      return target;
    },
    onSuccess: target => update({tab:"proposals", owner_skill:owner, proposal_id:target.id,
      review_revision:String(target.revision), pattern_id:null, turn_id:null}),
  });
  const apply = useMutation({
    mutationFn: (expected: Schema["DraftExpectation"]) => api.applyDraft(owner,turn,expected),
    onSuccess: async () => {
      await Promise.all([key,["wb",caller,owner],["revisions",caller,owner],["improvements",caller],["discussion",caller,owner]]
        .map(queryKey=>cache.invalidateQueries({queryKey})));
    },
  });
  if (!turn) return <Empty>请从研判记录中选择一份修改草案。</Empty>;
  if (query.error) return <Failure error={query.error} retry={query.refetch}/>;
  const d = query.data;
  if (!d) return <Loading/>;
  const source = d.turn;
  const applied = d.applied || apply.data;
  const currentNumber=d.applied_current_revision??applied?.revision??d.current_revision;
  const replaced=!!applied && currentNumber!==applied.revision;
  const currentState=d.applied_current_status??applied?.initial_status;
  const text = mode==="change" ? d.replacement_diff : mode==="draft" ? source.diff : d.current_diff;
  return <div className="space-y-4 wrap-anywhere">
    <div className="flex flex-wrap items-center justify-between gap-2">
      <div><h2>{d.title}</h2><p className="text-xs text-secondary">{d.week_key} · 讨论轮次 {turn.slice(0,10)}</p></div>
      <Button onClick={()=>update({tab:"discussion",owner_skill:owner,week_key:d.week_key,turn_id:turn,
        pattern_id:d.origin_kind==="pattern"?d.origin_id:null,proposal_id:d.origin_kind==="proposal"?d.origin_id:null})}>
        <ArrowLeft size={14}/>查看来源轮次</Button>
    </div>
    {applied ? <section className="card space-y-2 p-4" aria-label="已生成正式修订">
      <h2>已生成正式修订 v{applied.revision}</h2>
      <p>{replaced ? `这是历史修订，当前正式方案为 v${currentNumber}。` :
        currentState==="NEEDS_SPEC_REVIEW" ? "预检发现条款变化，须逐项确认。" :
        currentState==="s8a_blocked" ? "单项预检阻断，请在正式评审页核对原因。" :
        currentState==="approved"?"这份修订已由审核人采纳。":currentState==="released"?"这份修订已发布。":
        currentState==="s8b_verified"?"这份修订已通过合并验证。":currentState==="rejected"?"这份修订已驳回。":"单项预检通过，等待人工评审。"}</p>
      <p>单项预检回执 <code>{applied.s8a_receipt_id}</code></p>
      <Button className="primary" disabled={enter.isPending} onClick={()=>enter.mutate({id:applied.proposal_id,revision:currentNumber})}>
        {replaced?`查看当前正式修订 v${currentNumber}`:"进入正式方案评审"}</Button>
    </section> : d.conflicts.length>0 && <section className="warn rounded-lg p-3">
      <strong>这份草案需要重新核对</strong><ul className="list-inside list-disc">{d.conflicts.map(c=><li key={c}>{c}</li>)}</ul>
    </section>}
    <div className="grid items-start gap-4 xl:grid-cols-[minmax(0,1.8fr)_minmax(260px,1fr)]">
      <section className="card min-w-0 space-y-3 p-4" aria-label="方案改动对比">
        <h2><FileDiff size={18}/>方案改动对比</h2>
        <p className="text-sm text-secondary">{d.current_diff==null?"当前问题尚无正式方案。":
          `当前正式方案 · ${d.current_revision?"修订 v"+d.current_revision:"早期版本"} · ${d.current_proposal_id}`}</p>
        <div className="flex flex-wrap gap-1">{(Object.keys(labels) as Mode[]).map(m=>
          <Button key={m} aria-pressed={mode===m} className={mode===m?"bg-subtle font-semibold":""}
            disabled={m==="current" && d.current_diff==null} onClick={()=>setMode(m)}>{labels[m]}</Button>)}</div>
        {text ? <Patch key={mode} text={text} repo={source.repo}/> : <Empty>{text===""?"两份方案的文件内容一致。":"当前基线无法生成此项对比，可分别核对原始 Diff。"}</Empty>}
        <p className="text-xs text-secondary">目标仓 {source.repo} · 起草基线 <code>{source.base.slice(0,12)}</code>
          {source.base!==d.current_base && <> · 当前基线 <code>{d.current_base.slice(0,12)}</code></>}</p>
        <p className="text-xs text-secondary">修改文件　{d.changed_paths.join("、")||"无历史记录"}</p>
      </section>
      <section className="card min-w-0 space-y-3 p-4" aria-label="草案依据">
        <h2>草案依据</h2><p>{source.text}</p>
        <div><strong>起草时的人工约束</strong>
          {source.constraints.length ? <ul className="list-inside list-disc">{source.constraints.map((v,i)=><li key={i}>{v}</li>)}</ul>
            : <p className="text-secondary">本轮没有已记录的人工约束。</p>}</div>
        <div><strong>本轮材料</strong>{source.references.length ? source.references.map(ref=>
          <div className="mt-2" key={ref.ref}>{source.citations.includes(ref.ref) && <small className="text-brand">答复已引用</small>}
            <Source source={ref} skill={owner} embed={params.get("embed")==="1"}/></div>)
          : <p className="text-secondary">本轮没有附加引用。</p>}</div>
        <p className="text-xs text-secondary">起草时的正式方案　{d.expected?.proposal_id ?
          (d.expected.revision?`v${d.expected.revision}`:"早期版本")+" · "+d.expected.proposal_sha256?.slice(0,12) :
          d.expected?"首份方案":"无历史记录"}</p>
      </section>
    </div>
    {!applied && <section className="card flex flex-wrap items-center justify-between gap-3 p-4">
      <p>{d.expected?.proposal_id ? "带入后将整体替换这一版的改动，保留旧版本并重跑单项预检。" : "带入后会创建正式方案并运行单项预检。"}</p>
      <div className="flex flex-wrap gap-2">{d.current_proposal_id && <Button disabled={enter.isPending}
        onClick={()=>d.current_proposal_id && enter.mutate({id:d.current_proposal_id,revision:d.current_revision})}>评审现有方案</Button>}
        {writable && <Button className="primary" disabled={!d.can_apply || !d.expected || apply.isPending || !!apply.error}
          onClick={()=>d.expected && apply.mutate(d.expected)}>{apply.isPending?"正在运行预检…":"带入正式评审并预检"}</Button>}</div>
    </section>}
    {apply.error && <Conflict error={apply.error} refresh={async()=>{await query.refetch();apply.reset();}}/>}
    {enter.error && <Failure error={enter.error}/>}
  </div>;
}

export function RevisionHistory({proposal, owner}: {proposal: string; owner: string}) {
  const {caller,api} = useWorkspace();
  const {update} = useFilters();
  const [open,setOpen] = useState(false);
  const data = useQuery({queryKey:["revisions",caller,owner,proposal],queryFn:()=>api.revisions(owner,proposal),enabled:open});
  return <section className="card p-4" aria-label="正式修订历史">
    <button className="w-full text-left font-semibold" aria-expanded={open} onClick={()=>setOpen(!open)}>正式修订历史</button>
    {open && (data.error ? <Failure error={data.error} retry={data.refetch}/> : !data.data ? <Loading/> :
      data.data.length===0 ? <Empty>无历史记录。当前方案与预检回执可在评审页核对。</Empty> :
        <div className="mt-3 space-y-3">{data.data.map(r=><div key={r.revision} className="space-y-1 border-t pt-2">
          <div className="flex flex-wrap items-center justify-between gap-2"><strong>修订 v{r.revision}</strong>
            {r.turn_id && <Button onClick={()=>update({tab:"draft-review",owner_skill:owner,turn_id:r.turn_id})}>查看所选草案与来源轮次</Button>}</div>
          <p className="text-xs text-secondary">{r.actor||"早期现存版本"} · {r.repo} @ {r.base.slice(0,12)}</p>
          <p className="text-xs">首次预检　<code>{r.s8a_receipt_id||"无历史记录"}</code></p>
          <details><summary className="cursor-pointer text-sm">查看该版 Diff · {r.diff_sha256.slice(0,12)}</summary><Patch text={r.diff} repo={r.repo}/></details>
        </div>)}</div>)}
  </section>;
}

export function DraftChooser({proposal, owner, week}: {proposal: string; owner: string; week: string}) {
  const {api, caller} = useWorkspace();
  const {params, update} = useFilters();
  const [open,setOpen] = useState(params.get("section")==="drafts");
  const query = useQuery({
    queryKey:["proposal-drafts",caller,owner,proposal],
    queryFn:()=>api.proposalDrafts(owner,proposal),
    staleTime:0,
    enabled:open,
  });
  const drafts = query.data;
  return <section className="card space-y-3 p-4" aria-label="可选研判草案">
    <button className="w-full text-left font-semibold" aria-expanded={open} onClick={()=>setOpen(!open)}>可选研判草案</button>
    {open && (query.error ? <Failure error={query.error} retry={query.refetch}/> : !drafts ? <Loading/> :
      drafts.length===0 ? <div className="space-y-2 text-sm text-secondary"><p>这项讨论还没有已完成的草案。</p>
        <Button onClick={()=>update({tab:"discussion",owner_skill:owner,proposal_id:proposal,pattern_id:null,turn_id:null,week_key:week})}>前往研判</Button></div> :
        drafts.map(t=><div key={t.turn_id} className="flex flex-wrap items-center justify-between gap-3 border-t pt-2">
          <div className="min-w-0"><p>{t.text}</p><p className="text-xs text-secondary">{new Date(t.created_at).toLocaleString()} · {t.references.length} 项材料 · {t.constraints.length} 条人工约束</p></div>
          <Button onClick={()=>update({tab:"draft-review",owner_skill:owner,turn_id:t.turn_id})}>对比这份草案</Button>
        </div>))}
  </section>;
}
