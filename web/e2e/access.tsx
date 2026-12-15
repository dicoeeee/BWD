import { renderToStaticMarkup } from "react-dom/server";
import { MemoryRouter } from "react-router";
import { QueryClient, QueryClientProvider } from "@tanstack/react-query";
import assert from "node:assert/strict";
import { client, RequestError } from "../src/api/client";
import { Workspace } from "../src/lib/scope";
import { Audit, taskList } from "../src/features/audit/Audit";

// Chromium logs failed HTTP responses as console errors even when handled.
// Exercise the real 403 in the runner and render the same React Query state and
// Audit component here. The page fixture still rejects every browser error.
export async function forbiddenAudit(baseURL: string) {
  const api = client("beta", baseURL);
  const scope = { api, caller: "beta", visible: await api.skills(), skill: "ci-self-healing", theme: "light" } as const;
  const params = new URLSearchParams({ product_id: "alpha", skill_id: scope.skill });
  const cache = new QueryClient({ defaultOptions: { queries: { retry: false, retryOnMount: false } } });
  const query = taskList(scope, params);
  await cache.prefetchQuery(query);
  const error = cache.getQueryState(query.queryKey)?.error;
  assert(error instanceof RequestError);
  assert.equal(error.status, 403);
  const html = renderToStaticMarkup(
    <QueryClientProvider client={cache}>
      <MemoryRouter initialEntries={["/audit?" + params]}>
        <Workspace.Provider value={scope}><Audit /></Workspace.Provider>
      </MemoryRouter>
    </QueryClientProvider>,
  );
  cache.clear();
  return html;
}
