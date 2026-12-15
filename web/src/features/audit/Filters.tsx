import { RotateCcw, Search } from "lucide-react";
import type { Query, Schema } from "@/api/client";
import { useFilters } from "@/lib/scope";
import { Button, Select } from "@/components/ui/controls";

const entries: Schema["EntryScenario"][] =
  ["mr_pipeline", "local_compile", "local_log_download", "version_pipeline"];
const sources: Schema["CaseSourceType"][] = ["corp_wiki", "bwd_kb", "dual", "unqueried"];
const statuses: Schema["OuterFinalStatus"][] = ["success", "failed", "skip", "no_receipt", "not_applicable"];

const fields = [
  ["entry_scenario", "入口场景", entries],
  ["case_source_type", "案例来源", sources],
  ["outer_final_status", "外验状态", statuses],
] as const;
const inputs = [
  ["product_id", "产品 ID"], ["release_id", "发布 ID"], ["primary_category", "主分类"],
  ["signal_tag", "信号标签（含 @round）"],
] as const;

export function queryFor(params: URLSearchParams, skill: string): Query<"/api/v1/audit/tasks"> {
  const offset = Number(params.get("offset"));
  const value = (key: string) => params.get(key) || undefined;
  return {
    limit: 10, offset: Number.isSafeInteger(offset) && offset > 0 ? offset : 0,
    skill_id: skill === "all" ? undefined : skill,
    entry_scenario: entries.find(v => v === value("entry_scenario")),
    case_source_type: sources.find(v => v === value("case_source_type")),
    outer_final_status: statuses.find(v => v === value("outer_final_status")),
    product_id: value("product_id"), release_id: value("release_id"),
    primary_category: value("primary_category"), signal_tag: value("signal_tag"),
    date_from: value("date_from"), date_to: value("date_to"),
  };
}

export function Filters() {
  const { params, update } = useFilters();
  const query = [...fields, ...inputs].map(([key]) => [key, params.get(key)]);
  const reset = Object.fromEntries(query.map(([key]) => [key!, null]));
  function apply(changes: Record<string, string | null>) {
    update({ ...changes, offset: null, task: null });
  }
  return <form key={JSON.stringify(query)} className="grid grid-cols-2 gap-2 md:grid-cols-4 xl:grid-cols-[1.4fr_1.2fr_1.1fr_1fr_1fr_1fr_1.7fr_auto_auto]" onSubmit={e => {
    e.preventDefault();
    apply(Object.fromEntries(Array.from(new FormData(e.currentTarget), ([k, v]) => [k, String(v).trim()])));
  }}>
    {fields.map(([key, label, values]) => <Select key={key} aria-label={label} name={key}
      defaultValue={params.get(key) ?? ""} onChange={e => e.currentTarget.form?.requestSubmit()}>
      <option value="">全部{label}</option>
      {values.map(v => <option key={v}>{v}</option>)}
    </Select>)}
    {inputs.map(([key, label]) => <input key={key} className={`field ${key === "signal_tag" ? "col-span-2 xl:col-span-1" : ""} text-xs`}
      aria-label={label} name={key} placeholder={label} defaultValue={params.get(key) ?? ""} />)}
    <Button className="primary" type="submit"><Search size={14} />筛选</Button>
    <Button type="reset" onClick={() => apply({ ...reset, date_from: null, date_to: null })}>
      <RotateCcw size={14} />重置
    </Button>
    {(params.has("date_from") || params.has("date_to")) &&
      <Button className="col-span-full h-auto max-w-full justify-self-start py-1.5 whitespace-normal"
        onClick={() => apply({ date_from: null, date_to: null })}>
        {params.get("date_from")} 至 {params.get("date_to")} UTC　×
      </Button>}
  </form>;
}
