import { useState } from "react";
import { useMutation, useQuery, useQueryClient } from "@tanstack/react-query";
import type { Schema } from "@/api/client";
import { Button, Failure, Loading, Select } from "@/components/ui/controls";
import { useFilters, useWorkspace } from "@/lib/scope";
import { Dialog } from "./shared";

export function useConfigs() {
  const { api, caller, skill } = useWorkspace();
  return useQuery({ queryKey: ["wb", caller, skill, "configs"], queryFn: () => api.configs(skill) });
}

export function Manual({ file, close }: { file?: Schema["ConfigFile"]; close: () => void }) {
  const { skill, api, caller } = useWorkspace();
  const { update } = useFilters();
  const cache = useQueryClient();
  const files = useConfigs();
  const [index, select] = useState("0");
  const target = file ?? files.data?.[Number(index)];
  const submit = useMutation({
    mutationFn: api.submit,
    onSuccess: async p => {
      cache.setQueryData<Schema["ProposalView"][]>(["wb", caller, skill, "proposals"],
        rows => rows ? [p, ...rows] : undefined);
      await cache.invalidateQueries({ queryKey: ["wb", caller, skill, "proposals"] });
      await cache.invalidateQueries({ queryKey: ["improvements", caller] });
    },
  });
  return <Dialog title={file ? "发起定向修订" : "新建紧急热修复"} close={close} busy={submit.isPending}>
    <p>目标 Skill　<code>{skill}</code></p>
    {files.error ? <Failure error={files.error} retry={files.refetch} /> : !files.data ? <Loading /> : <>
      {!file && <Select aria-label="热修复文件" disabled={submit.isPending} className="w-full" value={index} onChange={e => { select(e.target.value); submit.reset(); }}>
        {files.data.map((f, i) => <option value={i} key={i}>{f.target_repo} / {f.path}</option>)}
        <option value="-1">手动指定仓库和基线（含 KB）</option>
      </Select>}
      <form key={index} className="grid gap-3" onSubmit={e => {
        e.preventDefault();
        const data = new FormData(e.currentTarget);
        const field = (k: string) => String(data.get(k) ?? "");
        submit.mutate({
          skill_id: skill, target_repo: target?.target_repo ?? field("repo").trim(),
          target_files: target ? [target.path] : field("files").split("\n").map(s => s.trim()).filter(Boolean),
          base_version: target?.base_version ?? field("base").trim(),
          revision_reason: field("reason").trim() || null,
          change_rationale: field("rationale").trim() || null,
          git_diff_text: field("diff").trim() ? field("diff") : null,
          evidence_card_ids: [], recommended_eval_tags: [],
        }, { onSuccess: p => {
          close();
          update({ tab: "proposals", proposal_id: p.proposal_id, pattern_id: null });
        } });
      }}>
        {target ? <div className="rounded-lg bg-subtle p-3 font-mono text-xs">
          {target.target_repo} / {target.path}<br />{target.base_version}
        </div> : <>
          <input className="field" name="repo" required aria-label="仓库" placeholder="仓库 ID" />
          <input className="field" name="base" required aria-label="基线版本" placeholder="基线版本" />
          <textarea className="rounded-md border p-2 font-mono" name="files" aria-label="目标文件" required placeholder="目标文件，每行一个路径" />
        </>}
        <label className="grid gap-1">修订原因（提案标题）<input name="reason" className="field" required pattern=".*\S.*" /></label>
        <label className="grid gap-1">修改理由（选填）
          <textarea name="rationale" maxLength={1600} className="rounded-md border p-2" placeholder="哪些现场记录支持这项改动？它适用于哪些情况？" />
        </label>
        <label className="grid gap-1">Git Diff（可选，留空时由 Agent 生成）
          <textarea className="min-h-28 rounded-md border p-3 font-mono text-xs" name="diff" spellCheck={false} />
        </label>
        {submit.error && <Failure error={submit.error} />}
        <Button type="submit" className="primary justify-self-end" disabled={submit.isPending}>
          {submit.isPending ? "正在运行 S8a…" : "创建建议并运行 S8a"}</Button>
      </form>
    </>}
  </Dialog>;
}
