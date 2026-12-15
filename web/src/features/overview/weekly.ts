import type { Schema } from "@/api/client";
import type { Scope } from "@/lib/scope";

type Report = Schema["Overview"];
type Ratios = Schema["WeeklyKpis"];

function ratio(items: Schema["Ratio"][]): Schema["Ratio"] {
  const numerator = items.reduce((n, v) => n + v.numerator, 0);
  const denominator = items.reduce((n, v) => n + v.denominator, 0);
  return { numerator, denominator, rate: denominator ? numerator / denominator : null };
}

function totals(rows: Pick<Report, "task_count" | "kpis">[]) {
  const keys = Object.keys(rows[0].kpis) as (keyof Ratios)[];
  const kpis = Object.fromEntries(keys.map(key =>
    [key, ratio(rows.map(row => row.kpis[key]))])) as Ratios;
  return { kpis, task_count: rows.reduce((n, row) => n + row.task_count, 0) };
}

function merge(rows: Report[], week: string | null, weeks: string[]): Report {
  const releases = new Map<string | null, Schema["ReleaseSummary"][]>();
  const signals = new Map<string, Schema["SignalCount"]>();
  const excluded: Record<string, number> = {};
  for (const row of rows) {
    if (row.week_key !== week) throw new Error("周报统计周期不一致");
    for (const r of row.release_comparison) {
      releases.set(r.release_id, [...releases.get(r.release_id) ?? [], r]);
    }
    for (const s of row.signal_distribution) {
      const key = JSON.stringify([s.primary_category, s.signal_tag]);
      signals.set(key, { ...s, count: s.count + (signals.get(key)?.count ?? 0) });
    }
    for (const [k, n] of Object.entries(row.excluded_counts)) excluded[k] = (excluded[k] ?? 0) + n;
  }
  return {
    ...totals(rows), available_weeks: weeks, week_key: week, excluded_counts: excluded,
    release_comparison: Array.from(releases, ([release_id, items]) => ({ release_id, ...totals(items) })),
    signal_distribution: [...signals.values()],
    attribution_accuracy: { label: rows[0].attribution_accuracy.label,
      ...ratio(rows.map(r => r.attribution_accuracy)) },
    top_patterns: rows.flatMap(r => r.top_patterns).sort((a, b) =>
      b.priority_score - a.priority_score || a.pattern_id.localeCompare(b.pattern_id)).slice(0, 8),
  };
}

export async function weekly({ api, skill, visible }: Scope, week_key: string | null,
  primary_category?: string, release_id?: string) {
  const ids = skill === "all" ? visible.map(v => v.skill_id) : [skill];
  const get = (skill_id: string, week_key: string | null) =>
    api.weekly({ skill_id, week_key, primary_category, release_id });
  const initial = await Promise.all(ids.map(id => get(id, week_key)));
  const weeks = [...new Set(initial.flatMap(r => r.available_weeks))].sort().reverse();
  const week = week_key ?? weeks[0] ?? null;
  // Defaults may differ by Skill. Request any mismatched rows again with the shared UTC week.
  const aligned = await Promise.all(initial.map((r, index) =>
    r.week_key === week ? r : get(ids[index], week)));
  return merge(aligned, week, weeks);
}

export function weekDates(key: string) {
  const [year, week] = key.split("-W").map(Number);
  const jan4 = new Date(Date.UTC(year, 0, 4));
  const first = 4 - (jan4.getUTCDay() + 6) % 7 + 7 * (week - 1);
  return [first, first + 6].map(d => new Date(Date.UTC(year, 0, d)).toISOString().slice(0, 10));
}

export const percent = ({ rate }: Schema["Ratio"]) => rate === null ? "—" : (rate * 100).toFixed(1) + "%";
