import { useState } from "react";
import { useQuery } from "@tanstack/react-query";
import { ArrowUpRight } from "lucide-react";
import { Link } from "react-router";
import type { Schema } from "@/api/client";
import { Failure, Loading, Select } from "@/components/ui/controls";
import { scopedUrl, useFilters, useWorkspace } from "@/lib/scope";
import { causes } from "./shared";
import { ReviewCases } from "./ReviewCases";
import { reviewFiles, ruleLabel } from "./reviewChange";

type Proposal = Schema["ProposalView"];
type Files = ReturnType<typeof reviewFiles>;

function excerpt(text?: string) {
  const first = text?.split(/\n\s*\n|\n\s*\|/)[0]?.replaceAll("`", "").trim() ?? "";
  return first.length > 280 ? first.slice(0, 280) + "…" : first;
}

function Change({ p, files }: { p: Proposal; files: Files }) {
  return <section aria-label="拟议改动" className="card min-w-0 space-y-2 p-4">
    <h2>拟议改动</h2>
    {files.length === 0 && <><p>没有可提取的逐行变更，请核对下方完整 Diff。</p><code>{p.target_files.join("、")}</code></>}
    {files.map((file, i) => <div key={i} className="space-y-2">
      <p className="text-xs text-secondary"><code>{file.path}</code></p>
      {file.deltas.map(({before, after}) => <div key={after.code} className="space-y-2">
        <p><strong>{after.description}</strong>　<code className="text-secondary">{after.code}</code></p>
        <div className="grid gap-2 sm:grid-cols-2">
          <div className="rounded-md border p-2"><span className="block text-xs text-secondary">当前规则</span>{ruleLabel(before)}</div>
          <div className="info rounded-md p-2"><span className="block text-xs">拟改为</span><strong>{ruleLabel(after)}</strong></div>
        </div>
      </div>)}
      {!file.deltas.length && <>{(["移除", "加入"] as const).map((label, index) => {
        const lines = (index ? file.added : file.removed).filter(l => l.trim());
        if (!lines.length) return null;
        return <div key={label} className="flex items-baseline gap-2"><span className="shrink-0 text-xs text-secondary">{label}</span>
          <code className="min-w-0 whitespace-pre-wrap">{excerpt(lines.slice(0, 3).join("\n"))}{lines.length > 3 && "…"}</code></div>;
      })}{!file.added.length && !file.removed.length && <p>文件元数据变更，见下方完整 Diff。</p>}</>}
    </div>)}
  </section>;
}

