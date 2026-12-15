import { Component, lazy, Suspense, useState, type ReactNode } from "react";
import { useQuery } from "@tanstack/react-query";
import { FileText, GitCompare } from "lucide-react";
import { Button, Failure, Loading } from "@/components/ui/controls";
import { useWorkspace } from "@/lib/scope";
import { humanRepository } from "./repositories";

const Diff = lazy(() => import("@/components/diff/GitDiffPanel").then(m => ({ default: m.GitDiffPanel })));
const Markdown = lazy(() => import("@/components/markdown/MarkdownViewer").then(m => ({ default: m.MarkdownViewer })));

class Preview extends Component<{ children: ReactNode; text: string }> {
  state = { failed: false };
  static getDerivedStateFromError() { return { failed: true }; }
  render() {
    return this.state.failed ? <pre>{this.props.text}</pre> : this.props.children;
  }
}

export function Evidence({ id, round }: { id: string; round?: number }) {
  const { api, caller, skill } = useWorkspace();
  const [open, show] = useState(false);
  const [raw, setRaw] = useState(false);
  const query = round ? { artifact: "report", round_no: round } : { artifact: "human_net_diff" };
  const { data, error, refetch } = useQuery({
    queryKey: ["evidence", caller, skill, id, query], enabled: open,
    queryFn: () => api.task(id, query),
  });
  const result = data?.artifact_preview;
  const mr = data?.mr_backfill;
  return <>
    <div className="flex items-center gap-2">
      <Button aria-expanded={open} className="h-7 text-xs text-brand" onClick={() => show(!open)}>
        {round ? <><FileText size={13} /><code>analysis-fix.md</code></> :
          <><GitCompare size={14} />人工 Diff</>}
      </Button>
      {open && result && <Button className="ml-auto h-7 text-xs" onClick={() => setRaw(!raw)}>
        {raw ? "渲染预览" : "纯文本"}</Button>}
    </div>
    {open && <div className="mt-3 space-y-2">
      {error ? <Failure error={error} retry={refetch} /> : !data ? <Loading /> :
        !result ? <p>未返回预览</p> : <>
          {result.truncated && <p className="rounded bg-warn-bg p-2 text-warn">内容已截断，仅显示前 16 KiB。</p>}
          {raw ? <pre className="bg-subtle p-3 text-xs">{result.text}</pre> :
            <Preview text={result.text}><Suspense fallback={<Loading />}>
              {round ? <Markdown text={result.text} /> : <Diff text={result.text} repoForPath={path => mr ? humanRepository(mr, path) : undefined} />}
            </Suspense></Preview>}
        </>}
    </div>}
  </>;
}
