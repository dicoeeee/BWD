import { useState } from "react";
import { useMutation, useQueryClient } from "@tanstack/react-query";
import { RequestError, type Schema } from "@/api/client";
import { Button, Failure, Select } from "@/components/ui/controls";
import { useWorkspace } from "@/lib/scope";
import { difficulties, entries, grades, Modal, object, tags, tiers, type Info, type Sample } from "./common";

type Draft = Schema["EvalSampleUpsertRequest"];
type Fields = Schema["EvalSamplePatchRequest"];
export const permitted = (info: Info, row: Pick<Draft, "sample_tier" | "product_id" | "project_id" | "is_must_pass">) =>
  info.is_bwd_reviewer || (row.sample_tier !== "generic" && !row.is_must_pass &&
    info.allowed_products.includes(row.product_id) && (!row.project_id || info.allowed_projects.includes(row.project_id)));

function json(text: string) {
  const value: unknown = JSON.parse(text);
  if (object(value) !== value) throw new Error("请输入 JSON 对象");
  return object(value);
}

export function Author({ info, row, ids, close, done }: {
  info: Info; row?: Sample; ids: Set<string>; close: () => void; done: (s: Sample) => void;
}) {
  const { api, caller } = useWorkspace();
  const cache = useQueryClient();
  const [draft, set] = useState<Draft>(() => {
    if (row) {
      const { sample_version, content_sha256, scoring_spec_json, ...fields } = row;
      return { ...fields, scoring_spec_json: object(scoring_spec_json) };
    }
    return { sample_id: "", lineage_id: "", product_id: info.allowed_products[0] ?? "",
      sample_tier: "product", sample_grade: "p1_core", language: "", build_tool: "", eval_category_code: "",
      difficulty: "medium", entry_scenario: "mr_pipeline", skill_runtime_context: "inline_ci_job",
      expected_disposition: "must_fix", expected_route: "standard_flow", is_must_pass: false, custom_tags: [],
      split: "regression", avg_duration_min: 25, problem_input_uri: "", scoring_spec_json: {}, status: "draft_unverified" };
  });
  const [custom, mark] = useState(draft.custom_tags.join(", "));
  const [scoring, score] = useState(JSON.stringify(draft.scoring_spec_json, null, 2));
  const [meta, repro] = useState(draft.repro_env_meta ? JSON.stringify(draft.repro_env_meta, null, 2) : "");
  const protectedField = !info.is_bwd_reviewer;
  const duplicate = !row && ids.has(draft.sample_id.trim());
  const project = ["project", "repo"].includes(draft.sample_tier);
  const values = { ...draft, product_id: draft.sample_tier === "generic" ? "shared" : draft.product_id,
    project_id: project ? draft.project_id : null, repo_id: draft.sample_tier === "repo" ? draft.repo_id : null,
    is_must_pass: draft.sample_grade === "p0_must_pass", custom_tags: tags(custom) };
  const valid = !duplicate && permitted(info, values) && (!project || !!values.project_id) &&
    (draft.sample_tier !== "repo" || !!values.repo_id) && (draft.sample_tier === "generic" || values.product_id !== "shared");
  const save = useMutation({
    mutationFn: async () => {
      const scoring_spec_json = json(scoring);
      for (const key of ["expected_disposition", "expected_route"] as const) {
        if (key in scoring_spec_json) scoring_spec_json[key] = draft[key];
      }
      const data: Draft = { ...values, scoring_spec_json,
        repro_env_meta: meta.trim() ? json(meta) as Draft["repro_env_meta"] : null };
      if (!row) return api.createSample(data);
      const changes: Fields = {};
      for (const [key, next] of Object.entries(data)) {
        if (key === "sample_id" || key === "status" || JSON.stringify(next) === JSON.stringify(row[key as keyof Sample])) continue;
        Object.assign(changes, { [key]: next });
      }
      if (!Object.keys(changes).length) throw new Error("未更改任何字段");
      return api.editSample(row.sample_id, {
        ...changes, expected_sample_version: row.sample_version, expected_status: row.status,
      });
    },
    onSuccess: done,
    onError: error => {
      if (error instanceof RequestError && error.status === 409)
        return cache.invalidateQueries({ queryKey: ["ev", caller, "samples"] });
    },
  });
  function text(key: keyof Draft, label: string, optional = false) {
    return <label className="grid gap-1">{label}<input className="field" aria-label={label} required={!optional}
      disabled={!!row && (key === "sample_id" || key === "source_task_id" && !!row.source_task_id)}
      value={String(draft[key] ?? "")} onChange={e => set({ ...draft, [key]: e.target.value || (optional ? null : "") })} /></label>;
  }
  function select(key: keyof Draft, label: string, options: readonly string[]) {
    return <label className="grid gap-1">{label}<Select aria-label={label} value={String(draft[key])}
      onChange={e => set({ ...draft, [key]: e.target.value })}>
      {options.map(x => <option key={x} value={x} disabled={protectedField && (x === "generic" || x === "p0_must_pass")}>{x}</option>)}
    </Select></label>;
  }
  return <Modal title={row ? "编辑样本 · v" + row.sample_version : "新建分层样本"} close={close} busy={save.isPending}>
    <form className="space-y-4" onSubmit={e => { e.preventDefault(); if (valid && !save.isPending) save.mutate(); }}>
      <fieldset disabled={save.isPending} className="grid min-w-0 grid-cols-2 gap-3 text-xs text-secondary sm:grid-cols-3">
        {text("sample_id", "样本 ID")}{text("lineage_id", "家族 ID")}{text("source_task_id", "来源任务（可选）", true)}
        {select("sample_tier", "层级", tiers)}{select("sample_grade", "等级", grades)}
        {draft.sample_tier !== "generic" && text("product_id", "产品 ID")}
        {project && text("project_id", "项目 ID")}{draft.sample_tier === "repo" && text("repo_id", "仓库 ID")}
        {text("language", "语言")}{text("build_tool", "构建工具")}{text("eval_category_code", "问题分类")}
        {select("difficulty", "难度", difficulties)}{select("entry_scenario", "入口", entries)}
        {select("skill_runtime_context", "运行环境", ["inline_ci_job", "local_checkout", "terminal_repair"])}
        {select("expected_disposition", "预期处置", ["must_fix", "must_handoff_or_ban"])}
        {select("expected_route", "预期路径", ["standard_flow", "case_lookup_only", "diagnose_then_handoff", "diagnose_then_handoff_with_cases", "policy_ban"])}
        <label className="grid gap-1">平均分钟<input className="field" type="number" min="0.01" step="any" required
          value={draft.avg_duration_min} onChange={e => set({ ...draft, avg_duration_min: Number(e.target.value) })} /></label>
        <label className="grid gap-1">自定义标签<input className="field" value={custom} onChange={e => mark(e.target.value)} /></label>
        <div className="col-span-2">{text("problem_input_uri", "输入包 URI")}</div>
        <label className="col-span-full grid gap-1">复现环境 JSON（可选）
          <textarea className="rounded-md border p-2 font-mono" value={meta} onChange={e => repro(e.target.value)}
            placeholder="container_image_ref、repro_build_cmd、expected_failure_fingerprint、preexisting_dirty_files" /></label>
        <label className="col-span-full grid gap-1">判分规范 JSON
          <textarea className="rounded-md border p-2 font-mono" value={scoring} onChange={e => score(e.target.value)} /></label>
      </fieldset>
      {duplicate && <p className="text-warn">样本 ID 已存在，请从列表编辑。</p>}
      {protectedField && <p className="text-secondary">仅可维护授权产品或项目下的 P1、P2。通用样本与 P0 由审核人维护。</p>}
      {save.error && <Failure error={save.error} />}
      {row && save.error instanceof RequestError && save.error.status === 409 &&
        <p className="text-warn">修改未保存。请复制要保留的内容，关闭后重新打开最新版本核对。</p>}
      <Button type="submit" className="primary" disabled={!valid || save.isPending}>{row ? "保存变更" : "保存草稿"}</Button>
    </form>
  </Modal>;
}

