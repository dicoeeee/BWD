import { Suspense, useState } from "react";
import { useMutation, useQuery, useQueryClient } from "@tanstack/react-query";
import { FileDiff, GitMerge, Zap } from "lucide-react";
import type { Schema } from "@/api/client";
import { GitDiffPanel } from "@/components/diff/GitDiffPanel";
import { Button, Empty, Failure, Loading, Select } from "@/components/ui/controls";
import { useFilters, useWorkspace } from "@/lib/scope";
import { Conflict, layers } from "./shared";
import { ReviewDossier } from "./ReviewDossier";
import { Manual } from "./Manual";
import { CandidateHistory } from "./CandidateHistory";
import { DraftChooser, RevisionHistory } from "./DraftReview";

type Proposal = Schema["ProposalView"];
type Info = Schema["SkillDetail"];
const open = (p: Proposal) => (p.status==="draft" && !!p.latest_return) || ["pending_review", "NEEDS_SPEC_REVIEW", "s8a_blocked"].includes(p.status);
const rank = (p: Proposal) => p.status === "NEEDS_SPEC_REVIEW" ? 0 : open(p) ? 1 : 2;
const risk = { low: "低", medium: "中", high: "高" };
const riskTone = { low: "neutral", medium: "warn", high: "danger" };
const state = { draft: "草稿", pending_review: "待审核", NEEDS_SPEC_REVIEW: "待确认条款",
  s8a_blocked: "预检阻断", approved: "已采纳", rejected: "已驳回", s8b_verified: "合并验证通过", released: "已发布" };

export function Proposals({ info }: { info: Info }) {
  const { skill, caller, api } = useWorkspace();
  const { params, update } = useFilters();
  const [creating, create] = useState(false);
  const { data, error, refetch } = useQuery({
    queryKey: ["wb", caller, skill, "proposals"], queryFn: () => api.proposals(skill),
  });
  const week = params.get("week_key") || undefined;
  const source = useQuery({
    queryKey: ["improvements", caller, skill, week], queryFn: () => api.improvements(skill, week),
    enabled: !!data?.some(row => row.pattern_id),
  });
  if (error) return <Failure error={error} retry={refetch} />;
  if (!data) return <Loading />;
  const rows = data.filter(p => p.skill_id === skill).sort((a, b) => rank(a) - rank(b));
  const id = params.get("proposal_id");
  const proposal = id ? rows.find(p => p.proposal_id === id) : rows[0];
  const issue = proposal?.pattern_id && source.data?.items.find(item =>
    item.pattern_id && item.proposals.some(link => link.proposal_id === proposal.proposal_id));
  const ready = info.status === "active" && !!info.eval_dir;
  return <>
    <div className="flex flex-wrap items-center gap-3">
      <h2>建议队列 <span className="badge neutral">{rows.filter(open).length} 待审</span></h2>
      {!!rows.length && <Select aria-label="选择建议" className="max-w-full flex-1" value={proposal?.proposal_id ?? ""}
        onChange={e => update({ proposal_id: e.target.value, pattern_id: null, section: null,review_revision:null })}>
        {!proposal && <option value="" disabled>此建议不在当前范围内</option>}
        {rows.map(p => <option value={p.proposal_id} key={p.proposal_id}>
          {state[p.status]}　{p.title} · {p.proposal_id}
        </option>)}
      </Select>}
      {info.is_bwd_reviewer && <Button className="primary ml-auto" disabled={!ready} onClick={() => create(true)}>
        <Zap size={15} />新建紧急热修复</Button>}
    </div>
    {issue && <Button onClick={() => update({tab:"item",owner_skill:skill,pattern_id:issue.pattern_id,
      proposal_id:null,offset:null,section:null})}>查看原问题与证据 · {issue.title}</Button>}
    {creating && <Manual close={() => create(false)} />}
    {proposal && params.has("review_revision") && Number(params.get("review_revision"))!==proposal.revision ?
      <section role="alert" className="warn rounded-lg p-4"><p>打开时指定的是 v{params.get("review_revision")}，当前正式修订已是 v{proposal.revision}。</p>
        <Button onClick={()=>update({review_revision:String(proposal.revision)})}>核对当前修订 v{proposal.revision}</Button></section> :
      proposal ? <Review key={JSON.stringify([proposal.proposal_id, proposal.revision, proposal.diff_sha256, proposal.s8a_receipt_id, proposal.status])}
      p={proposal} reviewer={info.is_bwd_reviewer} ready={ready} refresh={refetch} /> :
      <Empty>{id ? "此建议不在当前范围内" : "当前 Skill 暂无建议"}</Empty>}
    {proposal && <CandidateHistory key={proposal.proposal_id} owner={skill} proposals={[proposal.proposal_id]}/>}
    <Verification info={info} approved={rows.filter(p => p.status === "approved")} />
  </>;
}

