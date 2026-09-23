/**
 * Generic syntax highlighter — zero deps, regex tokenizer.
 *
 * Covers the token classes that carry most perceived value in a terminal:
 * comments, strings, numbers, keywords (python/js/ts union), decorators.
 * Not a parser: correctness degrades gracefully to plain text.
 */

export interface Token {
  text: string;
  kind: "plain" | "comment" | "string" | "number" | "keyword" | "decorator";
}

const KEYWORDS = new Set([
  // python
  "def", "class", "import", "from", "return", "if", "elif", "else", "for",
  "while", "try", "except", "finally", "with", "as", "pass", "raise",
  "lambda", "yield", "global", "nonlocal", "assert", "del", "in", "is",
  "not", "and", "or", "None", "True", "False", "self", "async", "await",
  // js/ts
  "function", "const", "let", "var", "export", "default", "new", "typeof",
  "instanceof", "extends", "implements", "interface", "type", "enum",
  "public", "private", "protected", "readonly", "static", "switch", "case",
  "break", "continue", "throw", "catch", "null", "undefined", "true",
  "false", "this", "super", "of", "void", "never", "any", "unknown",
]);

const TOKEN_RE =
  /(#[^\n]*|\/\/[^\n]*|\/\*[\s\S]*?\*\/)|("(?:[^"\\\n]|\\.)*"|'(?:[^'\\\n]|\\.)*'|`[^`]*`)|(\b\d[\d_.]*\b)|(@[A-Za-z_]\w*)|([A-Za-z_]\w*)/g;

export function tokenize(line: string): Token[] {
  const tokens: Token[] = [];
  let last = 0;
  for (const m of line.matchAll(TOKEN_RE)) {
    const start = m.index ?? 0;
    if (start > last) tokens.push({ text: line.slice(last, start), kind: "plain" });
    const [full, comment, str, num, decorator, word] = m;
    if (comment !== undefined) tokens.push({ text: full, kind: "comment" });
    else if (str !== undefined) tokens.push({ text: full, kind: "string" });
    else if (num !== undefined) tokens.push({ text: full, kind: "number" });
    else if (decorator !== undefined) tokens.push({ text: full, kind: "decorator" });
    else if (word !== undefined && KEYWORDS.has(word)) {
      tokens.push({ text: full, kind: "keyword" });
    } else tokens.push({ text: full, kind: "plain" });
    last = start + full.length;
  }
  if (last < line.length) tokens.push({ text: line.slice(last), kind: "plain" });
  return tokens;
}
