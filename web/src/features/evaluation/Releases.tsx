import { useState } from "react";
import { useMutation, useQuery } from "@tanstack/react-query";
import { Activity, AlertTriangle, Database, History, RefreshCw, Undo2 } from "lucide-react";
import type { Schema } from "@/api/client";
import { EChartBox } from "@/components/charts/EChartBox";
import { Button, Empty, Failure, Loading, Select } from "@/components/ui/controls";
import { useFilters, useWorkspace } from "@/lib/scope";
import { date, pct, Pill, Proof, Stat, useReleaseRefresh, type Release } from "./common";
import { Decision, KbRelease } from "./Decisions";

const kinds = { standard: "标准发布", kb_cold_start: "Wiki 冷启动", kb_emergency_disable: "紧急停用", rollback: "回滚" };

function Observation({ id }: { id: string }) {
  const { api, caller } = useWorkspace();
  const { data: d, error, refetch } = useQuery({
    queryKey: ["ev", caller, "observation", id], queryFn: () => api.observe(id), staleTime: 0,
  });
  if (error) return <Failure error={error} retry={refetch} />;
  if (!d) return <Loading />;
  return <div className="space-y-4 border-t p-4">
    <h2><Activity />两周线上观察 <code className="text-xs">{id}</code>
      {d.low_sample_warning && <span className="badge warn">低样本 · 少于 {d.min_lineages} 个家族</span>}</h2>
    <p className="text-xs text-secondary">UTC　{date(d.activated_at)} 至 {date(d.observation_end)} · 从生效起，最迟截止于同 Skill 下一次生效或第 14 天</p>
    <div className="grid grid-cols-2 gap-3 sm:grid-cols-4">
      <Stat label="净暴露天数">{Number(d.net_exposure_days.toFixed(2))}</Stat>
      <Stat label="有效家族" foot={"成功 " + d.successful_lineages}>{d.effective_lineages}</Stat>
      <Stat label="未查知识库占比" foot={d.unqueried_count + " / " + d.task_count}>{pct(d.unqueried_ratio)}</Stat>
      <Stat label="窗口外版本错配" foot={"±30 分钟排除 " + d.excluded_mismatches}>
        <span className={d.mismatch_alert ? "text-danger" : ""}>{d.mismatch_count}{d.mismatch_alert && " · 告警"}</span>
      </Stat>
    </div>
    <div className="flex items-center gap-2 text-xs text-secondary">
      <i className="size-2 rounded-full bg-brand" />任务数<i className="ml-2 size-2 rounded-full bg-pass" />外验成功
      <span className="ml-auto">每 24 小时 · 全局 KB 切换 {d.kb_confounding_events.length} 次</span>
    </div>
    {!!d.daily.length && <EChartBox label={"线上趋势 " + id} height={163} options={css => ({
      grid: { top: 12, bottom: 30, left: 36, right: 20 },
      xAxis: { type: "category", axisLabel: { color: css.getPropertyValue("--text-secondary").trim() }, data: d.daily.map(day => day.started_at.slice(5, 10)) },
      yAxis: { type: "value", axisLabel: { color: css.getPropertyValue("--text-secondary").trim() }, minInterval: 1 },
      series: (["tasks", "successful_tasks"] as const).map((key, i) => ({
        type: "line", name: i ? "外验成功" : "任务数", symbolSize: 6,
        color: css.getPropertyValue(i ? "--status-pass" : "--accent-brand").trim(),
        data: d.daily.map(day => day[key]),
      })),
    })} />}
    {d.kb_confounding_events.map((e, i) => <p className="text-xs text-warn" key={i}>
      {date(e.activated_at)} UTC · 全局 KB 切换可能影响结果　<code>{e.release_id ?? "受限发布"} → {e.snapshot_id}</code>
    </p>)}
  </div>;
}

