import { useEffect, useRef } from "react";
import { init, use, type EChartsCoreOption } from "echarts/core";
import { BarChart, HeatmapChart, LineChart } from "echarts/charts";
import { GridComponent, TooltipComponent, VisualMapComponent } from "echarts/components";
import { CanvasRenderer } from "echarts/renderers";
import { useWorkspace } from "@/lib/scope";

use([GridComponent, TooltipComponent, VisualMapComponent, HeatmapChart, LineChart, BarChart, CanvasRenderer]);

export function EChartBox({ label, options, height }: {
  label: string;
  options: (css: CSSStyleDeclaration) => EChartsCoreOption;
  height: number;
}) {
  const root = useRef<HTMLDivElement>(null);
  const { theme } = useWorkspace();
  useEffect(() => {
    const element = root.current!;
    const css = getComputedStyle(element);
    const color = (key: string) => css.getPropertyValue("--" + key).trim();
    const chart = init(element, {
      textStyle: { color: color("text-secondary"), fontFamily: css.fontFamily },
      valueAxis: { splitLine: { lineStyle: { color: color("border-subtle") } } },
      bar: { itemStyle: { borderRadius: 4 } },
    });
    chart.setOption({
      animation: false,
      tooltip: {
        confine: true, backgroundColor: color("bg-surface"), borderColor: color("border-strong"),
        textStyle: { color: color("text-primary"), fontSize: 12 },
        extraCssText: "font-variant-numeric:tabular-nums;box-shadow:none",
      },
      ...options(css),
    });
    const observer = new ResizeObserver(() => chart.resize());
    observer.observe(element);
    return () => { observer.disconnect(); chart.dispose(); };
  }, [theme, options]);
  return <div ref={root} role="img" aria-label={label} style={{ height }} />;
}