export function Bulk({ rows, reviewer, close, done }: {
  rows: Sample[]; reviewer: boolean; close: () => void; done: (failed: string[], total: number, conflicts: string[]) => void;
}) {
  const { api } = useWorkspace();
  const [selected] = useState(rows);
  const [tag, mark] = useState("");
  const [family, merge] = useState("");
  const [level, grade] = useState<Schema["SampleGrade"] | "">("");
  const [difficulty, change] = useState<Schema["EvalDifficulty"] | "">("");
  const apply = useMutation({
    mutationFn: async () => {
      const failed: string[] = [], conflicts: string[] = [];
      const added = tags(tag);
      for (const r of selected) {
        const patch: Fields = { expected_status: r.status };
        // A pure tag append merges with the locked head. Replacements must
        // apply to the exact sample the reviewer saw when the dialog opened.
        if (difficulty || level || family.trim()) patch.expected_sample_version = r.sample_version;
        if (difficulty) patch.difficulty = difficulty;
        if (level) patch.sample_grade = level;
        if (added.length) patch.append_tags = added;
        if (family.trim()) patch.lineage_id = family.trim();
        try { await api.editSample(r.sample_id, patch); }
        catch (error) {
          failed.push(r.sample_id);
          if (error instanceof RequestError && error.status === 409) conflicts.push(r.sample_id);
        }
      }
      return { failed, conflicts };
    }, onSuccess: ({ failed, conflicts }) => done(failed, selected.length, conflicts),
  });
  return <Modal title="批量维护" close={close} busy={apply.isPending}>
    <p>逐项保存 {selected.length} 个样本，仅修改填写的字段。P0 自动设为必过。</p>
    <fieldset className="grid gap-3" disabled={apply.isPending}>
      <input className="field" aria-label="追加标签" placeholder="追加标签，逗号分隔" value={tag} onChange={e => mark(e.target.value)} />
      <Select aria-label="批量难度" value={difficulty} onChange={e => change(e.target.value as typeof difficulty)}>
        <option value="">保留原难度</option>{difficulties.map(d => <option key={d}>{d}</option>)}</Select>
      <Select aria-label="批量等级" value={level} onChange={e => grade(e.target.value as typeof level)}>
        <option value="">保留原等级</option>{grades.map(d => <option key={d} disabled={!reviewer && d === "p0_must_pass"}>{d}</option>)}</Select>
      <input className="field" aria-label="合并家族" placeholder="合并到同一 lineage_id" value={family} onChange={e => merge(e.target.value)} />
      <Button className="primary" disabled={!tags(tag).length && !family.trim() && !level && !difficulty}
        onClick={() => apply.mutate()}>确认批量变更</Button>
    </fieldset>
  </Modal>;
}