function Detail({ r, current, reviewer, latest }: {
  r: Release; current: string | null; reviewer: boolean; latest: boolean;
}) {
  const { api } = useWorkspace();
  const refresh = useReleaseRefresh();
  const [confirmed, check] = useState<string | null>(null);
  if (confirmed !== null && confirmed !== current) check(null);
  const compatible = !!current && confirmed === current;
  const advanced = !!r.skill_id && current !== r.target_snapshot_id;
  const change = useMutation({
    mutationFn: (request: Schema["Rollback"] | null) => request ? api.rollback(r.release_id, request) : api.resume(r.release_id),
    onSuccess: refresh,
    onError: () => { check(null); return refresh(); },
  });
  const canRollback = latest && r.release_kind !== "rollback" && r.status === "completed" &&
    !!r.expected_old_snapshot_id && (!r.skill_id || !!r.expected_old_skill_version);
  return <section className="card wrap-anywhere">
    <div className="space-y-2 p-4">
      <div className="flex flex-wrap items-center gap-2">
        <h2>{kinds[r.release_kind]}</h2><Pill value={r.status} />
        <code className="text-xs" data-testid="selected-release">{r.release_id}</code>
        {canRollback && <Button className="ml-auto" disabled={!reviewer || change.isPending || advanced && !compatible}
          onClick={() => change.mutate(advanced ? {
            kb_compatible: true, rollback_kb: false, expected_snapshot_id: confirmed,
          } : {})}><Undo2 size={14} />一键回滚</Button>}
        {["pending", "kb_switched"].includes(r.status) && <Button disabled={!reviewer || change.isPending}
          onClick={() => change.mutate(null)}>恢复中断操作</Button>}
      </div>
      <p className="text-xs text-secondary">{r.skill_id ? <code>{r.skill_id}</code> : <span className="badge info">全局 KB</span>}　{r.release_kind} · {date(r.created_at)} UTC · {r.created_by}</p>
      {r.batch_run_id && <p className="text-xs">评测批次　<code>{r.batch_run_id}</code></p>}
      {r.skill_id && <p className="text-xs">平台 A　<code>{r.expected_old_skill_version ?? "—"} → {r.target_skill_version}</code></p>}
      <p className="text-xs">全局 KB　<code>{r.expected_old_snapshot_id === r.target_snapshot_id ? "保持 " : (r.expected_old_snapshot_id ?? "—") + " → "}{r.target_snapshot_id}</code>
        {r.precondition_receipt_json?.kb_preserved === true && <span className="badge info">仅回滚 Skill · kb_preserved</span>}</p>
      {r.rolled_back_to_release_id && <p>回滚至 <code>{r.rolled_back_to_release_id}</code></p>}
      {r.manual_decision_action && <p>人工决策　<code>{r.manual_decision_action}</code> · {r.manual_decision_by} · {date(r.manual_decision_at!)} UTC</p>}
      {canRollback && advanced && <label className="flex gap-2 text-warn">
        <input type="checkbox" disabled={!reviewer || !current || change.isPending} checked={compatible}
          onChange={e => { change.reset(); check(e.target.checked ? current : null); }} />
        已确认兼容，仅回滚 Skill，保留当前全局 KB {current}
      </label>}
      {canRollback && !advanced && r.expected_old_snapshot_id !== r.target_snapshot_id &&
        <p className="text-warn">回滚将恢复原全局 KB，影响所有 Skill。</p>}
      {change.error && <Failure error={change.error} retry={() => { change.reset(); void refresh(); }} />}
    </div>
    {r.status === "completed" && r.activated_at && <Observation id={r.release_id} />}
    <div className="space-y-3 border-t p-4">
      <h2><History />两端回执与审计事件</h2>
      <Proof title="平台 A 生效回执" value={r.platform_a_receipt} />
      <Proof title="BWD 快照切换回执" value={r.kb_switch_receipt} />
      <Proof title="发布前置条件与冻结目标" value={r.precondition_receipt_json} />
      {r.audit_events.map(e => <Proof key={e.event_id} title={date(e.created_at) + " UTC　" + e.event_type} value={e.detail_json} />)}
    </div>
  </section>;
}

