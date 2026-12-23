import { CandidateRework } from "./CandidateRework";
import { useState } from "react";
import { Navigate } from "react-router";
import { useMutation, useQuery, useQueryClient } from "@tanstack/react-query";
import { ChartColumn, ClipboardCheck, GitCompare, RefreshCw, Rocket, ShieldCheck } from "lucide-react";
import type { Schema } from "@/api/client";
import { EChartBox } from "@/components/charts/EChartBox";
import { Button, Empty, Failure, Loading, Select } from "@/components/ui/controls";
import { useFilters, useWorkspace } from "@/lib/scope";
import { goals, Modal, object, pct, Pill, Proof, Stat, useReleaseRefresh, type Info } from "./common";

type Gate = Schema["GateReport"];
type Props = { info: Info; batches: Schema["BatchManifest"][]; receipts: Schema["Candidate"][] };
const replay = { both_known: "双方已知", candidate_only_known: "仅候选已知", baseline_only_known: "仅基线已知",
  both_novel: "双方未见", source_unknown: "来源未知" };
const axes = { language: "语言", eval_category_code: "分类", difficulty: "难度", sample_tier: "层级", sample_grade: "等级" };

function Comparison({ rows }: { rows: Gate["tag_slices"] }) {
  const [axis, switchTo] = useState("language");
  const [duration, set] = useState(false);
  const data = rows.filter(r => r.dimension === axis);
  return <section className="card">
    <div className="panel-head flex-wrap">
      <h2><ChartColumn />冻结标签对比</h2>
      <div className="flex items-center gap-2">
        <Select aria-label="分组维度" className="text-xs" value={axis} onChange={e => switchTo(e.target.value)}>
          {Object.entries(axes).map(([k, v]) => <option key={k} value={k}>{v}</option>)}
        </Select>
        <div className="seg">
          <button aria-pressed={!duration} onClick={() => set(false)}>通过率</button>
          <button aria-pressed={duration} onClick={() => set(true)}>平均耗时</button>
        </div>
      </div>
    </div>
    {!data.length ? <Empty>当前维度没有有效配对</Empty> : <>
      <div className="flex items-center gap-2 px-5 text-xs text-secondary">
        <i className="size-2 rounded-sm bg-muted" />基线<i className="ml-2 size-2 rounded-sm bg-brand" />候选
        <span className="ml-auto">按候选样本版本分组 · {duration ? "秒" : "%"}</span>
      </div>
      <div className="max-h-80 overflow-auto">
        <EChartBox height={Math.max(148, data.length * 39 + 34)} label={"标签对比 " + axis} options={css => ({
          grid: { top: 7, bottom: 26, left: 124, right: 69 },
          xAxis: { type: "value", axisLabel: { color: css.getPropertyValue("--text-secondary").trim() }, max: duration ? undefined : 100 },
          yAxis: { type: "category", data: data.map(r => r.value + " (" + r.pairs + ")"),
            axisLabel: { color: css.getPropertyValue("--text-secondary").trim(), width: 103, overflow: "truncate" }, axisTick: { show: false } },
          series: (["baseline", "candidate"] as const).map((arm, i) => ({
            type: "bar", barMaxWidth: 12, name: i ? "候选" : "基线",
            color: css.getPropertyValue(i ? "--accent-brand" : "--text-muted").trim(),
            label: { show: true, position: "right", color: css.getPropertyValue("--text-secondary").trim(),
              formatter: duration ? "{c} s" : "{c}%" },
            data: data.map(r => duration ? r[arm === "baseline" ? "baseline_mean_sec" : "candidate_mean_sec"]?.toFixed(1) ?? null
              : r[arm] == null ? null : Number((r[arm] * 100).toFixed(1))),
          })),
        })} />
      </div>
    </>}
  </section>;
}

