import Markdown from "react-markdown";
import remarkGfm from "remark-gfm";

export function MarkdownViewer({ text }: { text: string }) {
  return <article className="space-y-3 text-sm leading-relaxed wrap-anywhere [&_h1]:text-lg
    [&_h2]:block [&_table]:block [&_table]:overflow-x-auto [&_td]:p-2 [&_th]:p-2
    [&_li]:ml-5 [&_ol]:list-decimal [&_ul]:list-disc [&_pre]:bg-subtle [&_pre]:p-3">
    <Markdown remarkPlugins={[remarkGfm]} skipHtml components={{
      img: ({ alt }) => <span>{alt || "图片"}</span>,
      a: ({ children, href }) => <a className="text-brand underline" href={href}
        target="_blank" rel="noopener noreferrer">{children}</a>,
    }}>{text}</Markdown>
  </article>;
}
