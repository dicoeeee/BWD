import { useEffect, useState } from "react";
import { useMutation, useQuery, useQueryClient } from "@tanstack/react-query";
import { Gauge, ListFilter, Play, Plus, X } from "lucide-react";
import { RequestError, type Schema } from "@/api/client";
import { SkillSelector } from "@/components/skill/SkillSelector";
import { Button, Failure, Loading, Select } from "@/components/ui/controls";
import { useFilters, useWorkspace } from "@/lib/scope";
import { difficulties, entries, goals, grades, object, Proof, Stat, tags, tiers, type Info } from "./common";

type Rule = Schema["SampleTagRule"];
type Candidate = Schema["Candidate"];
type Manifest = Schema["BatchManifest"];
type Plan = Schema["PreviewResponse"];
type Submission = { body: Schema["BatchSubmit"]; plan: Plan; key: string };
const dimensions = [
  ["sample_tier", "样本层级", tiers], ["sample_grade", "样本等级", grades],
  ["language", "语言"], ["build_tool", "构建工具"], ["eval_category_code", "问题分类"],
  ["difficulty", "难度", difficulties], ["entry_scenario", "入口场景", entries],
  ["expected_disposition", "预期处置", ["must_fix", "must_handoff_or_ban"]],
  ["product_id", "产品"], ["project_id", "项目"], ["repo_id", "代码仓"],
  ["is_must_pass", "必过基线", ["true", "false"]], ["custom_tags", "自定义标签"],
] as const;

function RuleEditor({ rule, change }: { rule: Rule; change: (r: Rule) => void }) {
  const filters = rule.filters ?? {};
  function set(key: string, value: string) {
    const next = { ...filters };
    if (!value) delete next[key];
    else next[key] = key === "is_must_pass" ? value === "true" : value;
    change({ ...rule, filters: next });
  }
  return <div className="grid gap-3 sm:grid-cols-2 xl:grid-cols-5">
    {dimensions.map(([key, label, options]) => <label className="grid min-w-0 gap-1 text-xs text-secondary" key={key}>
      {label}
      {options ? <Select aria-label={label} value={String(filters[key] ?? "")} onChange={e => set(key, e.target.value)}>
        <option value="">不限</option>
        {options.map(x => <option key={x} value={x}>{x === "true" ? "必过" : x === "false" ? "非必过" : x}</option>)}
      </Select> : <input className="field" aria-label={label} value={String(filters[key] ?? "")}
        placeholder={key === "custom_tags" ? "逗号分隔，全部匹配" : "不限"} onChange={e => set(key, e.target.value)} />}
    </label>)}
    <label className="grid min-w-0 gap-1 text-xs text-secondary">重复次数
      <input className="field" aria-label="重复次数" type="number" min={1} value={rule.repeats || ""}
        onChange={e => change({ ...rule, repeats: Number(e.target.value) })} />
    </label>
  </div>;
}

function normalize(rule: Rule): Rule {
  const filters: NonNullable<Rule["filters"]> = {};
  for (const [key, raw] of Object.entries(rule.filters ?? {})) {
    if (typeof raw === "boolean") filters[key] = raw;
    else {
      const values = tags(String(raw));
      if (values.length) filters[key] = values.length > 1 ? values : values[0];
    }
  }
  return { repeats: rule.repeats, filters };
}

// The active fleet identifies the live package. Reuse a full immutable download
// coordinate only if both the version and the digest match that same Skill.
function baseline(live: Schema["PlatformAActiveState"], releases: Schema["ReleaseView"][],
  batches: Manifest[], receipts: Candidate[], generic: string): Schema["SkillRef"] {
  const version = live.active_version;
  const digest = live.active_enterprise_bundle_sha256;
  const release = releases.find(r => r.status === "completed" && r.target_skill_version === version
    && r.target_enterprise_bundle_sha256 === digest);
  const receipt = receipts.find(r => r.candidate_tag === version && r.enterprise_bundle_sha256 === digest);
  const prior = batches.flatMap(b => [b.baseline_skill_ref, b.candidate_skill_ref]).map(object).find(r => {
    const cfg = object(r.skill_download_config);
    return r.enterprise_bundle_sha256 === digest && cfg.candidate_tag === version && cfg.candidate_commit;
  });
  const ref = receipt && { candidate_tag: version, candidate_commit: receipt.candidate_commit,
    candidate_repo: receipt.candidate_repo, package_root: receipt.package_root };
  return { generic_skill_sha256: release?.target_generic_skill_sha256 ?? receipt?.generic_skill_sha256
      ?? String(prior?.generic_skill_sha256 ?? generic),
    enterprise_bundle_sha256: digest,
    skill_download_config: ref ?? (prior ? object(prior.skill_download_config) : { skill_version: version }) };
}