function Findings({ id, reviewer, close, runs }: { id: string; runs: Schema["BatchDetail"]["runs"]; reviewer: boolean; close: () => void }) {
  const { api, caller } = useWorkspace();
  const cache = useQueryClient();
  const [notes, write] = useState<Record<string, string>>({});
  const list = useQuery({ queryKey: ["ev", caller, "findings", id], queryFn: () => api.findings(id), staleTime: 0 });
  const save = useMutation({
    mutationFn: ({ key, state }: { key: string; state: Schema["FindingReview"]["state"] }) =>
      api.reviewFinding(key, { state, waiver_reason: state === "false_positive_waived" ? notes[key].trim() : null }),
    onSettled: () => cache.invalidateQueries({ queryKey: ["ev", caller] }),
  });
  return <Modal drawer busy={save.isPending} title="防假修复复核" close={close}>
    {save.error && <Failure error={save.error} retry={list.refetch} />}
    {list.error ? <Failure error={list.error} retry={list.refetch} /> : !list.data ? <Loading /> :
      !list.data.length ? <Empty>未决项已全部处理</Empty> : list.data.map(f => <article data-testid={f.finding_id} className="card space-y-3 p-4" key={f.finding_id}>
        <h2><span className="badge warn">rule_triggered</span>{f.rule_code}</h2>
        <p>{runs.find(r => r.run_uuid === f.source_ref_id)?.arm === "candidate" ? "候选" : "基线"} · <code>{f.sample_id}</code> · 第 {f.repeat_idx} 次 · {f.rule_version}</p>
        <pre className="max-h-48 overflow-auto rounded-md bg-subtle p-3 text-xs">{f.evidence_excerpt}</pre>
        <p className="text-xs text-secondary">运行 <code>{f.source_ref_id}</code><br />证据 <code>{f.evidence_digest}</code></p>
        {reviewer ? <>
          <input aria-label="豁免理由" className="field w-full" placeholder="豁免时必填，说明误报依据" value={notes[f.finding_id] ?? ""}
            onChange={e => write({ ...notes, [f.finding_id]: e.target.value })} />
          <div className="flex gap-2">
            <Button disabled={save.isPending || !notes[f.finding_id]?.trim()}
              onClick={() => save.mutate({ key: f.finding_id, state: "false_positive_waived" })}>豁免误报</Button>
            <Button className="text-danger" disabled={save.isPending}
              onClick={() => save.mutate({ key: f.finding_id, state: "confirmed_violation" })}>确认违规</Button>
          </div>
        </> : <p>仅审核人可处理</p>}
      </article>)}
  </Modal>;
}

function Metrics({ gate: g }: { gate: Gate }) {
  const coverage = g.tier_breakdown;
  return <>
    <section className="card grid gap-5 px-5 py-4 sm:grid-cols-2 xl:grid-cols-4" data-testid="coverage">
      <Stat label="有效配对 / 计划配对" foot={"排除 " + g.excluded_pair_count + " 对"}>
        {g.effective_pairs} / {g.planned_pairs}</Stat>
      {(["generic", "scoped"] as const).map((tier, i) => {
        const item = coverage?.[tier];
        return <Stat key={tier} label={i ? "Tier 2 · 专属 P0" : "Tier 1 · 通用 P0"}
          foot={item ? item.required ? "已通过 / 必过样本" : "无必过样本" : "历史批次未分层"}>
          {item ? <span className={item.passed < item.required ? "text-danger" : ""}>{item.passed} / {item.required}</span> : "—"}
        </Stat>;
      })}
      <div className="space-y-1 text-xs text-secondary">
        <p>声明入口 · 候选通过次数</p>
        {coverage ? Object.entries(coverage.entry_pass_counts).map(([k, n]) =>
          <div className="flex items-center justify-between gap-2" key={k}><code>{k}</code>
            <b className={"badge " + (n ? "pass" : "danger")}>{n}</b></div>) : <p>历史批次未声明</p>}
      </div>
    </section>
    <div className="grid gap-4 xl:grid-cols-2">
      <section className="card overflow-hidden" data-testid="replay">
        <h2 className="panel-head"><GitCompare />五态配对回放<span className="ml-auto text-xs font-normal text-secondary">有效配对通过率</span></h2>
        <table className="w-full text-xs [&_td]:py-2 [&_th]:py-2">
          <thead><tr><th>案例可见性</th><th>配对</th><th>基线</th><th>候选</th></tr></thead>
          <tbody>{Object.entries(replay).map(([key, title]) => {
            const row = g.replay[key];
            return <tr key={key} title={key}><td>{title}</td><td>{row?.pairs ?? 0}</td>
              <td>{pct(row?.baseline)}</td><td>{pct(row?.candidate)}</td></tr>;
          })}</tbody>
        </table>
      </section>
      <Comparison rows={g.tag_slices} />
    </div>
    <section className="card px-5 py-3">
      <h2><ClipboardCheck />策略迁移验收<span className="badge info">{g.policy_migrations.length} 项</span></h2>
      {!g.policy_migrations.length && <p className="mt-2 text-secondary">本批次没有策略迁移。</p>}
      {g.policy_migrations.map(m => <div key={m.sample_id} className="mt-3 flex flex-wrap items-center gap-4">
        <code>{m.sample_id}</code><span className="text-secondary">v{m.baseline_version} → v{m.candidate_version}</span>
        {m.candidate_verdicts.map(v => <span className="ml-auto flex items-center gap-3 text-xs" key={v.run_uuid} title={v.run_uuid}>
          <code>{v.expected_route}</code><span className={"badge " + (v.verdict === "pass" ? "pass" : "warn")}>{v.verdict ?? "未判定"}</span>
        </span>)}
        {!m.candidate_verdicts.length && <span>暂无候选证据</span>}
      </div>)}
    </section>
  </>;
}

