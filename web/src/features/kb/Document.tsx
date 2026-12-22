import { Suspense, useState } from "react";
import { useQuery } from "@tanstack/react-query";
import { TriangleAlert } from "lucide-react";
import type { Schema } from "@/api/client";
import { KnowledgeGraph } from "@/components/graph/KnowledgeGraph";
import type { Relation, Vertex } from "@/components/graph/presentation";
import { MarkdownViewer } from "@/components/markdown/MarkdownViewer";
import { GitDiffPanel } from "@/components/diff/GitDiffPanel";
import { Button, Failure, Loading, Select } from "@/components/ui/controls";
import { useWorkspace } from "@/lib/scope";
import { EditPanel, Governance } from "./Governance";

type Props = {
  node: Vertex;
  snapshot: Schema["Snapshot"];
  snapshots: Schema["Snapshot"][];
  open: (node: Vertex) => void;
  expand: (node: Vertex) => void;
  inspect: (edge: Relation) => void;
};

const stripMetadata = (markdown: string) => markdown.replace(/^---[ \t]*\r?\n[\s\S]*?\n---[ \t]*(?:\r?\n|$)/, "");

export function PinnedSource({ snapshot, nodeRef }: { snapshot: Schema["Snapshot"]; nodeRef: string }) {
  const { api, caller } = useWorkspace();
  const [repo, id] = nodeRef.split(":");
  const valid = !!id && nodeRef === repo + ":" + id && Object.hasOwn(snapshot.repo_commits, repo);
  const result = useQuery({ queryKey: ["kb-item", caller, snapshot.snapshot_id, nodeRef], enabled: valid,
    queryFn: ({ signal }) => api.item({ repo_id: repo, node_id: id }, snapshot.snapshot_id, signal) });
  if (!valid) return <p>该快照中没有可读取的案例引用。</p>;
  if (result.error) return <Failure error={result.error} retry={result.refetch}/>;
  if (!result.data) return <Loading/>;
  const item = result.data;
  const lines = stripMetadata(item.markdown).trimStart().split("\n");
  if (lines[0].replace(/^#\s+/, "").trim() === item.title) lines.shift();
  return <section aria-label="案例原文" className="card space-y-3 p-5">
    <h2>{item.title}</h2>
    <p className="text-xs text-secondary"><code>{item.node_ref}</code>　知识快照 <code>{item.snapshot_id}</code></p>
    <MarkdownViewer text={lines.join("\n") || item.summary}/>
  </section>;
}

export function Document({ node, snapshot, snapshots, open, expand, inspect }: Props) {
  const { api, caller, theme } = useWorkspace();
  const sep = node.node_ref.indexOf(":");
  const path = { repo_id: node.node_ref.slice(0, sep), node_id: node.node_ref.slice(sep + 1) };
  const { data: item, error, refetch } = useQuery({
    queryKey: ["kb-item", caller, snapshot.snapshot_id, node.node_ref],
    queryFn: ({ signal }) => api.item(path, snapshot.snapshot_id, signal),
  });
  const [tab, setTab] = useState("结构化卡片");
  const [edited, save] = useState<Schema["GitCommitReceipt"]>();
  if (error) return <Failure error={error} retry={refetch} />;
  if (!item) return <Loading />;
  const { graph } = item;
  const pitfalls = graph.edges.filter(e => e.src_ref === node.node_ref && e.edge_type === "HAS_PITFALL")
    .map(e => graph.nodes.find(n => n.node_ref === e.dst_ref)!);
  const body = stripMetadata(item.markdown);
  const pins = [...new Set(snapshots.map(s => s.repo_commits[item.repo_id]?.commit_sha).filter(Boolean))];
  return <>
    <div className="space-y-1 text-xs text-secondary">
      <code>{item.file_path}</code>
      <div>Git blob　<code>{item.blob_sha}</code></div>
    </div>
    <div className="seg w-fit">
      {["结构化卡片", "Agent 原文", "历史 Diff", "编辑候选"].map(t =>
        <button key={t} aria-pressed={t === tab} onClick={() => setTab(t)}>{t}</button>)}
    </div>
    {tab === "结构化卡片" && <>
      {(pitfalls.length > 0 || item.node_type === "pitfall") &&
        <div className="space-y-1 rounded-lg bg-warn-bg p-3 text-warn">
          <strong className="flex items-center gap-2"><TriangleAlert size={16} />失败反例 · 避免重复尝试</strong>
          {pitfalls.map(p => <button key={p.node_ref} className="block underline" onClick={() => open(p)}>{p.title}</button>)}
          {item.node_type === "pitfall" && <p>{item.summary}</p>}
        </div>}
      <MarkdownViewer text={body} />
      {graph.nodes.length > 0 && <div className="overflow-hidden rounded-lg border">
        <h2 className="border-b p-3">一跳关联</h2>
        <div className="h-72"><KnowledgeGraph compact nodes={graph.nodes} edges={graph.edges}
          centerNodeId={node.node_ref} layoutMode="force" theme={theme}
          onNodeClick={open} onNodeDoubleClick={expand} onEdgeClick={inspect} /></div>
      </div>}
    </>}
    {tab === "Agent 原文" && <AgentPreview item={item} snapshot={snapshot} />}
    {tab === "历史 Diff" && <History item={item} commits={pins} base={snapshot.repo_commits[item.repo_id].commit_sha} edited={edited} />}
    <div hidden={tab !== "编辑候选"}><EditPanel item={item} snapshots={snapshots} onSaved={save} /></div>
    <Governance item={item} snapshot={snapshot} />
  </>;
}

function AgentPreview({ item, snapshot }: { item: Schema["Item"]; snapshot: Schema["Snapshot"] }) {
  const { api, caller } = useWorkspace();
  const [product, choose] = useState("");
  const products = Object.keys(snapshot.repo_commits).filter(repo => repo !== "bwd-kb-shared")
    .map(repo => repo.replace(/^bwd-kb-/, "")).sort();
  const { repo_id, node_id, snapshot_id } = item;
  const scoped = useQuery({
    queryKey: ["kb-preview", caller, snapshot_id, item.node_ref, product],
    enabled: !!product,
    queryFn: ({ signal }) => api.item({ repo_id, node_id }, snapshot_id, signal, product),
  });
  const preview = product ? scoped.data : item;
  return <>
    <div className="flex flex-wrap items-center justify-between gap-2 text-xs">
      <span className="badge info">Agent Markdown 预览 · 只读</span>
      {item.agent_product === null && products.length > 0 ?
        <label className="flex items-center gap-2">产品视角
          <Select aria-label="Agent 产品视角" value={product} onChange={e => choose(e.target.value)}>
            <option value="">仅公共仓</option>
            {products.map(p => <option key={p} value={p}>{p} + 公共仓</option>)}
          </Select>
        </label> :
        <span>产品视角 · {item.agent_product ? item.agent_product + " + 公共仓" : "仅公共仓"}</span>}
    </div>
    {product && scoped.error ? <Failure error={scoped.error} retry={scoped.refetch} /> :
      !preview ? <Loading /> : <pre className="rounded-lg bg-subtle p-4 text-xs leading-5">
        {preview.agent_markdown ?? "当前视角下，该条目对 Agent 不可见。"}
      </pre>}
  </>;
}

function History({ item, commits, base, edited }: {
  item: Schema["Item"]; commits: string[]; base: string; edited?: Schema["GitCommitReceipt"];
}) {
  const { api, caller } = useWorkspace();
  const [from, left] = useState(edited ? base : commits.find(s => s !== base) ?? "");
  const [to, right] = useState(edited?.commit_sha ?? base);
  const [pair, compare] = useState<Pick<Schema["ItemDiff"], "from_sha" | "to_sha">>();
  const { repo_id, node_id } = item;
  const changes = useQuery({ queryKey: ["kb-diff", caller, repo_id, node_id, pair], enabled: !!pair,
    queryFn: () => api.diff({ repo_id, node_id }, pair!) });
  const valid = (sha: string) => /^(?:[0-9a-f]{40}|[0-9a-f]{64})$/.test(sha);
  return <>
    <p className="text-xs text-secondary">使用两个完整 Git 提交 SHA 对比文件。这里的版本选择不会更改编辑基线。</p>
    <datalist id="kb-commits">{commits.map(c => <option key={c}>{c}</option>)}</datalist>
    <label className="block">起始提交<input className="field mt-1 w-full font-mono text-xs" list="kb-commits"
      value={from} onChange={e => { left(e.target.value); compare(undefined); }} /></label>
    <label className="block">目标提交<input className="field mt-1 w-full font-mono text-xs" list="kb-commits"
      value={to} onChange={e => { right(e.target.value); compare(undefined); }} /></label>
    <Button disabled={!valid(from) || !valid(to)} onClick={() => compare({ from_sha: from, to_sha: to })}>对比提交</Button>
    {changes.error ? <Failure error={changes.error} retry={changes.refetch} /> : changes.isLoading ? <Loading /> :
      changes.data && (changes.data.diff ? <Suspense fallback={<Loading />}>
        <GitDiffPanel text={changes.data.diff} repoId={repo_id} />
      </Suspense> : <p>两个提交的文件内容相同。</p>)}
  </>;
}
