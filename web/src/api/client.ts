import createClient from "openapi-fetch";
import type { components, paths } from "./schema";

export type Schema = components["schemas"];
export type Query<P extends keyof paths> =
  NonNullable<NonNullable<paths[P]["get"]>["parameters"]["query"]>;

export class RequestError extends Error {
  constructor(public readonly status: number, message: string, public readonly code?: Schema["ApiError"]["code"]) {
    super(message);
  }
}

async function read<T>(request: Promise<{ data?: T; response: Response; error?: unknown }>) {
  const { data, response, error } = await request;
  if (!response.ok || data === undefined) {
    const message = error && typeof error === "object" && "message" in error
      ? String(error.message) : response.statusText;
    const code = error && typeof error === "object" && "code" in error ? String(error.code) : undefined;
    throw new RequestError(response.status, message, code);
  }
  return data;
}

export const readiness = () => read(createClient<paths>().GET("/readyz"));

type ItemKey = Pick<Schema["Item"], "repo_id" | "node_id">;

type DiscussionPath = { subject_kind: Schema["DiscussionSubject"]; subject_id: string };
type DiscussionQuery = Query<"/api/v1/workbench/discussions/{subject_kind}/{subject_id}">;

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
    discussion: (path: DiscussionPath, query: DiscussionQuery) =>
      read(http.GET("/api/v1/workbench/discussions/{subject_kind}/{subject_id}", { params: { path, query } })),
    ask: (path: DiscussionPath, query: DiscussionQuery, body: Schema["Ask"]) =>
      read(http.POST("/api/v1/workbench/discussions/{subject_kind}/{subject_id}/turns", { params: { path, query }, body })),
    retryDiscussion: (path: DiscussionPath, query: DiscussionQuery, turn_id: string) =>
      read(http.POST("/api/v1/workbench/discussions/{subject_kind}/{subject_id}/turns/{turn_id}/retry", { params: { path: {...path, turn_id}, query } })),
    decideDiscussion: (path: DiscussionPath, query: DiscussionQuery, body: Schema["Decide"]) =>
      read(http.POST("/api/v1/workbench/discussions/{subject_kind}/{subject_id}/decisions", { params: { path, query }, body })),
    improvements: (skill_id: string, week_key?: string) =>
      read(http.GET("/api/v1/workbench/improvements", { params: { query: { skill_id, week_key } } })),
    workbenchEvidence: (pattern_id: string, skill_id: string, week_key?: string, offset = 0) =>
      read(http.GET("/api/v1/workbench/patterns/{pattern_id}/evidence", {
        params: { path: { pattern_id }, query: { skill_id, week_key, offset, limit: 10 } },
      })),
    evidenceHistory: (pattern_id: string, skill_id: string, week_key?: string, offset = 0) =>
      read(http.GET("/api/v1/workbench/patterns/{pattern_id}/evidence/history", {
        params: { path: { pattern_id }, query: { skill_id, week_key, offset, limit: 10 } },
      })),
    decideEvidence: (pattern_id: string, card_id: string, body: Schema["EvidenceDecision"]) =>
      read(http.POST("/api/v1/workbench/patterns/{pattern_id}/evidence/{card_id}", {
        params: { path: { pattern_id, card_id } }, body,
      })),
    patchPattern: (pattern_id: string, body: Schema["Patch"]) =>
      read(http.PATCH("/api/v1/workbench/patterns/{pattern_id}", { params: { path: { pattern_id } }, body })),
    merge: (body: Schema["Merge"]) => read(http.POST("/api/v1/workbench/patterns/merge", { body })),
    configs: (skill_id: string) =>
      read(http.GET("/api/v1/workbench/configs", { params: { query: { skill_id } } })),
    proposals: (skill_id: string) =>
      read(http.GET("/api/v1/workbench/proposals", { params: { query: { skill_id } } })),
    draftPreview: (skill_id: string, turn_id: string) =>
      read(http.GET("/api/v1/workbench/drafts/{turn_id}", { params: { path: { turn_id }, query: { skill_id } } })),
    applyDraft: (skill_id: string, turn_id: string, body: Schema["DraftExpectation"]) =>
      read(http.POST("/api/v1/workbench/drafts/{turn_id}/apply", { params: { path: { turn_id }, query: { skill_id } }, body })),
    revisions: (skill_id: string, proposal_id: string) =>
      read(http.GET("/api/v1/workbench/proposals/{proposal_id}/revisions", { params: { path: { proposal_id }, query: { skill_id } } })),
    proposalDrafts: (skill_id: string, proposal_id: string) =>
      read(http.GET("/api/v1/workbench/proposals/{proposal_id}/drafts", { params: { path: { proposal_id }, query: { skill_id } } })),
    submit: (body: Schema["ManualProposal"]) => read(http.POST("/api/v1/workbench/proposals", { body })),
    review: (proposal_id: string, body: Schema["Review"]) =>
      read(http.POST("/api/v1/workbench/proposals/{proposal_id}/review", { params: { path: { proposal_id } }, body })),
    verify: (body: Schema["Verify"]) => read(http.POST("/api/v1/workbench/s8b/verify", { body })),
    receipts: (skill_id: string, include_returned = false) =>
      read(http.GET("/api/v1/workbench/s8b/receipts", { params: { query: { skill_id, ...(include_returned ? {include_returned:true} : {}) } } })),
    samples: (skill_id: string, week_key: string | null) =>
      read(http.GET("/api/v1/workbench/audit-sample", { params: { query: { skill_id, week_key } } })),
    grade: (card_id: string, body: Schema["Grade"]) =>
      read(http.POST("/api/v1/workbench/audit-sample/{card_id}", { params: { path: { card_id } }, body })),
    active: (skill: string) => read(http.GET("/api/v1/releases/active", {
      params: { query: skill === "all" ? {} : { skill_id: skill } },
    })),
    datasets: () => read(http.GET("/api/v1/eval/datasets")),
    evalSamples: () => read(http.GET("/api/v1/eval/samples")),
    heatmap: () => read(http.GET("/api/v1/eval/samples/heatmap")),
    createSample: (body: Schema["EvalSampleUpsertRequest"]) =>
      read(http.POST("/api/v1/eval/samples", { params: { query: { create_only: true } }, body })),
    editSample: (sample_id: string, body: Schema["EvalSamplePatchRequest"]) =>
      read(http.PATCH("/api/v1/eval/samples/{sample_id}", { params: { path: { sample_id } }, body })),
    repro: (sample_id: string, sample_version: number) =>
      read(http.POST("/api/v1/eval/samples/{sample_id}/verify-repro", {
        params: { path: { sample_id } }, body: { sample_version },
      })),
    freeze: (body: Schema["DatasetFreezeRequest"]) => read(http.POST("/api/v1/eval/datasets/freeze", { body })),
    preview: (body: Schema["PreviewRequest"], signal: AbortSignal) =>
      read(http.POST("/api/v1/eval/samples/query", { body, signal })),
    batches: () => read(http.GET("/api/v1/eval/batches")),
    submitBatch: (body: Schema["BatchSubmit"], signal: AbortSignal) =>
      read(http.POST("/api/v1/eval/batches", { body, signal })),
    reworkOptions: (batch_run_id:string) =>
      read(http.GET("/api/v1/eval/batches/{batch_run_id}/rework",{params:{path:{batch_run_id}}})),
    retryCandidate: (batch_run_id:string, body:Schema["ReceiptRequest"]) =>
      read(http.POST("/api/v1/eval/batches/{batch_run_id}/retry",{params:{path:{batch_run_id}},body})),
    returnCandidate: (batch_run_id:string, body:Schema["ReturnRequest"]) =>
      read(http.POST("/api/v1/eval/batches/{batch_run_id}/return",{params:{path:{batch_run_id}},body})),
    report: (batch_run_id: string) =>
      read(http.GET("/api/v1/eval/batches/{batch_run_id}", { params: { path: { batch_run_id } } })),
    findings: (batch_run_id: string) => read(http.GET("/api/v1/eval/findings", {
      params: { query: { batch_run_id, source_type: "eval_run", state: "rule_triggered" } },
    })),
    reviewFinding: (finding_id: string, body: Schema["FindingReview"]) =>
      read(http.POST("/api/v1/eval/findings/{finding_id}/review", { params: { path: { finding_id } }, body })),
    eligibility: (batch_run_id: string) => read(http.GET("/api/v1/releases/eligibility", {
      params: { query: { batch_run_id } },
    })),
    releases: () => read(http.GET("/api/v1/releases")),
    publish: (body: Schema["Publish"]) => read(http.POST("/api/v1/releases", { body })),
    rollback: (release_id: string, body: Schema["Rollback"]) =>
      read(http.POST("/api/v1/releases/{release_id}/rollback", { params: { path: { release_id } }, body })),
    resume: (release_id: string) =>
      read(http.POST("/api/v1/releases/{release_id}/resume", { params: { path: { release_id } } })),
    confirm: (release_id: string, body: Schema["ManualConfirmation"]) =>
      read(http.POST("/api/v1/releases/{release_id}/manual-confirm", { params: { path: { release_id } }, body })),
    observe: (release_id: string) =>
      read(http.GET("/api/v1/releases/{release_id}/live-observation", { params: { path: { release_id } } })),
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