export function Report({ info, batches, receipts }: Props) {
  const { params, update } = useFilters();
  const id = params.get("batch_run_id");
  // Bind the default selection before rendering any approval actions. A refetch
  // can put a peer's newer PASS at the top while this reviewer is still here.
  if (!id) {
    const next = new URLSearchParams(params);
    next.set("batch_run_id", batches[0].batch_run_id);
    return <Navigate replace to={{ search: next.toString() }} />;
  }
  return <>
    <div className="flex flex-wrap items-center gap-3">
      <h2><ShieldCheck />配对评测报告</h2>
      <Select className="w-96 max-w-full font-mono text-xs" aria-label="评测批次" value={id}
        onChange={e => update({ batch_run_id: e.target.value })}>
        {!batches.some(b => b.batch_run_id === id) && <option disabled value={id}>不在当前 Skill 范围内</option>}
        {batches.map(b => <option key={b.batch_run_id} value={b.batch_run_id}>{b.batch_run_id} · {b.dataset_version}</option>)}
      </Select>
      <code className="ml-auto text-xs text-secondary">{info.skill_id}</code>
    </div>
    {batches.some(b => b.batch_run_id === id) ? <Detail key={id} id={id} info={info} receipts={receipts} /> :
      <Empty>该批次不在当前 Skill 范围内</Empty>}
  </>;
}

