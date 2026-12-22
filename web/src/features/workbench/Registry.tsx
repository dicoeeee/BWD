import { useState } from "react";
import { useMutation, useQuery, useQueryClient } from "@tanstack/react-query";
import { ArrowRight, Route } from "lucide-react";
import { RequestError, type Schema } from "@/api/client";
import { useWorkspace } from "@/lib/scope";
import { Button, Failure, Loading, Select } from "@/components/ui/controls";
import { Conflict, Dialog } from "./shared";

type Entry = Schema["EntryScenario"];
type Level = Schema["BindingLevel"];
type Info = Schema["SkillDetail"];
type Binding = Schema["BindingView"];
const entries: Entry[] = ["mr_pipeline", "local_compile", "local_log_download", "version_pipeline"];
const levels: Level[] = ["global", "product", "project", "repo"];
const coords = [["product_id", "产品"], ["project_id", "项目"], ["repo_id", "仓库"]] as const;
const field = (data: FormData, key: string) => String(data.get(key) ?? "").trim();

function environment(raw: string): NonNullable<Schema["SkillDefinition"]["runtime_config_json"]> {
  let parsed: unknown;
  try {
    parsed = JSON.parse(raw || "{}");
  } catch {
    throw new Error("运行配置须为有效的 JSON 对象");
  }
  if (!parsed || typeof parsed !== "object" || Array.isArray(parsed)) {
    throw new Error("运行配置须为 JSON 对象");
  }
  const entries = Object.entries(parsed);
  for (const [key, value] of entries) {
    if (!key || /[=\0]/.test(key)) throw new Error("运行配置的键不能为空，也不能含等号或空字符");
    if (typeof value !== "string" || value.includes("\0")) {
      throw new Error('运行配置的值必须是不含空字符的字符串，例如 {"RETRIES":"3"}');
    }
  }
  return Object.fromEntries(entries);
}

function useReload() {
  const cache = useQueryClient();
  return async () => {
    await Promise.all(["skills", "wb", "active", "patterns", "weekly"].map(k =>
      cache.invalidateQueries({ queryKey: [k] })));
  };
}

export function Registry({ info }: { info: Info }) {
  const { api, skill, caller } = useWorkspace();
  const [editor, edit] = useState<"skill" | "binding" | Binding>();
  const [archive, ask] = useState(false);
  const bindings = useQuery({ queryKey: ["wb", caller, skill, "bindings"], queryFn: () => api.bindings(skill) });
  const rows = bindings.data ?? info.bindings;
  const active = info.status === "active";
  const toggle = useMutation({
    mutationFn: () => api.updateSkill(skill, { status: active ? "archived" : "active" }),
    onSuccess: useReload(),
  });
  const reviewer = info.is_bwd_reviewer;
  return <section className="card space-y-3 p-4">
    <div className="flex flex-wrap items-center gap-2">
      <h2><Route />依赖绑定</h2><code>{skill}</code>
      {reviewer && <>
        <Button className="ml-auto" onClick={() => edit("skill")}>更新配置</Button>
        <Button onClick={() => ask(true)}>{active ? "归档 Skill" : "恢复 Skill"}</Button>
        <Button onClick={() => edit("binding")} disabled={!active}>新增绑定</Button>
      </>}
    </div>
    <p className="text-secondary">同一入口按 <code className="text-primary">repo &gt; project &gt; product &gt; global</code> 顺序匹配，优先使用范围最小的有效绑定。</p>
    <Resolver key={JSON.stringify(rows)} entry={info.supported_entry_scenarios[0]} />
    {bindings.error && <Failure error={bindings.error} retry={bindings.refetch} />}
    {!rows.length && <p className="text-muted">暂无可见绑定</p>}
    {rows.map(b => <div key={b.binding_id} className="flex flex-wrap items-center gap-2 border-t pt-2 text-xs">
      <code title={b.binding_id}>{b.entry_scenario}</code><ArrowRight size={14} />
      <span className="badge neutral">{b.scope_level}</span>
      <code>{[b.product_id, b.project_id, b.repo_id].filter(Boolean).join(" / ") || "全局"}</code>
      <span className={"badge " + (b.status === "active" ? "pass" : "neutral")}>{b.status}</span>
      {reviewer && <Button className="ml-auto" onClick={() => edit(b)}>编辑绑定</Button>}
    </div>)}
    {editor === "skill" ? <SkillEditor info={info} close={() => edit(undefined)} /> :
      editor && <BindingEditor info={info} key={editor === "binding" ? editor : editor.updated_at}
        row={editor === "binding" ? undefined : editor} close={() => edit(undefined)}
        refresh={async () => {
          if (editor === "binding") return;
          const latest = await bindings.refetch();
          if (latest.data && !latest.error) edit(latest.data.find(b => b.binding_id === editor.binding_id));
        }} />}
    {archive && <Dialog title={active ? "归档 Skill" : "恢复 Skill"} busy={toggle.isPending}
      close={() => { ask(false); toggle.reset(); }}>
      <p><code>{skill}</code>　{active ? "归档后停止自动生成建议，并保留历史记录。" : "恢复后可重新启用绑定。"}</p>
      {active && rows.some(b => b.status === "active") ? <p className="text-warn">请先停用所有有效绑定。</p> :
        <Button className="primary" disabled={toggle.isPending}
          onClick={() => toggle.mutate(undefined, { onSuccess: () => ask(false) })}>确认{active ? "归档" : "恢复"}</Button>}
      {toggle.error && <Failure error={toggle.error} />}
    </Dialog>}
  </section>;
}