function Review({ p, reviewer, ready, refresh }: {
  p: Proposal; reviewer: boolean; ready: boolean; refresh: () => void;
}) {
  const { api, skill } = useWorkspace();
  const { params, update } = useFilters();
  const cache = useQueryClient();
  const [editing, edit] = useState(false);
  const [diff, write] = useState(p.git_diff_text);
  const [note, annotate] = useState(p.reviewer_note ?? "");
  const [confirmed, confirm] = useState<string[]>([]);
  const [showSamples, expandSamples] = useState(false);
  const [samplesOpened, mountSamples] = useState(false);
  const [pairs, setPairs] = useState<Schema["VersionPair"][]>([]);
  const decision = useMutation({
    mutationFn: (action: Schema["Review"]["action"]) => api.review(p.proposal_id, {
      action, skill_id: skill, expected_revision:p.revision, expected_diff_sha256: p.diff_sha256,
      expected_s8a_receipt_id: p.s8a_receipt_id, reviewer_note: note || null,
      git_diff_text: action === "edit" ? diff : undefined,
      confirmed_clause_ids: action === "approve" ? confirmed : [],
      confirmed_migration_ids: action === "approve" ? pairs.map(pair => pair.sample_id) : [],
      migration_versions: action === "approve" ? pairs : [],
    }),
    onSuccess: async () => {
      await Promise.all(["wb", "patterns", "weekly", "improvements", "revisions", "draft-preview"].map(key => cache.invalidateQueries({ queryKey: [key] })));
    },
  });
  const spec = p.status === "NEEDS_SPEC_REVIEW";
  const blocked = p.status === "s8a_blocked";
  const approved = ["approved", "s8b_verified", "released"].includes(p.status);
  const awaitingMerge = p.status === "approved";
  const reviewing = reviewer && (open(p) || awaitingMerge);
  const disabled = !reviewing || !ready || decision.isPending || editing;
  const missing = (spec && (!p.spec_review_items.length || confirmed.length !== p.spec_review_items.length))
    || pairs.length !== p.policy_migrations.length;
  function submit(action: Schema["Review"]["action"]) {
    update({ proposal_id: p.proposal_id }, true);
    decision.mutate(action);
  }
  return <div className="space-y-3 wrap-anywhere">
    <div className="space-y-2 border-b pb-3">
        <div className="flex flex-wrap items-center gap-2">
          <span className="badge neutral">{p.revision?`当前修订 v${p.revision}`:"早期版本"}</span>
          <span className={"badge " + riskTone[p.risk_level]}>{risk[p.risk_level]}风险</span>
          <span className={"badge " + (blocked ? "danger" : spec ? "warn" : approved ? "pass" : "info")}>
            {spec || blocked ? "S8a · " + p.status : p.status === "pending_review" ? "S8a 通过" : state[p.status]}
          </span>
        </div>
        <div className="flex flex-wrap items-center justify-between gap-2"><h2>{p.title}</h2>
          <Button onClick={() => update({ tab:"discussion", owner_skill:skill, proposal_id:p.proposal_id, pattern_id:null })}>与 Agent 研判</Button></div>
        <div className="flex flex-wrap gap-x-4 text-xs text-secondary">
          <code>{p.proposal_id} · {p.week_key}</code>
          <p>{p.improvement_layer === "bwd_knowledge" ? "来源 Skill" : "目标 Skill"}　<code>{p.skill_id}</code></p>
          <p>{layers[p.improvement_layer] ?? p.improvement_layer}　<code>{p.target_repo}</code></p>
        </div>
        {p.blocking_error && <details open={blocked} className="text-xs">
          <summary className="cursor-pointer text-secondary">{spec ? "条款来源已变更，查看预检日志" : "预检阻断原因"}</summary>
          <pre className="mt-2 rounded-md bg-subtle p-2">{p.blocking_error}</pre>
        </details>}
    </div>
    {p.latest_return && <section className="card space-y-2 p-4" aria-label="评测退回依据">
      <h2>{p.status==="draft"?"评测退回，等待修改":"本次返工依据"}</h2>
      <p>{p.latest_return.reason}</p>{p.status==="draft" && <p className="text-sm text-secondary">先修改该提案并核对新的单项预检回执，再采纳新修订。</p>}<a className="btn" href={"/evaluation?"+new URLSearchParams({skill_id:skill,tab:"gate",batch_run_id:p.latest_return.batch_run_id,
        ...(params.get("embed")==="1"?{embed:"1"}:{})})}>查看失败样本与原报告</a>
    </section>}
    <DraftChooser key={p.proposal_id} proposal={p.proposal_id} owner={skill} week={p.week_key}/>
    <ReviewDossier p={p}/>
    <RevisionHistory key={p.s8a_receipt_id} proposal={p.proposal_id} owner={skill}/>
      {(spec || !!p.spec_review_items.length) && <details className="warn rounded-lg p-3" open={spec}>
        <summary className="cursor-pointer font-semibold">受影响条款 · {p.spec_review_items.length}</summary>
        {p.spec_review_items.map(item => {
          const id = String(item.behavior_id);
          const cases = Array.isArray(item.case_ids) ? item.case_ids.join(", ") : "";
          return <div className="mt-2 space-y-1.5 text-xs text-primary" key={id}>
            <code className="block">{String(item.source)}</code>
            <p><code>behaviors.json</code>　{id}</p>
            <p><code>cases.json</code>　{cases || "无关联用例"}</p>
            <details><summary className="cursor-pointer">来源文件摘要</summary>
              <code>{String(item.baseline_sha256)} → {String(item.updated_sha256)}</code>
            </details>
            <label className="flex items-center gap-2">
              <input type="checkbox" checked={!!item.confirmed_by || confirmed.includes(id)}
                disabled={disabled || !spec} onChange={e => confirm(e.target.checked ?
                  [...confirmed, id] : confirmed.filter(v => v !== id))} />确认条款 {id}
            </label>
          </div>;
        })}
      </details>}
      {p.modifies_profile_disposition && <section aria-label="评测样本确认" className="card space-y-2 p-4">
        <div className="flex flex-wrap items-center justify-between gap-2">
          <div><h2>评测样本确认</h2>
            <p className="text-xs text-secondary">Profile 处置方式变更 · 这些样本用于验证新规则。已确认 {reviewing && !approved ? pairs.length : p.policy_migrations.filter(m => m.confirmed).length} / {p.policy_migrations.length} 项</p>
          </div>
          <Button aria-expanded={showSamples} onClick={() => { mountSamples(true); expandSamples(!showSamples); }}>{showSamples ? "收起样本" : "查看受影响的评测样本"}</Button>
        </div>
        {samplesOpened && <div className="space-y-2" hidden={!showSamples}>
          <p className="text-xs text-secondary">受影响样本　<code>{p.affected_eval_sample_ids.join("、") || "无"}</code></p>
          {p.policy_migrations.map(m => <Migration key={m.sample_id} item={m} disabled={disabled || awaitingMerge}
            pair={pairs.find(pair => pair.sample_id === m.sample_id)}
            onChange={pair => setPairs(prev => [...prev.filter(x => x.sample_id !== m.sample_id), ...pair])}/>)}
        </div>}
      </section>}
    <section className="card space-y-3 p-4">
      <h2><FileDiff />变更对比 <code title={p.base_version} className="ml-auto text-xs font-normal text-secondary">
        {p.target_repo} @ {p.base_version.slice(0, 10)}</code></h2>
      {editing ? <>
        <textarea aria-label="编辑 Git Diff" className="min-h-72 w-full rounded-md border bg-subtle p-3 font-mono text-xs"
          value={diff} spellCheck={false} onChange={e => write(e.target.value)} />
        <p className="text-secondary">保存会重新运行 S8a。请核对新回执和变更条款后再采纳。</p>
      </> : <Suspense fallback={<Loading />}><GitDiffPanel text={p.git_diff_text} repoId={p.target_repo} /></Suspense>}
      <details className="text-xs text-secondary"><summary className="cursor-pointer">核对 Diff 摘要与 S8a 回执</summary>
        <code>{p.diff_sha256}</code><br /><code>{p.s8a_receipt_id ?? "暂无回执"}</code></details>
      {reviewing ? <>
        {awaitingMerge && <p className="text-secondary">如基线已变更，可用原 Diff 重新运行 S8a。重跑或编辑后须重新采纳。</p>}
        <input aria-label="审核意见" placeholder="审核意见（选填）" className="field w-full" value={note} onChange={e => annotate(e.target.value)} />
        <div className="flex flex-wrap gap-2">
          {editing ? <>
            <Button disabled={decision.isPending} onClick={() => { edit(false); write(p.git_diff_text); }}>取消编辑</Button>
            <Button className="primary ml-auto" disabled={!diff.trim() || decision.isPending} onClick={() => submit("edit")}>保存并重跑 S8a</Button>
          </> : <>
            <Button disabled={decision.isPending} className="text-danger" onClick={() => submit("reject")}>驳回</Button>
            <Button className="ml-auto" disabled={disabled} onClick={() => edit(true)}>编辑后采纳</Button>
            {awaitingMerge ?
              <Button disabled={disabled || !p.s8a_receipt_id} onClick={() => submit("edit")}>重新运行 S8a</Button> :
              <Button className="primary" disabled={disabled || blocked || missing || (p.status==="draft" && !!p.latest_return) || !p.s8a_receipt_id}
                onClick={() => submit("approve")}>采纳</Button>}
          </>}
        </div>
        {decision.isPending && <Loading />}
        {decision.error && <Conflict error={decision.error} refresh={() => { decision.reset(); refresh(); }} />}
      </> : p.reviewer_note && <p>审核意见　{p.reviewer_note}</p>}
    </section>
  </div>;
}

