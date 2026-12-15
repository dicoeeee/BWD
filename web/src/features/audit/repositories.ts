import type { Schema } from "@/api/client";

function single(rows: Record<string, unknown>[]) {
  const repos = new Set(rows.flatMap(row =>
    typeof row.repo_id === "string" && row.repo_id ? [row.repo_id] : []));
  return repos.size === 1 ? [...repos][0] : undefined;
}

// The MR owner may have no diff at all. Match the archived object or the human
// file list and leave ambiguous ownership unlabeled instead of guessing.
export function humanRepository(mr: Schema["MrBackfillView"], path: string) {
  const ranges = mr.repo_diff_ranges.filter(row => !!row.diff_uri);
  const exact = ranges.filter(row => row.diff_uri === mr.human_net_diff_uri);
  const files = mr.human_modified_files;
  const matching = files.filter(row => row.path === path);
  return single(exact) ?? single(matching) ?? single(files) ?? single(ranges);
}
