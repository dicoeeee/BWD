import { useState } from "react";
import { useMutation, useQuery, useQueryClient } from "@tanstack/react-query";
import { Check, FileDiff, GitCommitHorizontal, RefreshCw, Upload } from "lucide-react";
import { RequestError, type Schema } from "@/api/client";
import { Button, Empty, Failure, Loading, Select } from "@/components/ui/controls";
import { useFilters, useWorkspace } from "@/lib/scope";
import { Review } from "./Review";

type Row = Schema["MigrationView"];
type Batch = Schema["BatchView"];
const gates = {
  importing: "导入中", pending_sampling: "待抽检", approved: "抽检通过", rejected_below_threshold: "未达阈值 · 整批退回",
};
const votes = { pending: "待审核", approved: "条目已批准", conflict: "人工修改冲突", rejected: "已退审" };
const percent = (rate: number) => (rate * 100).toLocaleString("zh-CN", { maximumFractionDigits: 2 }) + "%";
const versioned = (row: Row) => row.review_status === "pending" && !!row.wiki_revision?.trim();
const eligible = (batch: Batch, row: Row) => batch.status === "approved" && versioned(row);
const awaitingWrite = (batch: Batch, row: Row) => batch.status === "approved"
  && row.review_status === "approved" && !row.last_applied_commit && !!row.wiki_revision?.trim();

export function Wiki({ products }: { products: string[] }) {
  const { params } = useFilters();
  const product = params.get("product") || products[0] || "";
  return <Product key={product} product={product} products={products} />;
}

function Product({ products, product }: { products: string[]; product: string }) {
  const { params, update } = useFilters();
  const { api, caller } = useWorkspace();
  const [busy, lock] = useState(false);
  const list = useQuery({ queryKey: ["migrations", caller, product], enabled: !!product,
    queryFn: ({ signal }) => api.migrations(product, signal) });
  const rows = list.data ?? [];
  const ids = [...new Set(rows.map(r => r.batch_id))].reverse();
  const selected = params.get("batch_id") || ids[0];
  if (selected && !ids.includes(selected)) ids.unshift(selected);
  const create = useMutation({
    mutationFn: api.importWiki,
    onSuccess: batch => update({ batch_id: batch.batch_id, product }),
  });
  const disabled = busy || create.isPending;
  return <>
    <form className="card flex flex-wrap items-end gap-4 p-4" onSubmit={e => {
      e.preventDefault();
      const input = new FormData(e.currentTarget);
      create.mutate({ product, sample_size: Number(input.get("size")), reject_threshold: Number(input.get("rate")) / 100 });
    }}>
      <label className="grid gap-1.5">产品
        {products.length ? <Select aria-label="迁移产品" value={product} disabled={disabled}
          onChange={e => update({ product: e.target.value, batch_id: null })}>
          {products.map(p => <option key={p}>{p}</option>)}
        </Select> : <input className="field" placeholder="输入产品 ID" defaultValue={product}
          onBlur={e => update({ product: e.target.value.trim(), batch_id: null })} />}
      </label>
      <label className="grid gap-1.5">抽检页数<input name="size" required type="number" className="field w-24" min={1} defaultValue={1} /></label>
      <label className="grid gap-1.5">合格率阈值（%）<input name="rate" type="number" required className="field w-32" min={1} max={100} defaultValue={85} /></label>
      <Button className="primary" type="submit" disabled={disabled || !product}><Upload size={15} />发起迁移</Button>
      {selected && <label className="ml-auto grid gap-1.5">审核批次
        <Select aria-label="审核批次" className="font-mono text-xs" value={selected} disabled={disabled}
          onChange={e => update({ batch_id: e.target.value, product })}>
          {ids.map(id => <option key={id}>{id}</option>)}
        </Select>
      </label>}
    </form>
    {create.error && <Failure error={create.error} />}
    {list.error ? <Failure error={list.error} retry={list.refetch} /> : list.isLoading ? <Loading /> :
      selected ? <BatchPanel key={selected} id={selected} product={product} lock={lock}
        rows={rows.filter(r => r.batch_id === selected)} /> : <Empty>暂无迁移记录，请先发起产品批次。</Empty>}
  </>;
}

