// Build a portable reading copy from the same Markdown that GitHub displays.
import { mkdirSync, readFileSync, realpathSync, writeFileSync } from "node:fs";
import { dirname, relative, resolve, sep } from "node:path";
import { createElement as h } from "react";
import { renderToStaticMarkup } from "react-dom/server";
import Markdown from "react-markdown";
import remarkGfm from "remark-gfm";

const root = resolve(import.meta.dirname, "..");
const book = resolve(root, "docs/guide");
const output = resolve(root, ".local_runtime/guide");
const chapterList = [
  ["README", "开始使用"],
  ["01-investigation", "周报与审计"],
  ["02-knowledge", "知识与案例"],
  ["03-workbench", "Skill 演进"],
  ["04-evaluation", "对比评测"],
  ["05-release", "发布与回滚"],
  ["06-operations", "后台与接口"],
  ["../ux-review", "体验审视与改进"],
];
const pages = new Map(chapterList.map(([file, title], index) =>
  [resolve(book, file + ".md"), { title, id: "chapter-" + index }]));
const images = new Map();
const repoUrl = "https://github.com/dicoeeee/BWD/blob/main/";
const read = file => readFileSync(file, "utf8");

function local(source, href) {
  const file = realpathSync(resolve(dirname(source), decodeURIComponent(href)));
  if (!file.startsWith(root + sep)) throw new Error("Link outside project: " + href);
  return file;
}

function link(source, href) {
  if (/^https?:\/\//.test(href)) return href;
  const [path, fragment] = href.split("#");
  const file = local(source, path);
  if (fragment?.startsWith("L")) {
    const lines = fragment.match(/^L(\d+)(?:-L(\d+))?$/);
    const last = Number(lines?.[2] ?? lines?.[1]);
    if (!lines || Number(lines[1]) < 1 || Number(lines[1]) > last ||
        last > read(file).trimEnd().split("\n").length) {
      throw new Error("Invalid line range: " + href);
    }
  }
  if (pages.has(file)) return "#" + pages.get(file).id;
  if (images.has(file)) return "#" + images.get(file);
  return repoUrl + relative(root, file).split(sep).map(encodeURIComponent).join("/") +
    (fragment ? "#" + fragment : "");
}

function screenshot(file, src, alt) {
  const path = local(file, src);
  const data = readFileSync(path);
  if (!path.startsWith(book + "/images/") || data.toString("hex", 0, 8) !== "89504e470d0a1a0a" ||
      data.readUInt32BE(16) !== 1440 || data.readUInt32BE(20) !== 900 || !alt || images.has(path)) {
    throw new Error("Expected a unique, captioned 1440 × 900 screenshot: " + src);
  }
  const id = "figure-" + (images.size + 1);
  images.set(path, id);
  return h("button", { type: "button", id, className: "screen", title: "点击放大图片" },
    h("img", { src: "data:image/png;base64," + data.toString("base64"), alt, width: 1440, height: 900 }),
    h("span", null, alt));
}

function render(file, page) {
  let heading = 0;
  const components = {
    a: ({ href, children }) => h("a", { href: link(file, href) }, children),
    img: ({ src, alt }) => screenshot(file, src, alt),
    h2: ({ children }) => h("h2", { id: page.id + "-" + ++heading }, children),
    table: ({ children }) => h("div", { className: "scroll" }, h("table", null, children)),
  };
  return renderToStaticMarkup(h("article", { id: page.id },
    h(Markdown, { remarkPlugins: [remarkGfm], skipHtml: true, components }, read(file))));
}

// Fail closed on new, removed or duplicated operations in the manual.
const paths = JSON.parse(read(resolve(root, "contracts/api/openapi.json"))).paths;
const expected = Object.entries(paths).flatMap(([path, item]) =>
  Object.keys(item).filter(method => /^(get|post|patch|put|delete|head|options|trace)$/.test(method))
    .map(method => method.toUpperCase() + " " + path));
const index = read(resolve(book, "06-operations.md"));
const documented = Array.from(index.matchAll(/^\| `([A-Z]+ \/[^`]+)` \|/gm), m => m[1]);
if (expected.sort().join("\n") !== documented.sort().join("\n")) {
  throw new Error("Update the HTTP index in 06-operations.md to match contracts/api/openapi.json");
}
const chapters = Array.from(pages, ([file, page]) => render(file, page)).join("\n");
const menu = Array.from(pages.values(), ({ title, id }, i) =>
  '<a href="#' + id + '"><small>' + (i === 7 ? "+" : "0" + i) + '</small>' + title + '</a>').join("\n");
const html = `<!doctype html>
<html lang="zh-CN"><head><meta charset="utf-8">
<meta name="viewport" content="width=device-width, initial-scale=1">
<title>BWD 一期 · 图文使用指南与体验审视</title>
<style>${read(resolve(book, "book.css"))}</style></head>
<body>
<aside><div class="brand">BWD <b>一期使用指南</b></div>
<nav aria-label="章节目录">${menu}</nav>
<footer>${images.size} 张操作截图　·　${expected.length} 个接口<br>点击图片放大，按 Esc 返回<br>演示链接需要本地服务<br>源码链接需要仓库权限</footer></aside>
<main>${chapters}</main>
<dialog aria-label="查看原图"><button type="button" aria-label="关闭原图">×</button><img alt=""></dialog>
<script>
const modal = document.querySelector("dialog");
for (const button of document.querySelectorAll(".screen")) button.onclick = () => {
  const image = button.querySelector("img");
  const enlarged = modal.querySelector("img");
  enlarged.src = image.src;
  enlarged.alt = image.alt;
  modal.showModal();
  modal.scrollTo(0, 0);
};
modal.onclick = () => modal.close();
const chapters = [...document.querySelectorAll("article")];
const links = [...document.querySelectorAll("nav a")];
function highlight() {
  const i = Math.max(0, chapters.findLastIndex(e => e.getBoundingClientRect().top <= 115));
  links.forEach((link, index) => link.toggleAttribute("aria-current", i === index));
}
addEventListener("scroll", highlight, {passive: true});
highlight();
</script></body></html>`;
mkdirSync(output, { recursive: true });
writeFileSync(resolve(output, "BWD-Guide.html"), html);
console.log(`Built .local_runtime/guide/BWD-Guide.html · ${pages.size} sections, ${images.size} images, ${documented.length} operations`);
