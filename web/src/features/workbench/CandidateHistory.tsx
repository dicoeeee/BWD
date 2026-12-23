import { useQuery } from "@tanstack/react-query";
import { useState } from "react";
import { Link } from "react-router";
import { Failure, Loading } from "@/components/ui/controls";
import { useFilters, useWorkspace } from "@/lib/scope";

export function CandidateHistory({ owner, proposals }: { owner: string; proposals: string[] }) {
  const { api, caller } = useWorkspace();
  const { params } = useFilters();
  const [open, setOpen] = useState(params.get("section") === "candidate");
  const candidates = useQuery({ queryKey: ["ev", caller, "proofs", owner, "history"], queryFn: () => api.receipts(owner,true), enabled: open });
  const batches = useQuery({ queryKey: ["ev", caller, "batches"], queryFn: api.batches, enabled: open });
  const releases = useQuery({ queryKey: ["ev", caller, "releases"], queryFn: api.releases, enabled: open });
  const error = candidates.error || batches.error || releases.error;
  const receipts = candidates.data?.filter(r => r.skill_id === owner && r.proposal_ids.some(id => proposals.includes(id)));
  function url(fields: Record<string,string>) {
    const query = new URLSearchParams({ skill_id: owner, ...fields });
    if (params.get("embed") === "1") query.set("embed", "1");
    return "/evaluation?" + query;
  }
  return <details className="card p-4 text-sm" open={open} onToggle={e => setOpen(e.currentTarget.open)}>
    <summary className="cursor-pointer font-medium">候选、对比评测与发布记录</summary>
    {open && (error ? <Failure error={error} retry={() => {
      void candidates.refetch(); void batches.refetch(); void releases.refetch();
    }}/> : !receipts || !batches.data || !releases.data ? <Loading/> :
      !receipts.length ? <p className="mt-3 text-secondary">当前改动暂无可见的合并验证回执。</p> :
      receipts.map(r => <div key={r.receipt_id} className="mt-3 space-y-2 border-t pt-2">
        <p>候选 <code>{r.candidate_tag}</code> · {r.proposal_ids.length} 项改动 {r.returned_for_rework && <span className="badge warn">已退回修改</span>}</p>
        <div className="flex flex-wrap gap-2">
          {!r.returned_for_rework && <Link className="btn" to={url({tab:"gate",action:"new",s8b_receipt_id:r.receipt_id})}>查看候选评测计划</Link>}
          {batches.data?.filter(b => b.skill_id === owner && b.s8b_receipt_id === r.receipt_id).map(b =>
            <Link className="btn" key={b.batch_run_id} to={url({tab:"gate",batch_run_id:b.batch_run_id})}>
              评测 {b.batch_run_id} · {b.gate_status}</Link>)}
          {releases.data?.filter(v => v.skill_id === owner && v.target_skill_version === r.candidate_tag &&
            v.proposal_ids.some(id=>r.proposal_ids.includes(id))).map(v =>
            <Link className="btn" key={v.release_id} to={url({tab:"releases",release_id:v.release_id})}>发布 {v.release_id} · {v.status}</Link>)}
        </div></div>))}
  </details>;
}
