import { useState } from "react";
import { useQuery } from "@tanstack/react-query";
import { BookOpen, CircleAlert, FileText, GitBranch, Network, Search } from "lucide-react";
import type { Schema } from "@/api/client";
import { Button, Empty, Failure, Loading, Select } from "@/components/ui/controls";
import { palette } from "@/components/graph/presentation";
import { useFilters, useWorkspace } from "@/lib/scope";
import { Explorer } from "./Explorer";
import { Wiki } from "./Wiki";
import { PinnedSource } from "./Document";

const levels = { global: "全局", stack_family: "技术栈", product: "产品", project: "项目" };
const states = { published: "已发布", needs_review: "待复核", draft: "草稿", deprecated: "已弃用" };
const docs = { case: "案例", knowledge: "知识", pitfall: "反例" };

export default function Knowledge() {
  const { params, update } = useFilters();
  const { api, caller } = useWorkspace();
  const wiki = params.get("tab") === "wiki";
  const snapshots = useQuery({ queryKey: ["snapshots", caller], queryFn: api.snapshots });
  const ready = snapshots.data?.filter(s => s.build_status === "ready") ?? [];
  const selected = params.get("snapshot_id");
  const snapshot = selected ? ready.find(s => s.snapshot_id === selected)
    : ready.find(s => s.is_active_release) ?? ready[0];
  return <>
    <div className="page-head">
      <div><h1>知识与案例库</h1>
        <p>{wiki ? "按产品导入 Wiki，抽检通过后逐条确认写入候选分支。" : "跨 Skill 共享知识快照，按当前身份展示可访问的仓库与关联案例。"}</p>
      </div>
      <div className="seg">
        <button aria-pressed={!wiki && params.get("view") !== "source"} onClick={() => update({ tab: null, view: null })}><BookOpen className="mr-1.5 inline" size={14} />检索与图谱</button>
        <button aria-pressed={wiki} onClick={() => update({ tab: "wiki" })}><FileText className="mr-1.5 inline" size={14} />Wiki 迁移审校</button>
      </div>
    </div>
    {snapshots.error && <Failure error={snapshots.error} retry={snapshots.refetch} />}
    {!snapshots.data ? !snapshots.error && <Loading /> : wiki ? <Wiki products={[...new Set(ready.flatMap(s => Object.keys(s.repo_commits)))]
        .filter(r => r !== "bwd-kb-shared").map(r => r.replace(/^bwd-kb-/, ""))} /> :
        !snapshot ? <Empty>{selected ? "该快照不可用或尚未就绪" : "暂无可读取的知识快照"}
          {selected && <Button onClick={() => update({ snapshot_id: null })}>返回默认快照</Button>}</Empty> :
          params.get("view") === "source" && selected && params.get("node_ref") ?
            <PinnedSource snapshot={snapshot} nodeRef={params.get("node_ref")!}/> :
            <SearchPage snapshot={snapshot} snapshots={ready} />}
  </>;
}

type SearchProps = { snapshot: Schema["Snapshot"]; snapshots: Schema["Snapshot"][] };