function Resolver({ entry }: { entry: Entry }) {
  const { api } = useWorkspace();
  const result = useMutation({ mutationFn: api.resolve });
  const b = result.data;
  return <>
    <form className="flex flex-wrap gap-2" onChange={() => result.reset()} onSubmit={e => {
      e.preventDefault();
      const d = new FormData(e.currentTarget);
      result.mutate({ entry_scenario: field(d, "entry") as Entry, product_id: field(d, "product_id") || undefined,
        project_id: field(d, "project_id") || undefined, repo_id: field(d, "repo_id") || undefined });
    }}>
      <Select name="entry" aria-label="解析入口" defaultValue={entry}>
        {entries.map(k => <option key={k}>{k}</option>)}
      </Select>
      {coords.map(([key, label]) => <input key={key} className="field w-32 flex-1" name={key} aria-label={label} placeholder={label + " ID"} />)}
      <Button type="submit" disabled={result.isPending}>解析测试</Button>
    </form>
    {b && <p role="status" aria-label="绑定解析结果" className="pass rounded-lg p-2">命中 <code>{b.skill_id}</code> · {b.scope_level} · <code>{b.binding_id}</code></p>}
    {result.error && (result.error instanceof RequestError && result.error.status === 404 ?
      <p role="alert">没有匹配的可见绑定</p> : <Failure error={result.error} />)}
  </>;
}

function BindingEditor({ info, row, close, refresh }: {
  info: Info; row?: Binding; close: () => void; refresh: () => Promise<void>;
}) {
  const { api, skill } = useWorkspace();
  const [level, set] = useState<Level>(row?.scope_level ?? "global");
  const save = useMutation({
    mutationFn: async (body: Schema["BindingDefinition"]) => {
      if (!row) return api.bind(skill, body);
      const changes = Object.entries(body).filter(([k, v]) => (row[k as keyof Binding] ?? null) !== v);
      if (!changes.length) return row;
      return api.updateBinding(skill, row.binding_id, {
        ...Object.fromEntries(changes), expected_updated_at: row.updated_at,
      });
    },
    onSuccess: useReload(),
  });
  const depth = levels.indexOf(level);
  return <Dialog title={row ? "编辑绑定" : "新增绑定"} close={close} busy={save.isPending}>
    <code>{skill}　{row?.binding_id}</code>
    <form className="grid gap-3" onSubmit={e => {
      e.preventDefault();
      const d = new FormData(e.currentTarget);
      save.mutate({
        entry_scenario: field(d, "entry") as Entry, scope_level: level,
        product_id: field(d, "product_id") || null, project_id: field(d, "project_id") || null,
        repo_id: field(d, "repo_id") || null, status: field(d, "status") as Schema["BindingStatus"],
      }, { onSuccess: close });
    }}>
      <Select name="entry" aria-label="绑定入口" defaultValue={row?.entry_scenario}>
        {[...new Set([...(row ? [row.entry_scenario] : []), ...info.supported_entry_scenarios])].map(k => <option key={k}>{k}</option>)}
      </Select>
      <Select aria-label="绑定级别" value={level} onChange={e => set(e.target.value as Level)}>
        {levels.map(k => <option key={k}>{k}</option>)}
      </Select>
      {coords.slice(0, depth).map(([key, label]) => <label key={key} className="grid gap-1">
        {label} ID<input className="field" name={key} required defaultValue={row?.[key] ?? ""} /></label>)}
      <Select name="status" aria-label="绑定状态" defaultValue={row?.status}>
        <option value="active">启用</option><option value="inactive">停用（保留历史记录）</option>
      </Select>
      {save.error && (row ? <Conflict error={save.error} refresh={async () => {
        save.reset();
        await refresh();
      }} /> : <Failure error={save.error} />)}
      <Button disabled={save.isPending} className="primary justify-self-end" type="submit">保存绑定</Button>
    </form>
  </Dialog>;
}