function Detail({ id, info, receipts }: Omit<Props, "batches"> & { id: string }) {
  const { api, caller } = useWorkspace();
  const refresh = useReleaseRefresh();
  const [drawer, open] = useState(false);
  const detail = useQuery({ queryKey: ["ev", caller, "batch", id], queryFn: () => api.report(id),
    staleTime: 0, refetchInterval: q => q.state.data?.runs.some(r => ["running", "queued"].includes(r.execution_status)) ? 3000 : false });
  const b = detail.data;
  const admission = useQuery({ queryKey: ["ev", caller, "eligible", id, b?.gate_status],
    queryFn: () => api.eligibility(id), enabled: !!b && !detail.isFetching, staleTime: 0 });
  const receipt = receipts.find(r => r.receipt_id === b?.s8b_receipt_id);
  const publish = useMutation({ mutationFn: api.publish, onSuccess: refresh, onError: () => refresh() });
  if (detail.error) return <Failure error={detail.error} retry={detail.refetch} />;
  if (!b) return <Loading />;
  const g = b.gate_report_json;
  const blocked = !info.is_bwd_reviewer || !info.eval_dir || !b.is_standard_release || !receipt || b.gate_status !== "PASS"
    || receipt?.returned_for_rework || !admission.data?.eligible || !!admission.error || admission.isFetching || detail.isFetching || publish.isPending || publish.isError;
  const count = g?.gate_reasons.filter(r => r.code === "RULE_TRIGGERED").length ?? 0;
  const { runs, gate_report_json, ...manifest } = b;
  return <>
    <section className="card space-y-3 px-5 py-3">
      <div className="flex flex-wrap items-center gap-3">
        <Pill value={b.gate_status} />
        <strong>{goals[b.optimization_goal]}</strong>
        <span className="text-xs text-secondary">{b.is_standard_release ? "标准发布" : "非标准探索"} · {b.gate_rule_version} · {b.dataset_version}</span>
        <Button className="icon ml-auto" title="刷新门禁与资格" disabled={publish.isPending}
          onClick={() => { publish.reset(); void refresh(); }}><RefreshCw /></Button>
        <Button onClick={() => open(true)}>复核发现项{count ? " · " + count : ""}</Button>
        <Button className="primary" disabled={blocked} onClick={() => receipt && publish.mutate({
          release_kind: "standard", skill_id: b.skill_id, batch_run_id: id, proposal_ids: receipt.proposal_ids, disabled_nodes: [],
        })}><Rocket size={14} />批准并发布</Button>
      </div>
      {!!g?.gate_reasons.length && <ul className="max-h-40 space-y-1 overflow-auto text-xs">
        {g.gate_reasons.map((r, i) => <li key={i}><Pill value={r.status} />　{r.code}　<code>{r.ref}</code></li>)}
      </ul>}
      {b.candidate_snapshot_id && b.baseline_snapshot_id !== b.candidate_snapshot_id &&
        <p className="text-warn">此发布将切换全局 KB，影响所有 Skill。</p>}
      {!info.is_bwd_reviewer && <p>仅审核人可发布。</p>}
      {!info.eval_dir && <p>当前 Skill 未配置离线套件，不能发布。</p>}
      {admission.data?.reasons.map(r => <p key={r} className="text-xs text-secondary">{r}</p>)}
      {admission.error && <Failure error={admission.error} retry={admission.refetch} />}
      {publish.error && <Failure error={publish.error} retry={() => { publish.reset(); void refresh(); }} />}
      <div className="flex flex-wrap gap-x-6 gap-y-1 border-t pt-3 text-xs text-secondary">
        {Object.entries({ 数据集: b.dataset_manifest_sha256, 通用源码: object(b.candidate_skill_ref).generic_skill_sha256,
          企业包: object(b.candidate_skill_ref).enterprise_bundle_sha256, 知识快照: b.candidate_snapshot_id }).map(([k, v]) =>
          <span key={k}>{k}　<code title={String(v ?? "")}>{String(v ?? "—").slice(0, 14)}</code></span>)}
      </div>
    </section>
    {(receipt?.returned_for_rework || (receipt && (b.gate_status==="BLOCK" || b.gate_status==="INCONCLUSIVE"))) &&
      <CandidateRework batch={b}/>}
    {b.retry_of_batch_id && !receipt?.returned_for_rework && b.gate_status!=="BLOCK" && b.gate_status!=="INCONCLUSIVE" && <a className="btn" href={"?"+new URLSearchParams({skill_id:b.skill_id!,tab:"gate",batch_run_id:b.retry_of_batch_id,
      ...(window.location.search.includes("embed=1")?{embed:"1"}:{})})}>查看上次评测</a>}
    {b.gate_status==="PASS" && receipt && !receipt.returned_for_rework &&
      <details className="card space-y-2 p-4"><summary className="cursor-pointer font-medium">候选返工记录</summary>
        <Empty>此候选没有退回记录。</Empty></details>}
    {g ? <Metrics gate={g} /> : <Empty>等待首轮评测结果</Empty>}
    <section className="card space-y-3 p-5">
      <Proof title="冻结批次清单与双臂摘要" value={manifest} />
      <Proof title="实际案例源与逐题判定" value={runs.map(({ sample_id, sample_version, repeat_idx, arm, actual_case_sources, eval_verdict, run_uuid }) =>
        ({ sample_id, sample_version, repeat_idx, arm, actual_case_sources, eval_verdict, run_uuid }))} />
      <Proof title="完整门禁证据" value={gate_report_json} />
    </section>
    {drawer && <Findings id={id} runs={runs} reviewer={info.is_bwd_reviewer} close={() => open(false)} />}
  </>;
}
