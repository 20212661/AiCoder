import { create } from "zustand";
import type {
  BudgetPayload,
  CheckView,
  RunFinishedParams,
  RunProgressParams,
  RunResultPayload,
  RunStartedParams,
  UsagePayload,
  VerificationResultParams,
} from "../rpc/protocol.js";

/** `interrupted` is the TUI's own: the backend went away before the run
 * reported an end.  It is never sent by the backend. */
export type RunStatus =
  | "running"
  | "succeeded"
  | "failed"
  | "blocked"
  | "unverified"
  | "budget_exhausted"
  | "cancelled"
  | "interrupted";

/** What the TUI knows about one run — the single-task view (W4 / H12). */
export interface RunView {
  runId: string;
  status: RunStatus;
  finishReason: string;
  reason: string;
  /** while running: thinking | model | tool | verifying | …; "" once ended */
  step: string;
  iteration: number;
  detail: string;
  goal: string;
  modelCalls: number;
  toolCalls: number;
  changedFiles: string[];
  checks: CheckView[];
  usage: UsagePayload;
  budget: BudgetPayload | null;
  unmet: string[];
  finalResponse: string;
  /** the seq of the last notification applied — anything with a lower one is a replay */
  seq: number;
  startedAt: number;
}

interface RunState {
  current: RunView | null;
  /** earlier runs of this session, oldest first */
  history: RunView[];
  /** each returns whether the notification was applied (tests and diagnostics) */
  onRunStarted: (params: RunStartedParams) => boolean;
  onRunProgress: (params: RunProgressParams) => boolean;
  onVerificationResult: (params: VerificationResultParams) => boolean;
  onRunFinished: (params: RunFinishedParams) => boolean;
  /** the backend exited (or stopped answering) with a run still open */
  onBackendLost: (reason?: string) => boolean;
  clear: () => void;
}

const TERMINAL = new Set<RunStatus>([
  "succeeded", "failed", "blocked", "unverified", "budget_exhausted", "cancelled", "interrupted",
]);

export function isTerminal(status: RunStatus): boolean {
  return TERMINAL.has(status);
}

function num(value: unknown, fallback = 0): number {
  return typeof value === "number" && Number.isFinite(value) ? value : fallback;
}

/** Where a token figure comes from.  Records written before W4 have no
 * `token_quality`; a missing figure is unknown, never a real 0. */
export function tokenQuality(usage: UsagePayload | null | undefined): "measured" | "estimated" | "unknown" {
  if (!usage) return "unknown";
  const quality = usage.token_quality;
  if (quality === "measured" || quality === "estimated" || quality === "unknown") return quality;
  if (usage.estimated === true) return "estimated";
  if (typeof usage.input_tokens === "number" && typeof usage.output_tokens === "number") return "measured";
  return "unknown";
}

export function normalizeUsage(raw: unknown): UsagePayload {
  const u = (raw && typeof raw === "object" ? raw : {}) as UsagePayload;
  const usage: UsagePayload = {
    model_calls: num(u.model_calls),
    tool_calls: num(u.tool_calls),
    input_tokens: typeof u.input_tokens === "number" ? u.input_tokens : null,
    output_tokens: typeof u.output_tokens === "number" ? u.output_tokens : null,
    cost_usd: typeof u.cost_usd === "number" ? u.cost_usd : null,
    token_quality: tokenQuality(u),
  };
  if (typeof u.model_attempts === "number") usage.model_attempts = u.model_attempts;
  if (typeof u.unknown_calls === "number") usage.unknown_calls = u.unknown_calls;
  return usage;
}

function normalizeChecks(raw: unknown): CheckView[] {
  if (!Array.isArray(raw)) return [];
  return raw
    .filter((c): c is CheckView => !!c && typeof c === "object")
    .map((c) => ({ ...c, task_id: typeof c.task_id === "string" ? c.task_id : "", status: String(c.status ?? "") }));
}

function normalizeBudget(raw: unknown): BudgetPayload | null {
  if (!raw || typeof raw !== "object") return null;
  return raw as BudgetPayload;
}

function startedView(params: RunStartedParams): RunView {
  return {
    runId: params.run_id,
    status: "running",
    finishReason: "",
    reason: "",
    step: "thinking",
    iteration: 0,
    detail: "",
    goal: typeof params.goal === "string" ? params.goal : "",
    modelCalls: 0,
    toolCalls: 0,
    changedFiles: [],
    checks: [],
    usage: normalizeUsage(undefined),
    budget: normalizeBudget(params.budget),
    unmet: [],
    finalResponse: "",
    seq: num(params.seq, -1),
    startedAt: num(params.started_at, Date.now() / 1000),
  };
}

