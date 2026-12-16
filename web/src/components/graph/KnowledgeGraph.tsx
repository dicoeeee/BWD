import { useEffect, useRef, useState } from "react";
import { DagreLayout, ForceLayout, Graph, type IElementEvent, type GraphData } from "@antv/g6";
import { Maximize, Minus, Plus } from "lucide-react";
import { Button, Select } from "@/components/ui/controls";
import type { Theme } from "@/lib/scope";
import {
  curvature, palette, relationNames, repository, separate, type Layout, type Vertex, type Relation,
} from "./presentation";

type Props = {
  nodes: Vertex[];
  edges: Relation[];
  centerNodeId: string;
  layoutMode: Layout;
  theme: Theme;
  onNodeClick: (node: Vertex) => void;
  onNodeDoubleClick: (node: Vertex) => void;
  onEdgeClick: (edge: Relation) => void;
  compact?: boolean;
};

async function layout(nodes: Vertex[], edges: Relation[], center: string, mode: Layout) {
  const others = nodes.filter(n => n.node_ref !== center);
  const data = {
    nodes: nodes.map(n => {
      if (n.node_ref === center) return { id: center, x: 360, y: 240 };
      const angle = (others.indexOf(n) + 0.5) * 2 * Math.PI / others.length + Math.PI / 2;
      return { id: n.node_ref, x: 360 + Math.cos(angle) * 220, y: 240 + Math.sin(angle) * 160 };
    }),
    edges: edges.map(e => ({ id: e.edge_id, source: e.src_ref, target: e.dst_ref })),
  };
  const algorithm = mode === "dagre"
    ? new DagreLayout({ rankdir: "LR", ranksep: 105, nodesep: 40, nodeSize: [110, 56] })
    : new ForceLayout({ width: 720, height: 480, nodeSize: 130, linkDistance: 178, gravity: 4,
        preventOverlap: true, maxIteration: 220 });
  const points = new Map<string, { x: number; y: number }>();
  try {
    const done = algorithm.execute(data);
    if (algorithm instanceof ForceLayout) {
      // Settle synchronously, without publishing intermediate frames.
      algorithm.stop();
      algorithm.tick(220);
    } else await done;
    algorithm.forEachNode(({ id, x, y }) => points.set(String(id), { x, y }));
    separate(nodes, edges, points, center, mode);
    return points;
  } finally {
    algorithm.destroy();
  }
}

type Mark = { id: string; label: string; edge: boolean; x: number; y: number };
const types = Object.keys(palette) as Vertex["node_type"][];

