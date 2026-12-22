import type { Schema } from "@/api/client";
import { splitPatch } from "@/components/diff/patch";

type Rule = { code: string; description: string; expected_disposition: string; expected_route: string };
type Delta = { before: Rule; after: Rule };

function rules(lines: string[]) {
  const result = new Map<string, Rule>();
  // Only complete flat JSON objects in a single hunk can identify a policy category.
  for (const match of lines.join("\n").matchAll(/\{(?:[^{}"\\]|"(?:[^"\\]|\\.)*")*\}/g)) {
    try {
      const entry = JSON.parse(match[0]);
      if (["code", "description", "expected_disposition", "expected_route"].every(k => typeof entry[k] === "string"))
        result.set(entry.code, entry);
    } catch { /* Partial or non-JSON content is shown as a literal file change. */ }
  }
  return result;
}

export function reviewFiles(p: Schema["ProposalView"]) {
  return splitPatch(p.git_diff_text).map(file => {
    const deltas: Delta[] = [];
    const removed: string[] = [], added: string[] = [];
    for (const chunk of file.patch.split(/^@@ -\d+(?:,\d+)? \+\d+(?:,\d+)? @@[^\n]*\n/gm).slice(1)) {
      const old: string[] = [], next: string[] = [];
      for (const line of chunk.split("\n")) {
        const content = line.slice(1);
        if (line.startsWith(" ")) { old.push(content); next.push(content); }
        if (line.startsWith("-")) { old.push(content); removed.push(content); }
        if (line.startsWith("+")) { next.push(content); added.push(content); }
      }
      if (file.path.split("/").at(-1) !== "classification-profile.json") continue;
      const before = rules(old);
      for (const [code, after] of rules(next)) {
        const original = before.get(code);
        if (original && (original.expected_route !== after.expected_route ||
          original.expected_disposition !== after.expected_disposition)) deltas.push({ before: original, after });
      }
    }
    return { path: file.path, deltas, removed, added };
  });
}

const dispositions: Record<string, string> = { must_fix: "要求修复", must_handoff_or_ban: "须转人工或禁止自动修复" };
const routes: Record<string, string> = { standard_flow: "标准修复流程", policy_ban: "策略禁止", case_lookup_only: "仅查询案例",
  diagnose_then_handoff: "诊断后转人工", diagnose_then_handoff_with_cases: "诊断后携案例转人工" };

export function ruleLabel(rule: Rule) {
  if (rule.expected_disposition === "must_handoff_or_ban" && rule.expected_route === "policy_ban") return "按策略禁止自动修复";
  if (rule.expected_disposition === "must_fix" && rule.expected_route === "standard_flow") return "按标准流程修复并验证";
  return [dispositions[rule.expected_disposition] ?? rule.expected_disposition, routes[rule.expected_route] ?? rule.expected_route].join(" · ");
}
