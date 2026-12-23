import { describe, it, expect, beforeEach } from "vitest";
import { useRunStore } from "../src/stores/runStore.js";
import { useApprovalStore } from "../src/stores/approvalStore.js";
import { formatBudget, formatUsage, runPanelLines } from "../src/stores/runView.js";

const started = (run = "run-a", seq = 1) => ({
  run_id: run,
  seq,
  goal: "fix calc.py",
  required_checks: ["syntax_check"],
  budget: { max_model_calls: 2, max_tool_calls: 9, max_seconds: 60 },
});

const progress = (run: string, seq: number, extra: Record<string, unknown> = {}) => ({
  run_id: run,
  seq,
  step: "tool",
  detail: "edit_file calc.py ✓",
  model_calls: 1,
  tool_calls: 1,
  changed_files: ["calc.py"],
  checks: [],
  usage: { model_calls: 1, tool_calls: 1, input_tokens: null, output_tokens: null, token_quality: "unknown" },
  budget: { limits: { max_model_calls: 2, max_tool_calls: 9, max_seconds: 60 }, used: { model_calls: 1, tool_calls: 1, seconds: 1.5 } },
  ...extra,
});

const finished = (run: string, seq: number, result: Record<string, unknown> = {}) => ({
  run_id: run,
  seq,
  result: {
    run_id: run,
    status: "succeeded",
    finish_reason: "checks_passed",
    reason: "所有必需检查在最终版本上通过。",
    changed_files: { "calc.py": "abc" },
    checks: [{ task_id: "syntax_check", status: "passed", required: true }],
    unmet: [],
    usage: { model_calls: 2, tool_calls: 1, input_tokens: 120, output_tokens: 30, token_quality: "measured" },
    budget: { limits: { max_model_calls: 2 }, used: { model_calls: 2, tool_calls: 1, seconds: 3 }, stopped: "" },
    ...result,
  },
});

const current = () => useRunStore.getState().current!;

