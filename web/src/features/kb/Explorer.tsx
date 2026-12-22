import { useEffect, useLayoutEffect, useRef, useState, type ReactNode } from "react";
import { useQuery } from "@tanstack/react-query";
import { Link } from "react-router";
import { ArrowUpRight, Crosshair, Expand, Shrink, X } from "lucide-react";
import { RequestError, type Schema } from "@/api/client";
import { KnowledgeGraph } from "@/components/graph/KnowledgeGraph";
import { palette, relationNames, type Vertex, type Relation } from "@/components/graph/presentation";
import { Button, Empty, Failure, Loading } from "@/components/ui/controls";
import { useFilters, useWorkspace } from "@/lib/scope";
import { Document } from "./Document";

type Props = {
  center: string;
  snapshot: Schema["Snapshot"];
  snapshots: Schema["Snapshot"][];
  results: ReactNode;
  card?: Schema["Card"];
};

export function Explorer({ center, snapshot, snapshots, results, card }: Props) {
  const { api, caller, theme } = useWorkspace();
  const { params, update } = useFilters();
  const [wide, widen] = useState(false);
  const overlay = useRef<HTMLDialogElement>(null);
  useLayoutEffect(() => {
    const dialog = overlay.current;
    if (!wide || !dialog) return;
    dialog.showModal();
    return () => dialog.close();
  }, [wide]);
  const [selected, show] = useState<Vertex>();
  const [edge, inspect] = useState<Relation>();
  const hops = params.get("hops") === "2" ? 2 : 1;
  const body: Schema["HumanGraph"] = { snapshot_id: snapshot.snapshot_id, node_ref: center, hops };
  const readable = !card || (card.ai_access && ["published", "needs_review"].includes(card.status));
  const { data, error, refetch } = useQuery({
    queryKey: ["kb-graph", caller, body], queryFn: ({ signal }) => api.graph(body, signal), enabled: readable,
  });
  const origin = data?.nodes.find(n => n.node_ref === center.replace(/^shared:/, "bwd-kb-shared:"));
  const open = (node: Vertex) => { show(node); };
  const expand = (n: Vertex) => {
    inspect(undefined);
    show(undefined);
    update({ node_ref: n.node_ref, hops: "2" });
  };
  useEffect(() => {
    const escape = (event: KeyboardEvent) => {
      if (event.key === "Escape" && !event.defaultPrevented && !document.querySelector("dialog:modal")) {
        if (selected) show(undefined);
        else if (edge) inspect(undefined);
        else widen(false);
      }
    };
    window.addEventListener("keydown", escape);
    return () => window.removeEventListener("keydown", escape);
  }, [selected, edge]);

  const content = <>
    <section data-testid="main-graph" className={`card relative flex min-w-0 flex-1 flex-col ${wide ? "h-full" : "max-lg:min-h-[560px]"}`}>
      <div className="flex flex-wrap items-center gap-2 border-b px-4 py-3">
        <h2><Crosshair />关系图谱</h2>
        <code className="min-w-0 truncate text-xs text-secondary" title={center}>{center}</code>
        <div className="seg ml-auto">
          {([1, 2] as const).map(hop => <button key={hop} aria-pressed={hops === hop} onClick={() => {
            inspect(undefined); show(undefined); update({ hops: String(hop) });
          }}>{hop} 跳</button>)}
        </div>
        <Button title={wide ? "收起画布" : "展开画布"} className="icon" onClick={() => widen(!wide)}>
          {wide ? <Shrink /> : <Expand />}
        </Button>
      </div>
      {!readable && card ? <Empty>
        此条目未开放给 Agent，暂无可展示的图谱。
        <Button onClick={() => open({ node_ref: card.node_ref, title: card.title, node_type: card.node_type, aliases: [], meta: {} })}>查看条目详情</Button>
      </Empty> : error instanceof RequestError && error.status === 404 ?
        <Empty>{center.startsWith("pat:") ? "当前快照下，该问题模式没有可见的关联案例。" : "当前快照中没有可见的关联节点。"}</Empty> :
        error ? <Failure error={error} retry={refetch} /> : !data ? <Loading /> :
          <div className="min-h-0 flex-1 max-lg:h-[480px] max-lg:flex-none">
            <KnowledgeGraph nodes={data.nodes} edges={data.edges} centerNodeId={origin?.node_ref ?? center}
              layoutMode="force" theme={theme} onNodeClick={open} onNodeDoubleClick={expand} onEdgeClick={inspect} />
          </div>}
      {origin && <div className="flex items-center gap-3 border-t px-4 py-2 text-xs text-secondary">
        <span className="truncate">单击节点查看详情，双击展开两跳，单击连线查看声明</span>
        <Button className="ml-auto h-7" onClick={() => open(origin)}>查看中心节点</Button>
      </div>}
      {edge && <section aria-label="关系属性"
        className="absolute bottom-[88px] left-3 z-10 max-h-[30%] w-[min(420px,92%)] space-y-1 overflow-auto rounded-lg border border-strong bg-surface p-3 text-xs shadow-sm wrap-anywhere">
        <div className="flex items-center justify-between">
          <strong>{relationNames[edge.edge_type]} · <code>{edge.edge_type}</code></strong>
          <Button aria-label="关闭属性" className="icon size-6" onClick={() => inspect(undefined)}><X /></Button>
        </div>
        <code className="block">{edge.src_ref} → {edge.dst_ref}</code>
        <div className="text-secondary">声明文件 · <code>{edge.repo_id}/{edge.file_path}</code></div>
        <div className="text-secondary">blob_sha · <code>{edge.blob_sha}</code></div>
        <pre className="max-h-24 overflow-auto rounded bg-subtle p-2">权重 {edge.weight} · {JSON.stringify(edge.properties)}</pre>
      </section>}
    </section>
    {selected && <dialog open aria-label="节点详情"
      className="fixed inset-y-0 right-0 left-auto z-20 m-0 h-dvh max-h-none w-[588px] max-w-full overflow-y-auto border-l bg-surface text-primary shadow-sm">
      <div className="sticky top-0 z-10 flex items-center gap-2 border-b bg-surface px-5 py-3">
        <span className="size-2.5 shrink-0 rounded-full" style={{ background: palette[selected.node_type][1] }} />
        <strong>{palette[selected.node_type][0]}</strong>
        <code className="min-w-0 truncate text-xs text-secondary" title={selected.node_ref}>{selected.node_ref}</code>
        <Button aria-label="关闭详情" className="icon ml-auto" onClick={() => show(undefined)}><X /></Button>
      </div>
      <div key={selected.node_ref} className="space-y-4 p-5 wrap-anywhere">
        <h2 className="text-lg">{selected.title}</h2>
        {selected.node_type === "problem_pattern" ? <Pattern node={selected} /> :
          selected.node_type === "category" || selected.node_type === "scope" || selected.node_type === "tech_entity"
            ? <dl className="grid grid-cols-[80px_1fr] gap-4">
              <dt>词表名称</dt><dd>{selected.title}</dd>
              <dt>别名</dt><dd>{selected.aliases.join("、") || "无"}</dd>
              <dt>父级 ID</dt><dd><code>{selected.parent_id ?? "无"}</code></dd>
              <dt>属性</dt><dd><pre>{JSON.stringify(selected.meta, null, 2)}</pre></dd>
            </dl> :
            <Document node={selected} snapshot={snapshot} snapshots={snapshots}
              open={open} expand={expand} inspect={inspect} />}
      </div>
    </dialog>}
  </>;
  if (wide) return <dialog ref={overlay} aria-label="展开关系图谱" onCancel={event => {
    event.preventDefault();
    if (selected) show(undefined);
    else if (edge) inspect(undefined);
    else widen(false);
  }} className={`fixed inset-3 m-0 h-auto max-h-none w-auto max-w-none rounded-xl bg-surface text-primary backdrop:bg-black/30 ${selected ? "lg:right-[600px]" : ""}`}>
    {content}
  </dialog>;
  return <div className={`flex h-[max(520px,calc(100dvh-272px))] min-w-0 gap-4 max-lg:flex-col max-lg:h-auto ${selected ? "lg:mr-[588px]" : ""}`}>
    <section className={`flex-col overflow-hidden lg:w-[31%] max-lg:max-h-80 ${selected ? "hidden" : "card flex"}`}>
      {results}
    </section>
    {content}
  </div>;
}

function Pattern({ node }: { node: Vertex }) {
  const { params } = useFilters();
  const query = new URLSearchParams({ tab: "item", pattern_id: node.node_ref.slice(4) });
  if (node.skill_id) query.set("skill_id", node.skill_id);
  if (params.get("embed") === "1") query.set("embed", "1");
  return <>
    <p>原始模式锚点　<code>{node.node_ref.slice(4)}</code></p>
    {node.skill_id ? <>
      <p>所属 Skill　<code>{node.skill_id}</code></p>
      <p>当前状态　{node.status}　·　近四周出现 {node.occurrences_4w} 次</p>
    </> : <p className="text-secondary">当前仅可查看快照锚点</p>}
    {node.skill_id && <Link className="btn" to={"/workbench?" + query}>在工作台查看<ArrowUpRight size={15} /></Link>}
  </>;
}
