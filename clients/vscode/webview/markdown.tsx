// A small Markdown renderer for model output. It builds React elements and
// never injects HTML, so text from the model can't add markup or scripts.

import { useState, type ReactNode } from "react";
import { post } from "./vscode";

function CodeBlock({ lang, code }: { lang: string; code: string }) {
  const [copied, setCopied] = useState(false);
  const copy = () => {
    void navigator.clipboard?.writeText(code).then(() => {
      setCopied(true);
      setTimeout(() => setCopied(false), 1200);
    });
  };
  return (
    <div className="code">
      <div className="code-bar">
        <span>{lang || "text"}</span>
        <button type="button" className="link" onClick={copy} aria-label="Copy code">
          {copied ? "Copied" : "Copy"}
        </button>
      </div>
      <pre>
        <code>{code}</code>
      </pre>
    </div>
  );
}

const FILE_RE = /^[\w.-]+(\/[\w.-]+)*\.[a-z0-9]{1,8}(:\d+(-\d+)?)?$/i;

function inline(text: string, key = 0): ReactNode[] {
  const out: ReactNode[] = [];
  // code, bold, italic, links, in that order of precedence
  const re = /(`+)([^`]+?)\1|\*\*([^*]+)\*\*|__([^_]+)__|(?<![\w*])\*([^*\s][^*]*?)\*(?!\w)|(?<![\w_])_([^_\s][^_]*?)_(?!\w)|\[([^\]]+)\]\(([^)\s]+)\)|(https?:\/\/[^\s<>()]+[^\s<>().,;:!?'"])/g;
  let last = 0;
  let m: RegExpExecArray | null;
  let k = key;
  while ((m = re.exec(text))) {
    if (m.index > last) out.push(text.slice(last, m.index));
    if (m[2] !== undefined) {
      const code = m[2];
      out.push(
        FILE_RE.test(code) ? (
          <code key={k++} className="file-ref" role="link" tabIndex={0} onClick={() => post({ type: "openFile", path: code })} onKeyDown={(e) => e.key === "Enter" && post({ type: "openFile", path: code })}>
            {code}
          </code>
        ) : (
          <code key={k++}>{code}</code>
        ),
      );
    } else if (m[3] !== undefined || m[4] !== undefined) out.push(<strong key={k++}>{inline(m[3] ?? m[4], k * 100)}</strong>);
    else if (m[5] !== undefined || m[6] !== undefined) out.push(<em key={k++}>{inline(m[5] ?? m[6], k * 100)}</em>);
    else if (m[7] !== undefined) {
      const url = m[8];
      out.push(<Link key={k++} url={url} text={m[7]} />);
    } else if (m[9] !== undefined) out.push(<Link key={k++} url={m[9]} text={m[9]} />);
    last = re.lastIndex;
  }
  if (last < text.length) out.push(text.slice(last));
  return out;
}

function Link({ url, text }: { url: string; text: string }) {
  if (!/^https?:\/\//i.test(url)) return <>{text}</>;
  return (
    <a
      href={url}
      title={url}
      onClick={(e) => {
        e.preventDefault();
        post({ type: "openLink", url });
      }}
    >
      {text}
    </a>
  );
}

type Block =
  | { t: "code"; lang: string; code: string }
  | { t: "h"; level: number; text: string }
  | { t: "p"; text: string }
  | { t: "list"; ordered: boolean; items: string[] }
  | { t: "quote"; text: string }
  | { t: "hr" }
  | { t: "table"; rows: string[][] };

/**
 * The block structure of a small Markdown subset: code, headings, paragraphs, lists, quotes, rules and
 * tables.
 */
export function parse(src: string): Block[] {
  const lines = src.replace(/\r\n/g, "\n").split("\n");
  const blocks: Block[] = [];
  let i = 0;
  while (i < lines.length) {
    const line = lines[i];
    const fence = /^\s*(```+|~~~+)\s*([\w+.#-]*)/.exec(line);
    if (fence) {
      const close = fence[1];
      const body: string[] = [];
      i++;
      while (i < lines.length && !lines[i].trim().startsWith(close)) body.push(lines[i++]);
      i++;
      blocks.push({ t: "code", lang: fence[2], code: body.join("\n") });
      continue;
    }
    if (!line.trim()) {
      i++;
      continue;
    }
    const h = /^(#{1,6})\s+(.*)$/.exec(line);
    if (h) {
      blocks.push({ t: "h", level: h[1].length, text: h[2].replace(/\s#+\s*$/, "") });
      i++;
      continue;
    }
    if (/^\s*([-*_])(\s*\1){2,}\s*$/.test(line)) {
      blocks.push({ t: "hr" });
      i++;
      continue;
    }
    if (/^\s*\|.*\|\s*$/.test(line) && i + 1 < lines.length && /^\s*\|?\s*:?-{2,}/.test(lines[i + 1])) {
      const rows: string[][] = [];
      while (i < lines.length && /^\s*\|.*\|\s*$/.test(lines[i])) {
        if (!/^\s*\|?\s*:?-{2,}/.test(lines[i])) rows.push(lines[i].trim().slice(1, -1).split("|").map((c) => c.trim()));
        i++;
      }
      blocks.push({ t: "table", rows });
      continue;
    }
    const li = /^\s*([-*+]|\d+[.)])\s+(.*)$/.exec(line);
    if (li) {
      const ordered = /\d/.test(li[1]);
      const items: string[] = [];
      while (i < lines.length) {
        const m = /^\s*([-*+]|\d+[.)])\s+(.*)$/.exec(lines[i]);
        if (m && /\d/.test(m[1]) === ordered) items.push(m[2]);
        else if (/^\s{2,}\S/.test(lines[i]) && items.length) items[items.length - 1] += `\n${lines[i].replace(/^\s{2,4}/, "")}`;
        else break;
        i++;
      }
      blocks.push({ t: "list", ordered, items });
      continue;
    }
    if (/^\s*>/.test(line)) {
      const body: string[] = [];
      while (i < lines.length && /^\s*>/.test(lines[i])) body.push(lines[i++].replace(/^\s*>\s?/, ""));
      blocks.push({ t: "quote", text: body.join("\n") });
      continue;
    }
    const para: string[] = [];
    while (
      i < lines.length &&
      lines[i].trim() &&
      !/^\s*(```|~~~|#{1,6}\s|>|([-*+]|\d+[.)])\s)/.test(lines[i]) &&
      !/^\s*\|.*\|\s*$/.test(lines[i])
    ) {
      para.push(lines[i++]);
    }
    if (!para.length) para.push(lines[i++]);
    blocks.push({ t: "p", text: para.join("\n") });
  }
  return blocks;
}

function withBreaks(text: string, key: number): ReactNode[] {
  return text.split("\n").flatMap((l, j) => (j ? [<br key={`b${key}-${j}`} />, ...inline(l, key + j * 1000)] : inline(l, key)));
}

/** A list item: its first line, then anything indented under it (nested lists, code) as blocks. */
function ListItem({ text }: { text: string }) {
  const nl = text.indexOf("\n");
  return (
    <>
      {inline(text.slice(0, nl))}
      <Markdown text={text.slice(nl + 1)} nested />
    </>
  );
}

/** Markdown rendered as React elements, never as raw HTML. */
export function Markdown({ text, nested = false }: { text: string; nested?: boolean }) {
  const blocks = parse(text);
  return (
    <div className={nested ? "md nested" : "md"}>
      {blocks.map((b, n) => {
        switch (b.t) {
          case "code":
            return <CodeBlock key={n} lang={b.lang} code={b.code} />;
          case "h": {
            const Tag = (b.level <= 2 ? "h3" : "h4") as "h3" | "h4";
            return <Tag key={n}>{inline(b.text)}</Tag>;
          }
          case "hr":
            return <hr key={n} />;
          case "quote":
            return <blockquote key={n}>{withBreaks(b.text, n)}</blockquote>;
          case "list": {
            const Tag = b.ordered ? "ol" : "ul";
            return (
              <Tag key={n}>
                {b.items.map((it, j) => (
                  <li key={j}>{it.includes("\n") ? <ListItem text={it} /> : inline(it, j * 1000)}</li>
                ))}
              </Tag>
            );
          }
          case "table":
            return (
              <div className="table-wrap" key={n}>
                <table>
                  <tbody>
                    {b.rows.map((r, j) => (
                      <tr key={j}>
                        {r.map((c, x) => (j === 0 ? <th key={x}>{inline(c)}</th> : <td key={x}>{inline(c)}</td>))}
                      </tr>
                    ))}
                  </tbody>
                </table>
              </div>
            );
          default:
            return <p key={n}>{withBreaks(b.text, n)}</p>;
        }
      })}
    </div>
  );
}
