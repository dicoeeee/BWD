import { memo, useState } from "react";
import { useMutation, useQuery, useQueryClient } from "@tanstack/react-query";
import { Grid3X3, Plus, Snowflake } from "lucide-react";
import type { Schema } from "@/api/client";
import { EChartBox } from "@/components/charts/EChartBox";
import { DataTable } from "@/components/table/DataTable";
import { Button, Empty, Failure, Loading, Select } from "@/components/ui/controls";
import { useWorkspace } from "@/lib/scope";
import { Author, Bulk, permitted } from "./Author";
import { difficulties, grades, Modal, object, Pill, tiers, type Info, type Sample } from "./common";

const Heatmap = memo(function Heatmap({ data }: { data: Schema["EvalHeatmapResponse"] }) {
  const cells = data.cells.map(object);
  const languages = [...new Set(cells.map(c => String(c.language)))];
  const categories = [...new Set(cells.map(c => String(c.eval_category_code)))];
  const rows = categories.flatMap(c => difficulties.map(d => c + " · " + d));
  const counts = new Map(cells.map(c =>
    [JSON.stringify([c.language, c.eval_category_code + " · " + c.difficulty]), Number(c.count)]));
  const points = rows.flatMap((row, y) => languages.map((lang, x) =>
    [x, y, counts.get(JSON.stringify([lang, row])) ?? 0]));
  const max = Math.max(1, ...counts.values());
  return <section className="card">
    <h2 className="panel-head"><Grid3X3 />样本覆盖热力图
      <span className="ml-auto text-xs font-normal text-secondary">全量 {data.total_samples} 题 · 语言 × 分类 × 难度</span></h2>
    {!cells.length ? <Empty>暂无样本</Empty> : <div className="max-h-80 overflow-y-auto">
      <EChartBox height={Math.max(190, rows.length * 22 + 50)} label="语言 × 分类 × 难度" options={css => ({
        grid: { left: 270, right: 24, top: 35, bottom: 12 },
        xAxis: { type: "category", data: languages, position: "top", axisLabel: { color: css.getPropertyValue("--text-secondary").trim() } },
        yAxis: { type: "category", data: rows, inverse: true, axisLabel: { color: css.getPropertyValue("--text-secondary").trim(), interval: 0, width: 247, overflow: "truncate" } },
        visualMap: { show: false, min: 0, max, inRange: { color: ["--bg-subtle", "--accent-brand"].map(k => css.getPropertyValue(k).trim()) } },
        series: [{ type: "heatmap", data: points.map(([x, y, n]) => ({ value: [x, y, n],
          label: { color: n > max * .55 ? "white" : css.getPropertyValue(n ? "--text-primary" : "--text-muted").trim() } })),
          label: { show: true }, itemStyle: { borderWidth: 2, borderColor: css.getPropertyValue("--bg-surface").trim() } }],
      })} />
    </div>}
  </section>;
});

function Freeze({ close, done, rows }: { close: () => void; done: (name: string) => void; rows: Sample[] }) {
  const { api } = useWorkspace();
  const [name, set] = useState("");
  const [note, edit] = useState("");
  const freeze = useMutation({ mutationFn: () => api.freeze({ dataset_version: name.trim(), notes: note || null }),
    onSuccess: r => done(r.dataset_version + " · 已冻结 " + r.sample_manifest.length + " 题") });
  const count = rows.filter(r => r.status === "active").length;
  return <Modal title="冻结新版本评测集" close={close} busy={freeze.isPending}>
    <p>冻结全库生效样本，与筛选或勾选无关。当前 {count} 题可用，排除草稿、疑似失效和已排除样本共 {rows.length - count} 题。最终以冻结时的版本为准。</p>
    <input className="field w-full" aria-label="新版本号" placeholder="填写唯一版本号" value={name} onChange={e => set(e.target.value)} />
    <input className="field w-full" aria-label="版本备注" placeholder="版本备注" value={note} onChange={e => edit(e.target.value)} />
    {freeze.error && <Failure error={freeze.error} />}
    <Button className="primary" disabled={!name.trim() || !count || freeze.isPending} onClick={() => freeze.mutate()}>确认冻结</Button>
  </Modal>;
}