export function KnowledgeGraph(props: Props) {
  const { nodes, edges, centerNodeId, layoutMode, theme, compact } = props;
  const host = useRef<HTMLDivElement>(null);
  const instance = useRef<Graph | null>(null);
  const actions = useRef(props);
  useEffect(() => { actions.current = props; });
  const [mode, setMode] = useState(layoutMode);
  const [hidden, hide] = useState<Vertex["node_type"][]>([]);
  const [marks, setMarks] = useState<Mark[]>([]);
  const [failed, fail] = useState(false);
  useEffect(() => { setMode(layoutMode); }, [layoutMode]);

  useEffect(() => {
    const container = host.current!;
    const mount = document.createElement("div");
    container.appendChild(mount);
    let disposed = false, drawing = false, graph: Graph | undefined;
    let timer: number | undefined;
    let observer: ResizeObserver | undefined;
    setMarks([]);
    fail(false);
    const visible = nodes.filter(n => !hidden.includes(n.node_type));
    const index = new Map(visible.map(n => [n.node_ref, n]));
    const links = edges.filter(e => index.has(e.src_ref) && index.has(e.dst_ref));
    const offsets = curvature(links);
    const styles = getComputedStyle(container);
    const token = (name: string) => styles.getPropertyValue("--" + name).trim();

    const select = (n: Vertex) => {
      const adjacent = links.filter(e => e.src_ref === n.node_ref || e.dst_ref === n.node_ref);
      const near = new Set(adjacent.flatMap(e => [e.edge_id, e.src_ref, e.dst_ref]));
      const states: Record<string, string[]> = {};
      for (const id of [...index.keys(), ...offsets.keys()]) {
        states[id] = id === n.node_ref ? ["focus"] : near.has(id) ? ["near"] : ["faint"];
      }
      void graph?.setElementState(states, false);
      actions.current.onNodeClick(n);
    };

    async function render() {
      await document.fonts.ready;
      if (disposed || !visible.length) return;
      const points = await layout(visible, links, centerNodeId, mode);
      if (disposed) return;
      const repos = [...new Set(visible.map(repository).filter(r => r !== undefined))];
      const data: GraphData = {
        combos: repos.map(id => ({ id, style: { labelText: id } })),
        nodes: visible.map(n => {
          const id = n.node_ref, focus = id === centerNodeId;
          const [, color] = palette[n.node_type];
          const title = [...n.title];
          return { id, combo: repository(n), style: {
            ...points.get(id), size: focus ? 43.2 : 32, fill: color,
            lineWidth: focus ? 2.5 : 1.5, stroke: focus ? token("accent-brand") : token("bg-surface"),
            halo: focus, haloStroke: color, haloStrokeOpacity: 0.16, haloLineWidth: 10,
            labelText: title.length > 10 ? title.slice(0, 9).join("").trim() + "…" : n.title,
            labelOffsetY: n.node_type === "problem_pattern" ? -5 : 5,
            labelFontWeight: focus ? 600 : 450, labelPlacement: n.node_type === "problem_pattern" ? "top" : "bottom",
            iconText: n.node_type === "pitfall" ? "!" : palette[n.node_type][0].slice(0, 1),
            iconFill: "#fff", iconFontSize: focus ? 16 : 13, iconFontWeight: 600,
          } };
        }),
        edges: links.map(e => {
          const kind = e.edge_type;
          const stroke = kind === "CONFLICTS_WITH" ? "#DC2626" : kind === "SUPERSEDES" ? "#D97706" :
            kind === "HAS_PITFALL" ? palette.pitfall[1] : token("text-muted");
          return { id: e.edge_id, source: e.src_ref, target: e.dst_ref, style: {
            stroke, curveOffset: offsets.get(e.edge_id), labelText: relationNames[kind],
            labelFill: stroke === token("text-muted") ? token("text-secondary") : stroke,
            lineDash: kind === "CONFLICTS_WITH" || kind === "SUPERSEDES" ? [5, 4] : undefined,
          } };
        }),
      };
      const surface = token("bg-surface");
      const g = graph = new Graph({
        container: mount, canvas: { enableMultiLayer: false }, width: container.clientWidth, height: container.clientHeight, data,
        theme, animation: false, padding: compact ? 8 : 16, zoomRange: [0.05, 3],
        behaviors: ["drag-canvas", "zoom-canvas", { type: "hover-activate", degree: 0 }],
        combo: { type: "rect", style: {
          padding: [36, 26, 22, 26], radius: 18, fill: token("accent-brand"), fillOpacity: 0.035,
          stroke: token("text-muted"), strokeOpacity: 0.55, lineDash: [5, 5], lineWidth: 1,
          labelPlacement: "top-left", labelTextAlign: "left", labelOffsetX: 13, labelOffsetY: 22,
          labelFontFamily: "Menlo, monospace", labelFontSize: 11, labelFill: token("text-secondary"),
        } },
        node: { type: "circle", style: {
          cursor: "pointer", labelFill: token("text-primary"), labelFontSize: 12,
          labelBackground: true, labelBackgroundFill: surface, labelPadding: [2, 4],
        }, state: { active: { halo: true }, focus: { halo: true, lineWidth: 3 },
          near: { halo: true }, faint: { opacity: 0.3 } } },
        edge: { type: "quadratic", style: {
          cursor: "pointer", lineWidth: 1.3, endArrow: true, endArrowSize: 6, increasedLineWidthForHitTesting: 10,
          labelFontSize: 10, labelAutoRotate: false, labelOffsetY: 0, labelOffsetX: 0,
          labelBackground: true, labelBackgroundFill: surface, labelBackgroundRadius: 6, labelPadding: [2, 4],
        }, state: { near: { lineWidth: 2 }, faint: { opacity: 0.2 }, active: { lineWidth: 2.5 } } },
      });
      drawing = true;
      try {
        await g.render();
        if (disposed) return;
        const measure = () => {
          if (disposed) return;
          const xy = (id: string) => g.getViewportByCanvas(g.getElementPosition(id));
          const next: Mark[] = g.getNodeData().map(({ id }) => {
            const [x, y] = xy(id);
            return { id, x, y, edge: false, label: index.get(id)!.title };
          });
          for (const { id, source, target } of g.getEdgeData()) {
            const [a, b] = xy(source), [c, d] = xy(target);
            const factor = offsets.get(id!)! * g.getZoom() / (2 * (Math.hypot(c - a, d - b) || 1));
            next.push({ id: id!, edge: true, label: links.find(e => e.edge_id === id)!.edge_type,
              x: (a + c) / 2 + (d - b) * factor, y: (b + d) / 2 - (c - a) * factor });
          }
          setMarks(next);
        };
        await g.fitView({}, false);
        if (disposed) return;
        measure();
        instance.current = g;
        g.on("aftertransform", measure);
        g.on("node:pointerenter", (event: IElementEvent) => { container.title = index.get(event.target.id)!.title; });
        g.on("node:pointerleave", () => { container.title = ""; });
        g.on("node:click", (event: IElementEvent) => {
          window.clearTimeout(timer);
          timer = window.setTimeout(() => select(index.get(event.target.id)!), 225);
        });
        g.on("node:dblclick", (event: IElementEvent) => {
          window.clearTimeout(timer);
          actions.current.onNodeDoubleClick(index.get(event.target.id)!);
        });
        g.on("edge:click", (event: IElementEvent) => {
          actions.current.onEdgeClick(links.find(e => e.edge_id === event.target.id)!);
        });
        observer = new ResizeObserver(() => {
          if (disposed || !container.clientWidth || !container.clientHeight) return;
          g.resize(container.clientWidth, container.clientHeight);
          void g.fitView({}, false).then(measure);
        });
        observer.observe(container);
      } finally {
        drawing = false;
        if (disposed) g.destroy();
      }
    }

    void render().catch(() => { if (!disposed) fail(true); });
    return () => {
      disposed = true;
      observer?.disconnect();
      window.clearTimeout(timer);
      instance.current = null;
      // Detach immediately. Destroy after an in-flight render finishes using its own canvas.
      mount.remove();
      if (!drawing) graph?.destroy();
    };
  }, [nodes, edges, centerNodeId, theme, mode, hidden, compact]);

  return <div className="flex h-full min-h-0 flex-col">
    {!compact && <div className="flex flex-wrap items-center justify-between gap-2 border-b px-4 py-2">
      <span className="text-xs text-secondary">{nodes.length} 个节点 · {edges.length} 条关系</span>
      <div className="flex items-center gap-1">
        <Button className="icon" title="适应画布" onClick={() => instance.current?.fitView({}, false)}><Maximize /></Button>
        <Button className="icon" title="放大" onClick={() => instance.current?.zoomBy(1.2, false)}><Plus /></Button>
        <Button className="icon" title="缩小" onClick={() => instance.current?.zoomBy(1 / 1.2, false)}><Minus /></Button>
        <Select aria-label="布局" value={mode} onChange={e => setMode(e.target.value as Layout)}>
          <option value="force">Force 力导向</option><option value="dagre">Dagre 层次</option>
        </Select>
      </div>
    </div>}
    <div className="relative min-h-0 flex-1 overflow-hidden" style={{
      backgroundImage: "radial-gradient(var(--border-subtle) 0.8px, transparent 0.8px)", backgroundSize: "18px 18px",
    }}>
      <div className="absolute inset-0" ref={host} data-settled={marks.length > 0} />
      {failed && <p role="alert" className="absolute inset-5">图谱绘制失败，请重新选择布局。</p>}
      {!failed && hidden.length > 0 && nodes.every(n => hidden.includes(n.node_type)) &&
        <p className="absolute inset-5">已隐藏全部节点，请点击图例恢复。</p>}
      <div className="sr-only focus-within:not-sr-only focus-within:absolute focus-within:bg-surface">
        {marks.map(m => <button key={m.id} data-node-ref={m.edge ? undefined : m.id}
          data-edge-id={m.edge ? m.id : undefined} data-x={m.x} data-y={m.y} onClick={() => m.edge
            ? props.onEdgeClick(edges.find(e => e.edge_id === m.id)!)
            : props.onNodeClick(nodes.find(n => n.node_ref === m.id)!)}>
          {m.label} · {m.id}
        </button>)}
      </div>
    </div>
    {!compact && <div className="flex flex-wrap justify-center gap-x-4 gap-y-2 border-t p-3">
      {types.map(t => <button key={t} className="flex items-center gap-1.5 text-xs text-secondary"
        style={{ opacity: hidden.includes(t) ? 0.4 : 1 }} aria-pressed={!hidden.includes(t)}
        onClick={() => hide(hidden.includes(t) ? hidden.filter(h => h !== t) : [...hidden, t])}>
        <span className="size-2.5 rounded-full" style={{ background: palette[t][1] }} />{palette[t][0]}
      </button>)}
    </div>}
  </div>;
}
