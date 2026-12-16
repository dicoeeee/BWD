import { Suspense } from "react";
import { useQuery } from "@tanstack/react-query";
import { ArrowLeft, FileDiff, FileText, GitBranch, LockKeyhole } from "lucide-react";
import type { Schema } from "@/api/client";
import { Button, Failure, Loading } from "@/components/ui/controls";
import { GitDiffPanel } from "@/components/diff/GitDiffPanel";
import { MarkdownViewer } from "@/components/markdown/MarkdownViewer";
import { useWorkspace } from "@/lib/scope";

type Props = {
  row: Schema["MigrationView"];
  approve: boolean; reject: boolean; busy: boolean;
  decide: (decision: Schema["Decision"]["decision"]) => void;
  close: () => void;
};

export function Review({ row, busy, approve, reject, close, decide }: Props) {
  const { api, caller } = useWorkspace();
  const { data, error, refetch } = useQuery({
    queryKey: ["wiki-file", caller, row.migration_id], staleTime: 0,
    queryFn: ({ signal }) => api.migration(row.migration_id, signal),
  });
  const conflict = row.review_status === "conflict" || (!!data && data.current_blob_sha !== row.expected_blob_sha);
  return <section aria-label="只读三栏审校" className="space-y-3">
    <div className="flex flex-wrap items-center gap-3">
      <Button className="icon" title="返回批次" disabled={busy} onClick={close}><ArrowLeft /></Button>
      <h2>{row.wiki_page_id}</h2>
      <span className="badge neutral"><LockKeyhole size={12} />只读审校</span>
      <span className="text-xs text-secondary">置信度 {row.confidence}</span>
      <div className="ml-auto flex gap-2">
        {reject && <Button className="text-danger" disabled={busy} onClick={() => decide("reject")}>退审</Button>}
        {approve && !conflict && <Button className="primary" disabled={!data || busy} onClick={() => decide("approve")}>批准条目</Button>}
      </div>
    </div>
    <p className={`rounded-md px-4 py-2.5 text-xs ${conflict ? "warn" : "neutral"}`}>
      {conflict ? "人工修改冲突 · 请在 Git 中核对并手动合并，退审本次草稿后重新导入。此处不会覆盖人工修改。" :
        !row.wiki_revision ? "原文缺少修订号，请退审并重新导入带版本的页面。" :
          "请核对根因、适用边界、验证依据和来源。抽检达标后，获批条目才会写入 Git。"}
      {!reject && row.review_status === "pending" && " 请先完成批次抽检。"}
    </p>
    {error ? <Failure error={error} retry={refetch} /> : !data ? <Loading /> :
      <div className="grid gap-3 lg:grid-cols-[1fr_1fr_1.15fr]">
        <div className="card h-[max(400px,calc(100dvh-442px))] overflow-auto">
          <h2 className="border-b p-4"><FileText />冻结的 Wiki 原文</h2>
          <div className="space-y-3 p-4">
            <p className="text-xs text-secondary wrap-anywhere">{data.wiki_revision} · <code>{data.source_url}</code></p>
            <MarkdownViewer text={data.source_content} />
          </div>
        </div>
        <div className="card h-[max(400px,calc(100dvh-442px))] overflow-auto">
          <h2 className="border-b p-4"><GitBranch />BWD 现有文件</h2>
          <div className="space-y-3 p-4">
            <div className="space-y-1 text-xs text-secondary">
              <code>{data.target_branch}</code>
              <p>commit　<code title={data.current_commit}>{data.current_commit.slice(0, 12)}</code></p>
              <p>blob_sha　<code title={data.current_blob_sha ?? ""}>{data.current_blob_sha?.slice(0, 12) ?? "尚未创建"}</code></p>
            </div>
            <pre className="text-xs leading-5">{data.current_markdown ?? "该路径尚无文件"}</pre>
          </div>
        </div>
        <div className="card h-[max(400px,calc(100dvh-442px))] overflow-auto">
          <h2 className="border-b p-4"><FileDiff />拟合入变更</h2>
          <div className="space-y-3 p-3">
            <code className="text-xs text-secondary">{data.target_repo_id}/{data.target_file_path}</code>
            <Suspense fallback={<Loading />}>
              {data.diff ? <GitDiffPanel text={data.diff} repoId={data.target_repo_id} /> : <p>与现有文件一致</p>}
            </Suspense>
          </div>
        </div>
      </div>}
  </section>;
}
