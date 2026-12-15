import type { ComponentProps, ReactNode } from "react";
import { ChevronDown, CircleAlert, Inbox, LoaderCircle } from "lucide-react";
import { RequestError } from "@/api/client";

export function Button({ className = "", ...props }: ComponentProps<"button">) {
  return <button type="button" data-slot="button" className={`btn ${className}`} {...props} />;
}

export function Select({ icon, className = "", ...props }: ComponentProps<"select"> & { icon?: ReactNode }) {
  return <span className={`select ${className}`}>{icon}<select {...props} /><ChevronDown size={14} /></span>;
}

export function Loading() {
  return <div role="status" className="flex items-center justify-center gap-2 p-5 text-secondary">
    <LoaderCircle size={16} className="animate-spin" />正在加载…
  </div>;
}

export function Failure({ error, retry }: { error: Error; retry?: () => void }) {
  const code = error instanceof RequestError ? error.status : null;
  return <div role="alert" className="flex flex-wrap items-center gap-2 rounded-lg bg-danger-bg p-3 text-danger">
    <CircleAlert size={16} />{code === 403 ? "403 · 无权访问当前范围" : `请求失败 ${code ?? ""} · ${error.message}`}
    {retry && <Button onClick={retry}>重试</Button>}
  </div>;
}

export function Empty({ children }: { children: ReactNode }) {
  return <div className="flex min-h-40 flex-col items-center justify-center gap-3 text-secondary">
    <Inbox size={27} strokeWidth={1.5} className="text-muted" />{children}
  </div>;
}

export function Status({ value }: { value: string }) {
  const tone = value === "success" || value === "merged" ? "pass" :
    value === "failed" || value.includes("timeout") ? "danger" : "neutral";
  return <span className={`badge ${tone}`}>{value}</span>;
}
