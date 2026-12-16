import { useState } from "react";
import { FileCode2, GitBranch, PencilLine } from "lucide-react";
import type { Schema } from "@/api/client";
import { Button, Empty, Failure, Loading } from "@/components/ui/controls";
import { useFilters, useWorkspace } from "@/lib/scope";
import { Manual, useConfigs } from "./Manual";
import { Registry, SkillEditor } from "./Registry";

export function Config({ info }: { info: Schema["SkillDetail"] }) {
  const { visible, skill } = useWorkspace();
  const { update } = useFilters();
  const [register, show] = useState(false);
  return <>
    <section className="card">
      <div className="panel-head"><h2><GitBranch />Skill 注册表 <span className="badge neutral">{visible.length}</span></h2>
        {info.is_bwd_reviewer && <Button onClick={() => show(true)}>注册 Skill</Button>}
      </div>
      <div className="max-h-64 overflow-auto">
        <table className="w-full text-xs [&_td]:px-4 [&_th]:px-4">
          <thead><tr>{["Skill", "支持入口", "组装模式", "评测套件", "访问范围", "状态"].map(h => <th key={h}>{h}</th>)}</tr></thead>
          <tbody>{visible.map(s => <tr key={s.skill_id} className={skill === s.skill_id ? "bg-brand/5" : ""}>
            <td><button className="text-left font-mono text-brand hover:underline" onClick={() =>
              update({ skill_id: s.skill_id, pattern_id: null, proposal_id: null, week_key: null })}>{s.skill_id}</button>
              <div className="mt-1">{s.display_name}</div></td>
            <td className="max-w-[240px]">{s.supported_entry_scenarios.join(" · ")}</td>
            <td>{s.enterprise_repo_id ? "双层组装" : "独立单仓"}</td>
            <td><code>{s.eval_dir ?? "未配置 eval_dir"}</code></td>
            <td><code>{s.access_scope}</code></td>
            <td><span className={"badge " + (s.status === "active" ? "pass" : "neutral")}>{s.status}</span></td>
          </tr>)}</tbody>
        </table>
      </div>
    </section>
    {register && <SkillEditor close={() => show(false)} />}
    <Registry info={info} />
    <Browser info={info} />
  </>;
}

function Browser({ info }: { info: Schema["SkillDetail"] }) {
  const { data, error, refetch } = useConfigs();
  const [index, select] = useState(0);
  const [revision, revise] = useState(false);
  if (error) return <Failure error={error} retry={refetch} />;
  if (!data) return <Loading />;
  const file = data[index] ?? data[0];
  if (!file) return <Empty>暂无可见配置文件</Empty>;
  return <section className="card wrap-anywhere">
    <div className="panel-head"><h2><FileCode2 />生效文件 <code className="text-xs">{info.skill_id}</code></h2>
      {info.is_bwd_reviewer && <Button className="primary" disabled={!info.eval_dir || info.status !== "active"}
        onClick={() => revise(true)}><PencilLine size={14} />发起定向修订</Button>}
    </div>
    <div className="grid border-t lg:grid-cols-[300px_minmax(0,1fr)]">
      <div className="max-h-96 space-y-1 overflow-auto border-r p-2">
        {data.map((f, i) => <button key={i} aria-pressed={file === f} onClick={() => select(i)}
          className="block w-full rounded-md p-2 text-left font-mono text-xs hover:bg-subtle aria-pressed:bg-brand/10 aria-pressed:text-brand">
          {f.path.replace(info.skill_dir + "/", "")}
        </button>)}
      </div>
      <div className="min-w-0 space-y-3 p-4 text-xs">
        <code title={file.base_version}>{file.target_repo} @ {file.base_version.slice(0, 12)} / {file.path}</code>
        {file.path.endsWith("classification-profile.json") && <Profile content={file.content} />}
        <pre className="max-h-96 overflow-auto rounded-lg bg-subtle p-4 leading-5">{file.content}</pre>
      </div>
    </div>
    {revision && <Manual file={file} close={() => revise(false)} />}
  </section>;
}

function Profile({ content }: { content: string }) {
  try {
    const categories: unknown = JSON.parse(content).categories;
    if (!Array.isArray(categories)) return null;
    return <table className="w-full table-fixed [&_td]:p-2 [&_th]:p-2">
      <thead><tr><th>分类</th><th className="info">处置方式</th><th>预期路径</th></tr></thead>
      <tbody>{categories.map((row, i) => <tr key={i}>
        <td>{String(row.code)}</td><td className="info font-semibold">{String(row.expected_disposition)}</td>
        <td>{String(row.expected_route)}</td>
      </tr>)}</tbody>
    </table>;
  } catch { return <p className="text-warn">无法解析分类表，请核对原始文件。</p>; }
}
