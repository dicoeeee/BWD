import { lazy, Suspense, useCallback, useMemo, useState } from "react";
import { ChartNoAxesColumn } from "lucide-react";
import type { Schema } from "@/api/client";

import { Empty, Loading } from "@/components/ui/controls";

const EChartBox = lazy(() => import("@/components/charts/EChartBox").then(m => ({ default: m.EChartBox })));

const names: Record<string, string> = {
  SINGLE_ROUND_CLEAN_PASS: "单轮净通过", LOCAL_PASS_OUTER_FAIL: "本地通过外验失败",
  FAKE_FIX_RULE_TRIGGERED: "疑似假修复", MANIFEST_ERROR: "清单错误", TIMEOUT_FAIL: "超时失败",
  TIMEOUT_SUCCESS: "超时后成功", MULTI_ROUND_SUCCESS: "多轮成功", STD_FLOW_TO_ADVISED: "标准流程转建议",
  UNRESOLVED: "未解决", POLICY_EXPECTED_HANDOFF: "按策略转交",
};
function display(tag: string) {
  const [base, round] = tag.split("@");
  return (names[base] ?? base) + (round ? "  @" + round : "");
}

export function Signals({ data }: { data: Schema["SignalCount"][] }) {
  const [byCategory, setByCategory] = useState(false);
  const rows = useMemo(() => {
    const counts = new Map<string, number>();
    for (const s of data) {
      const key = byCategory ? s.primary_category : s.signal_tag;
      counts.set(key, (counts.get(key) ?? 0) + s.count);
    }
    return [...counts].sort((a, b) => b[1] - a[1]);
  }, [data, byCategory]);
  const options = useCallback((css: CSSStyleDeclaration) => {
    const color = (token: string) => css.getPropertyValue("--" + token).trim();
    return {
      grid: { left: byCategory ? 198 : 193, right: 44, top: 8, bottom: 30 },
      xAxis: {
        type: "value", minInterval: 1, splitNumber: 4,
        axisLabel: { color: color("text-muted"), fontSize: 11 },
        splitLine: { lineStyle: { type: "dashed", color: color("border-subtle") } },
      },
      yAxis: {
        type: "category", inverse: true, data: rows.map(([tag]) => tag),
        axisLabel: { interval: 0, color: color("text-secondary"), margin: 12,
          formatter: byCategory ? undefined : display, width: byCategory ? 178 : 176, overflow: "truncate" },
        axisTick: { show: false }, axisLine: { show: false },
      },
      series: [{
        name: "信号数", type: "bar", barWidth: 13, itemStyle: { borderRadius: [0, 4, 4, 0] },
        label: { show: true, position: "right", distance: 8, color: color("text-primary") },
        data: rows.map(([tag, value]) => ({
          value, itemStyle: { color: color(tag.includes("@round") ? "status-info" : "accent-brand") },
        })),
      }],
    };
  }, [rows, byCategory]);
  const total = rows.reduce((n, [, count]) => n + count, 0);
  return <section className="card">
    <div className="panel-head">
      <h2><ChartNoAxesColumn />信号分布 <small className="text-xs font-normal text-muted">{total} 条</small></h2>
      <div className="seg">
        <button aria-pressed={!byCategory} onClick={() => setByCategory(false)}>按标签</button>
        <button aria-pressed={byCategory} onClick={() => setByCategory(true)}>按分类</button>
      </div>
    </div>
    {total ? <div className="max-h-[278px] overflow-y-auto">
      <Suspense fallback={<Loading />}><EChartBox height={Math.max(256, 38 + rows.length * 21)} options={options}
        label={rows.map(([tag, count]) => tag + " × " + count).join("，")} /></Suspense>
    </div> : <Empty>当前范围内没有信号</Empty>}
    <p className="px-5 pt-2 pb-4 text-xs text-muted">同一任务可包含多个信号，轮次标签分别计数。</p>
  </section>;
}