function Migration({ item: m, pair, disabled, onChange }: {
  item: Schema["Migration"]; pair?: Schema["VersionPair"]; disabled: boolean; onChange: (p: Schema["VersionPair"][]) => void;
}) {
  const [base, baseline] = useState(pair?.baseline_sample_version ?? m.baseline_sample_version);
  const [next, candidate] = useState(pair?.candidate_sample_version ?? m.candidate_sample_version);
  const [checked, check] = useState(!!pair || (disabled && m.confirmed));
  const fields = [["基线", base, baseline], ["候选", next, candidate]] as const;
  return <div className="space-y-2 border-t pt-2 text-xs text-primary">
    <code>{m.sample_id}</code>
    <p>{m.old_expected_disposition} / {m.old_expected_route}<br />→ {m.new_expected_disposition} / {m.new_expected_route}</p>
    <div className="flex flex-wrap gap-2">
      {fields.map(([label, value, set]) => <label key={label}>{label}版本
        <input type="number" min={1} className="field ml-1 w-16" disabled={disabled} value={value || ""}
          onChange={e => { set(Number(e.target.value)); check(false); onChange([]); }} /></label>)}
    </div>
    <label className="flex gap-2"><input type="checkbox" checked={checked}
      disabled={disabled || ![base, next].every(n => n > 0 && Number.isSafeInteger(n))}
      onChange={e => {
        check(e.target.checked);
        onChange(e.target.checked ? [{ sample_id: m.sample_id, baseline_sample_version: base, candidate_sample_version: next }] : []);
      }} />确认引用这两个样本版本</label>
  </div>;
}

