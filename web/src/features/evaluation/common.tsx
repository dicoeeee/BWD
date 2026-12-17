import { useEffect, useRef, type ReactNode } from "react";
import { useQueryClient } from "@tanstack/react-query";
import { X } from "lucide-react";
import type { Schema } from "@/api/client";
import { Button } from "@/components/ui/controls";
import { useFilters, useWorkspace } from "@/lib/scope";

export type Info = Schema["SkillDetail"];
export type Sample = Schema["EvalSampleVersionRecord"];
export type Release = Schema["ReleaseView"];
export const tiers = ["generic", "product", "project", "repo"] as const;
export const grades = ["p0_must_pass", "p1_core", "p2_extended"] as const;
export const difficulties = ["easy", "medium", "hard"] as const;
export const entries = ["mr_pipeline", "local_compile", "local_log_download", "version_pipeline"] as const;
export const goals = { efficiency: "执行效率", effectiveness: "修复效果", delivery_reliability: "交付可靠性" };
export const tags = (value: string) => [...new Set(value.split(/[,，\n]/).map(x => x.trim()).filter(Boolean))];
export const pct = (rate: number | null) => rate == null ? "—" : Number((rate * 100).toFixed(1)) + "%";
export const date = (time: string) => new Date(time).toISOString().slice(0, 16).replace("T", " ");
export function object(value: unknown): Record<string, unknown> {
  return value && typeof value === "object" && !Array.isArray(value) ? value as Record<string, unknown> : {};
}
export function Pill({ value }: { value: string | null }) {
  const tone = value === "PASS" || value === "completed" || value === "active" ? "pass" :
    value === "failed" || value === "BLOCK" ? "danger" :
    value?.includes("PENDING") || value === "suspect_defect" ? "warn" : "neutral";
  return <span className={"badge " + tone}>{value ?? "待评测"}</span>;
}

export function Modal({ title, children, close, drawer = false, busy = false, left = false }: {
  title: string; children: ReactNode; close: () => void; drawer?: boolean; busy?: boolean; left?: boolean;
}) {
  const ref = useRef<HTMLDialogElement>(null);
  useEffect(() => {
    const node = ref.current!;
    node.showModal();
    return () => node.close();
  }, []);
  return <dialog ref={ref} aria-label={title} onCancel={e => { e.preventDefault(); if (!busy) close(); }}
    className={"max-w-full space-y-4 overflow-auto border bg-surface p-5 text-primary backdrop:bg-black/25 " +
      (drawer ? "ml-auto h-dvh max-h-dvh w-[620px]" : left ? "m-auto max-h-[92dvh] w-[536px] rounded-xl xl:ml-5" : "m-auto max-h-[92dvh] w-[690px] rounded-xl")}>
    <h2>{title}<Button title="关闭" className="icon ml-auto" disabled={busy} onClick={close}><X /></Button></h2>
    {children}
  </dialog>;
}

export function useReleaseRefresh() {
  const cache = useQueryClient();
  const { caller } = useWorkspace();
  const { update } = useFilters();
  return async (row?: Release) => {
    await Promise.all([["active"], ["ev", caller], ["wb", caller], ["snapshots", caller]]
      .map(queryKey => cache.invalidateQueries({ queryKey })));
    if (row) update({ tab: "releases", timeline: null, release_id: row.release_id,
      action: null, snapshot_id: null, batch_run_id: null, skill_id: row.skill_id });
  };
}

export function Stat({ label, children, foot }: { label: string; children: ReactNode; foot?: ReactNode }) {
  return <div className="min-w-0 space-y-1">
    <div className="text-xs text-secondary">{label}</div>
    <div className="text-[21px] leading-7 font-semibold tracking-tight">{children}</div>
    {foot && <div className="text-xs text-secondary">{foot}</div>}
  </div>;
}

export function Proof({ title, value }: { title: string; value: unknown }) {
  return <details className="min-w-0">
    <summary className="cursor-pointer text-xs font-medium text-secondary">{title}</summary>
    <pre className="mt-2 max-h-72 overflow-auto rounded-lg bg-subtle p-3 text-xs">{JSON.stringify(value, null, 2)}</pre>
  </details>;
}