describe("runStore — one run, deduplicated by run_id and seq (W4-4)", () => {
  beforeEach(() => useRunStore.getState().clear());

  it("starts a run, follows its progress and ends it once", () => {
    const store = useRunStore.getState();
    expect(store.onRunStarted(started())).toBe(true);
    expect(current()).toMatchObject({ runId: "run-a", status: "running", step: "thinking", seq: 1 });

    expect(store.onRunProgress(progress("run-a", 4, { step: "model", detail: "model call: in 10 / out 2 tokens" }))).toBe(true);
    expect(current()).toMatchObject({ step: "model", seq: 4, modelCalls: 1, toolCalls: 1 });

    expect(store.onVerificationResult({
      run_id: "run-a", seq: 7, check: { task_id: "syntax_check", status: "passed" },
    })).toBe(true);
    expect(current().checks).toEqual([{ task_id: "syntax_check", status: "passed" }]);

    expect(store.onRunFinished(finished("run-a", 9))).toBe(true);
    expect(current()).toMatchObject({
      status: "succeeded", finishReason: "checks_passed", step: "finished", seq: 9,
      modelCalls: 2, changedFiles: ["calc.py"], unmet: [],
    });
    expect(current().usage).toMatchObject({ token_quality: "measured", input_tokens: 120 });
  });

  it("applies a replayed notification once", () => {
    const store = useRunStore.getState();
    store.onRunStarted(started());
    expect(store.onRunProgress(progress("run-a", 3))).toBe(true);
    const after = current();
    expect(store.onRunProgress(progress("run-a", 3, { detail: "changed by the replay" }))).toBe(false);
    expect(current()).toBe(after);
  });

  it("treats an older seq as a replay too", () => {
    const store = useRunStore.getState();
    store.onRunStarted(started());
    store.onRunProgress(progress("run-a", 5));
    expect(store.onRunProgress(progress("run-a", 4, { model_calls: 99 }))).toBe(false);
    expect(current().modelCalls).toBe(1);
  });

  it("ignores a late event of the run before", () => {
    const store = useRunStore.getState();
    store.onRunStarted(started("run-a"));
    store.onRunProgress(progress("run-a", 3));
    store.onRunStarted(started("run-b"));
    expect(current().runId).toBe("run-b");

    expect(store.onRunProgress(progress("run-a", 4, { modelCalls: 77 }))).toBe(false);
    expect(store.onRunFinished(finished("run-a", 5))).toBe(false);
    expect(current()).toMatchObject({ runId: "run-b", status: "running", modelCalls: 0 });
  });

  it("never lets a result rewind", () => {
    const store = useRunStore.getState();
    store.onRunStarted(started());
    store.onRunFinished(finished("run-a", 9));
    const ended = current();
    expect(store.onRunFinished(finished("run-a", 9, { status: "failed" }))).toBe(false);
    expect(store.onRunFinished(finished("run-a", 10, { status: "failed" }))).toBe(false);
    expect(store.onRunProgress(progress("run-a", 11, { modelCalls: 50 }))).toBe(false);
    expect(store.onVerificationResult({ run_id: "run-a", seq: 12, check: { task_id: "x", status: "failed" } })).toBe(false);
    expect(current()).toBe(ended);
  });

  it("keeps a run open until run/finished — idle is not an ending", () => {
    const store = useRunStore.getState();
    store.onRunStarted(started());
    store.onRunProgress(progress("run-a", 3));
    // `status/update {phase: "idle"}` has no handler in the run store on purpose
    expect(current().status).toBe("running");
  });

  it("marks a run as interrupted when the backend goes away first", () => {
    const store = useRunStore.getState();
    store.onRunStarted(started());
    store.onRunProgress(progress("run-a", 3));
    expect(store.onBackendLost()).toBe(true);
    expect(current()).toMatchObject({ status: "interrupted", step: "finished", modelCalls: 1 });
    expect(runPanelLines(current())[0]).toContain("interrupted");
    // and it still does not look like it ended normally afterwards
    expect(store.onRunFinished(finished("run-a", 4))).toBe(false);
  });

  it("a newer run that starts before the previous one ended interrupts it — never a success", () => {
    const store = useRunStore.getState();
    store.onRunStarted(started("run-a"));
    store.onRunProgress(progress("run-a", 3));
    store.onRunStarted(started("run-b"));
    expect(current().runId).toBe("run-b");
    expect(useRunStore.getState().history).toHaveLength(1);
    expect(useRunStore.getState().history[0]).toMatchObject({ runId: "run-a", status: "interrupted" });
  });

  it("shows the end of a run whose start was missed", () => {
    expect(useRunStore.getState().onRunFinished(finished("run-x", 9))).toBe(true);
    expect(current()).toMatchObject({ runId: "run-x", status: "succeeded" });
  });

  it("shows a rejected key operation as blocked", () => {
    const store = useRunStore.getState();
    store.onRunStarted(started());
    store.onRunFinished(finished("run-a", 9, {
      status: "blocked", finish_reason: "key_operation_rejected", changed_files: {},
      unmet: ["要求修改代码，但没有任何有效变更"],
    }));
    expect(current()).toMatchObject({ status: "blocked", finishReason: "key_operation_rejected" });
  });
});

describe("usage — unknown is unknown, never a real 0 (W4-5)", () => {
  it("says so when nothing was reported", () => {
    expect(formatUsage(undefined)).toBe("usage: 0 model calls, 0 tool calls, tokens unknown");
    expect(formatUsage({})).toBe("usage: 0 model calls, 0 tool calls, tokens unknown");
    expect(formatUsage({ model_calls: 1, input_tokens: null, output_tokens: null, token_quality: "unknown" }))
      .toBe("usage: 1 model call, 0 tool calls, tokens unknown (not reported)");
  });

  it("names the requests a partly unknown figure leaves out", () => {
    expect(formatUsage({
      model_calls: 1, model_attempts: 2, unknown_calls: 1, input_tokens: 77, output_tokens: 1, token_quality: "unknown",
    })).toBe("usage: 1 model call (2 requests, 1 retried), 0 tool calls, ≥77 in / ≥1 out (1 request without usage data)");
  });

  it("marks estimates and leaves measured figures bare", () => {
    expect(formatUsage({ model_calls: 2, input_tokens: 1234, output_tokens: 567, token_quality: "estimated" }))
      .toBe("usage: 2 model calls, 0 tool calls, ~1.2k in / ~567 out (estimated)");
    expect(formatUsage({ model_calls: 2, tool_calls: 3, input_tokens: 0, output_tokens: 20, token_quality: "measured" }))
      .toBe("usage: 2 model calls, 3 tool calls, 0 in / 20 out");
  });

  it("reads records written before W4 (no token_quality)", () => {
    expect(formatUsage({ model_calls: 1, input_tokens: 10, output_tokens: 5 }))
      .toBe("usage: 1 model call, 0 tool calls, 10 in / 5 out");
    expect(formatUsage({ model_calls: 1, input_tokens: 10, output_tokens: 5, estimated: true }))
      .toBe("usage: 1 model call, 0 tool calls, ~10 in / ~5 out (estimated)");
  });

  it("a run without a usage record on the wire is unknown", () => {
    const store = useRunStore.getState();
    store.onRunStarted(started("run-no-usage"));
    store.onRunFinished({
      run_id: "run-no-usage", seq: 2,
      result: { run_id: "run-no-usage", status: "succeeded", finish_reason: "answered" },
    });
    expect(current().usage).toMatchObject({ token_quality: "unknown", input_tokens: null });
    expect(runPanelLines(current()).at(-1)).toContain("tokens unknown");
  });
});