function BatchPanel({ id, product, rows, lock }: { id: string; product: string; rows: Row[]; lock: (v: boolean) => void }) {
  const { api, caller } = useWorkspace();
  const cache = useQueryClient();
  const [selection, select] = useState<string[]>([]);
  const [current, view] = useState("");
  const batchKey = ["wiki-batch", caller, id];
  const listKey = ["migrations", caller, product];
  const query = useQuery({
    queryKey: batchKey, queryFn: async () => {
      const result = await api.batch(id);
      if (result.product_id !== product) throw new Error("请切换到批次所属的产品。");
      if (result.status !== "importing" && (rows.length !== result.total_pages ||
        rows.some(row => result.status === "approved" && row.review_status === "approved" && !row.last_applied_commit))) {
        await cache.invalidateQueries({ queryKey: listKey });
      }
      return result;
    },
    refetchInterval: q => q.state.data?.status === "importing" ||
      (q.state.data?.status === "approved" && rows.some(row => row.review_status === "approved" && !row.last_applied_commit)) ? 2500 : false,
  });
  const refresh = async () => {
    await Promise.all([batchKey, listKey, ["wiki-file", caller]].map(queryKey => cache.invalidateQueries({ queryKey })));
  };
  const actions = useMutation({
    mutationFn: async ({ targets, decision, writeOnly }: {
      targets: Row[]; decision: Schema["Decision"]["decision"]; writeOnly?: boolean;
    }) => {
      const errors: { id: string; conflict: boolean; message: string }[] = [];
      for (const row of targets) {
        try {
          await api.decide(row.migration_id, { decision, expected_blob_sha: decision === "approve" ? row.expected_blob_sha : null });
        } catch (e) {
          errors.push({ id: row.migration_id, conflict: e instanceof RequestError && e.status === 409,
            message: e instanceof Error ? e.message : "网络异常" });
        }
      }
      return { decision, writeOnly, success: targets.length - errors.length, errors };
    },
    onMutate: () => lock(true),
    onSuccess: report => {
      select(report.errors.map(e => e.id));
      if (!report.errors.length) view("");
    },
    onSettled: async () => { try { await refresh(); } finally { lock(false); } },
  });
  const batch = query.data;
  if (query.error) return <Failure error={query.error} retry={query.refetch} />;
  if (!batch) return <Loading />;
  const chosen = rows.filter(r => eligible(batch, r) && selection.includes(r.migration_id));
  const active = rows.find(r => r.migration_id === current);
  const canReview = (row: Row) => (batch.status === "approved" || (batch.status === "pending_sampling" && row.sampled))
    && (row.review_status === "pending" || row.review_status === "conflict");
  const report = actions.data;
  const conflicts = report?.errors.filter(e => e.conflict).length ?? 0;
  const retry = rows.filter(r => canReview(r) && report?.errors.some(e => e.id === r.migration_id)
    && (report.decision === "reject" || versioned(r)));
  const busy = actions.isPending;
  const write = (row: Row) => actions.mutate({ targets: [row], decision: "approve", writeOnly: true });
  return <>
    <div className="card flex flex-wrap items-center gap-x-8 gap-y-3 p-4">
      <div className="min-w-52 flex-1 space-y-2">
        <div className="flex justify-between">
          <strong>{gates[batch.status]}</strong><span>已抽检 {batch.sampled_checked} / {batch.sample_size}</span>
        </div>
        <div role="progressbar" className="h-2 overflow-hidden rounded-full bg-subtle" aria-label="抽检进度"
          aria-valuemin={0} aria-valuenow={batch.sampled_checked} aria-valuemax={batch.sample_size || 1}>
          <div className={`h-full rounded-full ${batch.status === "rejected_below_threshold" ? "bg-danger" :
            batch.status === "approved" ? "bg-pass" : "bg-brand"}`}
            style={{ width: (batch.sampled_checked * 100 / (batch.sample_size || 1)) + "%" }} />
        </div>
      </div>
      <div>合格率　<strong>{batch.sampled_checked ? percent(batch.sampled_passed / batch.sampled_checked) : "—"}</strong>
        <p className="text-xs text-secondary">低于 {percent(batch.reject_threshold)} 整批退回</p></div>
      <p>条目已批准　<strong>{rows.filter(r => r.review_status === "approved").length}</strong> / {batch.total_pages}</p>
      <p>已写入 Git　<strong>{rows.filter(r => r.last_applied_commit).length}</strong> / {batch.total_pages}</p>
      <Button className="icon" title="刷新批次" disabled={busy} onClick={refresh}><RefreshCw /></Button>
    </div>
    {busy && <Loading />}
    {report && !busy && <div role="status" className="space-y-1 rounded-lg bg-subtle p-3">
      {report.writeOnly ? "补写" : report.decision === "approve" ? "批准" : "退审"}成功 {report.success} · 409 冲突 {conflicts} · 其他失败 {report.errors.length - conflicts}
      {report.errors.map(e => {
        const row = rows.find(r => r.migration_id === e.id);
        return <div key={e.id} className="flex flex-wrap items-center gap-2 text-xs">
          <code>{row?.wiki_page_id ?? e.id}</code>
          {row && awaitingWrite(batch, row) ? <>
            <span className="text-warn">已批准，待补写 · 沿用原审批基线</span>
            <Button className="h-7" onClick={() => write(row)}>补写此条</Button>
          </> : row?.review_status === "conflict" ?
            <span className="text-danger">文件内容冲突，请进入三栏审校</span> :
            row?.last_applied_commit ? "已写入 Git" : e.message}
        </div>;
      })}
      {!!retry.length && <Button onClick={() => actions.mutate({ targets: retry, decision: report.decision })}>重试未完成项</Button>}
    </div>}
    {active ? <Review row={active} busy={busy} close={() => view("")}
      approve={canReview(active) && versioned(active)} reject={canReview(active)}
      decide={decision => actions.mutate({ targets: [active], decision })} /> :
      <section className="card overflow-hidden">
        <div className="panel-head">
          <h2><FileDiff />迁移条目</h2>
          <Button className="primary" disabled={busy || !chosen.length} onClick={() => actions.mutate({ targets: chosen, decision: "approve" })}>
            <Check size={15} />逐条批准（{chosen.length}）
          </Button>
        </div>
        {batch.status === "importing" ? <Loading /> : <div className="overflow-auto">
          <table className="w-full text-xs">
            <thead><tr><th>选择</th><th>Wiki 页面 / 修订</th><th>抽检</th><th>置信度</th><th>审核状态</th><th>Git 写入</th><th>操作</th></tr></thead>
            <tbody>{rows.map(row => <tr key={row.migration_id}>
              <td><input type="checkbox" aria-label={"选择 " + row.wiki_page_id} disabled={!eligible(batch, row) || busy}
                checked={chosen.includes(row)} onChange={e => select(e.target.checked
                  ? [...selection, row.migration_id] : selection.filter(k => k !== row.migration_id))} /></td>
              <td><strong>{row.wiki_page_id}</strong> · {row.wiki_revision || "缺少版本，请重新导入"}</td>
              <td>{row.sampled ? "样本" : "—"}</td><td>{row.confidence}</td>
              <td><span className={"badge " + (row.review_status === "conflict" ? "danger" : "neutral")}>{votes[row.review_status]}</span></td>
              <td>{row.last_applied_commit ? <code className="text-pass" title={row.last_applied_commit}>
                <GitCommitHorizontal size={14} className="mr-1 inline" />{row.last_applied_commit.slice(0, 9)}</code> :
                awaitingWrite(batch, row) ? <span className="badge warn">待补写</span> : "未写入"}</td>
              <td><div className="flex flex-wrap gap-2">
                {awaitingWrite(batch, row) && <Button className="h-7" disabled={busy} onClick={() => write(row)}>补写 Git</Button>}
                <Button className="h-7" disabled={busy} onClick={() => { actions.reset(); view(row.migration_id); }}>三栏审校</Button>
              </div></td>
            </tr>)}</tbody>
          </table>
        </div>}
      </section>}
  </>;
}