function Verification({ info, approved }: { info: Info; approved: Proposal[] }) {
  const { skill, caller, api } = useWorkspace();
  const { update } = useFilters();
  const cache = useQueryClient();
  const [ids, select] = useState<string[]>([]);
  const selected = ids.filter(id => approved.some(p => p.skill_id === skill && p.proposal_id === id));
  const receiptKey = ["ev", caller, "proofs", skill];
  const history = useQuery({ queryKey: [...receiptKey,"eligible"], queryFn: () => api.receipts(skill) });
  const submit = useMutation({
    mutationFn: () => api.verify({ skill_id: skill, proposal_ids: selected }),
    onSuccess: async () => {
      select([]);
      await Promise.all([
        cache.invalidateQueries({ queryKey: receiptKey }),
        cache.invalidateQueries({ queryKey: ["wb", caller, skill] }),
        cache.invalidateQueries({ queryKey: ["improvements", caller] }),
      ]);
    },
  });
  const canVerify = info.is_bwd_reviewer && info.status === "active" && !!info.eval_dir;
  return <section className="card space-y-3 p-4">
    <div className="flex flex-wrap items-center gap-2">
      <h2><GitMerge />合并验证</h2><code>{skill}</code>
      {!info.eval_dir && <span className="badge warn">未配置 eval_dir，仅支持探索试跑，无法运行 S8b</span>}
      <Button className="ml-auto" disabled={!canVerify || !selected.length || submit.isPending}
        onClick={() => submit.mutate()}>触发 S8b 合并验证（{selected.length}）</Button>
    </div>
    {approved.map(p => <div key={p.proposal_id} className="flex flex-wrap items-center gap-2">
      <label className="flex items-center gap-2">
        <input type="checkbox" disabled={!canVerify || submit.isPending} checked={selected.includes(p.proposal_id)}
          onChange={e => select(e.target.checked ? [...selected, p.proposal_id] : selected.filter(id => id !== p.proposal_id))} />
        <code>{p.proposal_id}</code> · {p.title}
      </label>
      {info.is_bwd_reviewer && <button className="text-brand hover:underline" onClick={() => {
        update({ proposal_id: p.proposal_id });
        window.scrollTo(0, 0);
      }}>重新审核</button>}
    </div>)}
    {!approved.length && <p className="text-secondary">暂无待合并的已采纳建议</p>}
    {submit.isPending && <Loading />}
    {submit.error && <Conflict error={submit.error} refresh={() => {
      submit.reset(); select([]); void cache.invalidateQueries({ queryKey: ["wb", caller, skill] });
    }} />}
    {history.error && <Failure error={history.error} retry={history.refetch} />}
    {history.data?.map(r => <div className="border-t pt-3 text-xs" key={r.receipt_id}>
      <span className="badge pass">S8b 通过</span>　<code>{r.candidate_tag}</code>
      <p className="mt-1 text-secondary">已合并建议　<code>{r.proposal_ids.join("、")}</code></p>
    </div>)}
  </section>;
}
