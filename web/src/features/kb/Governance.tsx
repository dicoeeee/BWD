import { useRef, useState } from "react";
import { Link } from "react-router";
import { useMutation, useQueryClient } from "@tanstack/react-query";
import { ArrowUpRight, GitPullRequest, ShieldOff, X } from "lucide-react";
import { RequestError, type Schema } from "@/api/client";
import { Button, Failure, Select } from "@/components/ui/controls";
import { useFilters, useWorkspace } from "@/lib/scope";

type Item = Schema["Item"];
type Snapshot = Schema["Snapshot"];
const key = ({ node_id, repo_id }: Item) => ({ node_id, repo_id });
const editor = "block h-80 w-full resize-y rounded-md border bg-canvas p-3 font-mono text-xs leading-5";

export function EditPanel({ item, snapshots, onSaved }: {
  item: Item; snapshots: Snapshot[]; onSaved: (receipt: Schema["GitCommitReceipt"]) => void;
}) {
  const { api, caller } = useWorkspace();
  const { params, update } = useFilters();
  const cache = useQueryClient();
  const [draft, write] = useState(item.markdown);
  const [sha, setSha] = useState(item.blob_sha);
  const [snapshot, setSnapshot] = useState(item.snapshot_id);
  const save = useMutation({
    mutationFn: () => api.edit(key(item), {
      branch: "candidate/kb", expected_blob_sha: sha, markdown: draft, snapshot_id: snapshot,
    }),
    onError(error) {
      // Freeze the drawer's route before refreshing the list can move the live pointer.
      if (error instanceof RequestError && error.status === 409 && !params.get("snapshot_id")) {
        update({ snapshot_id: item.snapshot_id }, true);
      }
    },
    onSuccess(receipt) { setSha(receipt.blob_sha); onSaved(receipt); },
  });
  const refresh = useMutation({
    mutationFn: async (id: string) => {
      await cache.invalidateQueries({ queryKey: ["snapshots", caller] }, { throwOnError: true });
      return api.item(key(item), id, new AbortController().signal);
    },
  });
  const conflict = save.error instanceof RequestError && save.error.status === 409;
  return <div className="space-y-3">
    <p>编辑 Git 原文 · <code>candidate/kb</code></p>
    <p className="text-xs text-secondary">基线 blob　<code>{sha}</code></p>
    <textarea className={editor} aria-label="Git 原文" value={draft} disabled={save.isPending}
      onChange={e => { write(e.target.value); if (save.isSuccess) save.reset(); }} />
    {conflict ? <div role="alert" className="space-y-2 rounded-lg bg-warn-bg p-3">
      <p>候选文件已更新，草稿已保留。请先刷新快照，核对新的 Git 原文后再重试。若新提交尚未建快照，请先在仓库核对。</p>
      <div className="flex items-center gap-2">
        <Button className="shrink-0" onClick={() => refresh.mutate(refresh.variables ?? snapshot)}
          disabled={refresh.isPending}>刷新基线</Button>
        <Select aria-label="核对快照" className="flex-1 font-mono text-xs"
          title={refresh.variables ?? snapshot} value={refresh.variables ?? snapshot}
          onChange={e => refresh.mutate(e.target.value)} disabled={refresh.isPending}>
          {snapshots.map(s => <option key={s.snapshot_id} value={s.snapshot_id}>
            {s.is_active_release ? "线上" : s.snapshot_type === "candidate" ? "候选" : "历史"} · {s.snapshot_id}
          </option>)}
        </Select>
      </div>
      {refresh.error && <Failure error={refresh.error} />}
      {refresh.data && <details>
        <summary className="cursor-pointer">核对原文 · <code>{refresh.data.blob_sha}</code></summary>
        <pre className="max-h-44 overflow-auto">{refresh.data.markdown}</pre>
        <Button disabled={refresh.data.blob_sha === sha} onClick={() => {
          setSha(refresh.data!.blob_sha); setSnapshot(refresh.data!.snapshot_id); save.reset(); refresh.reset();
        }}>已核对，采用此基线并保留草稿</Button>
      </details>}
    </div> : save.error && <Failure error={save.error} />}
    <Button className="primary" disabled={save.isPending || !draft.trim()} onClick={() => save.mutate()}>
      {conflict ? "重试提交" : "提交至候选分支"}
    </Button>
    {save.data && <p role="status" className="text-pass">已提交 <code>{save.data.commit_sha}</code></p>}
  </div>;
}