export function ReviewDossier({ p }: { p: Proposal }) {
  const { api, caller, skill } = useWorkspace();
  const { params } = useFilters();
  const [selection, choose] = useState(0);
  const [roundIndex, chooseRound] = useState(0);
  const card = p.evidence_cards[selection];
  const taskId = card?.healing_task_id;
  const roundNo = card?.round_numbers[roundIndex];
  const source = useQuery({ queryKey: ["task", caller, skill, taskId], enabled: !!taskId, queryFn: () => api.task(taskId!) });
  const detail = !source.error && source.data?.task.skill_id === p.skill_id ? source.data : undefined;
  const round = detail?.rounds.find(r => r.round_no === roundNo);
  const sections = !round?.report_missing ? round?.parsed_report_sections : null;
  const categories = [...new Set(detail?.classifications.filter(c => c.round_no === roundNo).map(c => c.primary_category) ?? [])];
  const files = reviewFiles(p);
  const targets = files.flatMap(file => file.deltas.map(d => d.after));
  const targetCodes = [...new Set(targets.map(t => t.code))];
  const outside = categories.length > 0 && targetCodes.length > 0 &&
    !categories.some(c => targetCodes.some(t => c === t || c.startsWith(t + "/")));
  const category = targetCodes.length === 1 ? targetCodes[0] : categories.length === 1 ? categories[0] : undefined;
  const query = targets.find(t => t.code === category)?.description || category;
  const audit = scopedUrl("/audit", params, skill) + "&task=" + encodeURIComponent(taskId ?? "") +
    (roundNo === undefined ? "" : "&focus_round=" + roundNo);
  const control = card?.attribution_type === "clean_pass_control";
  return <div className="grid items-stretch gap-3 lg:grid-cols-2">
    <section aria-label="问题现象" className="card min-w-0 space-y-2 p-4">
      <h2>问题现象</h2>
      {!card ? <p className="text-secondary">这张提案没有可核对的现场任务。</p> : <>
        <div className="flex flex-wrap items-center gap-2 text-xs text-secondary">
          {p.evidence_cards.length > 1 && <Select aria-label="选择现场证据" value={selection} onChange={e => {
            choose(Number(e.target.value)); chooseRound(0);
          }}>{p.evidence_cards.map((c, i) => <option key={c.card_id} value={i}>{c.healing_task_id} · {c.card_id}</option>)}</Select>}
          <Link className="inline-flex items-center gap-1 text-brand hover:underline" to={audit}>
            <code>{taskId}</code><span>{roundNo === undefined ? "任务审计" : "第 " + roundNo + " 轮原文"}</span><ArrowUpRight size={13}/></Link>
          {card.round_numbers.length > 1 && <Select aria-label="选择引用轮次" value={roundIndex}
            onChange={e => chooseRound(Number(e.target.value))}>{card.round_numbers.map((n, i) => <option key={n} value={i}>第 {n} 轮</option>)}</Select>}
          {round && <span>外层验证{({success:"通过", failed:"失败", skip:"跳过", no_receipt:"无回执", not_applicable:"不适用"} as Record<string,string>)[round.outer_verify_status ?? ""] ?? "无明确结论"}</span>}
        </div>
        {source.error ? <Failure error={source.error} retry={source.refetch}/> : source.isPending ? <Loading/> : <>
          <p className="leading-relaxed">{excerpt(sections?.["2"]) || excerpt(sections?.["1"]) ||
            (roundNo === undefined ? "证据卡没有标明引用轮次。" : "该轮没有可读取的问题描述。")}</p>
          {excerpt(sections?.["3"]) && <details className="text-xs text-secondary"><summary className="cursor-pointer">查看现场实际修复</summary>
            <p className="mt-1 leading-5">{excerpt(sections?.["3"])}</p></details>}
        </>}
        <details className="text-xs text-secondary">
          <summary className="cursor-pointer">冻结证据卡 · {p.evidence_cards.length} 张　{control ? "成功对照" : causes[card.attribution_type] ?? card.attribution_type}</summary>
          <div className="mt-1 space-y-1"><code>{card.card_id}</code>
            <p>卡片分类　{card.primary_category}</p><p>引用材料　{card.evidence_kinds.join("、") || "未记录"}</p></div>
        </details>
      </>}
    </section>
    <Change p={p} files={files}/>
    <section aria-label="修改理由与依据" className="card min-w-0 space-y-2 p-4">
      <h2>修改理由与依据</h2>
      <p className="leading-relaxed"><strong>提交人说明　</strong>{p.change_rationale || "当前可见材料里没有说明为什么要改。"}</p>
      {card && <p className="text-secondary"><strong>归因记录　</strong>{card.root_cause || "未记录"}{control && "（成功对照）"}。</p>}
      {categories.length > 0 && <p className="text-xs text-secondary">本轮故障分类　<code>{categories.join("、")}</code></p>}
      {outside ? <p className="warn rounded-md p-2 leading-relaxed">本轮分类与拟改规则不符。仅凭这条记录，无法判断是否应调整
        <code> {targetCodes.join("、")} </code>的处置方式。</p> :
        control ? <p className="warn rounded-md p-2">这是成功对照。仍需核实当前规则导致了什么问题。</p> :
        !card ? <p className="text-secondary">尚无现场记录可供核实。</p> : null}
    </section>
    <ReviewCases task={detail?.task} round={round} category={category} query={query}/>
  </div>;
}
