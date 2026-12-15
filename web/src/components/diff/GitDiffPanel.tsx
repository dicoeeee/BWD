import { use, useMemo, useState } from "react";
import { DiffModeEnum, DiffView } from "@git-diff-view/react";
import "@git-diff-view/react/styles/diff-view.css";
import { Check, Copy } from "lucide-react";
import { Button, Select } from "@/components/ui/controls";
import { useWorkspace } from "@/lib/scope";
import { highlighter, language } from "./highlight";
import { metadataPreview, splitPatch } from "./patch";

type Props = {
  text: string;
  repoId?: string;
  repoForPath?: (path: string) => string | undefined;
};

function groupFiles({ text, repoId = "", repoForPath }: Props) {
  // Resolve ownership before grouping. A type change can have separate delete and add patches.
  const groups = new Map<string, { repo: string; path: string; patches: string[] }>();
  for (const { repo: header, path, patch } of splitPatch(text)) {
    const repo = header || repoForPath?.(path) || repoId;
    const key = JSON.stringify([repo, path]);
    const group = groups.get(key);
    if (group) group.patches.push(patch);
    else groups.set(key, { repo, path, patches: [patch] });
  }
  return Array.from(groups, ([key, { repo, path, patches }]) => {
    const file = { fileName: repo ? repo + "/" + path : path, fileLang: language(path) };
    // Independent patches restart their line numbers. Keep a separate view for each one.
    const sections = patches.map(patch => ({
      patch,
      modes: patches.length > 1 ? patch.match(/^(?:deleted file|new file|old|new) mode [0-7]+$/gm)?.join("\n") : null,
      data: { oldFile: file, newFile: file, hunks: [patch] },
    }));
    return { key, path, repo, lang: file.fileLang, sections };
  });
}

export function GitDiffPanel({ text, repoId, repoForPath }: Props) {
  const { theme } = useWorkspace();
  const files = useMemo(() => groupFiles({ text, repoId, repoForPath }), [text, repoId, repoForPath]);
  const [key, select] = useState("");
  const [copied, copy] = useState("");
  const [mode, setMode] = useState(DiffModeEnum.Unified);
  const file = files.find(f => f.key === key) ?? files[0];
  if (!file) return <pre>{text}</pre>;
  const lang = file.lang;
  const engine = lang === "text" ? undefined : use(highlighter(lang));
  return <div className="overflow-hidden rounded-lg border">
    <div className="flex items-center gap-1 bg-subtle p-2">
      <Select className="flex-1 font-mono text-xs" aria-label="变更文件" value={file.key}
        onChange={e => select(e.target.value)}>
        {files.map(f => <option key={f.key} value={f.key}>{f.repo && f.repo + " / "}{f.path}</option>)}
      </Select>
      <Button title="复制路径" className="icon" onClick={async () => {
        try {
          await navigator.clipboard.writeText(file.path);
          copy(file.key);
          setTimeout(() => copy(""), 1500);
        } catch { copy("failed"); }
      }}>{copied === file.key ? <Check /> : <Copy />}</Button>
      {copied === "failed" && <small>复制失败</small>}
      <div className="seg">
        <button aria-pressed={mode === DiffModeEnum.Split} onClick={() => setMode(DiffModeEnum.Split)}>分栏</button>
        <button aria-pressed={mode === DiffModeEnum.Unified} onClick={() => setMode(DiffModeEnum.Unified)}>单栏</button>
      </div>
    </div>
    {file.sections.map(({ patch, modes, data }, index) =>
      /^@@ /m.test(patch) ? <div key={file.key + index}>
        {modes && <pre className="bg-subtle px-2 py-1 text-xs text-secondary">{modes}</pre>}
        <DiffView data={data} registerHighlighter={engine} diffViewTheme={theme}
          diffViewHighlight={lang !== "text"} diffViewFontSize={12} diffViewWrap diffViewMode={mode} />
      </div> : <pre key={file.key + index}>{metadataPreview(patch)}</pre>)}
  </div>;
}
