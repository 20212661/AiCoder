import { describe, it, expect } from "vitest";
import {
  looksLikeMarkdown,
  parseInline,
  parseMarkdown,
} from "../src/official-ink/markdown.js";
import { tokenize } from "../src/official-ink/highlight.js";

describe("parseInline", () => {
  it("splits bold/italic/code/link spans", () => {
    const spans = parseInline("plain **bold** *it* `c` [t](http://x)");
    expect(spans).toEqual([
      { kind: "text", text: "plain " },
      { kind: "bold", text: "bold" },
      { kind: "text", text: " " },
      { kind: "italic", text: "it" },
      { kind: "text", text: " " },
      { kind: "code", text: "c" },
      { kind: "text", text: " " },
      { kind: "link", text: "t", url: "http://x" },
    ]);
  });

  it("plain text stays one span", () => {
    expect(parseInline("hello world")).toEqual([{ kind: "text", text: "hello world" }]);
  });

  it("unbalanced markers degrade to text", () => {
    expect(parseInline("a * b")).toEqual([{ kind: "text", text: "a * b" }]);
  });
});

describe("parseMarkdown", () => {
  it("parses fenced code blocks with language", () => {
    const blocks = parseMarkdown("before\n```python\nx = 1\n```\nafter");
    expect(blocks).toEqual([
      { kind: "paragraph", spans: [{ kind: "text", text: "before" }] },
      { kind: "code", lang: "python", lines: ["x = 1"] },
      { kind: "paragraph", spans: [{ kind: "text", text: "after" }] },
    ]);
  });

  it("parses headings and lists", () => {
    const blocks = parseMarkdown("# Title\n- a\n- b\n1. one");
    expect(blocks[0]).toMatchObject({ kind: "heading", level: 1 });
    expect(blocks[1]).toMatchObject({
      kind: "list",
      ordered: false,
      items: [
        [{ kind: "text", text: "a" }],
        [{ kind: "text", text: "b" }],
      ],
    });
    expect(blocks[2]).toMatchObject({ kind: "list", ordered: true });
  });

  it("parses blockquotes", () => {
    const blocks = parseMarkdown("> quoted words");
    expect(blocks[0]).toMatchObject({ kind: "quote" });
  });

  it("empty input yields no blocks", () => {
    expect(parseMarkdown("")).toEqual([]);
  });
});

describe("looksLikeMarkdown", () => {
  it("detects markdown features", () => {
    expect(looksLikeMarkdown("# hi")).toBe(true);
    expect(looksLikeMarkdown("- item")).toBe(true);
    expect(looksLikeMarkdown("**bold**")).toBe(true);
    expect(looksLikeMarkdown("`code`")).toBe(true);
  });

  it("plain text is not markdown", () => {
    expect(looksLikeMarkdown("just some words")).toBe(false);
    expect(looksLikeMarkdown("")).toBe(false);
  });
});

describe("tokenize", () => {
  it("classifies python tokens", () => {
    const tokens = tokenize("def f(x):  # comment");
    const kinds = tokens.map((t) => t.kind);
    expect(kinds).toContain("keyword"); // def
    expect(kinds).toContain("comment"); // # comment
  });

  it("classifies strings and numbers", () => {
    const tokens = tokenize("s = 'hello' + 42");
    expect(tokens.some((t) => t.kind === "string" && t.text === "'hello'")).toBe(true);
    expect(tokens.some((t) => t.kind === "number" && t.text === "42")).toBe(true);
  });

  it("plain words stay plain", () => {
    expect(tokenize("foo bar")).toEqual([
      { kind: "plain", text: "foo" },
      { kind: "plain", text: " " },
      { kind: "plain", text: "bar" },
    ]);
  });

  it("empty line yields no tokens", () => {
    expect(tokenize("")).toEqual([]);
  });
});
