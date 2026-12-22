import { useState } from "react";
import { useMutation, useQuery, useQueryClient } from "@tanstack/react-query";
import type { ColumnDef } from "@tanstack/react-table";
import { Link } from "react-router";
import { Activity, CircleCheck, CircleMinus, GitMerge, Layers, Network, RotateCcw, Search, TriangleAlert } from "lucide-react";
import type { Schema } from "@/api/client";
import { DataTable } from "@/components/table/DataTable";
import { Button, Empty, Failure, Loading, Select } from "@/components/ui/controls";
import { useFilters, useWorkspace } from "@/lib/scope";
import { causes, Dialog, layers } from "./shared";

type Pattern = Schema["PatternView"];
const statuses: Record<Pattern["status"], [string, string]> = {
  emerging: ["新出现", "info"], persistent: ["持续", "neutral"], rising: ["上升", "warn"],
  proposed: ["已出建议", "info"], released_observing: ["发布观察中", "info"],
  resolved: ["已解决", "pass"], not_improved: ["未见改善", "warn"],
  regressed: ["复发", "danger"], ignored: ["已忽略", "neutral"],
};

function Trend({ weekly_trend: weeks = [] }: Pattern) {
  if (!weeks.length) return <span className="text-muted">暂无分析</span>;
  const max = Math.max(0, ...weeks.map(w => w.rate ?? 0)) || 1;
  const tooltip = weeks.map(w => w.week_key + "　" + w.count + " / " + w.total + "　" +
    (w.rate == null ? "无有效任务" : (w.rate * 100).toFixed(1) + "%")).join("\n");
  const y = (i: number) => 27 - 22 * (weeks[i].rate ?? 0) / max;
  return <div title={tooltip} className="flex items-center gap-3">
    <svg viewBox="0 0 84 32" className="h-8 w-20 text-brand" role="img" aria-label={tooltip}>
      {weeks.map((w, i) => {
        const x = 3 + 26 * i;
        return w.rate === null ? <path key={i} d={`M${x - 3},17h6`} stroke="var(--text-muted)" /> :
          <g key={i}>
            {i > 0 && weeks[i - 1].rate !== null &&
              <line x1={x - 26} y1={y(i - 1)} x2={x} y2={y(i)} stroke="currentColor" strokeWidth="1.8" />}
            <circle cx={x} cy={y(i)} r={2.5} fill="currentColor" />
          </g>;
      })}
    </svg>
    <b className="text-[13px]">{weeks.reduce((n, w) => n + w.count, 0)}</b>
  </div>;
}

