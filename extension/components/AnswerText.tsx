import type { ReactNode } from "react";

/**
 * Renders the Markdown that agents write: headings, nested lists, tables, code and
 * links. Everything becomes React text, so page or model HTML is never interpreted.
 */

function safeLink(value: string): string | null {
  try {
    const url = new URL(value);
    if (["https:", "http:"].includes(url.protocol) && !url.username && !url.password)
      return url.href;
  } catch {
    // Incomplete links stay readable as plain text.
  }
  return null;
}

const INLINE =
  /(`[^`\n]+`|\[[^\]\n]+\]\(https?:\/\/(?:[^\s()]|\([^\s()]*\))+\)|https?:\/\/[^\s<>|]+|\*\*(?=\S)[^\n]+?\*\*|(?<![\w*])\*(?=[^\s*])[^*\n]+?\*(?![\w*]))/g;

function externalLink(key: number, href: string, children: ReactNode): ReactNode {
  return (
    <a key={key} href={href} target="_blank" rel="noopener noreferrer">
      {children}
    </a>
  );
}

function inlinePart(part: string, key: number): ReactNode {
  if (part.length > 2 && part.startsWith("`") && part.endsWith("`"))
    return <code key={key}>{part.slice(1, -1)}</code>;
  const markdown = part.match(/^\[([^\]]+)\]\((.+)\)$/);
  if (markdown) {
    const href = safeLink(markdown[2]);
    return href ? externalLink(key, href, inlineText(markdown[1])) : part;
  }
  if (/^https?:\/\//.test(part)) {
    const address = part.replace(/[.,;:!?)\]*]+$/, "");
    const href = safeLink(address);
    if (!href) return part;
    return [externalLink(key, href, address), part.slice(address.length)];
  }
  if (part.length > 4 && part.startsWith("**") && part.endsWith("**"))
    return <strong key={key}>{inlineText(part.slice(2, -2))}</strong>;
  if (part.length > 2 && /^\*[^*]/.test(part) && part.endsWith("*"))
    return <em key={key}>{inlineText(part.slice(1, -1))}</em>;
  return part;
}

function inlineText(text: string): ReactNode[] {
  return text.split(INLINE).map(inlinePart);
}

type ListItem = { text: string; depth: number; ordered: boolean; start: number };
type Block =
  | { kind: "paragraph" | "heading" | "code"; text: string }
  | { kind: "table"; lines: string[] }
  | { kind: "list"; items: ListItem[] };

const FENCE = /^\s*(`{3,}|~{3,})/;
const HEADING = /^\s{0,3}#{1,6}\s+(.+?)\s*#*$/;
const RULE = /^\s*([-*_])(\s*\1){2,}\s*$/;
const LIST_ITEM = /^(\s*)(?:([-*+•])|(\d{1,4})[.)])\s+(.*)$/;
const TABLE_ROW = /^\s*\|.*\|\s*$/;
const TABLE_RULE = /^\s*\|?\s*:?-{3,}:?\s*(\|\s*:?-{3,}:?\s*)*\|?\s*$/;

function readList(lines: string[], from: number): { items: ListItem[]; next: number } {
  const items: ListItem[] = [];
  const indents: number[] = [];
  let index = from;
  for (; index < lines.length; index += 1) {
    const line = lines[index];
    const match = line.match(LIST_ITEM);
    if (match) {
      const indent = match[1].replace(/\t/g, "    ").length;
      while (indents.length && indent < indents[indents.length - 1]) indents.pop();
      if (!indents.length || indent > indents[indents.length - 1]) indents.push(indent);
      items.push({
        text: match[4],
        depth: indents.length - 1,
        ordered: match[3] !== undefined,
        start: Number(match[3] ?? 1),
      });
    } else if (/^\s{2,}\S/.test(line)) {
      // An indented line continues the item above it.
      items[items.length - 1].text += `\n${line.trim()}`;
    } else if (line.trim() || !LIST_ITEM.test(lines[index + 1] ?? "")) {
      break;
    }
  }
  return { items, next: index };
}

