import { useState } from "react";
import { useMutation, useQuery, useQueryClient } from "@tanstack/react-query";
import { CalendarDays, Check, ClipboardCheck, Fingerprint, ListChecks, SquareTerminal, X } from "lucide-react";
import type { Schema } from "@/api/client";
import { Button, Empty, Failure, Loading, Select } from "@/components/ui/controls";
import { useFilters, useWorkspace } from "@/lib/scope";
import { causes, Conflict, layers, TaskLink } from "./shared";

type Card = Schema["AuditCard"];
const rule = "归因与分类均准确才点准确，任一有误点有误并填原因";

export function Sampling({ reviewer }: { reviewer: boolean }) {
  const { caller, api, skill } = useWorkspace();
  const { params, update } = useFilters();
  const id = params.get("audit_card");
  const select = (card: string) => update({audit_card:card}, true);
  const week = params.get("week_key");
  const key = ["wb", caller, skill, "audit", week];
  const sample = useQuery({ queryKey: key, queryFn: () => api.samples(skill, week) });
  const cache = useQueryClient();
  const data = sample.data;
  if (sample.error) return <Failure error={sample.error} retry={sample.refetch} />;
  if (!data) return <Loading />;
  const { items, accuracy } = data;
  const card = id ? items.find(c => c.card_id === id) : items.find(c => c.human_audit_accurate === null) ?? items[0];
  const percent = accuracy.rate === null ? null : (100 * accuracy.rate).toFixed(1);
  return <>
    <div className="card flex flex-wrap items-center gap-3 px-4 py-4">
      <Select aria-label="抽检周" icon={<CalendarDays size={15} />} value={data.week_key ?? ""}
        onChange={e => update({week_key:e.target.value,audit_card:null})}>
        {week && !data.available_weeks.includes(week) && <option>{week}</option>}
        {data.available_weeks.map(w => <option key={w}>{w}</option>)}
        {!data.week_key && <option value="">暂无抽检周</option>}
      </Select>
      <span className="badge info" title="BWD_WEEKLY_AUDIT_CAP / BWD_WEEKLY_AUDIT_CAP_MODE">
        {data.weekly_audit_cap_mode === "global" ? "全局" : "每个 Skill"}每周上限 {data.weekly_audit_cap} 张 · {data.weekly_audit_cap_mode}
      </span>
      <div className="ml-auto flex flex-wrap items-center gap-3 text-secondary">
        <span>{accuracy.label}</span>
        <div className="h-2 w-28 overflow-hidden rounded-full bg-subtle">
          <div className="h-full rounded-full bg-pass" style={{ width: (percent ?? 0) + "%" }} />
        </div>
        <strong className="text-lg text-primary">{percent === null ? "尚未抽检" : percent + "%"}</strong>
        <span>准确 {accuracy.numerator} / 已评 {accuracy.denominator}</span>
      </div>
    </div>
    {!card ? <Empty>{id ? <>这张抽检卡不在当前范围内。<Button onClick={()=>select("")}>返回本周队列</Button></> : "本周没有可见的抽检任务"}</Empty> :
      <div className="grid items-start gap-4 lg:grid-cols-[260px_minmax(0,1fr)]">
        <section className="card overflow-hidden">
          <div className="panel-head">
            <h2><ListChecks />抽检队列 <span className="badge neutral">{items.length}</span></h2>
            <small>待评 {items.length - accuracy.denominator}</small>
          </div>
          <div className="max-h-[max(300px,calc(100dvh-370px))] overflow-y-auto">
            {items.map(c => <button key={c.card_id} aria-pressed={card === c} onClick={() => select(c.card_id)}
              className="block w-full border-t border-l-[3px] border-l-transparent px-4 py-3 text-left text-xs hover:bg-subtle aria-pressed:border-l-brand aria-pressed:bg-brand/5">
              <span className="flex items-center justify-between gap-2">
                <code className="truncate font-semibold" title={c.healing_task_id}>{c.healing_task_id}</code>
                <GradeBadge card={c} />
              </span>
              <span className="mt-1 block truncate text-secondary">{c.primary_category} · {c.rounds} 轮</span>
            </button>)}
          </div>
        </section>
        <Inspection key={JSON.stringify([card.card_id, card.analysis_digest])} card={card} reviewer={reviewer}
          refresh={sample.refetch} pin={() => select(card.card_id)} saved={result => {
            cache.setQueryData(key, result);
            void cache.invalidateQueries({ queryKey: ["wb", caller, skill, "audit"] });
            void cache.invalidateQueries({ queryKey: ["weekly"] });
            void cache.invalidateQueries({ queryKey: ["task"] });
          }} />
      </div>}
  </>;
}