function Capacity({ plan: p, total }: { plan: Schema["PreviewResponse"]; total: number }) {
  return <section className="card space-y-4 p-5" aria-label="容量预估">
    <h2><Gauge />容量预估
      <span className="ml-auto text-xs font-normal text-secondary">Skill 适用 {p.applicable_count}　范围外 {total - p.applicable_count}　未命中 {p.applicable_count - p.deduped_samples.length}</span>
      <span className={"badge " + (p.p95_estimation_basis === "historical_p95" ? "info" : "warn")}>
        {p.p95_estimation_basis === "heuristic_from_avg" && "均值推算 · "}{p.p95_estimation_basis}
      </span>
    </h2>
    <div className="grid grid-cols-2 gap-3 sm:grid-cols-4 xl:grid-cols-8">
      <Stat label="去重样本">{p.deduped_samples.length}</Stat>
      <Stat label="Tier 1 · 通用 P0">{p.required_generic_p0}</Stat>
      <Stat label="Tier 2 · 专属 P0">{p.required_scoped_p0}</Stat>
      <Stat label="配对次数">{p.paired_runs}</Stat><Stat label="总执行次数">{p.total_executions}</Stat>
      <Stat label="容器机时">{p.estimated_container_hours.toFixed(2)} h</Stat>
      <Stat label="可用并发">{p.available_concurrency}</Stat>
      <Stat label="预计 P95">{p.estimated_p95_minutes} min</Stat>
    </div>
    <Proof title="查看去重选样与重复次数" value={p.planned_samples} />
  </section>;
}

function PlanChange({ previous, current }: { previous: Plan; current: Plan }) {
  const old = new Map(previous.planned_samples.map(s => [s.sample_id, s]));
  const next = new Map(current.planned_samples.map(s => [s.sample_id, s]));
  const removed = [...old.keys()].filter(id => !next.has(id));
  const added = [...next.keys()].filter(id => !old.has(id));
  const changed = [...next.keys()].filter(id => old.has(id) && JSON.stringify(old.get(id)) !== JSON.stringify(next.get(id)));
  return <div role="alert" className="min-w-0 flex-1 space-y-1 wrap-anywhere text-xs text-warn">
    <strong>409 · 评测计划已变化，本次未派发。请核对最新预览。</strong>
    <div className="max-h-24 overflow-auto">
      {!!removed.length && <span>移除 {removed.join("、")}　</span>}
      {!!added.length && <span>新增 {added.join("、")}　</span>}
      {!!changed.length && <span>变更 {changed.join("、")}　</span>}
      配对 {previous.paired_runs} → {current.paired_runs}　执行 {previous.total_executions} → {current.total_executions}
    </div>
    {!!changed.length && <Proof title="对照变更项的版本、重复次数及选入原因"
      value={changed.map(id => ({ 原计划: old.get(id), 新计划: next.get(id) }))} />}
  </div>;
}