export function Datasets({ info }: { info: Info }) {
  const { api, caller } = useWorkspace();
  const cache = useQueryClient();
  const [tier, setTier] = useState("");
  const [grade, setGrade] = useState("");
  const [status, setStatus] = useState("");
  const [q, search] = useState("");
  const [offset, page] = useState(0);
  const [checked, select] = useState<string[]>([]);
  const [editor, edit] = useState<Sample | "new" | "batch" | "freeze" | null>(null);
  const [message, notify] = useState("");
  const samples = useQuery({ queryKey: ["ev", caller, "samples"], queryFn: api.evalSamples, staleTime: 0 });
  const heat = useQuery({ queryKey: ["ev", caller, "heatmap"], queryFn: api.heatmap, staleTime: 0 });
  const reviewer = info.is_bwd_reviewer;
  const done = async (msg: string, retry: string[] = []) => {
    notify(msg);
    edit(null);
    select(retry);
    await cache.invalidateQueries({ queryKey: ["ev", caller] });
  };
  const action = useMutation({
    mutationFn: async ({ row, verify }: { row: Sample; verify: boolean }) => {
      if (!verify) return (await api.editSample(row.sample_id, { status: "excluded",
        expected_sample_version: row.sample_version, expected_status: row.status })).sample_id + " 已排除";
      const r = await api.repro(row.sample_id, row.sample_version);
      return r.sample_id + (r.verified ? " 复现通过，已生效" : " 复现失败，标记为疑似失效");
    },
    onSuccess: msg => done(msg),
  });
  const error = samples.error ?? heat.error;
  if (error) return <Failure error={error} retry={() => { samples.refetch(); heat.refetch(); }} />;
  if (!samples.data || !heat.data) return <Loading />;
  const all = samples.data;
  const rows = all.filter(r => (!tier || tier === r.sample_tier) && (!grade || grade === r.sample_grade) &&
    (!status || r.status === status) && [r.sample_id, r.language, r.eval_category_code, ...r.custom_tags]
      .some(v => v.toLowerCase().includes(q.trim().toLowerCase())));
  const chosen = rows.filter(r => checked.includes(r.sample_id) && permitted(info, r));
  const limit = 10;
  const start = offset >= rows.length ? 0 : offset;
  const reset = () => { page(0); select([]); notify(""); action.reset(); };
  const filters = [
    ["筛选层级", tier, setTier, tiers], ["筛选等级", grade, setGrade, grades],
    ["筛选状态", status, setStatus, ["active", "draft_unverified", "suspect_defect", "excluded"]],
  ] as const;
  return <>
    <Heatmap data={heat.data} />
    <div className="flex flex-wrap items-center gap-2">
      {filters.map(([label, value, change, options]) =>
        <Select key={label} aria-label={label} value={value} onChange={e => { reset(); change(e.target.value); }}>
          <option value="">{label}</option>{options.map(x => <option key={x}>{x}</option>)}
        </Select>)}
      <input className="field w-48" aria-label="筛选标签" placeholder="样本、语言、分类或标签" value={q}
        onChange={e => { reset(); search(e.target.value); }} />
      <Button className="ml-auto" disabled={!chosen.length || action.isPending} onClick={() => edit("batch")}>批量维护 ({chosen.length})</Button>
      <Button onClick={() => edit("new")}><Plus size={15} />新建样本</Button>
      <Button className="primary" disabled={!reviewer || action.isPending} onClick={() => edit("freeze")}>
        <Snowflake size={15} />冻结新版本评测集</Button>
    </div>
    {!reviewer && <p className="text-xs text-secondary">仅可编辑授权范围内的非 P0 专属样本。通用样本、P0、复现准入和冻结需要审核人权限。</p>}
    {message && <p role="status" className="wrap-anywhere rounded-lg bg-subtle p-3">{message}</p>}
    {action.error && <Failure error={action.error} retry={async () => { await done("列表已刷新"); action.reset(); }} />}
    <section className="card overflow-hidden">
      {rows.length ? <DataTable rows={rows.slice(start, start + limit)} total={rows.length} offset={start} limit={limit}
        rowId={r => r.sample_id} onPage={page} columns={[
          { header: "样本 / 版本", size: 21, cell: ({ row: { original: r } }) =>
            <label className="flex items-start gap-2"><input type="checkbox" aria-label={"选择 " + r.sample_id}
              checked={checked.includes(r.sample_id)} disabled={!permitted(info, r) || action.isPending}
              onChange={e => select(e.target.checked ? [...checked, r.sample_id] : checked.filter(k => k !== r.sample_id))} />
              <span><code>{r.sample_id}</code> · v{r.sample_version}<br />{[r.product_id, r.project_id, r.repo_id].filter(Boolean).join(" / ")}</span></label> },
          { header: "层级 / 等级", size: 14, cell: ({ row: { original: r } }) =>
            <>{r.sample_tier}<br /><span className={r.is_must_pass ? "text-warn" : "text-secondary"}>{r.sample_grade}</span></> },
          { header: "语言 / 分类 / 难度", size: 19, cell: ({ row: { original: r } }) =>
            <>{r.language} · {r.difficulty}<br />{r.eval_category_code}<div className="text-secondary">{r.custom_tags.join(" · ")}</div></> },
          { header: "状态", size: 15, cell: ({ row }) => <Pill value={row.original.status} /> },
          { header: "样本治理", size: 31, cell: ({ row: { original: r } }) => <div className="flex flex-wrap gap-1.5">
            <Button disabled={!permitted(info, r) || action.isPending} onClick={() => edit(r)}>编辑</Button>
            <Button disabled={!reviewer || r.status === "excluded" || action.isPending}
              onClick={() => action.mutate({ row: r, verify: true })}>触发复现准入校验</Button>
            {r.status === "suspect_defect" && <Button disabled={!permitted(info, r) || action.isPending}
              onClick={() => action.mutate({ row: r, verify: false })}>排除</Button>}
          </div> },
        ]} /> : <Empty>没有符合筛选条件的样本
          <Button onClick={() => { reset(); search(""); setTier(""); setGrade(""); setStatus(""); }}>清除筛选</Button>
        </Empty>}
    </section>
    {editor === "freeze" ? <Freeze close={() => edit(null)} done={done} rows={all} /> :
      editor === "batch" ? <Bulk close={() => edit(null)} reviewer={reviewer} rows={chosen}
        done={(failed, total, conflicts) => done("已保存 " + (total - failed.length) + " 项" +
          (failed.length ? "，失败项已保留，核对后可重试 " + failed.join("、") : "") +
          (conflicts.length ? "。写入冲突，请复核最新版本 " + conflicts.join("、") : ""), failed)} /> :
        editor && <Author info={info} row={editor === "new" ? undefined : editor} close={() => edit(null)}
          ids={new Set(all.map(r => r.sample_id))} done={r => done(r.sample_id + " 已保存 · v" + r.sample_version)} />}
  </>;
}
