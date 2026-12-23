import { useEffect, useRef } from "react";
import { useQuery } from "@tanstack/react-query";
import { GitPullRequest, Layers3, X } from "lucide-react";
import { useFilters, useWorkspace } from "@/lib/scope";
import { Button, Failure, Loading, Status } from "@/components/ui/controls";
import type { Schema } from "@/api/client";
import { Evidence } from "./Evidence";

function Rounds({ data }: { data: Schema["TaskDetail"] }) {
  const {params}=useFilters();
  const focus=Number(params.get("focus_round"));
  const selected=useRef<HTMLDivElement>(null);
  useEffect(()=>{selected.current?.scrollIntoView({block:"nearest"});},[focus,data.task.healing_task_id]);
  return <section className="space-y-3">
    <h2><Layers3 />执行轮次 <span className="text-muted">{data.rounds.length}</span></h2>
    {data.rounds.map(r => {
      const attempts = data.attempts.filter(a => a.invocation_id === r.invocation_id);
      const classes = data.classifications.filter(c => c.round_no === r.round_no);
      return <div key={r.invocation_id} ref={r.round_no===focus?selected:undefined}
        className={"card space-y-2 p-3 text-xs"+(r.round_no===focus?" ring-1 ring-brand":"")} data-testid={"round-" + r.round_no}>
        <div className="flex flex-wrap items-center gap-2">
          <strong className="text-[13px]">第 {r.round_no} 轮</strong>
          <code className="text-secondary">{r.invocation_id}</code>
          <span className="ml-auto">{r.scheduler_exit_reason} · {r.duration_sec ?? "—"} s</span>
          <Status value={r.outer_verify_status ?? "no_receipt"} />
        </div>
        <p>报告结论　{r.agent_report_outcome ?? "—"}　 外验　<code>{r.outer_verify_run_id ?? "—"}</code></p>
        <div className="flex flex-wrap gap-x-4 gap-y-1 text-secondary">
          {!attempts.length && <p>无尝试记录</p>}
          {attempts.map(a => <p key={a.attempt_idx}>尝试 {a.attempt_idx}　{a.local_verify_result ?? "—"} · {a.decision_control ?? "—"}</p>)}
          {!classes.length && <p>无分类记录</p>}
          {classes.map(c => <p key={c.id}>分类 {c.failure_object_idx}　{c.primary_category} · {c.selected_disposition} · {c.final_path}</p>)}
        </div>
        <details>
          <summary className="cursor-pointer text-muted">轮次、尝试与分类原始记录</summary>
          <pre className="mt-2 bg-subtle p-2">{JSON.stringify({ round: r, attempts, classifications: classes }, null, 2)}</pre>
        </details>
        {!r.report_missing && !!r.artifacts_uris.report ?
          <Evidence id={data.task.healing_task_id} round={r.round_no} /> : <span className="text-muted">本轮无报告</span>}
      </div>;
    })}
  </section>;
}

function Detail({ data }: { data: Schema["TaskDetail"] }) {
  const { task, mr_backfill: mr, attribution_card: card } = data;
  return <div className="space-y-5 p-5 text-secondary wrap-anywhere [&_h2]:text-primary">
    <div className="space-y-2">
      <div className="flex flex-wrap items-center gap-2">
        <Status value={task.outer_final_status} />
        <span>{task.entry_scenario} · {task.product_id} / {task.project_id}</span>
        <code className="ml-auto">{task.release_id ?? "发布前"}</code>
      </div>
      <p><code>{task.skill_id} · {task.skill_version}</code>　{task.skill_resolution_source}</p>
      <div className="flex flex-wrap gap-1.5">{task.signal_tags.map(t =>
        <span key={t} className="badge info">{t}</span>)}</div>
      <details className="text-xs">
        <summary className="cursor-pointer">任务详情与归因{card ? " · " + card.primary_category : ""}</summary>
        <pre className="mt-2 bg-subtle p-2">{JSON.stringify({ task, attribution: card }, null, 2)}</pre>
      </details>
    </div>
    <Rounds data={data} />
    <section className="space-y-3">
      <h2><GitPullRequest />MR 回补 {mr && <><code className="text-xs">{mr.mr_ref}</code><Status value={mr.mr_state} /></>}</h2>
      {mr ? <>
        {mr.human_net_diff_uri ? <Evidence id={task.healing_task_id} /> : <p>暂无人工 Diff</p>}
        <details className="text-xs"><summary className="cursor-pointer">提交与文件记录</summary>
          <pre>{JSON.stringify(mr, null, 2)}</pre></details>
      </> : <p>{task.entry_scenario === "version_pipeline" ? "版本流水线不适用 MR 回补" : "暂无 MR 回补"}</p>}
    </section>
  </div>;
}

export function TaskDrawer({ id, close }: { id: string; close: () => void }) {
  const { api, caller, skill, visible } = useWorkspace();
  const ref = useRef<HTMLDialogElement>(null);
  const { data, error, refetch } = useQuery({
    queryKey: ["task", caller, skill, id], queryFn: () => api.task(id),
  });
  useEffect(() => {
    const dialog = ref.current!;
    dialog.showModal();
    const style = document.body.style;
    const before = style.overflow;
    style.overflow = "hidden";
    return () => { dialog.close(); style.overflow = before; };
  }, []);
  return <dialog ref={ref} aria-label="任务证据" onCancel={event => { event.preventDefault(); close(); }}
    onClick={e => { if (e.target === ref.current && e.clientX < e.currentTarget.getBoundingClientRect().left) close(); }}
    className="fixed inset-y-0 mr-0 ml-auto h-dvh max-h-dvh w-[660px] max-w-full border-l bg-surface text-primary backdrop:bg-black/25">
    <div className="sticky top-0 z-10 flex items-center justify-between border-b bg-surface px-5 py-3">
      <h2>任务证据 <code className="text-sm">{id}</code></h2>
      <Button className="icon" title="关闭抽屉" onClick={close}><X /></Button>
    </div>
    {error ? <Failure error={error} retry={refetch} /> : !data ? <Loading /> :
      (skill !== "all" && skill !== data.task.skill_id) || !visible.some(s => s.skill_id === data.task.skill_id) ?
        <p className="p-5">任务不属于当前 Skill 范围</p> : <Detail data={data} />}
  </dialog>;
}
