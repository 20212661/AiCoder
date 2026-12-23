import React from "react";
import { Box, Text } from "ink";
import { theme } from "../theme.js";

const MAX_RESULT_LINES = 6;
const MAX_RESULT_CHARS = 300;
const MAX_ARG_VALUE = 70;
/** A change is shown as a diff of at most this many lines a side. */
const MAX_DIFF_LINES = 6;
/** LCS over lines is quadratic; a change is never this long, but a file passed as `search` could be. */
const MAX_DIFF_INPUT = 400;

/** The arguments that say what a call is about, most telling first: what a
 * search looks for beats the directory it looks in. */
const TELLING_ARGS = ["command", "pattern", "regex", "query", "path", "file_path", "goal", "task"];

export interface ToolCallCardProps {
  tool: string;
  status: "running" | "done" | "error";
  args?: Record<string, unknown>;
  result?: string;
}

export interface DiffLine {
  sign: "-" | "+";
  text: string;
}

/** What an edit does to a file: the lines it takes out and puts in. */
export interface ChangeView {
  lines: DiffLine[];
  hidden: number;
  /** `write_file`: the whole content is new; a few lines stand for the rest. */
  whole: boolean;
}

function oneLine(value: unknown, max: number): string {
  const text = String(value).replace(/\s+/g, " ");
  return text.length > max ? `${text.slice(0, max - 1)}…` : text;
}

function linesOf(value: unknown): string[] {
  return String(value ?? "").replace(/\r\n/g, "\n").split("\n");
}

/**
 * The longest common subsequence of two lists of lines, as the lines only
 * the first has (`-`) and only the second has (`+`).  What both have is
 * context and is left out: a change is read by what differs.
 */
export function lineDiff(before: string[], after: string[]): DiffLine[] {
  before = before.slice(0, MAX_DIFF_INPUT);
  after = after.slice(0, MAX_DIFF_INPUT);
  const n = before.length;
  const m = after.length;
  const common = Array.from({ length: n + 1 }, () => new Array<number>(m + 1).fill(0));
  for (let i = n - 1; i >= 0; i--) {
    for (let j = m - 1; j >= 0; j--) {
      common[i][j] = before[i] === after[j] ? common[i + 1][j + 1] + 1 : Math.max(common[i + 1][j], common[i][j + 1]);
    }
  }
  const out: DiffLine[] = [];
  let i = 0;
  let j = 0;
  while (i < n && j < m) {
    if (before[i] === after[j]) {
      i++;
      j++;
    } else if (common[i + 1][j] >= common[i][j + 1]) {
      out.push({ sign: "-", text: before[i] });
      i++;
    } else {
      out.push({ sign: "+", text: after[j] });
      j++;
    }
  }
  while (i < n) out.push({ sign: "-", text: before[i++] });
  while (j < m) out.push({ sign: "+", text: after[j++] });
  return out;
}

/**
 * The change an `edit_file` or `write_file` call makes, as the lines it
 * removes and adds — or null for any other tool.  Known from the call's own
 * arguments, so it shows while the call is still running.
 */
export function changeView(tool: string, args?: Record<string, unknown>): ChangeView | null {
  if (!args) return null;
  const keep = (all: DiffLine[]) =>
    all.length <= MAX_DIFF_LINES ? { lines: all, hidden: 0 } : { lines: all.slice(0, MAX_DIFF_LINES), hidden: all.length - MAX_DIFF_LINES };
  if (tool === "edit_file" && (args.search !== undefined || args.replace !== undefined)) {
    const all = lineDiff(linesOf(args.search), linesOf(args.replace));
    return all.length ? { ...keep(all), whole: false } : null;
  }
  if (tool === "write_file" && typeof args.content === "string") {
    const all = linesOf(args.content).filter((line) => line.trim() !== "");
    if (!all.length) return null;
    const shown = all.slice(0, 3).map((text) => ({ sign: "+" as const, text }));
    return { lines: shown, hidden: all.length - shown.length, whole: true };
  }
  return null;
}

/** One line for the arguments: the one that says what the call is about
 * (`path`, `command`, …), else the first two as `key=value`. */
export function argsSummary(args?: Record<string, unknown>): string {
  if (!args) return "";
  for (const key of TELLING_ARGS) {
    const value = args[key];
    if (value !== undefined && value !== null && value !== "") return oneLine(value, MAX_ARG_VALUE);
  }
  return Object.entries(args)
    .filter(([, value]) => typeof value !== "object")
    .slice(0, 2)
    .map(([key, value]) => `${key}=${oneLine(value, MAX_ARG_VALUE)}`)
    .join(", ");
}

/** The lines of a result that are shown, and how many are not. */
export function resultLines(result?: string): { lines: string[]; hidden: number } {
  if (!result) return { lines: [], hidden: 0 };
  const all = result.split("\n");
  let lines = all.slice(0, MAX_RESULT_LINES);
  let hidden = all.length - lines.length;
  if (lines.join("\n").length > MAX_RESULT_CHARS) {
    let kept: string[] = [];
    for (const line of lines) {
      if (kept.join("\n").length + line.length + 1 > MAX_RESULT_CHARS) break;
      kept.push(line);
    }
    if (!kept.length) kept = [lines[0].slice(0, MAX_RESULT_CHARS - 1) + "…"];
    hidden += lines.length - kept.length;
    lines = kept;
  }
  return { lines, hidden };
}

/**
 * A tool call the way a transcript shows it: a `⏺` line with the tool's name
 * and the argument that says what it is about; for a change to a file the
 * lines it takes out (`-`, red) and puts in (`+`, green); then the result
 * under a `⎿`, in grey, a few lines at most.
 */
export function ToolCallCard({ tool, status, args, result }: ToolCallCardProps) {
  const palette = theme.colors;
  const mark = status === "running" ? "◐" : status === "done" ? "⏺" : "✗";
  const markColor =
    status === "running" ? palette.warning : status === "done" ? palette.accent : palette.error;
  const summary = argsSummary(args);
  const { lines, hidden } = resultLines(result);
  const change = changeView(tool, args);

  return (
    <Box flexDirection="column">
      <Box>
        <Text color={markColor}>{mark} </Text>
        <Text bold>{tool}</Text>
        {summary && <Text color={palette.dim}> {summary}</Text>}
      </Box>
      {change?.lines.map((line, i) => (
        <Box key={`d${i}`}>
          <Text color={line.sign === "-" ? palette.error : palette.success}>  {line.sign} </Text>
          <Text color={line.sign === "-" ? palette.error : palette.success}>{line.text}</Text>
        </Box>
      ))}
      {change && change.hidden > 0 && (
        <Text color={palette.dim}>
          {"     "}… {change.hidden} more line{change.hidden === 1 ? "" : "s"}
          {change.whole ? " (new content)" : ""}
        </Text>
      )}
      {lines.map((line, i) => (
        <Box key={i}>
          <Text color={palette.dim}>{i === 0 ? "  ⎿  " : "     "}</Text>
          <Text color={palette.dim}>{line}</Text>
        </Box>
      ))}
      {hidden > 0 && <Text color={palette.dim}>     … +{hidden} line{hidden === 1 ? "" : "s"}</Text>}
    </Box>
  );
}