function GradeBadge({ card }: { card: Card }) {
  const value = card.human_audit_accurate;
  return <span className={"badge " + (value === null ? "neutral" : value ? "pass" : "danger")}>
    {value === null ? "待评" : value ? "准确" : "有误"}
  </span>;
}

function Inspection({ card: c, reviewer, refresh, pin, saved }: {
  card: Card; reviewer: boolean; refresh: () => void; pin: () => void; saved: (result: Schema["AuditSample"]) => void;
}) {
  const { api, skill } = useWorkspace();
  const [note, setNote] = useState(c.human_audit_note ?? "");
  const layer = String(c.improvement_target?.layer ?? "");
  const grade = useMutation({
    mutationFn: (ok: boolean) => api.grade(c.card_id, {
      skill_id: skill, human_audit_accurate: ok, human_audit_note: note.trim() || null,
      expected_analysis_digest: c.analysis_digest,
    }),
    onSuccess: saved,
  });
  const mark = (ok: boolean) => { pin(); grade.mutate(ok); };
  return <section className="card wrap-anywhere">
    <div className="flex flex-wrap items-center gap-3 border-b px-5 py-4">
      <TaskLink id={c.healing_task_id} /><GradeBadge card={c} />
      {c.reused_from_card_id && <span className="badge info" title={c.reused_from_card_id}><Fingerprint size={13} />复用指纹</span>}
      <code className="ml-auto text-xs text-secondary">{c.product_id} / {c.project_id} · {c.skill_version}</code>
    </div>
    <div className="grid xl:grid-cols-2 xl:divide-x [&_p]:mt-3 [&_p]:leading-5 [&_dt]:text-secondary [&_dd]:mb-2">
      <div className="p-5">
        <h2><SquareTerminal />任务证据</h2>
        <p>{c.entry_scenario} · 共 {c.rounds} 轮 · 外验 {c.outer_final_status}</p>
        <p className="font-mono text-xs text-secondary">{c.signal_tags.join(" · ") || "无结果信号"}</p>
        <p className="text-secondary">报错指纹</p>
        <pre className="mt-1 rounded-md bg-subtle p-3 text-xs leading-5">{c.error_fingerprint || "—"}</pre>
        <p>原始分类　{c.all_categories?.join("、") || c.primary_category}</p>
        <details className="mt-3 text-xs text-secondary"><summary className="cursor-pointer">任务与轮次引用 · {c.evidence_refs.length}</summary>
          <pre className="mt-2 max-h-48 overflow-auto">{JSON.stringify(c.evidence_refs, null, 2)}</pre></details>
      </div>
      <div className="p-5">
        <h2><ClipboardCheck />归因结论 <span className="badge neutral">置信度 · {c.confidence}</span></h2>
        <p>{c.reviewed_category ?? c.primary_category} · {causes[c.attribution_type] ?? c.attribution_type}</p>
        {c.classification_issue && <p className="text-warn">原分类需修正</p>}
        <p>{c.root_cause}</p>
        <dl className="mt-3 grid grid-cols-[76px_1fr] gap-1">
          <dt>处置判定</dt><dd>{c.disposition_verdict}</dd>
          {c.failed_step && <><dt>失败步骤</dt><dd>{c.failed_step}</dd></>}
          {c.outer_verify_gap && <><dt>外验差异</dt><dd>{c.outer_verify_gap}</dd></>}
          {c.correct_approach && <><dt>建议做法</dt><dd>{c.correct_approach}</dd></>}
          {layer && <><dt>改进层</dt><dd>{layers[layer] ?? layer}</dd></>}
        </dl>
      </div>
    </div>
    <div className="space-y-3 border-t p-5">
      <p>{rule}</p>
      {reviewer ? <div className="flex flex-wrap gap-2">
        <input className="field min-w-36 flex-1" aria-label="抽检原因" placeholder="填写原因（有误时必填）" value={note}
          disabled={grade.isPending} onChange={e => setNote(e.target.value)} />
        <Button className="text-danger" disabled={!note.trim() || grade.isPending} onClick={() => mark(false)}>
          <X size={14} />归因有误</Button>
        <Button className="primary" disabled={grade.isPending} onClick={() => mark(true)}>
          <Check size={14} />归因准确</Button>
      </div> : <p className="text-secondary">{c.human_audit_note}</p>}
      {grade.error && <Conflict error={grade.error} refresh={() => { grade.reset(); refresh(); }} />}
      {grade.isSuccess && <p role="status" className="text-pass">已保存本次抽检</p>}
    </div>
  </section>;
}
