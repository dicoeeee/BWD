import { useEffect, useRef, useState } from "react";
import { useMutation, useQuery, useQueryClient } from "@tanstack/react-query";
import { Link } from "react-router";
import { Database, ExternalLink, X } from "lucide-react";
import { Button, Failure, Loading, Select } from "@/components/ui/controls";
import { useWorkspace } from "@/lib/scope";
import type { Schema } from "@/api/client";

export function ActiveRelease() {
  const { api, caller, skill } = useWorkspace();
  const { data, error } = useQuery({
    queryKey: ["active", caller, skill], queryFn: () => api.active(skill),
  });
  if (error) return <span className="text-danger">版本读取失败</span>;
  if (!data) return null;
  const links = data.skills.flatMap(s => {
    if (!s.release_id) return [];
    const label = `${s.skill_id} · ${s.release_id} · ${s.live?.active_version ?? "—"}`;
    return [<Link key={s.skill_id} title={label} aria-label={label}
      to={"/evaluation?" + new URLSearchParams({
        tab: "releases", release_id: s.release_id, skill_id: s.skill_id,
      })}><i /><code>{s.release_id}</code><ExternalLink size={12} /></Link>];
  });
  return <div className="versions">
    {links.length <= 3 ? links : <>
      {links.slice(0, 2)}
      <details className="relative shrink-0">
        <summary className="cursor-pointer whitespace-nowrap">另 {links.length - 2} 个</summary>
        <div className="card absolute top-8 right-0 grid max-h-72 gap-2 overflow-y-auto p-3"
          onClick={e => e.currentTarget.parentElement?.removeAttribute("open")}>
          {links.slice(2)}
        </div>
      </details>
    </>}
    {!links.length && <span>暂无在线发布</span>}
    <span title={data.snapshot_id ?? ""}><Database size={13} /> KB {data.snapshot_id?.slice(0, 10) ?? "—"}</span>
  </div>;
}

type Mode = NonNullable<Schema["EvalDemoMode"]["platform_a_mode"]>;
const modes: Record<Mode, string> = {
  normal: "正常", explicit_terminal_failure: "明确失败", timeout_but_activated: "超时，已激活",
  timeout_and_old_not_in_flight: "超时，旧版本且无在途请求",
  timeout_and_in_flight_old: "超时，旧版本仍在途",
  timeout_and_digest_mismatch: "超时，摘要不匹配",
  timeout_and_query_fails: "超时，查询失败", timeout_and_third_version: "超时，第三版本",
};

export function DemoControls() {
  const { api, caller } = useWorkspace();
  const cache = useQueryClient();
  const [open, setOpen] = useState(false);
  const root = useRef<HTMLDivElement>(null);
  const key = ["demo", caller];
  const { data, error, isFetching } = useQuery({
    queryKey: key, queryFn: api.faults, enabled: open, staleTime: 0,
  });
  const apply = useMutation({
    mutationFn: api.setPlatform,
    onSuccess: result => {
      cache.setQueryData(key, result);
      cache.invalidateQueries({ queryKey: ["active"] });
    },
  });
  useEffect(() => {
    if (!open) return;
    const outside = (e: PointerEvent) => { if (!root.current?.contains(e.target as Node)) setOpen(false); };
    const escape = (e: KeyboardEvent) => { if (e.key === "Escape") setOpen(false); };
    document.addEventListener("pointerdown", outside);
    document.addEventListener("keydown", escape);
    return () => {
      document.removeEventListener("pointerdown", outside);
      document.removeEventListener("keydown", escape);
    };
  }, [open]);
  return <div className="relative" ref={root}>
    <button className="badge warn" aria-expanded={open} onClick={() => setOpen(!open)}>MOCK MODE</button>
    {open && <div className="card absolute top-9 right-0 w-72 space-y-3 p-4" role="dialog" aria-label="演示场景">
      <h2>演示场景<Button className="icon ml-auto" onClick={() => setOpen(false)} title="关闭"><X /></Button></h2>
      {error ? <Failure error={error} /> : !data ? <Loading /> : <>
        <label>平台 A
          <Select className="mt-1 w-full" aria-label="平台 A 故障模式" value={data.platform_a_mode ?? ""}
            disabled={!data.platform_a_mode || caller !== "reviewer" || apply.isPending || isFetching}
            onChange={e => apply.mutate(e.target.value as Mode)}>
            {!data.platform_a_mode && <option value="">不可用</option>}
            {Object.entries(modes).map(([mode, label]) => <option key={mode} value={mode}>{label}</option>)}
          </Select>
        </label>
        <div className="text-xs text-secondary">快速评测 · {data.eval_fast_demo_mode ? "开启" : "关闭"}
          {caller !== "reviewer" && " · 仅 reviewer 可调整"}</div>
      </>}
      {apply.error && <Failure error={apply.error} />}
    </div>}
  </div>;
}
