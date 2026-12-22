import { useLayoutEffect, useRef, type ReactNode } from "react";
import { Link } from "react-router";
import { ArrowUpRight, X } from "lucide-react";
import { Button, Failure } from "@/components/ui/controls";
import { RequestError } from "@/api/client";
import { scopedUrl, useFilters, useWorkspace } from "@/lib/scope";

export function Dialog({ title, close, children, busy }: {
  title: string; close: () => void; children: ReactNode; busy?: boolean;
}) {
  const ref = useRef<HTMLDialogElement>(null);
  useLayoutEffect(() => {
    const el = ref.current!;
    el.showModal();
    return () => el.close();
  }, []);
  return <dialog ref={ref} aria-label={title} onCancel={e => {
    e.preventDefault();
    if (!busy) close();
  }} className="fixed inset-0 m-auto max-h-[88dvh] w-[610px] max-w-[94vw] rounded-xl border bg-surface text-primary backdrop:bg-black/30">
    <div className="panel-head sticky top-0 z-10 border-b bg-surface">
      <h2>{title}</h2><Button title="关闭" className="icon" onClick={close} disabled={busy}><X /></Button>
    </div>
    <div className="space-y-4 p-5 wrap-anywhere">{children}</div>
  </dialog>;
}

export function Conflict({ error, refresh }: { error: Error; refresh: () => void }) {
  return error instanceof RequestError && error.status === 409 ?
    <div role="alert" className="warn flex flex-wrap items-center gap-2 rounded-lg p-3">
      <strong>提交冲突，刷新后请重新核对。</strong>{error.message}
      <Button onClick={refresh}>刷新数据</Button>
    </div> : <Failure error={error} />;
}

export function TaskLink({ id }: { id: string }) {
  const { skill } = useWorkspace();
  const { params } = useFilters();
  return <Link className="inline-flex items-center gap-1 font-mono text-brand hover:underline"
    to={scopedUrl("/audit", params, skill) + "&task=" + encodeURIComponent(id)}>
    {id}<ArrowUpRight size={13} />
  </Link>;
}

export const layers: Record<string, string> = {
  generic_skill: "通用 Skill", enterprise_profile: "分类 Profile", enterprise_policy: "企业修复策略",
  enterprise_output: "输出规范", case_source_config: "案例源配置", bwd_knowledge: "知识与案例",
};
export const causes: Record<string, string> = {
  knowledge_gap: "知识缺失", rule_defect: "规则缺陷", rule_conflict_or_unclear: "规则冲突或不清",
  non_compliance: "执行不遵从", case_or_kb_quality: "案例或知识质量", applicability_misjudgment: "适用性误判",
  tool_script_defect: "工具脚本缺陷", cost_redundancy: "成本冗余", clean_pass_control: "干净通过对照",
  profile_misconfig: "分类配置不当", enterprise_policy_misconfig: "策略配置不当", enterprise_output_spec_defect: "输出规范缺陷",
};

export const decisionLabels = { awaiting_evidence:"待补证",no_change:"暂不修改",external:"外部跟踪",reopen:"重新研判" };
