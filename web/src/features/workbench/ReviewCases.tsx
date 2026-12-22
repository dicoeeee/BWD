import { useQuery } from "@tanstack/react-query";
import { Link } from "react-router";
import type { Schema } from "@/api/client";
import { Failure, Loading } from "@/components/ui/controls";
import { useFilters, useWorkspace } from "@/lib/scope";

type Task = Schema["TaskView"];
type Round = Schema["RoundView"];

function recordLabel(record: Round["case_access_records"][number]) {
  const text = (key: string) => typeof record[key] === "string" ? record[key] : "";
  if (record.case_source_id === "corp-wiki") {
    return ["企业 Wiki", text("page_id") || text("wiki_page_id"), text("revision") || text("version")].filter(Boolean).join(" · ");
  }
  if (record.case_source_id === "bwd-kb") {
    return ["BWD 案例库", text("node_ref"), text("snapshot_id")].filter(Boolean).join(" · ");
  }
  return text("case_source_id") || "来源未标明";
}

function Matches({ nodeType, snapshot, task, category, query }: {
  nodeType: "case" | "pitfall"; snapshot: string; task: Task; category: string; query: string;
}) {
  const { api, caller, skill } = useWorkspace();
  const { params } = useFilters();
  const body: Schema["HumanSearch"] = { node_type: nodeType, snapshot_id: snapshot, product: task.product_id,
    project: task.project_id, category, query, status: "published", limit: 2, hops: 1 };
  const results = useQuery({ queryKey: ["kb-search", caller, body], queryFn: ({ signal }) => api.search(body, signal) });
  if (results.error) return <Failure error={results.error} retry={results.refetch} />;
  if (!results.data) return <Loading />;
  const items = results.data.items.filter(c => c.snapshot_id === snapshot && c.node_type === nodeType);
  const label = nodeType === "case" ? "修复案例" : "反例";
  return <div className="min-w-0">
    <p className="mb-1 text-xs font-semibold text-secondary">{label}</p>
    {items.length ? items.map((c, i) => {
      const target = new URLSearchParams({ skill_id: skill, view: "source", snapshot_id: snapshot, node_ref: c.node_ref });
      if (params.get("embed") === "1") target.set("embed", "1");
      const content = <><Link className="font-semibold text-brand hover:underline" to={"/kb?" + target}>{c.title}</Link>
        <p className="text-xs leading-5 text-secondary">{c.summary || c.applicability_hint}</p></>;
      return i === 0 ? <div key={c.node_ref}>{content}</div> : <details key={c.node_ref} className="mt-1 text-xs">
        <summary className="cursor-pointer text-secondary">另一个{label}</summary>{content}</details>;
    }) : <p className="text-xs text-secondary">该范围未检索到{label}。</p>}
  </div>;
}

export function ReviewCases({ task, round, category, query }: {
  task?: Task; round?: Round; category?: string; query?: string;
}) {
  const { caller, api } = useWorkspace();
  const enabled = !!(task && category && query);
  const snapshots = useQuery({ queryKey: ["snapshots", caller], queryFn: api.snapshots, enabled });
  const snapshot = snapshots.data?.find(s => s.build_status === "ready" && s.is_active_release);
  const records = round?.case_access_records ?? [];
  return <section aria-label="案例参考" className="card min-w-0 space-y-2 p-4">
    <h2>案例参考</h2>
    <div className="text-xs leading-5"><strong>现场引用　</strong>{records.length ?
      <span>{records.map(recordLabel).join("；")}</span> : round && task?.case_source_type === "unqueried" ?
      "本轮未查询案例库。" : "没有可核对的本轮案例引用。"}</div>
    <div className="border-t pt-2 text-xs text-secondary">
      <strong className="text-primary">评审时检索　</strong>{enabled ? <>{task.product_id}/{task.project_id} · <code>{category}</code> · 已发布知识</> :
        "缺少项目或可核对的分类，无法定位同类案例。"}
    </div>
    {enabled && (snapshots.error ? <Failure error={snapshots.error} retry={snapshots.refetch}/> :
      !snapshots.data ? <Loading/> : !snapshot ? <p className="text-secondary">暂无可检索的线上知识快照。</p> :
      <div className="grid gap-3 sm:grid-cols-2">{(["case", "pitfall"] as const).map(t =>
        <Matches key={t} nodeType={t} task={task} snapshot={snapshot.snapshot_id} category={category!} query={query!}/>)}</div>)}
  </section>;
}
