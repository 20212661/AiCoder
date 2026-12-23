import React from "react";
import { Box, Text } from "ink";
import { theme } from "../theme.js";
import { tokenize } from "../highlight.js";
import type { InlineSpan, MdBlock } from "../markdown.js";
import { looksLikeMarkdown, parseMarkdown } from "../markdown.js";

// Syntax colours are the quiet kind: grey comments, green strings, blue
// keywords. The accent is reserved for structure (headings, inline code).
const TOKEN_COLORS = {
  plain: undefined,
  comment: theme.colors.dim,
  string: theme.colors.success,
  number: theme.colors.warning,
  keyword: theme.colors.info,
  decorator: theme.colors.error,
} as const;

function HighlightedLine({ line }: { line: string }) {
  const tokens = tokenize(line);
  return (
    <Text>
      {tokens.map((t, i) => (
        <Text key={i} color={TOKEN_COLORS[t.kind]}>
          {t.text}
        </Text>
      ))}
      {tokens.length === 0 ? " " : ""}
    </Text>
  );
}

/** A fenced block: indented, no frame — the way a transcript sets code off. */
export function CodeBlockView({ lang, lines }: { lang: string; lines: string[] }) {
  return (
    <Box flexDirection="column" paddingLeft={2}>
      {lang ? (
        <Text dimColor>{lang}</Text>
      ) : null}
      {lines.slice(0, 40).map((line, i) => (
        <HighlightedLine key={i} line={line} />
      ))}
      {lines.length > 40 ? (
        <Text dimColor>  +{lines.length - 40} lines</Text>
      ) : null}
    </Box>
  );
}

function SpanView({ span }: { span: InlineSpan }) {
  switch (span.kind) {
    case "bold":
      return <Text bold>{span.text}</Text>;
    case "italic":
      return <Text italic>{span.text}</Text>;
    case "code":
      return <Text color={theme.colors.accent}>{span.text}</Text>;
    case "link":
      return <Text color={theme.colors.accent}>{span.text}</Text>;
    default:
      return <Text>{span.text}</Text>;
  }
}

function BlockView({ block }: { block: MdBlock }) {
  switch (block.kind) {
    case "code":
      return <CodeBlockView lang={block.lang} lines={block.lines} />;
    case "heading": {
      const color = block.level <= 2 ? theme.colors.accent : undefined;
      return (
        <Text bold color={color}>
          {block.spans.map((s, i) => (
            <SpanView key={i} span={s} />
          ))}
        </Text>
      );
    }
    case "list":
      return (
        <Box flexDirection="column">
          {block.items.map((item, i) => (
            <Box key={i}>
              <Text color={theme.colors.dim}>{block.ordered ? `${i + 1}. ` : "• "}</Text>
              {item.map((s, j) => (
                <SpanView key={j} span={s} />
              ))}
            </Box>
          ))}
        </Box>
      );
    case "quote":
      return (
        <Box>
          <Text color={theme.colors.dim}>│ </Text>
          {block.spans.map((s, i) => (
            <SpanView key={i} span={s} />
          ))}
        </Box>
      );
    default:
      return (
        <Text>
          {block.spans.map((s, i) => (
            <SpanView key={i} span={s} />
          ))}
        </Text>
      );
  }
}

/** Render assistant text as markdown when it looks like markdown. */
export function Markdown({ text }: { text: string }) {
  if (!looksLikeMarkdown(text)) {
    return <Text>{text}</Text>;
  }
  return (
    <Box flexDirection="column">
      {parseMarkdown(text).map((block, i) => (
        <BlockView key={i} block={block} />
      ))}
    </Box>
  );
}