export function Patterns({ reviewer }: { reviewer: boolean }) {
  const { api, skill, visible, caller } = useWorkspace();
  const { params, update } = useFilters();
  const cache = useQueryClient();
  const all = skill === "all";
  const ids = all ? visible.map(v => v.skill_id) : [skill];
  const target = params.get("pattern_id");
  const q = params.get("q") ?? "";
  const [input, setInput] = useState(q);
  const [category, filter] = useState("");
  const [status, choose] = useState("");
  const [offset, page] = useState(0);
  const [source, merge] = useState<Pattern>();
  const active = useQuery({ queryKey: ["active", caller, skill], queryFn: () => api.active(skill) });
  const query = (term: string) => ({
    queryKey: ["patterns", caller, ids, term],
    queryFn: async () => (await Promise.all(ids.map(id => api.patterns(id, term)))).flat()
      .sort((a, b) => b.priority_score - a.priority_score),
  });
  const catalog = useQuery(query(""));
  const result = useQuery({ ...query(q), enabled: !!q });
  const change = useMutation({
    mutationFn: (body: Schema["Merge"] | Pattern) => {
      if (all || !reviewer || body.skill_id !== skill) throw new Error("请选择同一 Skill 的模式");
      return "source_pattern_id" in body ? api.merge(body) : api.patchPattern(body.pattern_id, {
        skill_id: skill, status: body.status === "ignored" ? "persistent" : "ignored",
      });
    },
    onSuccess: async () => {
      await Promise.all(["patterns", "weekly", "kb-graph", "improvements", "problem-evidence"].map(key => cache.invalidateQueries({ queryKey: [key] })));
      merge(undefined);
    },
  });
  const error = catalog.error || result.error;
  if (error) return <Failure error={error} retry={() => { void catalog.refetch(); if (q) void result.refetch(); }} />;
  if (!catalog.data) return <Loading />;
  const library = catalog.data;
  const current = library.filter(p => !p.merged_into_pattern_id);
  const metrics = [
    ["独立模式", current.length, Layers, "text-brand"],
    ["未见改善", current.filter(p => p.status === "not_improved").length, TriangleAlert, "text-warn"],
    ["复发", current.filter(p => p.status === "regressed").length, Activity, "text-danger"],
    ["已解决", current.filter(p => p.status === "resolved").length, CircleCheck, "text-pass"],
  ] as const;
  const rows = (q ? result.data ?? [] : library).filter(p =>
    (!category || p.primary_category === category) && (!status || (!p.merged_into_pattern_id && p.status === status)) &&
    (!target || p.pattern_id === target));
  const limit = 12;
  const start = offset >= rows.length ? 0 : offset;
  const snapshot = active.data?.snapshot_id;
  // The table measures widths as percentages. Keep narrow columns below its default minimum.
  const columns: ColumnDef<Pattern>[] = [
    { header: "问题模式 / 主分类", size: 35, cell: ({ row: { original: p } }) => <>
      <button className="text-left text-[13px] font-medium hover:text-brand" onClick={() => update({
        tab:"item",pattern_id:p.pattern_id,owner_skill:p.skill_id,offset:null,
      })}>{p.title}</button>
      <div className="mt-1 flex flex-wrap items-center gap-2 text-secondary">
        <code>{p.pattern_id}</code><span>{p.primary_category}</span>
        {all && <span className="badge info font-mono">{p.skill_id}</span>}
      </div>
    </> },
    { header: "状态", size: 12, cell: ({ row: { original: p } }) => p.merged_into_pattern_id ?
      <span className="text-muted">已并入 <code>{p.merged_into_pattern_id}</code></span> :
      <span className={"badge " + statuses[p.status][1]}>{statuses[p.status][0]}</span> },
    { header: "四周占比 / 次数", size: 16, cell: ({ row }) => <Trend {...row.original} /> },
    { header: "优先分 ↓", size: 10, cell: ({ row }) => <b>{row.original.priority_score.toFixed(1)}</b> },
    { header: "归因 / 改进层", size: 13, cell: ({ row: { original: p } }) => <>
      {causes[p.attribution_type]}<div className="mt-1 text-secondary">{layers[p.improvement_layer]}</div>
    </> },
    { header: "操作", size: 14, cell: ({ row: { original: p } }) =>
      <div className="flex items-center gap-1">
        {snapshot && <Link title="知识图谱" aria-label="知识图谱" className="btn icon"
          to={"/kb?node_ref=pat:" + encodeURIComponent(p.pattern_id) + "&snapshot_id=" + encodeURIComponent(snapshot)
            + "&skill_id=" + encodeURIComponent(p.skill_id) + (params.get("embed") === "1" ? "&embed=1" : "")}>
          <Network /></Link>}
        {reviewer && !p.merged_into_pattern_id && <>
          <Button title="软合并" className="icon" disabled={change.isPending || current.length < 2}
            onClick={() => { change.reset(); merge(p); }}><GitMerge /></Button>
          {["persistent", "ignored"].includes(p.status) && <Button className="icon"
            title={p.status === "ignored" ? "恢复" : "忽略"} disabled={change.isPending} onClick={() => change.mutate(p)}>
            {p.status === "ignored" ? <RotateCcw /> : <CircleMinus />}</Button>}
        </>}
      </div> },
  ];
  const reset = () => {
    setInput(""); filter(""); choose(""); page(0); update({ q: null, pattern_id: null });
  };
  const weeks = library[0]?.weekly_trend;
  return <>
    <div className="card grid grid-cols-2 divide-x md:grid-cols-4">
      {metrics.map(([label, value, Icon, tone]) =>
        <div key={label} className="flex items-center gap-2.5 px-5 py-4 text-secondary">
          <Icon size={17} className={tone} />{label}
          <b className="ml-auto text-xl font-semibold text-primary">{value}</b>
        </div>)}
    </div>
    <section className="card overflow-hidden">
      <form className="flex flex-wrap items-center gap-2 p-4" onSubmit={e => {
        e.preventDefault(); page(0); update({ q: input.trim(), pattern_id: null });
      }}>
        <label className="field w-64"><Search size={15} />
          <input aria-label="搜索模式" className="min-w-0 flex-1 outline-none" placeholder="搜索标题、模式 ID 或分类"
            value={input} onChange={e => setInput(e.target.value)} /></label>
        <Button type="submit">搜索</Button>
        <Select aria-label="主分类" className="max-w-56" value={category} onChange={e => { filter(e.target.value); page(0); }}>
          <option value="">全部主分类</option>
          {[...new Set(library.map(p => p.primary_category))].sort().map(c => <option key={c}>{c}</option>)}
        </Select>
        <Select aria-label="模式状态" value={status} onChange={e => { choose(e.target.value); page(0); }}>
          <option value="">全部状态</option>
          {Object.entries(statuses).map(([id, [label]]) => <option key={id} value={id}>{label}</option>)}
        </Select>
        {(q || category || status || target) && <Button onClick={reset}>重置</Button>}
        <span className="ml-auto text-xs text-secondary">{all ? "各 Skill 分别统计" :
          weeks?.length ? weeks[0].week_key + " — " + weeks.at(-1)?.week_key + " · UTC" : "暂无分析周"}</span>
      </form>
      {active.error && <Failure error={active.error} retry={active.refetch} />}
      {change.error && !source && <Failure error={change.error} />}
      {q && !result.data ? <Loading /> : !rows.length ? <Empty>没有匹配的问题模式<Button onClick={reset}>清除筛选</Button></Empty> :
        <div className="[&_table]:min-w-[1000px] [&_td]:px-4 [&_td]:py-2.5 [&_th]:px-4">
          <DataTable rows={rows.slice(start, start + limit)} columns={columns.map(c => ({ ...c, minSize: 0 }))} total={rows.length} rowId={p => p.pattern_id}
            offset={start} limit={limit} onPage={page} />
        </div>}
    </section>
    {source && <Dialog title="软合并问题模式" close={() => merge(undefined)} busy={change.isPending}>
      <p><code>{source.pattern_id}</code>　{source.title}</p>
      <p className="text-secondary">历史图谱保留原 ID。合并后，任务和四周统计归入目标模式。</p>
      <form className="grid gap-3" onSubmit={e => {
        e.preventDefault();
        const id = String(new FormData(e.currentTarget).get("target"));
        if (current.some(p => p.skill_id === skill && p.pattern_id === id && id !== source.pattern_id))
          change.mutate({ skill_id: skill, source_pattern_id: source.pattern_id, target_pattern_id: id });
      }}>
        <Select aria-label="目标模式" name="target" required defaultValue="">
          <option value="" disabled>选择同一 Skill 的目标模式</option>
          {current.filter(p => p.pattern_id !== source.pattern_id && p.skill_id === skill)
            .map(p => <option key={p.pattern_id} value={p.pattern_id}>{p.pattern_id} · {p.title}</option>)}
        </Select>
        {change.error && <Failure error={change.error} />}
        <Button type="submit" className="primary justify-self-end" disabled={change.isPending}>确认合并</Button>
      </form>
    </Dialog>}
  </>;
}
