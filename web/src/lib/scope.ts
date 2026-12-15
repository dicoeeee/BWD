import { createContext, useContext } from "react";
import { useSearchParams } from "react-router";
import type { client, Schema } from "@/api/client";

export type Theme = "light" | "dark";
export type Scope = {
  api: ReturnType<typeof client>;
  caller: string | null;
  skill: string;
  visible: Schema["SkillView"][];
  theme: Theme;
};

export const Workspace = createContext<Scope | null>(null);

export function useWorkspace() {
  const scope = useContext(Workspace);
  if (!scope) throw new Error("Missing workspace");
  return scope;
}

export function useFilters() {
  const [params, setParams] = useSearchParams();
  const update = (changes: Record<string, string | null>, replace = false) => {
    const next = new URLSearchParams(params);
    for (const [key, value] of Object.entries(changes)) {
      if (value) next.set(key, value);
      else next.delete(key);
    }
    setParams(next, { replace, preventScrollReset: true });
  };
  return { params, update };
}

export function scopedUrl(path: string, params: URLSearchParams, skill: string) {
  const query = new URLSearchParams({ skill_id: skill });
  if (params.get("embed") === "1") query.set("embed", "1");
  return path + "?" + query;
}
