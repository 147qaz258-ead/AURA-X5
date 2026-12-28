import type { ReactNode } from "react";

function inline(source: string, keyPrefix: string, onOpenLink: (url: string) => void): ReactNode[] {
  const token = /(!\[[^\]]*\]\(https?:\/\/[^)\s]+\)|\[[^\]]+\]\((?:https?:\/\/|mailto:)[^)\s]+\)|\*\*[^*]+\*\*|`[^`]+`|\*[^*]+\*)/g;
  const output: ReactNode[] = [];
  let cursor = 0;
  let index = 0;
  for (const match of source.matchAll(token)) {
    const value = match[0];
    const start = match.index ?? 0;
    if (start > cursor) output.push(source.slice(cursor, start));
    if (value.startsWith("![")) {
      const split = value.match(/^!\[([^\]]*)\]\(([^)]+)\)$/);
      if (split) output.push(<img key={`${keyPrefix}-${index}`} src={split[2]} alt={split[1]} loading="lazy" referrerPolicy="no-referrer" />);
    } else if (value.startsWith("[") && value.includes("](")) {
      const split = value.match(/^\[([^\]]+)\]\(([^)]+)\)$/);
      if (split) output.push(<a key={`${keyPrefix}-${index}`} href={split[2]} target={/^mailto:/i.test(split[2]) ? "_blank" : undefined} rel={/^mailto:/i.test(split[2]) ? "noreferrer noopener" : undefined} onClick={(event) => { if (/^https?:\/\//i.test(split[2])) { event.preventDefault(); onOpenLink(split[2]); } }}>{split[1]}</a>);
    } else if (value.startsWith("**")) {
      output.push(<strong key={`${keyPrefix}-${index}`}>{value.slice(2, -2)}</strong>);
    } else if (value.startsWith("`")) {
      output.push(<code key={`${keyPrefix}-${index}`}>{value.slice(1, -1)}</code>);
    } else {
      output.push(<em key={`${keyPrefix}-${index}`}>{value.slice(1, -1)}</em>);
    }
    cursor = start + value.length;
    index += 1;
  }
  if (cursor < source.length) output.push(source.slice(cursor));
  return output;
}

function tableCells(line: string): string[] {
  return line.trim().replace(/^\|/, "").replace(/\|$/, "").split("|").map((cell) => cell.trim());
}

export function MarkdownContent({ source, onOpenLink }: { source: string; onOpenLink: (url: string) => void }) {
  const lines = source.replace(/\r\n/g, "\n").split("\n");
  const blocks: ReactNode[] = [];
  let index = 0;
  let cursor = 0;

  while (cursor < lines.length) {
    const line = lines[cursor];
    if (!line.trim()) { cursor += 1; continue; }

    if (line.startsWith("```")) {
      const code: string[] = [];
      cursor += 1;
      while (cursor < lines.length && !lines[cursor].startsWith("```")) code.push(lines[cursor++]);
      if (cursor < lines.length) cursor += 1;
      blocks.push(<pre key={index++}><code>{code.join("\n")}</code></pre>);
      continue;
    }

    const heading = line.match(/^(#{1,4})\s+(.+)$/);
    if (heading) {
      const level = heading[1].length;
      const children = inline(heading[2], `h-${index}`, onOpenLink);
      if (level === 1) blocks.push(<h1 key={index++}>{children}</h1>);
      else if (level === 2) blocks.push(<h2 key={index++}>{children}</h2>);
      else if (level === 3) blocks.push(<h3 key={index++}>{children}</h3>);
      else blocks.push(<h4 key={index++}>{children}</h4>);
      cursor += 1;
      continue;
    }

    if (/^\s*(---+|\*\*\*+)\s*$/.test(line)) {
      blocks.push(<hr key={index++} />);
      cursor += 1;
      continue;
    }

    if (/^>\s?/.test(line)) {
      const quote: string[] = [];
      while (cursor < lines.length && /^>\s?/.test(lines[cursor])) quote.push(lines[cursor++].replace(/^>\s?/, ""));
      blocks.push(<blockquote key={index++}>{quote.map((part, i) => <p key={i}>{inline(part, `q-${index}-${i}`, onOpenLink)}</p>)}</blockquote>);
      continue;
    }

    if (line.includes("|") && cursor + 1 < lines.length && /^\s*\|?\s*:?-{3,}:?\s*(\|\s*:?-{3,}:?\s*)+\|?\s*$/.test(lines[cursor + 1])) {
      const headers = tableCells(line);
      cursor += 2;
      const rows: string[][] = [];
      while (cursor < lines.length && lines[cursor].includes("|") && lines[cursor].trim()) rows.push(tableCells(lines[cursor++]));
      blocks.push(
        <div className="markdown-table-wrap" key={index++}>
          <table>
            <thead><tr>{headers.map((cell, i) => <th key={i}>{inline(cell, `th-${index}-${i}`, onOpenLink)}</th>)}</tr></thead>
            <tbody>{rows.map((row, rowIndex) => <tr key={rowIndex}>{headers.map((_, cellIndex) => <td key={cellIndex}>{inline(row[cellIndex] ?? "", `td-${index}-${rowIndex}-${cellIndex}`, onOpenLink)}</td>)}</tr>)}</tbody>
          </table>
        </div>,
      );
      continue;
    }

    const listMatch = line.match(/^\s*([-*+] |\d+\. )/);
    if (listMatch) {
      const ordered = /^\s*\d+\. /.test(line);
      const items: ReactNode[] = [];
      while (cursor < lines.length) {
        const match = lines[cursor].match(/^\s*(?:[-*+] |\d+\. )(.*)$/);
        if (!match) break;
        const checkbox = match[1].match(/^\[([ xX])\]\s+(.*)$/);
        items.push(<li key={items.length}>{checkbox ? <><input type="checkbox" checked={checkbox[1].toLowerCase() === "x"} readOnly /> {inline(checkbox[2], `li-${index}-${items.length}`, onOpenLink)}</> : inline(match[1], `li-${index}-${items.length}`, onOpenLink)}</li>);
        cursor += 1;
      }
      blocks.push(ordered ? <ol key={index++}>{items}</ol> : <ul key={index++}>{items}</ul>);
      continue;
    }

    const paragraph: string[] = [];
    while (cursor < lines.length && lines[cursor].trim() && !/^(#{1,4}\s|>\s?|\s*(---+|\*\*\*+)\s*$|```)/.test(lines[cursor]) && !/^\s*(?:[-*+] |\d+\. )/.test(lines[cursor])) {
      paragraph.push(lines[cursor++]);
    }
    blocks.push(<p key={index++}>{paragraph.map((part, i) => <span key={i}>{i > 0 && <br />}{inline(part, `p-${index}-${i}`, onOpenLink)}</span>)}</p>);
  }

  return <div className="markdown-content">{blocks}</div>;
}
