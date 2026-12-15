import { spawnSync } from "node:child_process";
import { chmodSync, mkdirSync, symlinkSync, writeFileSync } from "node:fs";
import { join } from "node:path";
import { expect, type Page } from "@playwright/test";
import { createServer } from "vite";
import { splitPatch } from "../src/components/diff/patch";
import { layout, test } from "./runtime";

const bundle = "../artifacts/acceptance/13-web-shell-overview-audit/rework-2";
const round3 = "../artifacts/acceptance/13-web-shell-overview-audit/rework-3";

// A real Git patch, generated without a repository, index, or commit.
function gitDiff(cwd: string) {
  const git = spawnSync("git", ["-c", "core.quotePath=true", "-c", "core.fileMode=true",
    "diff", "--no-index", "--no-prefix", "--no-ext-diff", "--no-color", "--", "a", "b"],
  { cwd, encoding: "utf8" });
  expect(git.status, git.stderr).toBe(1); // --no-index returns 1 for differences.
  console.log(git.stdout);
  return git.stdout;
}

function mixedPatch(cwd: string) {
  for (const dir of ["a", "b"]) {
    const root = join(cwd, dir);
    mkdirSync(root, { recursive: true });
    writeFileSync(join(root, "notes.txt"), dir === "a" ? "ordinary old\n" : "ordinary new\n");
    writeFileSync(join(root, "构建.sh"), "#!/bin/sh\n");
    chmodSync(join(root, "构建.sh"), dir === "a" ? 0o644 : 0o755);
    writeFileSync(join(root, "配置.yaml"), dir === "a" ? "service: original\n" : "service: updated\n");
  }
  const patch = gitDiff(cwd);
  expect(patch.match(/^diff --git /gm)).toHaveLength(3);
  expect(patch).toContain("old mode 100644\nnew mode 100755");
  expect(patch).toMatch(/^diff --git "a\/\\[0-7]{3}/m);
  return patch;
}

test("Git C quoting · mixed UTF-8 octets, escaped quotes, backslashes, tabs and deletion", () => {
  const text = String.raw`diff --git "a/src dir/\346\236\204\345\273\272 \"v1\"\\run\t1.sh" "b/src dir/\346\236\204\345\273\272 \"v1\"\\run\t1.sh"
old mode 100644
new mode 100755
--- "a/\351\205\215\347\275\256.yaml"
+++ /dev/null
@@ -1 +0,0 @@
-deleted
--- /dev/null
+++ "b/新\351\205\215\347\275\256.yaml"
@@ -0,0 +1 @@
+added
`;
  expect(splitPatch(text).map(f => f.path)).toEqual(['src dir/构建 "v1"\\run\t1.sh', "配置.yaml", "新配置.yaml"]);
  const renamed = 'diff --git a/old name "b/new \\\\123\\n\\r\\v\\a\\b\\f.txt"\nold mode 100644\nnew mode 100755\n';
  expect(splitPatch(renamed)[0]).toMatchObject({ path: "new \\123\n\r\v\x07\b\f.txt", patch: renamed });
});

// Serve the production component on loopback with the patch as its only input.
// No business API interception or mutation of the seeded archive.
test.use({
  baseURL: async ({}, use) => {
    const vite = await createServer({
      server: { host: "127.0.0.1", port: 0, strictPort: false, hmr: false, watch: null },
      plugins: [{
        name: "git-path-component",
        transformIndexHtml: { order: "pre", handler: () => `<!doctype html>
          <html lang="zh-CN"><head><meta charset="UTF-8" /></head><body>
          <main style="max-width:860px"><h1>人工 Diff</h1><div id="root"></div></main>
          <script type="module">
            import { createElement as h } from "react";
            import { createRoot } from "react-dom/client";
            import { Workspace } from "/src/lib/scope";
            import { GitDiffPanel } from "/src/components/diff/GitDiffPanel";
            import "/src/lib/base.css";
            createRoot(document.querySelector("#root")).render(
              h(Workspace.Provider, { value: { theme: "light" } },
                h(GitDiffPanel, { text: window.patch, repoId: "alpha-core" })));
          </script></body></html>` },
      }],
    });
    try {
      await vite.listen();
      await use(new URL(vite.resolvedUrls!.local[0]).origin);
    } finally {
      await vite.close();
    }
  },
});

async function openPatch(page: Page, patch: string) {
  await page.addInitScript(text => Object.assign(window, { patch: text }), patch);
  await page.context().grantPermissions(["clipboard-read", "clipboard-write"]);
  await page.goto("/");
  const picker = page.getByLabel("变更文件");
  await expect(picker).toBeVisible();
  return picker;
}

test("real Git mixed patch · retain mode-only file, decoded clipboard and YAML highlighting", async ({ page }, info) => {
  const picker = await openPatch(page, mixedPatch(info.outputPath("git-paths")));
  const diff = page.locator('[data-component="git-diff-view"]');
  await expect(diff).toContainText("ordinary new");
  await expect(diff).not.toContainText(/old mode|service:/);
  const names = await picker.locator("option").allTextContents();
  console.log("file selector", names);
  await picker.selectOption({ index: names.length - 1 });
  await expect(diff).toContainText("service:");
  await expect(diff).toHaveAttribute("data-highlighter", "shiki");
  await expect(diff.locator('[style*="--diff-view-"]').first()).toBeAttached();
  await expect(diff).not.toContainText(/ordinary|old mode/);
  await layout(page);
  await page.screenshot({ path: bundle + "/after-yaml.png" });
  await picker.selectOption({ index: 1 });
  const paths = ["notes.txt", "构建.sh", "配置.yaml"];
  expect(names).toEqual(paths.map(path => "alpha-core / " + path));
  const mode = page.locator("pre");
  await expect(mode).toContainText('diff --git "a/构建.sh" "b/构建.sh"');
  await expect(mode).toContainText("old mode 100644");
  await expect(mode).toContainText("new mode 100755");
  await expect(mode).not.toContainText(/ordinary|service:|@@/);
  await expect(diff).toHaveCount(0);
  await layout(page);
  await page.screenshot({ path: bundle + "/after-mode.png" });
  for (const path of paths) {
    await picker.selectOption({ label: "alpha-core / " + path });
    await page.getByTitle("复制路径").click();
    await expect.poll(() => page.evaluate(() => navigator.clipboard.readText())).toBe(path);
    console.log("clipboard verified", path);
  }
  await expect(diff).toContainText("updated");
  await expect(diff).toHaveAttribute("data-highlighter", "shiki");
});

test("P1-1 · real Git symlink replacement shows both sections under one path", async ({ page }, info) => {
  const cwd = info.outputPath("type-change");
  for (const dir of ["a", "b"]) mkdirSync(join(cwd, dir), { recursive: true });
  symlinkSync("scripts/gradle-wrapper", join(cwd, "a/gradlew"));
  writeFileSync(join(cwd, "b/gradlew"), "#!/bin/sh\necho local-wrapper\n");
  chmodSync(join(cwd, "b/gradlew"), 0o755);
  const patch = gitDiff(cwd);
  expect(patch.match(/^diff --git /gm)).toHaveLength(2);
  expect(patch).toContain("deleted file mode 120000");
  expect(patch).toContain("new file mode 100755");
  const picker = await openPatch(page, patch);
  await expect(page.getByText("scripts/gradle-wrapper")).toBeVisible();
  const names = await picker.locator("option").allTextContents();
  console.log("gradlew options", names);
  await layout(page);
  await page.screenshot({ path: round3 + "/after-type-change.png" });
  expect(names).toEqual(["alpha-core / gradlew"]);
  await picker.selectOption({ label: names[0] });
  for (const mode of ["单栏", "分栏"]) {
    await page.getByText(mode, { exact: true }).click();
    for (const line of ["deleted file mode 120000", "scripts/gradle-wrapper",
      "new file mode 100755", "#!/bin/sh", "echo local-wrapper"]) {
      await expect(page.getByText(line)).toBeVisible();
    }
    console.log("gradlew", mode, "old target and new script visible");
  }
});

test("P1-2 · real Git mode-only path with internal b/ displays and copies exactly", async ({ page }, info) => {
  const cwd = info.outputPath("mode-change");
  const path = "module b/build.sh";
  for (const dir of ["a", "b"]) {
    mkdirSync(join(cwd, dir, "module b"), { recursive: true });
    writeFileSync(join(cwd, dir, path), "#!/bin/sh\n");
    chmodSync(join(cwd, dir, path), dir === "a" ? 0o644 : 0o755);
  }
  const patch = gitDiff(cwd);
  expect(patch).toBe("diff --git a/module b/build.sh b/module b/build.sh\nold mode 100644\nnew mode 100755\n");
  const picker = await openPatch(page, patch);
  await expect(page.locator("pre")).toContainText("new mode 100755");
  const names = await picker.locator("option").allTextContents();
  await layout(page);
  await page.screenshot({ path: round3 + "/after-spaces.png" });
  await page.getByTitle("复制路径").click();
  await expect.poll(() => page.evaluate(() => navigator.clipboard.readText())).toBe(names[0].slice("alpha-core / ".length));
  const clipboard = await page.evaluate(() => navigator.clipboard.readText());
  console.log("mode-only options", names, "clipboard", clipboard);
  expect({ names, clipboard }).toEqual({ names: ["alpha-core / " + path], clipboard: path });
  for (const kind of ["rename", "copy"]) {
    const moved = `diff --git a/old b/name b/${path}\n${kind} from old b/name\n${kind} to ${path}\n`;
    expect(splitPatch(moved)[0]?.path).toBe(path);
  }
});
