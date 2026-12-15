import { useQuery } from "@tanstack/react-query";
import { ArrowUpRight, CalendarDays, Filter, GitBranch, RotateCcw, Tags } from "lucide-react";
import { Link } from "react-router";
import { Button, Failure, Loading, Select } from "@/components/ui/controls";
import { useFilters, useWorkspace } from "@/lib/scope";
import { weekDates, weekly } from "./weekly";
import { Report } from "./Report";

export function Overview() {
  const scope = useWorkspace();
  const { skill, visible, caller } = scope;
  const { params, update } = useFilters();
  const week = params.get("week_key");
  const category = params.get("primary_category") || undefined;
  const release = params.get("release_id") || undefined;
  const key = ["weekly", caller, skill, visible.map(v => v.skill_id), week];
  const base = useQuery({ queryKey: key, queryFn: () => weekly(scope, week) });
  const current = base.data?.week_key ?? null;
  const filtered = useQuery({
    queryKey: [...key, current, category, release],
    queryFn: () => weekly(scope, current, category, release),
    enabled: !!current && !!(category || release),
  });
  if (base.error) return <Failure error={base.error} retry={base.refetch} />;
  if (!base.data) return <Loading />;
  const report = (category || release) && current ? filtered : base;
  const categories = new Set([...base.data.signal_distribution, ...base.data.top_patterns].map(s => s.primary_category));
  const releases = new Set(base.data.release_comparison.flatMap(r => r.release_id ? [r.release_id] : []));
  if (category) categories.add(category);
  if (release) releases.add(release);
  const dates = current && weekDates(current);
  const audit = new URLSearchParams({ skill_id: skill });
  if (params.get("embed") === "1") audit.set("embed", "1");
  if (dates) {
    audit.set("date_from", dates[0]);
    audit.set("date_to", dates[1]);
  }
  if (release) audit.set("release_id", release);
  if (category) audit.set("primary_category", category);
  return <>
    <div className="page-head">
      <div>
        <h1>总览与周报</h1>
        <p>{dates ? dates.join(" 至 ") + "（UTC）" : "暂无可见周次"} · 共 {report.data?.task_count ?? "—"} 个自愈任务</p>
      </div>
      <div className="flex flex-wrap gap-2">
        <Select aria-label="统计周" icon={<CalendarDays size={15} />} value={current ?? ""} disabled={!current}
          onChange={e => update({ week_key: e.target.value, primary_category: null, release_id: null })}>
          {!current && <option value="">暂无周报</option>}
          {current && !base.data.available_weeks.includes(current) && <option>{current}</option>}
          {base.data.available_weeks.map(week => <option key={week}>{week}</option>)}
        </Select>
        <Link className="btn primary" to={"/audit?" + audit}>查看任务 <ArrowUpRight size={15} /></Link>
      </div>
    </div>
    <div className="flex flex-wrap items-center gap-2">
      <span className="mr-1 flex items-center gap-1.5 text-secondary"><Filter size={14} />筛选</span>
      <Select aria-label="问题分类" icon={<Tags size={14} />} value={category ?? ""}
        onChange={e => update({ primary_category: e.target.value })}>
        <option value="">全部分类</option>
        {[...categories].sort().map(c => <option key={c}>{c}</option>)}
      </Select>
      <Select aria-label="发布版本" icon={<GitBranch size={14} />} value={release ?? ""}
        onChange={e => update({ release_id: e.target.value })}>
        <option value="">全部发布版本</option>
        {[...releases].map(r => <option key={r}>{r}</option>)}
      </Select>
      {(category || release) && <Button className="border-transparent bg-transparent"
        onClick={() => update({ primary_category: null, release_id: null })}><RotateCcw size={13} />重置</Button>}
    </div>
    {report.error ? <Failure error={report.error} retry={report.refetch} /> :
      report.data ? <Report data={report.data} release={release} /> : <Loading />}
  </>;
}
