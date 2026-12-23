import { useQuery } from "@tanstack/react-query";
import { Database, FlaskConical, History, Plus } from "lucide-react";
import { SkillSelector } from "@/components/skill/SkillSelector";
import { Button, Empty, Failure, Loading } from "@/components/ui/controls";
import { useFilters, useWorkspace } from "@/lib/scope";
import { Datasets } from "./Datasets";
import { Report } from "./Report";
import { Picker } from "./Picker";
import { Releases } from "./Releases";

const tabs = [
  ["gate", "对比评测与门禁", FlaskConical, "核对基线与候选版本的配对结果，检查发布条件。"],
  ["datasets", "评测集管理", Database, "按分层和等级检查样本覆盖，复现通过后冻结评测集。"],
  ["releases", "发布与回滚记录", History, "跟踪各 Skill 与全局知识快照的变更，观察生效后 14 天的线上表现。"],
] as const;

export default function Evaluation() {
  const { params, update } = useFilters();
  const { caller, skill, api } = useWorkspace();
  const [tab, , , subtitle] = tabs.find(t => t[0] === params.get("tab")) ?? tabs[0];
  const picker = tab === "gate" && params.get("action") === "new";
  const info = useQuery({ queryKey: ["ev", caller, "info", skill], queryFn: () => api.skill(skill), staleTime: 0 });
  const history = useQuery({ queryKey: ["ev", caller, "batches"], queryFn: api.batches, enabled: tab === "gate" });
  const proofs = useQuery({ queryKey: ["ev", caller, "proofs", skill, "history"], queryFn: () => api.receipts(skill,true),
    enabled: tab === "gate", staleTime: 0 });
  const batches = history.data?.filter(b => b.skill_id === skill);
  const receipts = proofs.data?.filter(r => r.skill_id === skill);
  const failure = info.error ?? (tab === "gate" && (history.error ?? proofs.error));
  return <>
    <div className="page-head">
      <div><h1>评测与发布中心</h1><p>{subtitle}</p></div>
      <div className="flex flex-wrap items-center gap-3">
        {params.has("embed") && !picker && <SkillSelector aggregate={false} />}
        {tab === "gate" && <Button className={picker ? "" : "primary"}
          onClick={() => update({ action: picker ? null : "new" })}>
          {!picker && <Plus size={15} />}{picker ? "返回报告" : "新建对比评测"}
        </Button>}
      </div>
    </div>
    <div aria-label="评测与发布视图" className="flex flex-wrap gap-x-6 border-b">
      {tabs.map(([key, label, Icon]) => <button key={key} aria-pressed={tab === key}
        onClick={() => update({ tab: key, action: null, release_id: null, timeline: null, snapshot_id: null })}
        className="flex items-center gap-2 border-b-2 border-transparent px-1 py-2.5 font-medium text-secondary hover:text-primary aria-pressed:border-brand aria-pressed:text-brand">
        <Icon size={16} />{label}
      </button>)}
    </div>
    {failure ? <Failure error={failure} retry={() => {
      if (info.error) info.refetch();
      if (history.error) history.refetch();
      if (proofs.error) proofs.refetch();
    }} /> : !info.data ? <Loading /> :
      tab === "datasets" ? <Datasets info={info.data} /> :
      tab === "releases" ? <Releases reviewer={info.data.is_bwd_reviewer} /> :
      !batches || !receipts ? <Loading /> :
      picker ? <Picker info={info.data} batches={batches} receipts={receipts.filter(c=>!c.returned_for_rework)} /> :
      batches.length ? <Report info={info.data} batches={batches} receipts={receipts} /> :
      <Empty>当前 Skill 暂无评测批次，可新建对比评测。</Empty>}
  </>;
}
