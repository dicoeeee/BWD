import { processAST, type DiffFileHighlighter } from "@git-diff-view/core";
import { createHighlighterCore } from "shiki/core";
import { createJavaScriptRegexEngine } from "shiki/engine/javascript";
import light from "shiki/themes/github-light.mjs";
import dark from "shiki/themes/github-dark.mjs";
const grammars = {
  markdown: () => import("shiki/langs/markdown.mjs"),
  yaml: () => import("shiki/langs/yaml.mjs"),
  json: () => import("shiki/langs/json.mjs"),
  xml: () => import("shiki/langs/xml.mjs"),
  java: () => import("shiki/langs/java.mjs"),
  python: () => import("shiki/langs/python.mjs"),
  c: () => import("shiki/langs/c.mjs"),
  cpp: () => import("shiki/langs/cpp.mjs"),
  shellscript: () => import("shiki/langs/shellscript.mjs"),
  diff: () => import("shiki/langs/diff.mjs"),
};
type Language = keyof typeof grammars;
const extensions: Record<string, Language> = {
  md: "markdown", markdown: "markdown", yaml: "yaml", yml: "yaml", json: "json", xml: "xml",
  java: "java", py: "python", c: "c", h: "c", cc: "cpp", cpp: "cpp", hpp: "cpp", cxx: "cpp",
  sh: "shellscript", bash: "shellscript", zsh: "shellscript", diff: "diff", patch: "diff",
};
export function language(file: string): Language | "text" {
  const suffix = file.split(".").pop()!.toLowerCase();
  return Object.hasOwn(extensions, suffix) ? extensions[suffix] : "text";
}

// Import only local grammars and both themes. No CDN, remote workers or WebAssembly fetch.
const core = createHighlighterCore({
  themes: [light, dark], langs: [],
  engine: createJavaScriptRegexEngine({ forgiving: true }),
});
const cache = new Map<Language, Promise<DiffFileHighlighter>>();

export function highlighter(language: Language) {
  const ready = cache.get(language);
  if (ready) return ready;
  const loading = load(language);
  cache.set(language, loading);
  return loading;
}

async function load(language: Language): Promise<DiffFileHighlighter> {
  const [engine, grammar] = await Promise.all([core, grammars[language]()]);
  await engine.loadLanguage(grammar.default);
  return {
    name: "shiki", type: "class", maxLineToIgnoreSyntax: 2000, ignoreSyntaxHighlightList: [],
    setMaxLineToIgnoreSyntax(this: DiffFileHighlighter, n) { this.maxLineToIgnoreSyntax = n; },
    setIgnoreSyntaxHighlightList(this: DiffFileHighlighter, items) { this.ignoreSyntaxHighlightList = items; },
    hasRegisteredCurrentLang: lang => engine.getLoadedLanguages().includes(lang),
    processAST,
    getAST: (raw, _file, lang) => engine.codeToHast(raw, {
      lang: lang || "text", themes: { light: "github-light", dark: "github-dark" },
      cssVariablePrefix: "--diff-view-", defaultColor: false, mergeWhitespaces: false,
    }),
  };
}
