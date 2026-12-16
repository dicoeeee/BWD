import createClient from "openapi-fetch";
import type { components, paths } from "./schema";

export type Schema = components["schemas"];
export type Query<P extends keyof paths> =
  NonNullable<NonNullable<paths[P]["get"]>["parameters"]["query"]>;

export class RequestError extends Error {
  constructor(public readonly status: number, message: string) {
    super(message);
  }
}

async function read<T>(request: Promise<{ data?: T; response: Response; error?: unknown }>) {
  const { data, response, error } = await request;
  if (!response.ok || data === undefined) {
    const message = error && typeof error === "object" && "message" in error
      ? String(error.message) : response.statusText;
    throw new RequestError(response.status, message);
  }
  return data;
}

export const readiness = () => read(createClient<paths>().GET("/readyz"));

type ItemKey = Pick<Schema["Item"], "repo_id" | "node_id">;

export function client(caller: string | null, baseUrl?: string) {
  const http = createClient<paths>({ baseUrl, headers: caller ? { "X-BWD-User": caller } : {} });
  return {
    snapshots: () => read(http.GET("/api/v1/kb/snapshots")),
    buildSnapshot: (body: Schema["SnapshotBuild"]) => read(http.POST("/api/v1/kb/snapshots/build", { body })),
    search: (body: Schema["HumanSearch"], signal: AbortSignal) =>
      read(http.POST("/api/v1/kb/search", { body, signal })),
    graph: (body: Schema["HumanGraph"], signal: AbortSignal) =>
      read(http.POST("/api/v1/kb/graph", { body, signal })),
    item: (path: ItemKey, snapshot_id: string, signal: AbortSignal, product?: string) =>
      read(http.GET("/api/v1/kb/items/{repo_id}/{node_id}", { params: { path, query: { snapshot_id, product } }, signal })),
    edit: (path: ItemKey, body: Schema["Edit"]) =>
      read(http.PUT("/api/v1/kb/items/{repo_id}/{node_id}", { params: { path }, body })),
    promote: (path: ItemKey, body: Schema["Promotion"]) =>
      read(http.POST("/api/v1/kb/items/{repo_id}/{node_id}/promote", { params: { path }, body })),
    diff: (path: ItemKey, query: Query<"/api/v1/kb/items/{repo_id}/{node_id}/diff">) =>
      read(http.GET("/api/v1/kb/items/{repo_id}/{node_id}/diff", { params: { path, query } })),
    migrations: (product: string, signal: AbortSignal) =>
      read(http.GET("/api/v1/kb/wiki-migrations", { params: { query: { product } }, signal })),
    migration: (migration_id: string, signal: AbortSignal) =>
      read(http.GET("/api/v1/kb/wiki-migrations/{migration_id}", { params: { path: { migration_id } }, signal })),
    importWiki: (body: Schema["BatchRequest"]) =>
      read(http.POST("/api/v1/kb/wiki-migrations/batches", { body })),
    batch: (batch_id: string) =>
      read(http.GET("/api/v1/kb/wiki-migrations/batches/{batch_id}", { params: { path: { batch_id } } })),
    decide: (migration_id: string, body: Schema["Decision"]) =>
      read(http.POST("/api/v1/kb/wiki-migrations/{migration_id}/decision", { params: { path: { migration_id } }, body })),
    skills: () => read(http.GET("/api/v1/skills")),
    skill: (skill_id: string) =>
      read(http.GET("/api/v1/skills/{skill_id}", { params: { path: { skill_id } } })),
    bindings: (skill_id: string) =>
      read(http.GET("/api/v1/skills/{skill_id}/bindings", { params: { path: { skill_id } } })),
    resolve: (query: Query<"/api/v1/skills/resolve">) =>
      read(http.GET("/api/v1/skills/resolve", { params: { query } })),
    register: (body: Schema["SkillDefinition"]) => read(http.POST("/api/v1/skills", { body })),
    updateSkill: (skill_id: string, body: Schema["SkillPatch"]) =>
      read(http.PATCH("/api/v1/skills/{skill_id}", { params: { path: { skill_id } }, body })),
    bind: (skill_id: string, body: Schema["BindingDefinition"]) =>
      read(http.POST("/api/v1/skills/{skill_id}/bindings", { params: { path: { skill_id } }, body })),
    updateBinding: (skill_id: string, binding_id: string, body: Schema["BindingPatch"]) =>
      read(http.PATCH("/api/v1/skills/{skill_id}/bindings/{binding_id}", {
        params: { path: { skill_id, binding_id } }, body,
      })),
    patterns: (skill_id: string, q: string) =>
      read(http.GET("/api/v1/workbench/patterns", { params: { query: { skill_id, q } } })),
    patchPattern: (pattern_id: string, body: Schema["Patch"]) =>
      read(http.PATCH("/api/v1/workbench/patterns/{pattern_id}", { params: { path: { pattern_id } }, body })),
    merge: (body: Schema["Merge"]) => read(http.POST("/api/v1/workbench/patterns/merge", { body })),
    configs: (skill_id: string) =>
      read(http.GET("/api/v1/workbench/configs", { params: { query: { skill_id } } })),
    proposals: (skill_id: string) =>
      read(http.GET("/api/v1/workbench/proposals", { params: { query: { skill_id } } })),
    submit: (body: Schema["ManualProposal"]) => read(http.POST("/api/v1/workbench/proposals", { body })),
    review: (proposal_id: string, body: Schema["Review"]) =>
      read(http.POST("/api/v1/workbench/proposals/{proposal_id}/review", { params: { path: { proposal_id } }, body })),
    verify: (body: Schema["Verify"]) => read(http.POST("/api/v1/workbench/s8b/verify", { body })),
    receipts: (skill_id: string) =>
      read(http.GET("/api/v1/workbench/s8b/receipts", { params: { query: { skill_id } } })),
    samples: (skill_id: string, week_key: string | null) =>
      read(http.GET("/api/v1/workbench/audit-sample", { params: { query: { skill_id, week_key } } })),
    grade: (card_id: string, body: Schema["Grade"]) =>
      read(http.POST("/api/v1/workbench/audit-sample/{card_id}", { params: { path: { card_id } }, body })),
    active: (skill: string) => read(http.GET("/api/v1/releases/active", {
      params: { query: skill === "all" ? {} : { skill_id: skill } },
    })),
    faults: () => read(http.GET("/api/v1/dev/mock-faults")),
    setPlatform: (platform_a_mode: NonNullable<Schema["EvalDemoMode"]["platform_a_mode"]>) =>
      read(http.POST("/api/v1/dev/mock-faults", { body: { platform_a_mode } })),
    weekly: (query: Query<"/api/v1/workbench/overview/weekly">) =>
      read(http.GET("/api/v1/workbench/overview/weekly", { params: { query } })),
    tasks: (query: Query<"/api/v1/audit/tasks">) =>
      read(http.GET("/api/v1/audit/tasks", { params: { query } })),
    task: (healing_task_id: string, query?: Query<"/api/v1/audit/tasks/{healing_task_id}">) =>
      read(http.GET("/api/v1/audit/tasks/{healing_task_id}", { params: { path: { healing_task_id }, query } })),
  };
}