function SearchPage({ snapshot, snapshots }: SearchProps) {
  const { api, caller } = useWorkspace();
  const { params, update } = useFilters();
  const [input, setInput] = useState("Java 编译目标");
  const [category, setCategory] = useState("");
  const [filters, filter] = useState<Schema["HumanSearch"]>({ query: input, hops: 1, limit: 12 });
  const { snapshot_id, repo_commits } = snapshot;
  const body = { ...filters, snapshot_id };
  const search = useQuery({ queryKey: ["kb-search", caller, body], queryFn: ({ signal }) => api.search(body, signal) });
  const items = search.data?.items ?? [];
  const anchor = params.get("node_ref");
  const center = anchor ?? items[0]?.node_ref;
  const select = (node_ref: string | null) => update({ node_ref, hops: null });
  function apply(next: Partial<Schema["HumanSearch"]>) {
    filter({ ...filters, ...next });
    select(null);
  }
  const field = (name: "scope" | "status" | "node_type" | "repo_id", label: string, options: Record<string, string>) =>
    <Select aria-label={label + "筛选"} value={filters[name] ?? ""}
      onChange={e => apply({ [name]: e.target.value || undefined })}>
      <option value="">全部{label}</option>
      {Object.entries(options).map(([k, v]) => <option key={k} value={k}>{v}</option>)}
    </Select>;
  return <>
    <form className="flex flex-wrap items-center gap-2" onSubmit={e => {
      e.preventDefault();
      if (!input.trim()) return;
      apply({ query: input.trim(), category: category.trim() || undefined });
      if (filters.query === input.trim() && !anchor && (filters.category ?? "") === category.trim()) void search.refetch();
    }}>
      <label className="field h-10 min-w-56 flex-1 gap-2">
        <Search size={17} /><input value={input} required maxLength={1024} onChange={e => setInput(e.target.value)}
          aria-label="检索内容" placeholder="输入报错、日志片段或问题描述" className="min-w-0 flex-1 text-sm text-primary focus:outline-none" />
      </label>
      <Button className="primary h-10 px-5" type="submit" disabled={!input.trim()}>检索</Button>
      <Select icon={<GitBranch size={15} />} aria-label="知识快照" className="max-w-72 font-mono [&_select]:h-10"
        value={snapshot_id} title={snapshot_id} onChange={e => {
          filter({ ...filters, repo_id: undefined });
          update({ snapshot_id: e.target.value });
        }}>
        {snapshots.map(s => <option value={s.snapshot_id} key={s.snapshot_id}>
          {s.is_active_release ? "线上" : s.snapshot_type === "candidate" ? "候选" : "历史"} · {s.snapshot_id.slice(0, 15)}
        </option>)}
      </Select>
      <div className="flex w-full flex-wrap items-center gap-2 text-xs">
        {field("repo_id", "仓库", Object.fromEntries(Object.keys(repo_commits).sort().map(id => [id, id])))}
        {field("node_type", "类型", docs)}{field("scope", "作用域", levels)}{field("status", "状态", states)}
        <Select aria-label="AI 访问" value={filters.ai_access?.toString() ?? ""}
          onChange={e => apply({ ai_access: e.target.value ? e.target.value === "true" : undefined })}>
          <option value="">AI 访问不限</option><option value="true">AI 可读</option><option value="false">AI 不可读</option>
        </Select>
        <input aria-label="企业分类" className="field min-w-32 flex-1" placeholder="企业分类代码，如 build/toolchain"
          value={category} onChange={e => setCategory(e.target.value)} />
        <Button onClick={() => {
          setCategory("");
          filter({ query: filters.query, limit: 12, hops: 1 });
          select(null);
        }}>清除筛选</Button>
      </div>
    </form>
    {search.error ? <Failure error={search.error} retry={search.refetch} /> : !search.data ? <Loading /> :
      !center ? <div className="card py-24"><Empty>
        <strong>没有符合条件的知识或案例</strong>请检查分类代码，或放宽仓库、作用域和状态筛选。
      </Empty></div> :
        <Explorer key={snapshot_id + center} center={center} snapshot={snapshot} snapshots={snapshots}
          card={items.find(c => c.node_ref === center)} results={<>
            <div className="flex items-center justify-between border-b px-4 py-3">
              <h2><Network />检索结果</h2><span className="text-xs text-secondary">返回 {items.length} 条</span>
            </div>
            <div className="min-h-0 overflow-auto">
              {items.map(c => <button type="button" key={c.node_ref} onClick={() => select(c.node_ref)}
                data-result={c.node_ref} aria-current={center === c.node_ref}
                className="block w-full border-b border-l-[3px] border-l-transparent p-4 text-left hover:bg-subtle aria-current:border-l-brand aria-current:bg-brand/5">
                <div className="mb-1.5 flex items-center gap-2 text-[11px] text-secondary">
                  <span className="size-2 shrink-0 rounded-full" style={{ background: palette[c.node_type][1] }} />
                  {docs[c.node_type]} · {levels[c.scope.level]} · {states[c.status]}
                  <code className="ml-auto">{c.version.slice(0, 7)}</code>
                </div>
                <strong className="text-sm">{c.title}</strong>
                <p className="my-1.5 line-clamp-2 text-xs leading-5 text-secondary">{c.applicability_hint || c.summary}</p>
                <div className="flex items-center gap-1.5 text-[11px] text-muted">
                  <code className="truncate">{c.node_ref}</code>
                  <CircleAlert size={12} className="ml-auto" />{c.pitfall_count} 反例
                </div>
              </button>)}
              {!items.length && <Empty>暂无结果</Empty>}
            </div>
          </>} />}
  </>;
}