export function Releases({ reviewer }: { reviewer: boolean }) {
  const { api, caller, visible } = useWorkspace();
  const { params, update } = useFilters();
  const [decision, decide] = useState<Release | null>(null);
  const refresh = useReleaseRefresh();
  const fleet = useQuery({ queryKey: ["active", caller, "all"], queryFn: () => api.active("all"), staleTime: 0 });
  const list = useQuery({ queryKey: ["ev", caller, "releases"], queryFn: api.releases, staleTime: 0 });
  const error = list.error ?? fleet.error;
  if (error) return <Failure error={error} retry={() => refresh()} />;
  if (!list.data || !fleet.data) return <Loading />;
  const rows = list.data;
  const scope = params.get("timeline") ?? "";
  const filtered = rows.filter(r => !scope || scope === r.skill_id || (scope === "/kb" && !r.skill_id));
  const id = params.get("release_id");
  const selected = id ? filtered.find(r => r.release_id === id) : filtered[0];
  const pending = rows.find(r => r.status === "PENDING_MANUAL_CONFIRM");
  const snapshot = fleet.data.snapshot_id;
  const action = params.get("action");
  const latest = selected && rows.filter(r => r.status === "completed" && (selected.skill_id ?
    r.skill_id === selected.skill_id : r.precondition_receipt_json?.kb_changed === true))
    .sort((a, b) => Date.parse(b.activated_at!) - Date.parse(a.activated_at!))[0];
  function filter(key: string) { update({ timeline: key, release_id: null }); }
  return <>
    <div className="card flex flex-wrap gap-3 p-3">
      <button className="min-w-0 flex-1 truncate rounded-lg px-2 py-1 text-left text-xs hover:bg-subtle"
        title={snapshot ?? ""} onClick={() => filter("/kb")}>
        <span className="flex items-center gap-2 font-medium"><Database size={14} />全局 KB</span>
        <code className="text-secondary">{snapshot ?? "暂无快照"}</code>
      </button>
      {fleet.data.skills.map(s => <button key={s.skill_id} aria-pressed={scope === s.skill_id}
        className="min-w-0 flex-1 rounded-lg border px-3 py-1 text-left text-xs hover:bg-subtle aria-pressed:border-brand"
        title={[s.skill_id, s.live?.active_version, s.release_id].join(" · ")} onClick={() => filter(s.skill_id)}>
        <strong className="block truncate">{s.skill_id}</strong>
        <code className="block truncate text-secondary">{s.live ? s.live.active_version : "查询失败"}</code>
        <code className="block truncate text-muted">{s.release_id ?? "无匹配记录"}</code>
      </button>)}
    </div>
    {pending && <div role="alert" className="flex flex-wrap items-center gap-2 rounded-lg border border-warn/30 bg-warn-bg p-3 text-warn">
      <AlertTriangle size={16} /><strong>PENDING_MANUAL_CONFIRM</strong>
      <code>{pending.release_id}</code> · {pending.pending_operation} · 全局发布锁等待人工确认
      <Button className="ml-auto" onClick={() => decide(pending)} disabled={!reviewer}>人工确认</Button>
    </div>}
    <div className="grid items-start gap-4 xl:grid-cols-[300px_minmax(0,1fr)]">
      <div className="space-y-3">
        <div className="flex gap-2">
          <Select className="flex-1" aria-label="筛选发布 Skill" value={scope} onChange={e => filter(e.target.value)}>
            <option value="">所有发布</option><option value="/kb">全局 KB</option>
            {visible.map(s => <option key={s.skill_id}>{s.skill_id}</option>)}
          </Select>
          <Button className="icon" title="刷新发布记录" onClick={() => refresh()}><RefreshCw /></Button>
          <Button disabled={!reviewer} onClick={() => update({ action: "kb_emergency_disable" })}>发布 KB</Button>
        </div>
        <div className="card max-h-[560px] divide-y overflow-auto">
          {!filtered.length && <Empty>暂无发布记录</Empty>}
          {filtered.map(r => <button key={r.release_id} aria-pressed={r === selected}
            onClick={() => update({ release_id: r.release_id })}
            className="block w-full space-y-1 border-l-2 border-l-transparent p-3 text-left hover:bg-subtle aria-pressed:border-l-brand aria-pressed:bg-brand/5">
            <div className="flex flex-wrap items-center justify-between gap-1"><strong>{kinds[r.release_kind]}</strong><Pill value={r.status} /></div>
            <div className="truncate text-xs"><code title={r.release_id}>{r.release_id}</code></div>
            <div className="truncate text-xs text-secondary">{r.skill_id ?? <span className="badge info">全局 KB</span>} · {date(r.created_at).slice(5)}</div>
          </button>)}
        </div>
      </div>
      {selected ? <Detail key={selected.release_id} r={selected} reviewer={reviewer} current={snapshot} latest={latest === selected} /> :
        <Empty>未找到所选发布记录</Empty>}
    </div>
    {decision && reviewer && <Decision row={decision} close={() => decide(null)} />}
    {(action === "kb_cold_start" || action === "kb_emergency_disable") && (reviewer ?
      <KbRelease current={snapshot} close={() => update({ action: null, snapshot_id: null })} /> :
      <p role="alert">仅审核人可发布全局知识快照。</p>)}
  </>;
}
