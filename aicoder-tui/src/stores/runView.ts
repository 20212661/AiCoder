import type { BudgetPayload, CheckView, UsagePayload } from "../rpc/protocol.js";
import { tokenQuality, type RunStatus, type RunView } from "./runStore.js";

/**
 * Text of the run panel (W4 / H12) — pure functions, so the same lines can
 * be rendered by Ink, printed by a script, and asserted by a test.
 *
 * A token figure says where it comes from: `1.2k` measured, `~1.2k`
 * estimated, `≥1.2k` partly unknown.  A missing figure is "unknown" — it is
 * never shown as a real 0.
 */

const MAX_DETAIL = 110;
const MAX_FILES = 5;

export function formatTokens(n: number | null | undefined): string {
  if (n === null || n === undefined || !Number.isFinite(n)) return "?";
  if (n >= 1_000_000) return `${(n / 1_000_000).toFixed(1)}M`;
  if (n >= 1000) return `${(n / 1000).toFixed(1)}k`;
  return String(n);
}

function count(n: number, singular: string): string {
  return `${n} ${singular}${n === 1 ? "" : "s"}`;
}

export function formatUsage(usage: UsagePayload | null | undefined): string {
  const quality = tokenQuality(usage);
  const u = usage ?? {};
  const calls = u.model_calls ?? 0;
  const attempts = u.model_attempts ?? 0;
  const tools = u.tool_calls ?? 0;
  const unknown = u.unknown_calls ?? 0;
  const unknownNote = unknown ? ` (${count(unknown, "request")} without usage data)` : "";

  let requests = count(calls, "model call");
  if (attempts > calls) requests += ` (${attempts} requests, ${attempts - calls} retried)`;

  let tokens: string;
  const nothingKnown = u.input_tokens == null && u.output_tokens == null;
  if (quality === "unknown" && nothingKnown) {
    tokens = "tokens unknown" + (unknownNote || (calls ? " (not reported)" : ""));
  } else {
    const sign = quality === "unknown" ? "≥" : quality === "estimated" ? "~" : "";
    tokens = `${sign}${formatTokens(u.input_tokens)} in / ${sign}${formatTokens(u.output_tokens)} out`;
    if (quality === "unknown") tokens += unknownNote;
    else if (quality === "estimated") tokens += " (estimated)";
  }
  const cost = typeof u.cost_usd === "number" ? `, $${u.cost_usd.toFixed(4)}` : "";
  return `usage: ${requests}, ${count(tools, "tool call")}, ${tokens}${cost}`;
}

export function formatSeconds(seconds: number | null | undefined): string {
  if (seconds === null || seconds === undefined || !Number.isFinite(seconds)) return "—";
  const total = Math.floor(seconds);
  const h = Math.floor(total / 3600);
  const m = Math.floor((total % 3600) / 60);
  const s = total % 60;
  const mm = String(m).padStart(2, "0");
  const ss = String(s).padStart(2, "0");
  return h ? `${h}:${mm}:${ss}` : `${m}:${ss}`;
}

/** What stopped the run, in words. */
export const STOP_LABELS: Record<string, string> = {
  model_calls: "model-call budget",
  tool_calls: "tool-call budget",
  time: "time budget",
  stalled: "no progress",
};

export function formatBudget(budget: BudgetPayload | null | undefined): string {
  if (!budget) return "";
  const limits = budget.limits ?? budget;
  const used = budget.used ?? {};
  const parts = [
    `model ${used.model_calls ?? 0}/${limits.max_model_calls ?? "—"}`,
    `tools ${used.tool_calls ?? 0}/${limits.max_tool_calls ?? "—"}`,
    `time ${formatSeconds(used.seconds ?? 0)}/${formatSeconds(limits.max_seconds)}`,
  ];
  const stall = budget.stall;
  if (stall && (stall.repeats ?? 0) >= 2 && (stall.limit ?? 0) > 0) {
    parts.push(`same action ×${stall.repeats}/${stall.limit}`);
  }
  if (budget.stopped) parts.push(`stopped by ${STOP_LABELS[budget.stopped] ?? budget.stopped}`);
  return `budget: ${parts.join(" · ")}`;
}

export function statusLabel(status: RunStatus, finishReason: string): string {
  return finishReason ? `${status} (${finishReason})` : status;
}

/** "✓ syntax_check · ✗ test_subset (2 failed) · - type_check (not_authorized)" */
export function checksSummary(checks: CheckView[]): string {
  if (!checks.length) return "";
  return checks
    .map((c) => {
      const mark = c.status === "passed" ? "✓" : c.status === "failed" || c.status === "error" ? "✗" : "-";
      const failures = c.failures?.length ? ` (${c.failures.length} failed)` : "";
      const why = c.status !== "passed" && c.reason ? ` (${c.reason})` : "";
      return `${mark} ${c.task_id}${failures}${why}`;
    })
    .join(" · ");
}

function clip(text: string, max = MAX_DETAIL): string {
  const oneLine = text.replace(/\s+/g, " ").trim();
  return oneLine.length > max ? `${oneLine.slice(0, max - 1)}…` : oneLine;
}

