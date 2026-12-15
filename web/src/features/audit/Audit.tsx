import { useQuery } from "@tanstack/react-query";
import type { ColumnDef } from "@tanstack/react-table";
import { ListFilter } from "lucide-react";
import type { Schema } from "@/api/client";
import { DataTable } from "@/components/table/DataTable";
import { Button, Empty, Failure, Loading, Status } from "@/components/ui/controls";
import { useWorkspace, useFilters, type Scope } from "@/lib/scope";
import { Filters, queryFor } from "./Filters";
import { TaskDrawer } from "./TaskDrawer";

export function taskList({ api, caller, skill }: Scope, params: URLSearchParams) {
  const query = queryFor(params, skill);
  return { queryKey: ["audit", caller, skill, query], queryFn: () => api.tasks(query) };
}

export function Audit() {
  const scope = useWorkspace();
  const { visible } = scope;
  const { params, update } = useFilters();
  const task = params.get("task");
  const { error, data, refetch } = useQuery(taskList(scope, params));
  const columns: ColumnDef<Schema["TaskView"]>[] = [
    { header: "任务 ID / 启动时间 UTC", size: 22, cell: ({ row: { original: t } }) => <>
      <button className="font-mono font-medium text-brand hover:underline"
        onClick={() => update({ task: t.healing_task_id })}>{t.healing_task_id}</button>
      <div className="mt-1 text-muted">{t.task_started_at.slice(0, 16).replace("T", " ")}</div>
    </> },
    { header: "Skill / 版本 / 解析来源", size: 21, cell: ({ row: { original: t } }) => <>
      <code>{t.skill_id}</code>
      <div className="mt-1 text-secondary"><code>{t.skill_version}</code> · {t.skill_resolution_source}</div>
    </> },
    { header: "入口 / 产品", size: 16, cell: ({ row: { original: t } }) => <>
      {t.entry_scenario}<div className="mt-1 text-secondary">{t.product_id} / {t.project_id}</div>
    </> },
    { header: "发布 / 案例来源", size: 13, cell: ({ row: { original: t } }) => <>
      <code>{t.release_id ?? "—"}</code><div className="mt-1 text-secondary">{t.case_source_type}</div>
    </> },
    { header: "外验状态", size: 11, cell: ({ row }) => <Status value={row.original.outer_final_status} /> },
    { header: "信号标签", size: 17, cell: ({ row }) => row.original.signal_tags.length ?
      row.original.signal_tags.map(tag => <div key={tag} className="text-[11px] text-secondary">{tag}</div>) : "—" },
  ];
  const page = (offset: number) => update({ offset: String(offset), task: null });
  return <>
    <div className="page-head">
      <div><h1>任务与证据审计</h1><p>按任务追溯执行轮次、修复尝试、问题分类与人工变更。</p></div>
      <form onSubmit={e => {
        e.preventDefault();
        const id = String(new FormData(e.currentTarget).get("id")).trim();
        if (id) update({ task: id });
      }} className="flex gap-2">
        <input name="id" required aria-label="任务 ID" placeholder="输入任务 ID" className="field font-mono" />
        <Button type="submit">查看证据</Button>
      </form>
    </div>
    <Filters />
    <section className="card overflow-hidden">
      <div className="panel-head"><h2><ListFilter />任务明细</h2>
        {data && !error && <span className="text-xs text-secondary">共 {data.total} 条</span>}
      </div>
      {error ? <Failure error={error} retry={refetch} /> : !data ? <Loading /> :
        data.total === 0 ? <Empty>没有符合条件的任务</Empty> :
        !data.items.length ? <Empty><Button onClick={() => page(0)}>返回第一页</Button></Empty> :
        data.items.some(t => !visible.some(s => t.skill_id === s.skill_id)) ?
          <div role="alert">当前列表包含不可见的 Skill，请调整筛选。</div> :
          <DataTable columns={columns} rows={data.items} rowId={row => row.healing_task_id}
            limit={data.limit} total={data.total} offset={data.offset} onPage={page} />}
    </section>
    {task && <TaskDrawer key={task} id={task} close={() => update({ task: null }, true)} />}
  </>;
}
