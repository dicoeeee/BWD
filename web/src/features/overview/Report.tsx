import { CircleCheck, CircleX, GitCompareArrows, ListOrdered, Repeat2, ShieldAlert, Zap } from "lucide-react";
import type { Schema } from "@/api/client";
import { Link } from "react-router";
import { useFilters, useWorkspace } from "@/lib/scope";
import { Empty } from "@/components/ui/controls";
import { percent } from "./weekly";
import { Signals } from "./Signals";

const metrics = [
  ["outer_success", "最终外验成功率", CircleCheck, "pass"],
  ["single_round_clean_pass", "单轮净通过率", Zap, "brand"],
  ["multi_round_outer_success", "多轮最终成功率", Repeat2, "info"],
  ["round1_outer_fail", "首轮外验失败率", CircleX, "danger"],
  ["round1_local_pass_outer_fail", "首轮本地通过外验失败率", ShieldAlert, "warn"],
] as const;

function Measure({ value }: { value: Schema["Ratio"] }) {
  return <span className="inline-flex items-baseline gap-2 whitespace-nowrap">
    <strong>{percent(value)}</strong>
    <span className="text-xs text-muted">{value.numerator} / {value.denominator}</span>
  </span>;
}

function Patterns({ rows, week }: { rows: Schema["PatternView"][]; week: string | null }) {
  const {params}=useFilters();
  const {skill}=useWorkspace();
  const source=new URLSearchParams(params);
  source.set("skill_id",skill);
  if(week)source.set("week_key",week);
  return <section className="card">
    <div className="panel-head"><h2><ListOrdered />优先问题模式</h2><span className="text-xs text-muted">近 4 周次数</span></div>
    {!rows.length && <Empty>本周暂无优先问题模式</Empty>}
    <ol className="max-h-[292px] overflow-y-auto px-5">
      {rows.map((row, i) => <li key={JSON.stringify([row.skill_id, row.pattern_id])}
        className="flex h-[57px] items-center gap-3 border-t">
        <span className={`grid size-6 shrink-0 place-items-center rounded-md text-xs font-semibold
          ${i < 3 ? "bg-brand/10 text-brand" : "bg-subtle text-secondary"}`}>{i + 1}</span>
        <div className="min-w-0 flex-1">
          <Link className="block truncate font-medium hover:text-brand" title={row.title} to={"/workbench?"+new URLSearchParams({
            tab:"item", skill_id:skill, owner_skill:row.skill_id, pattern_id:row.pattern_id, from:"weekly", weekly_query:source.toString(),
            ...(week?{week_key:week}:{}), ...(params.get("embed")==="1"?{embed:"1"}:{})
          })}>{row.title}</Link>
          <div className="mt-1 truncate text-[11px] text-muted" title={row.skill_id}>
            <code>{row.pattern_id}</code> · {row.primary_category} · 优先级 {row.priority_score.toFixed(1)}
          </div>
        </div>
        <strong className="text-sm">{row.occurrences_4w}</strong>
      </li>)}
    </ol>
  </section>;
}

export function Report({ data, release }: { data: Schema["Overview"]; release?: string }) {
  const excluded = data.excluded_counts;
  return <>
    <div className="grid gap-3 sm:grid-cols-2 xl:grid-cols-5">
      {metrics.map(([key, name, Icon, tone]) => <section key={key} data-testid={key} className="card p-4">
        <div className="mb-2.5 flex items-center justify-between gap-1 text-secondary">
          {name}<Icon size={17} className={tone === "brand" ? "text-brand" : undefined}
            style={tone !== "brand" ? { color: `var(--status-${tone})` } : undefined} />
        </div>
        <div className="text-[27px] leading-8 tracking-tight"><Measure value={data.kpis[key]} /></div>
      </section>)}
    </div>
    {data.task_count === 0 ? <div className="card"><Empty>本周没有符合条件的任务</Empty></div> :
      <div className="grid gap-4 lg:grid-cols-[1.22fr_1fr]">
        <Signals data={data.signal_distribution} /><Patterns rows={data.top_patterns} week={data.week_key} />
      </div>}
    <section className="card overflow-hidden">
      <div className="panel-head">
        <h2><GitCompareArrows />发布版本对比</h2>
        <span className="text-xs text-muted">本周全部版本 · 不受分类和发布筛选影响</span>
      </div>
      {data.release_comparison.length ? <div className="overflow-x-auto">
        <table className="w-full whitespace-nowrap text-xs">
          <thead><tr><th>发布 ID</th><th>任务数</th>
            {metrics.slice(0, 4).map(([key, name]) => <th key={key}>{name}</th>)}
          </tr></thead>
          <tbody>{data.release_comparison.map(row => <tr key={JSON.stringify(row.release_id)}
            className={release === row.release_id ? "bg-brand/5" : ""}>
            <td><code>{row.release_id ?? "发布前"}</code></td><td>{row.task_count}</td>
            {metrics.slice(0, 4).map(([key]) => <td key={key}><Measure value={row.kpis[key]} /></td>)}
          </tr>)}</tbody>
        </table>
      </div> : <Empty>本周暂无发布数据</Empty>}
    </section>
    <div className="flex flex-wrap items-center gap-x-5 gap-y-2 text-xs text-secondary">
      <span>排除率　<Measure value={data.kpis.excluded} /></span>
      <span>基础设施 {excluded.infra ?? 0}　权限 {excluded.permission ?? 0}　Flaky {excluded.flaky ?? 0}</span>
      <span className="ml-auto">已抽检样本准确率　<Measure value={data.attribution_accuracy} /></span>
    </div>
  </>;
}
