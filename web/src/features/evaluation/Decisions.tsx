import { useState } from "react";
import { useMutation, useQuery } from "@tanstack/react-query";
import type { Schema } from "@/api/client";
import { Button, Failure, Loading, Select } from "@/components/ui/controls";
import { useFilters, useWorkspace } from "@/lib/scope";
import { Modal, object, tags, useReleaseRefresh, type Release } from "./common";

const matrix = {
  activate: { complete_release: "完成发布", rollback_compensate: "撤销发布" },
  rollback: { complete_release: "完成回滚", rollback_compensate: "撤销回滚" },
};

export function Decision({ row, close }: { row: Release; close: () => void }) {
  const { api, caller } = useWorkspace();
  const refresh = useReleaseRefresh();
  const [version, setVersion] = useState("");
  const [digest, setDigest] = useState("");
  const [idle, setIdle] = useState(false);
  const [review, setReview] = useState(false);
  const op = row.pending_operation;
  const state = useQuery({ queryKey: ["active", caller, row.skill_id], queryFn: () => api.active(row.skill_id!),
    enabled: !!row.skill_id, staleTime: 0 });
  const live = state.data?.skills.find(s => s.skill_id === row.skill_id)?.live;
  const human = !!row.skill_id && live === null;
  const proof = row.precondition_receipt_json;
  const action = useMutation({
    mutationFn: (body: Schema["ManualConfirmation"]) => api.confirm(row.release_id, body),
    onSuccess: async r => { await refresh(r); close(); },
  });
  if (!op) return null;
  return <Modal left title="待人工确认" busy={action.isPending} close={close}>
    <div className="space-y-1 text-xs text-secondary">
      <p><span className="badge warn">PENDING_MANUAL_CONFIRM</span>　{op} · <code>{row.skill_id ?? "全局 KB"}</code></p>
      <p>操作记录　<code>{row.release_id}</code></p>
      <p>{row.manual_confirm_reason}</p>
    </div>
    <p>{proof?.kb_preserved ? "仅回滚 Skill，保留当前全局 KB（kb_preserved）。" :
      proof?.kb_changed ? "全局 KB 变更将影响所有 Skill。" : "全局 KB 保持不变。"}请按实际在线状态选择最终结果。</p>
    {row.skill_id && (state.error ? <Failure error={state.error} retry={state.refetch} /> :
      state.isFetching ? <Loading /> : human ?
        <fieldset className="space-y-2 rounded-lg border p-3" disabled={action.isPending}>
          <p className="text-warn">平台 A 查询失败，请在平台侧独立核实当前版本和企业包摘要。</p>
          <input aria-label="人工核实版本" className="field w-full font-mono" placeholder="当前在线版本" value={version} onChange={e => setVersion(e.target.value)} />
          <input aria-label="人工核实摘要" className="field w-full font-mono text-[11px]" placeholder="企业包 SHA-256" value={digest} onChange={e => setDigest(e.target.value)} />
          <label className="flex items-center gap-2"><input type="checkbox" checked={idle} onChange={e => setIdle(e.target.checked)} />已确认无在途请求</label>
        </fieldset> :
        <p>平台 A 在线　<code>{live?.active_version}</code> {live?.in_flight && "仍在切换，暂不可决策"}</p>)}
    <div className="grid gap-3 sm:grid-cols-2">
      {(["complete_release", "rollback_compensate"] as const).map(key => {
        const target = object(proof?.[key === "complete_release" ? "post" : "pre"]);
        const matched = human ? idle && version.trim() === target.skill_version && digest.trim() === target.enterprise_bundle_sha256 :
          live && !live.in_flight && live.active_version === target.skill_version &&
          live.active_enterprise_bundle_sha256 === target.enterprise_bundle_sha256;
        const allowed = "snapshot_id" in target && (!row.skill_id || matched && !state.error && !state.isFetching);
        return <article className="card flex flex-col gap-2 p-3 text-xs" key={key} data-testid={key}>
          <div className="font-medium">{key === "complete_release" ? "达到目标状态" : "恢复操作前状态"}</div>
          <code className="block text-secondary">{key}</code>
          <p>最终版本　<code>{String(target.skill_version ?? "—")}</code></p>
          <p>企业包　<code>{String(target.enterprise_bundle_sha256 ?? "—")}</code></p>
          <p>全局 KB　<code>{String(target.snapshot_id ?? "—")}</code></p>
          <Button className="mt-auto w-full" disabled={!allowed || action.isPending || review}
            onClick={() => action.mutate({ action: key, verified_platform: human ? {
              active_version: version.trim(), active_enterprise_bundle_sha256: digest.trim(), in_flight: false,
            } : null })}>{matrix[op][key]}</Button>
        </article>;
      })}
    </div>
    {action.error && <Failure error={action.error} />}
    <Button disabled={review || action.isPending} onClick={async () => { setReview(true); await refresh(); close(); }}>刷新发布记录</Button>
  </Modal>;
}