function filesLine(view: RunView): string {
  if (!view.changedFiles.length) return "  no files changed";
  const shown = view.changedFiles.slice(0, MAX_FILES).join(", ");
  const more = view.changedFiles.length > MAX_FILES ? ` +${view.changedFiles.length - MAX_FILES} more` : "";
  return `  ${count(view.changedFiles.length, "file")} changed: ${shown}${more}`;
}

/** The lines of the run panel: one heading, then what the user needs to
 * know — progress while the run is going, the outcome and why once it ended. */
export function runPanelLines(view: RunView): string[] {
  const lines: string[] = [];
  const shortId = view.runId.length > 14 ? `${view.runId.slice(0, 14)}…` : view.runId;
  if (view.status === "running") {
    lines.push(`▸ run ${shortId} · ${view.step}${view.detail ? ` — ${clip(view.detail)}` : ""}`);
    const budget = formatBudget(view.budget);
    if (budget) lines.push(`  ${budget}`);
    lines.push(`  ${view.changedFiles.length ? filesLine(view).trim() : "no files changed yet"}`);
    const checks = checksSummary(view.checks);
    if (checks) lines.push(`  checks: ${checks}`);
    if (view.modelCalls > 0 || view.usage.input_tokens !== null) lines.push(`  ${formatUsage(view.usage)}`);
    return lines;
  }
  lines.push(`■ ${statusLabel(view.status, view.finishReason)}${view.reason ? ` — ${clip(view.reason, 220)}` : ""}`);
  lines.push(filesLine(view));
  const checks = checksSummary(view.checks);
  if (checks) lines.push(`  checks: ${checks}`);
  if (view.unmet.length) lines.push(`  unmet: ${view.unmet.slice(0, 3).join("; ")}${view.unmet.length > 3 ? ` (+${view.unmet.length - 3} more)` : ""}`);
  const budget = formatBudget(view.budget);
  if (budget) lines.push(`  ${budget}`);
  lines.push(`  ${formatUsage(view.usage)}`);
  return lines;
}

/** Colour of the panel border and heading, by outcome. */
export function statusColor(status: RunStatus): string {
  switch (status) {
    case "running":
      return "cyan";
    case "succeeded":
      return "green";
    case "failed":
    case "blocked":
      return "red";
    case "budget_exhausted":
    case "unverified":
      return "yellow";
    default:
      return "gray";
  }
}

/** One line of the compact run view, and what it is to the reader. */
export interface CompactLine {
  kind: "heading" | "summary" | "figures" | "unmet";
  text: string;
}

const MAX_COMPACT_FILES = 3;

/**
 * The run in three lines for the TUI (`RunPanel`): the outcome and why, what
 * it changed and what the checks said, and what it used. `runPanelLines`
 * has the same facts one per line, for the CLI, the replay script and the
 * tests; here the facts are joined with `·`, and a part that is empty is
 * left out rather than printed empty.
 */
export function compactRunLines(view: RunView): CompactLine[] {
  const lines: CompactLine[] = [];
  if (view.status === "running") {
    // where the run is — its id says nothing to whoever is waiting
    lines.push({
      kind: "heading",
      text: `▸ ${view.step}${view.detail ? ` — ${clip(view.detail)}` : ""}`,
    });
  } else {
    lines.push({
      kind: "heading",
      text: `■ ${statusLabel(view.status, view.finishReason)}${view.reason ? ` — ${clip(view.reason, 160)}` : ""}`,
    });
  }

  const parts: string[] = [];
  if (view.changedFiles.length) {
    const shown = view.changedFiles.slice(0, MAX_COMPACT_FILES).join(", ");
    const more = view.changedFiles.length > MAX_COMPACT_FILES ? ` +${view.changedFiles.length - MAX_COMPACT_FILES} more` : "";
    parts.push(`${count(view.changedFiles.length, "file")} changed: ${shown}${more}`);
  }
  const checks = checksSummary(view.checks);
  if (checks) parts.push(checks);
  if (parts.length) lines.push({ kind: "summary", text: parts.join(" · ") });

  for (const item of view.unmet.slice(0, 3)) lines.push({ kind: "unmet", text: item });
  if (view.unmet.length > 3) lines.push({ kind: "unmet", text: `+${view.unmet.length - 3} more` });

  const figures: string[] = [];
  const budget = formatBudget(view.budget).replace(/^budget: /, "").replace(/\btime /, "");
  if (budget) figures.push(budget);
  figures.push(shortUsage(view.usage));
  lines.push({ kind: "figures", text: figures.join(" · ") });
  return lines;
}

/** `formatUsage` in fewer words, for a line that has to share its row: "2 calls, 1 tool, ~165 in / ~29 out (est.)". */
function shortUsage(usage: UsagePayload | null | undefined): string {
  return formatUsage(usage)
    .replace(/^usage: /, "")
    .replace(/ model calls\b/g, " calls")
    .replace(/ model call\b/g, " call")
    .replace(/ tool calls\b/g, " tools")
    .replace(/ tool call\b/g, " tool")
    .replace(/\(estimated\)/, "(est.)")
    .replace(/ requests\b/g, " req.")
    .replace(/ request\b/g, " req.");
}
