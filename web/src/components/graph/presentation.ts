import type { Schema } from "@/api/client";

export type Vertex = Schema["GraphNode"];
export type Relation = Schema["GraphEdge"];
export type Layout = "force" | "dagre";
export const palette = {
  case: ["案例", "#4F46E5"], knowledge: ["知识", "#0D9488"], pitfall: ["反例", "#E11D48"],
  problem_pattern: ["问题模式", "#D97706"], category: ["分类", "#64748B"],
  tech_entity: ["技术实体", "#0284C7"], scope: ["作用域", "#7C3AED"],
} satisfies Record<Vertex["node_type"], [string, string]>;

export const relationNames = {
  INSTANCE_OF: "模式", HAS_PITFALL: "反例", GUIDED_BY: "指引", INVOLVES_TECH: "涉及",
  BELONGS_TO_CATEGORY: "归类", SCOPED_TO: "适用", CONFLICTS_WITH: "冲突", SUPERSEDES: "取代",
} satisfies Record<Relation["edge_type"], string>;

export function repository(n: Vertex) {
  switch (n.node_type) {
    case "problem_pattern": return undefined;
    case "scope": case "category": case "tech_entity": return "bwd-kb-shared";
    default: return n.node_ref.split(":", 1)[0];
  }
}

export function curvature(edges: Relation[]) {
  const pairs = new Map<string, Relation[]>();
  for (const edge of edges) {
    const key = JSON.stringify([edge.src_ref, edge.dst_ref].sort());
    const group = pairs.get(key) ?? [];
    group.push(edge);
    pairs.set(key, group);
  }
  const offsets = new Map<string, number>();
  for (const group of pairs.values()) {
    group.forEach(({ edge_id, src_ref, dst_ref }, i) => {
      const offset = group.length === 1 ? 23 : (i - (group.length - 1) / 2) * 82;
      offsets.set(edge_id, offset * (src_ref < dst_ref ? 1 : -1));
    });
  }
  return offsets;
}

type Point = { x: number; y: number };

// Keep repository boxes disjoint even when a high-degree shared node attracts product cases.
export function separate(nodes: Vertex[], edges: Relation[], positions: Map<string, Point>, center: string, mode: Layout) {
  const groups = new Map<string, Point[]>();
  for (const n of nodes) {
    const group = repository(n) ?? "pat";
    const points = groups.get(group) ?? [];
    points.push(positions.get(n.node_ref)!);
    groups.set(group, points);
  }
  const repos = [...groups].filter(([k]) => k !== "pat").sort(([a], [b]) => a.localeCompare(b));
  // Project small force layouts onto separated lanes. Retain the simulated ordering and
  // curvature while leaving room for labels, arrows and the top-level pattern anchor.
  if (mode === "force" && repos.length === 2 && nodes.length <= 10) {
    const root = positions.get(center);
    const rootGroup = repos.find(([, points]) => root && points.includes(root));
    const patterns = groups.get("pat") ?? [];
    if (rootGroup && patterns.length <= 1 && repos.every(([, points]) => points.length <= 5)) {
      const sign = rootGroup === repos[0] ? 1 : -1;
      for (const group of repos) {
        const local = group === rootGroup;
        const side = local ? -sign : sign;
        const leaves = group[1].filter(p => p !== root).sort((a, b) => a.y - b.y);
        const span = Math.max(1, ...leaves.map(p => Math.abs(p.x - root!.x)));
        leaves.forEach((p, i) => {
          const fraction = leaves.length === 1 ? 0 : i / (leaves.length - 1) - 0.5;
          p.x = side * ((local ? 170 : 245) + 54 * Math.abs(p.x - root!.x) / span);
          p.y = fraction * Math.min(300, (leaves.length - 1) * (local ? 206 : 106));
        });
      }
      if (patterns.length) Object.assign(patterns[0], { x: sign * 118, y: -157 });
      Object.assign(root!, { x: 0, y: 0 });
      return;
    }
  }
  if (repos.length > 2) {
    const shared = repos.findIndex(([repo]) => repo === "bwd-kb-shared");
    if (shared >= 0) repos.splice(Math.floor(repos.length / 2), 0, ...repos.splice(shared, 1));
  }
  let right = -Infinity;
  for (const [, points] of repos) {
    if (mode === "force" && nodes.length > 10) compact(points);
    const delta = Number.isFinite(right) ? right + 165 - Math.min(...points.map(p => p.x)) : 0;
    for (const point of points) point.x += delta;
    right = Math.max(...points.map(p => p.x));
  }
  const docs = repos.flatMap(([, points]) => points);
  if (docs.length && groups.has("pat")) {
    const top = Math.min(...docs.map(p => p.y)) - 94;
    const patterns = groups.get("pat")!;
    const middle = (Math.min(...docs.map(p => p.x)) + right) / 2;
    const sources = new Map(edges.map(e => [positions.get(e.dst_ref), positions.get(e.src_ref)]));
    const preferred = (p: Point) => sources.get(p)?.x ?? middle;
    let previous = -Infinity;
    patterns.sort((a, b) => preferred(a) - preferred(b)).forEach(p => {
      p.y = top;
      p.x = previous = Math.max(previous + 130, preferred(p));
    });
  }
}

// Distant second-hop leaves otherwise force the whole graph into a small corner.
// Compress each repository, then separate overlapping node + caption rectangles.
function compact(points: Point[]) {
  const cols = Math.ceil(Math.sqrt(points.length));
  for (const axis of ["x", "y"] as const) {
    const values = points.map(p => p[axis]);
    const lo = Math.min(...values), hi = Math.max(...values);
    const target = axis === "x" ? (cols - 1) * 108 : (Math.ceil(points.length / cols) - 1) * 100;
    const scale = Math.min(1, Math.max(target, 80) / (hi - lo || 1));
    for (const point of points) point[axis] = (point[axis] - (hi + lo) / 2) * scale;
  }
  for (let pass = 0; pass < 36; pass++) {
    let settled = true;
    for (let i = 0; i < points.length; i++) {
      for (let j = 0; j < i; j++) {
        const a = points[i], b = points[j];
        const dx = 128 - Math.abs(a.x - b.x), dy = 88 - Math.abs(a.y - b.y);
        if (dx < 0.5 || dy < 0.5) continue;
        const axis = dx < dy ? "x" : "y";
        const shift = (a[axis] < b[axis] ? -1 : 1) * Math.min(dx, dy) / 2;
        a[axis] += shift;
        b[axis] -= shift;
        settled = false;
      }
    }
    if (settled) break;
  }
}