export function KbRelease({ current, close }: { current: string | null; close: () => void }) {
  const { api, caller } = useWorkspace();
  const { params } = useFilters();
  const refresh = useReleaseRefresh();
  const [cold, mode] = useState(params.get("action") === "kb_cold_start");
  const [target, set] = useState(params.get("snapshot_id") ?? "");
  const [nodes, change] = useState("");
  const [wiki, batch] = useState("");
  const snapshots = useQuery({ queryKey: ["snapshots", caller], queryFn: api.snapshots, staleTime: 0 });
  const ready = snapshots.data?.filter(s => s.build_status === "ready" && current !== s.snapshot_id);
  const publish = useMutation({ mutationFn: api.publish, onSuccess: refresh, onError: () => refresh() });
  const valid = cold ? !!wiki.trim() : !!current && tags(nodes).length > 0 && tags(nodes).every(n => /^[^:]+:.+/.test(n));
  return <Modal title="发布全局知识快照" close={close} busy={publish.isPending}>
    <p className="rounded-lg bg-warn-bg p-3 text-warn">全局 KB 变更会影响所有 Skill。此次仅切换知识快照，平台 A 的 Skill 版本保持不变。</p>
    <p>当前快照　<code>{current ?? "尚未发布"}</code></p>
    <div className="seg w-fit">
      <button aria-pressed={!cold} onClick={() => mode(false)}>紧急停用</button>
      <button aria-pressed={cold} onClick={() => mode(true)}>Wiki 冷启动</button>
    </div>
    {snapshots.error ? <Failure error={snapshots.error} retry={snapshots.refetch} /> :
      <Select className="w-full" aria-label="目标快照" value={target} onChange={e => set(e.target.value)}>
        <option value="">选择就绪快照</option>
        {ready?.map(s => <option key={s.snapshot_id}>{s.snapshot_id}</option>)}
      </Select>}
    {cold ? <input className="field w-full" aria-label="Wiki 批次" value={wiki} placeholder="已批准并写入 Git 的 Wiki 批次 ID"
      onChange={e => batch(e.target.value)} /> :
      <textarea className="w-full rounded-md border p-3 font-mono" aria-label="停用节点" value={nodes}
        placeholder="每行一个完整的 repo_id:node_id" onChange={e => change(e.target.value)} />}
    {publish.error && <Failure error={publish.error} />}
    <Button className="primary" disabled={!valid || !ready?.some(s => s.snapshot_id === target) || publish.isPending}
      onClick={() => publish.mutate({ release_kind: cold ? "kb_cold_start" : "kb_emergency_disable",
        skill_id: null, proposal_ids: [], expected_old_snapshot_id: current, target_snapshot_id: target,
        disabled_nodes: cold ? [] : tags(nodes), wiki_batch_id: cold ? wiki.trim() : null })}>确认全局发布</Button>
  </Modal>;
}