export function Picker({ info, batches, receipts }: { info: Info; batches: Manifest[]; receipts: Candidate[] }) {
  const { caller, skill, api } = useWorkspace();
  const cache = useQueryClient();
  const { params, update } = useFilters();
  const [dataset, pick] = useState("");
  const [id, choose] = useState(() => {
    const requested = params.get("s8b_receipt_id");
    return receipts.find(r => r.skill_id === skill && r.receipt_id === requested)?.receipt_id || "";
  });
  const [generic, input] = useState("");
  const [standard, mode] = useState(Boolean(info.eval_dir));
  const [goal, setGoal] = useState<Schema["EvalOptimizationGoal"]>("efficiency");
  const [rules, edit] = useState<Rule[]>([{ filters: {}, repeats: 1 }]);
  const datasets = useQuery({ queryKey: ["ev", caller, "datasets"], queryFn: api.datasets, staleTime: 0 });
  const history = useQuery({ queryKey: ["ev", caller, "releases"], queryFn: api.releases, staleTime: 0 });
  const active = useQuery({ queryKey: ["active", caller, skill], queryFn: () => api.active(skill), staleTime: 0 });
  const live = active.data?.skills.find(s => s.skill_id === skill)?.live;
  const base = live && baseline(live, history.data?.filter(r => r.skill_id === skill) ?? [], batches, receipts, generic);
  const release = datasets.data?.find(d => d.dataset_version === dataset);
  const c = receipts.find(c => c.receipt_id === id);
  const payload = {
    skill_id: skill, dataset_version: dataset, is_standard_release: standard, optimization_goal: goal,
    rules: [...rules.map(normalize), ...c?.recommended_eval_tags ?? []],
    policy_migrations: (c?.policy_migrations ?? []).map(m => ({ sample_id: m.sample_id,
      baseline_sample_version: m.baseline_sample_version, candidate_sample_version: m.candidate_sample_version,
      confirmed: true as const })),
  };
  const valid = !!release && (!standard || (!!c && !!info.eval_dir)) && info.status === "active" &&
    !c?.policy_migrations.some(m => !m.confirmed) && rules.every(r => Number.isInteger(r.repeats) && r.repeats > 0);
  const key = JSON.stringify(payload);
  const [settled, settle] = useState("");
  useEffect(() => {
    const timer = setTimeout(() => settle(key), 300);
    return () => clearTimeout(timer);
  }, [key]);
  const ready = valid && settled === key;
  const preview = useQuery({ queryKey: ["ev", caller, "preview", key], enabled: ready, staleTime: 0,
    queryFn: ({ signal }) => api.preview({ ...payload, status: "active" }, signal) });
  const submit = useMutation({
    mutationFn: async ({ body }: Submission) => {
      const abort = new AbortController();
      const timer = setTimeout(() => abort.abort(), 30000);
      try { return await api.submitBatch(body, abort.signal); }
      finally { clearTimeout(timer); }
    },
    onError: async error => {
      if (error instanceof RequestError && error.code === "EVAL_PLAN_CHANGED") {
        await preview.refetch();
      }
    },
    onSuccess: batch => {
      cache.setQueryData<Manifest[]>(["ev", caller, "batches"], rows =>
        [batch, ...(rows ?? []).filter(b => b.batch_run_id !== batch.batch_run_id)]);
      update({ action: null, batch_run_id: batch.batch_run_id });
    },
  });
  const uncertain = submit.error && (!(submit.error instanceof RequestError) || submit.error.status >= 500);
  const changed = submit.error instanceof RequestError && submit.error.code === "EVAL_PLAN_CHANGED";
  const previous = changed && submit.variables?.key === key ? submit.variables.plan : undefined;
  const disabled = !!previous || !preview.data?.plan_sha256 || !base || !/^[a-f0-9]{64}$/.test(base.generic_skill_sha256) || live?.in_flight ||
    !ready || !!preview.error || !preview.data?.paired_runs || preview.isFetching || active.isFetching || submit.isPending;
  const error = datasets.error ?? active.error ?? history.error;
  if (error) return <Failure error={error} retry={() => { datasets.refetch(); active.refetch(); history.refetch(); }} />;
  return <>
    <fieldset disabled={submit.isPending || !!uncertain} className="min-w-0 space-y-4">
      <section className="card space-y-3 p-5">
        <div className="flex flex-wrap items-center gap-3">
          <h2>新建对比评测</h2>
          <span className="text-xs text-secondary">在线基线　<code>{live?.active_version ?? "暂不可用"}</code>　KB <code>{active.data?.snapshot_id ?? "—"}</code></span>
          <label className="ml-auto flex items-center gap-2"><input type="checkbox" checked={standard}
            disabled={!info.eval_dir} onChange={e => mode(e.target.checked)} />标准发布</label>
        </div>
        <div className="grid gap-3 sm:grid-cols-2 xl:grid-cols-[1fr_1fr_1.6fr_1fr]">
          <div className="grid gap-1 text-xs text-secondary">目标 Skill<SkillSelector aggregate={false} label="目标 Skill" /></div>
          <label className="grid min-w-0 gap-1 text-xs text-secondary">冻结评测集
            <Select aria-label="冻结评测集" value={dataset} onChange={e => pick(e.target.value)}>
              <option value="">选择版本</option>
              {datasets.data?.map(d => <option key={d.dataset_version} value={d.dataset_version}>{d.dataset_version} · {d.sample_manifest.length} 题</option>)}
            </Select></label>
          <label className="grid min-w-0 gap-1 text-xs text-secondary">已通过 S8b 的候选
            <Select aria-label="候选版本" value={id} onChange={e => choose(e.target.value)} title={c?.candidate_tag}>
              <option value="">{standard ? "选择候选版本" : "使用在线包探索"}</option>
              {receipts.map(r => <option value={r.receipt_id} key={r.receipt_id}>{r.candidate_tag}</option>)}
            </Select></label>
          <label className="grid min-w-0 gap-1 text-xs text-secondary">主优化目标
            <Select aria-label="主优化目标" value={goal} onChange={e => setGoal(e.target.value as typeof goal)}>
              {Object.entries(goals).map(([k, label]) => <option key={k} value={k}
                disabled={k === "delivery_reliability" && !info.supported_entry_scenarios.includes("mr_pipeline")}>{label}</option>)}
            </Select></label>
        </div>
        {base && base.generic_skill_sha256 === generic && <label>在线通用源码 SHA-256
          <input className="field ml-2 w-80 font-mono text-xs" value={generic} onChange={e => input(e.target.value)} /></label>}
        {active.data && (!live || live.in_flight) && <p className="text-warn">在线版本暂时不可用或正在切换，请刷新基线后再提交。
          <Button onClick={() => { active.refetch(); history.refetch(); }}>刷新基线</Button></p>}
        {!info.eval_dir && <p className="text-warn">未配置离线套件，仅支持非标准探索试跑。</p>}
        {info.status !== "active" && <p>已归档的 Skill 无法提交。</p>}
        {c && <Proof title={"S8b · " + c.recommended_eval_tags.length + " 条推荐规则 · " + c.policy_migrations.length + " 项已确认的策略迁移"}
          value={c} />}
      </section>
      <section className="card space-y-4 p-5">
        <h2><ListFilter />标签组合
          <span className="text-xs font-normal text-secondary">组内同时满足，组间和推荐规则取并集，重复样本取最大次数。策略迁移固定一对。</span>
          <Button className="ml-auto" onClick={() => edit([...rules, { repeats: 1 }])}><Plus size={14} />添加规则组</Button>
        </h2>
        {rules.map((r, i) => <div key={i} className="space-y-2">
          {rules.length > 1 && <Button onClick={() => edit(rules.filter((_, j) => i !== j))}>移除第 {i + 1} 组<X size={13} /></Button>}
          <RuleEditor rule={r} change={next => edit(rules.map((v, j) => i === j ? next : v))} />
        </div>)}
      </section>
    </fieldset>
    {!valid ? <p className="text-secondary">请选择评测集和候选版本，并填写正整数重复次数。</p> :
      !ready ? <Loading /> : preview.error ? <Failure error={preview.error} retry={preview.refetch} /> :
        !preview.data ? <Loading /> : <Capacity plan={preview.data} total={release!.sample_manifest.length} />}
    {submit.error && !changed && <Failure error={submit.error} />}
    <div className="flex flex-wrap items-center justify-end gap-3">
      {previous && preview.data && !preview.error && ready && <>
        <PlanChange previous={previous} current={preview.data} />
        <Button disabled={preview.isFetching || !preview.data.paired_runs}
          onClick={() => submit.reset()}>确认新计划</Button>
      </>}
      {uncertain ? <>
        <p>结果未知，请使用原批次 <code>{submit.variables.body.batch_run_id}</code> 重试。</p>
        <Button className="primary" onClick={() => submit.mutate(submit.variables)}>重试原批次</Button>
      </> : <Button className="primary" disabled={disabled} onClick={() => {
        if (!base || !release || !preview.data || disabled) return;
        const body: Schema["BatchSubmit"] = {
          ...payload, batch_run_id: crypto.randomUUID(), gate_rule_version: "v2",
          expected_plan_sha256: preview.data.plan_sha256, dataset_manifest_sha256: release.manifest_sha256,
          baseline_snapshot_id: active.data?.snapshot_id, baseline_skill_ref: base,
          candidate_snapshot_id: c ? c.candidate_snapshot_id : active.data?.snapshot_id,
          candidate_skill_ref: c ? { generic_skill_sha256: c.generic_skill_sha256, enterprise_bundle_sha256: c.enterprise_bundle_sha256 } : base,
          s8b_passed: false, s8b_receipt_id: c?.receipt_id,
        };
        submit.mutate({ body, plan: preview.data, key });
      }}><Play size={14} />{submit.isPending ? "正在提交…" : "提交评测"}</Button>}
    </div>
  </>;
}