function parseBlocks(text: string): Block[] {
  const lines = text.replace(/\r\n?/g, "\n").split("\n");
  const blocks: Block[] = [];
  let paragraph: string[] = [];
  const flush = () => {
    if (paragraph.length) blocks.push({ kind: "paragraph", text: paragraph.join("\n") });
    paragraph = [];
  };
  for (let index = 0; index < lines.length;) {
    const line = lines[index];
    const fence = line.match(FENCE);
    if (fence) {
      flush();
      const end = lines.findIndex(
        (candidate, at) => at > index && candidate.trim().startsWith(fence[1]),
      );
      const stop = end < 0 ? lines.length : end;
      blocks.push({ kind: "code", text: lines.slice(index + 1, stop).join("\n") });
      index = stop + 1;
    } else if (TABLE_ROW.test(line) && TABLE_RULE.test(lines[index + 1] ?? "")) {
      flush();
      let stop = index;
      while (stop < lines.length && TABLE_ROW.test(lines[stop])) stop += 1;
      blocks.push({ kind: "table", lines: lines.slice(index, stop) });
      index = stop;
    } else if (HEADING.test(line)) {
      flush();
      blocks.push({ kind: "heading", text: line.match(HEADING)![1] });
      index += 1;
    } else if (!line.trim() || RULE.test(line)) {
      flush();
      index += 1;
    } else if (LIST_ITEM.test(line)) {
      flush();
      const { items, next } = readList(lines, index);
      blocks.push({ kind: "list", items });
      index = next;
    } else {
      paragraph.push(line.trim());
      index += 1;
    }
  }
  flush();
  return blocks;
}

function AnswerList({ items }: { items: ListItem[] }) {
  const depth = items[0].depth;
  const groups: { item: ListItem; children: ListItem[] }[] = [];
  for (const item of items) {
    if (item.depth > depth && groups.length) groups[groups.length - 1].children.push(item);
    else groups.push({ item, children: [] });
  }
  const content = groups.map(({ item, children }, index) => (
    <li key={index}>
      {inlineText(item.text)}
      {children.length > 0 && <AnswerList items={children} />}
    </li>
  ));
  return items[0].ordered ? <ol start={items[0].start}>{content}</ol> : <ul>{content}</ul>;
}

function tableCells(line: string): string[] {
  return line
    .trim()
    .replace(/^\||\|$/g, "")
    .split(/(?<!\\)\|/)
    .map((cell) => cell.trim().replace(/\\\|/g, "|"));
}

/** A GitHub-style pipe table: header row, rule row, body rows. */
function AnswerTable({ lines }: { lines: string[] }) {
  const header = tableCells(lines[0]);
  const classes = tableCells(lines[1]).map((rule) =>
    rule.endsWith(":") && !rule.startsWith(":") ? "numeric" : undefined,
  );
  return (
    <div className="answer-table-wrap" role="region" aria-label="Answer table" tabIndex={0}>
      <table className="answer-table">
        <thead>
          <tr>
            {header.map((cell, index) => (
              <th key={index} className={classes[index]}>
                {inlineText(cell)}
              </th>
            ))}
          </tr>
        </thead>
        <tbody>
          {lines.slice(2).map((line, rowIndex) => {
            const row = tableCells(line);
            return (
              <tr key={rowIndex}>
                {header.map((_, index) => (
                  <td key={index} className={classes[index]}>
                    {inlineText(row[index] ?? "")}
                  </td>
                ))}
              </tr>
            );
          })}
        </tbody>
      </table>
    </div>
  );
}

function AnswerBlock({ block }: { block: Block }) {
  switch (block.kind) {
    case "table":
      return <AnswerTable lines={block.lines} />;
    case "list":
      return <AnswerList items={block.items} />;
    case "heading":
      return <h3>{inlineText(block.text)}</h3>;
    case "code":
      return (
        <pre tabIndex={0}>
          <code>{block.text}</code>
        </pre>
      );
    default:
      return <p>{inlineText(block.text)}</p>;
  }
}

export function AnswerText({ text }: { text: string }) {
  return (
    <div className="answer-text">
      {parseBlocks(text).map((block, index) => (
        <AnswerBlock key={index} block={block} />
      ))}
    </div>
  );
}