export function SkillEditor({ info, close }: { info?: Info; close: () => void }) {
  const { api } = useWorkspace();
  const save = useMutation({
    mutationFn: async (data: FormData) => {
      const value = (k: string) => field(data, k);
      const list = (k: string) => value(k).split(",").map(v => v.trim()).filter(Boolean);
      const config = environment(value("runtime_config_json"));
      const supported = data.getAll("entries") as Entry[];
      if (!supported.length) throw new Error("请至少勾选一个入口");
      const body = {
        display_name: value("display_name"), git_repo_id: value("git_repo_id"), skill_dir: value("skill_dir"),
        verified_ref: value("verified_ref"), access_scope: value("access_scope"),
        eval_dir: value("eval_dir") || null, sealed_evidence_path: value("sealed_evidence_path") || null,
        verified_eval_ref: value("verified_eval_ref") || null, enterprise_repo_id: value("enterprise_repo_id") || null,
        verified_enterprise_ref: value("verified_enterprise_ref") || null, allowed_skips: list("allowed_skips"),
        applicable_languages: list("applicable_languages"), applicable_build_tools: list("applicable_build_tools"),
        runtime_config_json: config, supported_entry_scenarios: supported,
      };
      if (!info) return api.register({ ...body, skill_id: value("skill_id"), platform_a_name: value("platform_a_name"), status: "active" });
      const changed = Object.entries(body).filter(([k, v]) => JSON.stringify(info[k as keyof Info] ?? null) !== JSON.stringify(v));
      return api.updateSkill(info.skill_id, Object.fromEntries(changed));
    },
    onSuccess: useReload(),
  });
  const input = (k: keyof Info, label: string, required = false, fallback = "") =>
    <label className="grid min-w-0 gap-1 text-xs text-secondary">{label}
      <input className="field" name={k} required={required} defaultValue={String(info?.[k] ?? fallback)} />
    </label>;
  return <Dialog title={info ? "更新配置" : "注册 Skill"} close={close} busy={save.isPending}>
    <form className="grid gap-3" onSubmit={e => {
      e.preventDefault();
      save.mutate(new FormData(e.currentTarget), { onSuccess: close });
    }}>
      {info ? <code>{info.skill_id} · {info.platform_a_name}</code> : <div className="grid grid-cols-2 gap-3">
        {input("skill_id", "Skill ID", true)}{input("platform_a_name", "平台 A 名称", true)}
      </div>}
      <div className="grid grid-cols-2 gap-3">
        {input("display_name", "显示名", true)}{input("access_scope", "访问范围", true, "internal-public")}
        {input("git_repo_id", "Git 仓库 ID", true)}{input("skill_dir", "Skill 目录", true)}
      </div>
      {input("verified_ref", "已验证 Git 引用", true, "refs/bwd/seed")}
      <fieldset className="flex flex-wrap gap-3"><legend className="mb-2">支持入口</legend>
        {entries.map(k => <label className="flex gap-1 text-xs" key={k}>
          <input type="checkbox" name="entries" value={k} defaultChecked={info?.supported_entry_scenarios.includes(k)} />{k}
        </label>)}
      </fieldset>
      <details>
        <summary className="cursor-pointer">离线套件、企业配置与适用范围</summary>
        <div className="mt-3 grid grid-cols-2 gap-3">
          {input("eval_dir", "评测目录")}{input("sealed_evidence_path", "封存证据目录")}
          {input("verified_eval_ref", "评测引用")}{input("allowed_skips", "允许跳过项（逗号分隔）")}
          {input("enterprise_repo_id", "企业仓库 ID")}{input("verified_enterprise_ref", "企业引用")}
          {input("applicable_languages", "语言（逗号分隔）")}{input("applicable_build_tools", "构建工具（逗号分隔）")}
          <label className="col-span-2 grid gap-1">运行配置 JSON
            <textarea name="runtime_config_json" className="rounded-md border p-2 font-mono text-xs"
              defaultValue={JSON.stringify(info?.runtime_config_json ?? {}, null, 2)} /></label>
        </div>
      </details>
      {save.error && <Failure error={save.error} />}
      {save.isPending && <Loading />}
      <Button type="submit" className="primary justify-self-end" disabled={save.isPending}>保存 Skill</Button>
    </form>
  </Dialog>;
}