describe("budget text", () => {
  it("shows used/limit and what stopped the run", () => {
    expect(formatBudget({
      limits: { max_model_calls: 2, max_tool_calls: 60, max_seconds: 900 },
      used: { model_calls: 2, tool_calls: 5, seconds: 42 },
      stopped: "model_calls",
    })).toBe("budget: model 2/2 · tools 5/60 · time 0:42/15:00 · stopped by model-call budget");
    expect(formatBudget(null)).toBe("");
  });
});

describe("three outcomes, three different panels (W4-5)", () => {
  beforeEach(() => useRunStore.getState().clear());

  const panels = (result: Record<string, unknown>) => {
    useRunStore.getState().clear();
    const store = useRunStore.getState();
    store.onRunStarted(started("run-x"));
    store.onRunFinished(finished("run-x", 9, result));
    return runPanelLines(current());
  };

  it("succeeded, failed and budget_exhausted read differently", () => {
    const ok = panels({});
    const failed = panels({
      status: "failed", finish_reason: "checks_failed", reason: "必需检查在最终版本上未通过。",
      checks: [{ task_id: "syntax_check", status: "failed", failures: [{ test: "a" }, { test: "b" }] }],
      unmet: ["必需检查未通过：syntax_check calc.py"],
    });
    const budget = panels({
      status: "budget_exhausted", finish_reason: "loops_exhausted", reason: "循环预算用完（2/2 轮）时模型尚未结束。",
      changed_files: {}, budget: { limits: { max_model_calls: 2 }, used: { model_calls: 2 }, stopped: "model_calls" },
    });
    expect(ok[0]).toContain("succeeded (checks_passed)");
    expect(failed[0]).toContain("failed (checks_failed)");
    expect(failed.join("\n")).toContain("✗ syntax_check (2 failed)");
    expect(budget[0]).toContain("budget_exhausted (loops_exhausted)");
    expect(budget.join("\n")).toContain("stopped by model-call budget");
    expect(new Set([ok[0], failed[0], budget[0]]).size).toBe(3);
  });

  it("while running it shows the step, the change count, the checks and the budget", () => {
    const store = useRunStore.getState();
    store.onRunStarted(started("run-live"));
    store.onRunProgress(progress("run-live", 6, {
      step: "verifying", detail: "1 check(s) started",
      checks: [{ task_id: "syntax_check", status: "passed" }],
    }));
    const text = runPanelLines(current()).join("\n");
    expect(text).toContain("verifying");
    expect(text).toContain("1 file changed: calc.py");
    expect(text).toContain("✓ syntax_check");
    expect(text).toContain("model 1/2 · tools 1/9");
  });
});

describe("approval still works next to the run panel (W4-5)", () => {
  beforeEach(() => {
    useRunStore.getState().clear();
    useApprovalStore.getState().clear();
  });

  it("a request can be rejected while a run is in progress, and the run says blocked", () => {
    const store = useRunStore.getState();
    store.onRunStarted(started("run-approval"));
    const approval = useApprovalStore.getState();
    approval.addRequest({ id: "ap-1", question: "Allow write to calc.py?" });
    expect(useApprovalStore.getState().pending).toMatchObject({ id: "ap-1" });
    expect(current().status).toBe("running");

    // [n] in the TUI
    expect(useApprovalStore.getState().respond("ap-1", false)).toBe(false);
    expect(useApprovalStore.getState().pending).toBeNull();

    store.onRunFinished(finished("run-approval", 9, {
      status: "blocked", finish_reason: "key_operation_rejected", changed_files: {},
    }));
    expect(current()).toMatchObject({ status: "blocked", changedFiles: [] });
  });
});
