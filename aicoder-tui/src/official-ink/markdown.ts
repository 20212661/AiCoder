/**
 * Lightweight markdown parser → block tree (pure, testable, zero deps).
 *
 * Supports the subset that matters in a terminal chat: fenced code blocks,
 * headings, bullet/numbered lists, blockquotes, paragraphs; inline bold /
 * italic / code spans / links. Tables and images degrade to plain text.
 */

export type InlineSpan =
  | { kind: "text"; text: string }
  | { kind: "bold"; text: string }
  | { kind: "italic"; text: string }
  | { kind: "code"; text: string }
  | { kind: "link"; text: string; url: string };

export type MdBlock =
  | { kind: "code"; lang: string; lines: string[] }
  | { kind: "heading"; level: number; spans: InlineSpan[] }
  | { kind: "list"; ordered: boolean; items: InlineSpan[][] }
  | { kind: "quote"; spans: InlineSpan[] }
  | { kind: "paragraph"; spans: InlineSpan[] };

const INLINE_RE =
  /(\*\*[^*]+\*\*|\*[^*\n]+\*|`[^`\n]+`|\[[^\]\n]+\]\([^)\s]+\))/g;
const LINK_RE = /^\[([^\]]+)\]\(([^)\s]+)\)$/;
const HEADING_RE = /^(#{1,4})\s+(.*)$/;
const LIST_ITEM_RE = /^\s*(?:[-*+]|\d+[.)])\s+(.*)$/;

export function parseInline(text: string): InlineSpan[] {
  const spans: InlineSpan[] = [];
  let last = 0;
  for (const match of text.matchAll(INLINE_RE)) {
    const token = match[0];
    const start = match.index ?? 0;
    if (start > last) spans.push({ kind: "text", text: text.slice(last, start) });
    if (token.startsWith("**")) {
      spans.push({ kind: "bold", text: token.slice(2, -2) });
    } else if (token.startsWith("`")) {
      spans.push({ kind: "code", text: token.slice(1, -1) });
    } else if (token.startsWith("[")) {
      const m = token.match(LINK_RE);
      if (m) spans.push({ kind: "link", text: m[1], url: m[2] });
      else spans.push({ kind: "text", text: token });
    } else {
      spans.push({ kind: "italic", text: token.slice(1, -1) });
    }
    last = start + token.length;
  }
  if (last < text.length) spans.push({ kind: "text", text: text.slice(last) });
  return spans.filter((s) => s.text !== "");
}

export function parseMarkdown(source: string): MdBlock[] {
  const lines = (source || "").split("\n");
  const blocks: MdBlock[] = [];
  let i = 0;

  while (i < lines.length) {
    const line = lines[i];

    if (line.trim().startsWith("```")) {
      const lang = line.trim().slice(3).trim();
      const body: string[] = [];
      i += 1;
      while (i < lines.length && !lines[i].trim().startsWith("```")) {
        body.push(lines[i]);
        i += 1;
      }
      i += 1; // closing fence
      blocks.push({ kind: "code", lang, lines: body });
      continue;
    }

    if (line.trim() === "") {
      i += 1;
      continue;
    }

    const heading = line.match(HEADING_RE);
    if (heading) {
      blocks.push({ kind: "heading", level: heading[1].length, spans: parseInline(heading[2]) });
      i += 1;
      continue;
    }

    if (LIST_ITEM_RE.test(line)) {
      const items: InlineSpan[][] = [];
      const ordered = /^\s*\d/.test(line);
      while (i < lines.length) {
        const item = lines[i].match(LIST_ITEM_RE);
        if (!item) break;
        // marker switch (unordered ↔ numbered) starts a new list
        if (/^\s*\d/.test(lines[i]) !== ordered) break;
        items.push(parseInline(item[1]));
        i += 1;
      }
      blocks.push({ kind: "list", ordered, items });
      continue;
    }

    if (line.startsWith("> ")) {
      const quote: string[] = [];
      while (i < lines.length && lines[i].startsWith("> ")) {
        quote.push(lines[i].slice(2));
        i += 1;
      }
      blocks.push({ kind: "quote", spans: parseInline(quote.join(" ")) });
      continue;
    }

    // paragraph: consecutive non-special lines
    const para: string[] = [];
    while (
      i < lines.length &&
      lines[i].trim() !== "" &&
      !lines[i].trim().startsWith("```") &&
      !HEADING_RE.test(lines[i]) &&
      !LIST_ITEM_RE.test(lines[i]) &&
      !lines[i].startsWith("> ")
    ) {
      para.push(lines[i]);
      i += 1;
    }
    if (para.length) blocks.push({ kind: "paragraph", spans: parseInline(para.join(" ")) });
    else i += 1; // unknown line — skip defensively
  }

  return blocks;
}

/** Heuristic: does this text benefit from markdown rendering at all? */
export function looksLikeMarkdown(text: string): boolean {
  if (!text) return false;
  return (
    /(^|\n)#{1,4}\s/.test(text) ||
    /(^|\n)\s*[-*+]\s/.test(text) ||
    /\*\*[^*]+\*\*/.test(text) ||
    /`[^`\n]+`/.test(text) ||
    /```/.test(text)
  );
}
