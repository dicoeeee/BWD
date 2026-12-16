import { Layers3 } from "lucide-react";
import { Select } from "@/components/ui/controls";
import { useFilters, useWorkspace } from "@/lib/scope";

export function SkillSelector({ aggregate }: { aggregate: boolean }) {
  const { skill, visible } = useWorkspace();
  const { update } = useFilters();
  return <Select icon={<Layers3 size={15} />} aria-label="选择 Skill" value={skill}
    className="skill-select" onChange={e => update({
      skill_id: e.target.value, offset: null, task: null, week_key: null,
      release_id: null, primary_category: null, proposal_id: null, pattern_id: null, q: null,
    })}>
    {aggregate && <option value="all">全部 Skill · 只读</option>}
    {visible.map(s => <option key={s.skill_id} value={s.skill_id}>
      {s.skill_id}{s.status === "archived" ? "（归档）" : ""}
    </option>)}
  </Select>;
}