export function Governance({ item, snapshot }: { item: Item; snapshot: Snapshot }) {
  const { api, caller } = useWorkspace();
  const cache = useQueryClient();
  const dialog = useRef<HTMLDialogElement>(null);
  const [mode, setMode] = useState<"promote" | "disable">("promote");
  const [draft, write] = useState("");
  const [method, choose] = useState("ai_access");
  const promotion = useMutation({
    mutationFn: () => api.promote(key(item), { snapshot_id: item.snapshot_id, markdown: draft }),
  });
  const disable = useMutation({
    mutationFn: async () => {
      const field = method === "ai_access" ? "ai_access: false" : "status: deprecated";
      const header = item.markdown.match(/^---[ \t]*\r?\n[\s\S]*?\n---[ \t]*(?:\r?\n|$)/)?.[0] ?? "";
      const next = header.replace(new RegExp("^" + method + ":[^\\r\\n]*", "m"), field);
      if (next === header) throw new Error("无法定位顶层字段，请在 Git 中核对条目。");
      const saved = await api.edit(key(item), {
        snapshot_id: item.snapshot_id, expected_blob_sha: item.blob_sha,
        markdown: next + item.markdown.slice(header.length), branch: "candidate/disable-" + crypto.randomUUID(),
      });
      const pins = Object.fromEntries(Object.entries(snapshot.repo_commits).map(([repo, v]) => [repo, v.commit_sha]));
      const target = await api.buildSnapshot({ repo_commits: { ...pins, [item.repo_id]: saved.commit_sha } });
      await cache.invalidateQueries({ queryKey: ["snapshots", caller] });
      return target;
    },
  });
  const busy = disable.isPending || promotion.isPending;
  const show = (next: typeof mode) => { setMode(next); dialog.current?.showModal(); };
  return <div className="flex flex-wrap gap-2 border-t pt-4">
    {item.repo_id !== "bwd-kb-shared" && <Button onClick={() => show("promote")}>
      <GitPullRequest size={15} />脱敏晋升
    </Button>}
    {snapshot.is_active_release && item.can_prepare_emergency_disable && <Button className="text-danger" onClick={() => show("disable")}>
      <ShieldOff size={15} />紧急停用
    </Button>}
    <dialog ref={dialog} aria-label="知识治理" className="fixed inset-0 m-auto w-[560px] space-y-4 rounded-xl border bg-surface p-6 text-primary backdrop:bg-black/25"
      onCancel={e => { if (busy) e.preventDefault(); }}>
      <div className="flex items-center justify-between">
        <h2>{mode === "promote" ? "脱敏晋升至公共仓" : "准备全局 KB 停用快照"}</h2>
        <Button className="icon" aria-label="关闭治理" disabled={busy} onClick={() => dialog.current?.close()}><X /></Button>
      </div>
      {mode === "promote" ? <>
        <p>请粘贴脱敏后的完整 Markdown，使用新 ID、internal-public 和全局或技术栈作用域。移除产品标识、项目路径、来源与证据引用。</p>
        <textarea aria-label="脱敏 Markdown" className={editor} value={draft} disabled={busy}
          onChange={e => { write(e.target.value); promotion.reset(); }} />
        <Button className="primary" disabled={busy || !draft.trim() || promotion.isSuccess} onClick={() => promotion.mutate()}>创建晋升 PR</Button>
        {promotion.error && <Failure error={promotion.error} />}
        {promotion.data && <p className="text-pass">已创建 PR · <code>{promotion.data.pr_id}</code> → {promotion.data.target_repo_id}</p>}
      </> : <>
        <p>此变更影响共享该知识库的所有 Skill。只修改线上原文的一个字段，生成独立候选分支及快照，等待发布审批。</p>
        <Select value={method} aria-label="停用方式" onChange={e => choose(e.target.value)} disabled={busy || disable.isSuccess}>
          <option value="ai_access">关闭 AI 访问 · ai_access = false</option>
          <option value="status">弃用条目 · status = deprecated</option>
        </Select>
        <div>{disable.data ? <Link className="btn primary" to={`/evaluation?tab=releases&action=kb_emergency_disable&snapshot_id=${encodeURIComponent(disable.data.snapshot_id)}`}>
          待发布 · 前往发布中心 <ArrowUpRight size={15} /></Link> :
          <Button className="primary" disabled={busy} onClick={() => disable.mutate()}>生成停用快照</Button>}</div>
        {disable.error && <Failure error={disable.error} />}
      </>}
    </dialog>
  </div>;
}