function finishedView(params: RunFinishedParams, base: RunView | null): RunView {
  const r = params.result ?? ({} as RunResultPayload);
  return {
    runId: params.run_id,
    status: (isTerminal(r.status as RunStatus) ? r.status : "failed") as RunStatus,
    finishReason: typeof r.finish_reason === "string" ? r.finish_reason : "",
    reason: typeof r.reason === "string" ? r.reason : "",
    step: "finished",
    iteration: base?.iteration ?? 0,
    detail: "",
    goal: base?.goal ?? "",
    modelCalls: num(r.usage?.model_calls, base?.modelCalls ?? 0),
    toolCalls: num(r.usage?.tool_calls, base?.toolCalls ?? 0),
    changedFiles: r.changed_files && typeof r.changed_files === "object" ? Object.keys(r.changed_files) : base?.changedFiles ?? [],
    checks: Array.isArray(r.checks) && r.checks.length ? normalizeChecks(r.checks) : base?.checks ?? [],
    usage: normalizeUsage(r.usage ?? base?.usage),
    budget: r.budget && typeof r.budget === "object" ? normalizeBudget(r.budget) : base?.budget ?? null,
    unmet: Array.isArray(r.unmet) ? r.unmet.filter((u): u is string => typeof u === "string") : [],
    finalResponse: typeof r.final_response === "string" ? r.final_response : "",
    seq: num(params.seq, base?.seq ?? -1),
    startedAt: base?.startedAt ?? 0,
  };
}

/**
 * The run store (W4 / H12).
 *
 * Deduplication is by `(run_id, seq)`:
 *  - a notification of another run than the current one is a late arrival
 *    (or a replay of the run before) and is dropped;
 *  - a notification whose seq is not above the last applied one is a replay;
 *  - once a run ended, nothing about that run changes any more — the
 *    result never rewinds.
 *
 * `status/update` with phase `idle` is deliberately not wired here: idle
 * only means the backend is not busy.  A run ends through `run/finished`,
 * or — when the backend goes away first — through `onBackendLost`.
 */
export const useRunStore = create<RunState>((set, get) => ({
  current: null,
  history: [],

  /** an event is applied only to the run it belongs to, only once, and
   * only while that run is open */
  onRunStarted(params) {
    if (!params || typeof params.run_id !== "string") return false;
    const { current, history } = get();
    if (current && current.runId === params.run_id) {
      return false; // the same run announced twice: a replay
    }
    const next = startedView(params);
    const kept = current ? [...history, current] : history;
    if (current && current.status === "running") {
      // a new run began before the previous one reported an end
      kept[kept.length - 1] = {
        ...current,
        status: "interrupted",
        step: "finished",
        reason: "A newer run started before this one reported how it ended.",
      };
    }
    set({ current: next, history: kept.slice(-20) });
    return true;
  },

  onRunProgress(params) {
    const current = get().current;
    if (!params || !current || current.runId !== params.run_id) return false;
    if (current.status !== "running") return false; // terminal is sticky
    if (typeof params.seq === "number" && params.seq <= current.seq) return false; // replay
    const usage = normalizeUsage(params.usage);
    set({
      current: {
        ...current,
        seq: num(params.seq, current.seq),
        step: typeof params.step === "string" ? params.step : current.step,
        iteration: num(params.iteration, current.iteration),
        detail: typeof params.detail === "string" ? params.detail : current.detail,
        modelCalls: num(params.model_calls, usage.model_calls ?? current.modelCalls),
        toolCalls: num(params.tool_calls, usage.tool_calls ?? current.toolCalls),
        changedFiles: Array.isArray(params.changed_files)
          ? params.changed_files.filter((p): p is string => typeof p === "string")
          : current.changedFiles,
        checks: Array.isArray(params.checks) && params.checks.length ? normalizeChecks(params.checks) : current.checks,
        usage,
        budget: params.budget && typeof params.budget === "object" ? normalizeBudget(params.budget) : current.budget,
      },
    });
    return true;
  },

  onVerificationResult(params) {
    const current = get().current;
    if (!params || !current || current.runId !== params.run_id) return false;
    if (current.status !== "running") return false;
    if (typeof params.seq === "number" && params.seq <= current.seq) return false;
    const check = normalizeChecks([params.check])[0];
    if (!check) return false;
    const checks = current.checks.filter((c) => c.task_id !== check.task_id);
    set({
      current: {
        ...current,
        seq: num(params.seq, current.seq),
        step: "verifying",
        detail: `${check.task_id} ${check.status}`.trim(),
        checks: [...checks, check],
      },
    });
    return true;
  },

  onRunFinished(params) {
    if (!params || typeof params.run_id !== "string") return false;
    const { current, history } = get();
    if (current && current.runId === params.run_id) {
      if (current.status !== "running") return false; // ended already: no rewind, no recount
      if (typeof params.seq === "number" && params.seq <= current.seq) return false; // replay
      set({ current: finishedView(params, current) });
      return true;
    }
    if (!current) {
      // the start was missed; the end is still worth showing
      set({ current: finishedView(params, null) });
      return true;
    }
    return false; // another run's end, arriving late
  },

  onBackendLost(reason) {
    const current = get().current;
    if (!current || current.status !== "running") return false;
    set({
      current: {
        ...current,
        status: "interrupted",
        step: "finished",
        reason:
          reason ??
          "The backend exited before the run reported how it ended. Its changes are on disk; nothing was committed by it.",
      },
    });
    return true;
  },

  clear() {
    set({ current: null, history: [] });
  },
}));
