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

export function client(caller: string | null, baseUrl?: string) {
  const http = createClient<paths>({ baseUrl, headers: caller ? { "X-BWD-User": caller } : {} });
  return {
    skills: () => read(http.GET("/api/v1/skills")),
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
