import { useQuery } from "@tanstack/react-query";
import { ClipboardCheck, GitPullRequest, Library, SlidersHorizontal } from "lucide-react";
import { SkillSelector } from "@/components/skill/SkillSelector";
import { Empty, Failure, Loading } from "@/components/ui/controls";
import { useFilters, useWorkspace } from "@/lib/scope";
import { Patterns } from "./Patterns";
import { Proposals } from "./Proposals";
import { Config } from "./Config";
import { Sampling } from "./Sampling";

const tabs = [
  ["patterns", "问题模式库", Library, "按主分类查看近四周的发生频率，跟踪发布后的改善情况。"],
  ["proposals", "待审建议", GitPullRequest, "核对归因证据与变更内容，将同一 Skill 已采纳的建议合并验证。"],
  ["config", "企业配置浏览", SlidersHorizontal, "查看生效文件和依赖绑定，按入口与仓库解析实际使用的 Skill。"],
  ["sampling", "归因抽检", ClipboardCheck, "对照任务证据核验分类和归因，跟踪每周抽检准确率。"],
] as const;

export default function Workbench() {
  const { api, caller, skill } = useWorkspace();
  const { params, update } = useFilters();
  const [tab, , , subtitle] = tabs.find(([k]) => params.get("tab") === k) ?? tabs[0];
  const all = skill === "all";
  const detail = useQuery({
    queryKey: ["wb", caller, skill, "detail"], queryFn: () => api.skill(skill), enabled: !all,
  });
  const info = detail.data;
  return <>
    <div className="page-head">
      <div><h1>Skill 演进工作台</h1><p>{subtitle}</p></div>
      <div className="flex flex-wrap items-center gap-2 text-xs text-secondary">
        <code>{all ? "全部 Skill" : skill}</code>
        {!all && info?.status === "archived" && <span className="badge neutral">已归档</span>}
        {(all || info && !info.is_bwd_reviewer) && <span className="badge neutral">只读</span>}
      </div>
    </div>
    <div className="flex flex-wrap gap-x-6 border-b" aria-label="工作台视图">
      {tabs.map(([key, label, Icon]) =>
        <button key={key} aria-pressed={tab === key} onClick={() => update({
          tab: key, pattern_id: null, proposal_id: null, week_key: null, q: null,
        })} className="flex items-center gap-2 border-b-2 border-transparent px-1 py-2.5 font-medium text-secondary hover:text-primary aria-pressed:border-brand aria-pressed:text-brand">
          <Icon size={16} />{label}
        </button>)}
    </div>
    {all ? tab === "patterns" ? <Patterns reviewer={false} /> :
      <Empty>此视图需要指定 Skill，请选择单个 Skill 后继续。
        {params.get("embed") === "1" && <SkillSelector aggregate />}</Empty>
      : detail.error ? <Failure error={detail.error} retry={detail.refetch} /> : !info ? <Loading /> :
        tab === "patterns" ? <Patterns reviewer={info.is_bwd_reviewer} /> :
        tab === "proposals" ? <Proposals info={info} /> :
        tab === "config" ? <Config info={info} /> :
        <Sampling reviewer={info.is_bwd_reviewer} />}
  </>;
}
