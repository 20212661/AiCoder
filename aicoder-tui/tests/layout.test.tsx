import { describe, it, expect } from "vitest";
import { readFileSync } from "node:fs";
import { dirname, resolve } from "node:path";
import { fileURLToPath } from "node:url";
import { render, snapshot } from "../scripts/snapshot-tui.js";
import { applyNotification, isChatter } from "../src/hooks/notifications.js";
import { argsSummary, changeView, lineDiff, resultLines } from "../src/official-ink/components/ToolCallCard.js";
import { compactRunLines } from "../src/stores/runView.js";
import { useRunStore, type RunView } from "../src/stores/runStore.js";
import { useChatStore } from "../src/stores/chatStore.js";

/**
 * The layout, rendered to a string in the states a session goes through
 * (scripts/snapshot-tui.tsx stages the stores with a real backend
 * recording). What is asserted is what the user reads — and the rule of
 * the look: the input box is the only frame once a conversation has begun
 * (the welcome box is the other one, and only until the first message).
 */

const ANSI = /\x1b\[[0-9;?]*[A-Za-z]/g;
const plain = (scenario: Parameters<typeof snapshot>[0], rows = 40) =>
  snapshot(scenario, 100, rows).replace(ANSI, "");

function notes(name: string): { method: string; params: unknown }[] {
  const path = resolve(dirname(fileURLToPath(import.meta.url)), "fixtures", name);
  return readFileSync(path, "utf8").split("\n").filter((l) => l.trim()).map((l) => JSON.parse(l));
}

describe("the main layout", () => {
  it("reads like a transcript: `>` for the user, ⏺ for tool calls, the change under an edit", () => {
    const out = plain("finished");
    expect(out).toContain("> 按状态分页查询订单");
    expect(out).not.toContain("You\n");
    expect(out).not.toContain("Assistant\n");
    expect(out).toContain("⏺ read_file src/main/java/com/example/orders/OrderService.java");
    expect(out).toContain("⎿");
    expect(out).toContain("1 | package com.example.orders;");
    // what the edit took out and put in, in the colours of a diff
    expect(out).toContain("-         return matched.subList(from, to);");
    expect(out).toContain("+         int end = Math.min(to, matched.size());");
    expect(out).toContain("+         return matched.subList(from, end);");
    // the new file: its first lines and how many more
    expect(out).toContain("+ package com.example.orders;");
    expect(out).toContain("… 1 more line (new content)");
    expect(out).toContain("⎿  Created src/main/java/com/example/orders/OrderPage.java (388 bytes)");
  });

  it("sums a run up in three lines", () => {
    const out = plain("finished");
    expect(out).toContain("■ succeeded (checks_passed) — 所有必需检查在最终版本上通过。");
    expect(out).toContain("1 file changed: calc.py · ✓ syntax_check");
    expect(out).toContain("model 2/12 · tools 1/60 · 0:00/15:00 · 2 calls, 1 tool, ~165 in / ~29 out (est.)");
    expect(out).not.toContain("checks: ");   // one fact a line was the panel before
  });

  it("has the input box as its only frame once the conversation has begun", () => {
    for (const scenario of ["finished", "running", "approval", "plan"] as const) {
      const out = plain(scenario);
      expect(out.split("╭").length - 1, scenario).toBe(1);
      expect(out.split("╰").length - 1, scenario).toBe(1);
      expect(out, scenario).not.toMatch(/[┌└]/);
      expect(out, scenario).toContain("❯");
      expect(out, scenario).toContain("/help for commands · shift+tab mode");
      expect(out, scenario).toContain("deepseek/deepseek-flash · project/AiCoder");
      expect(out.indexOf("╰"), scenario).toBeLessThan(out.indexOf("/help for commands"));
      if (scenario !== "plan") expect(out, scenario).toContain("ACT · deepseek/deepseek-flash");
    }
  });

  it("marks the read-only modes by colour, with a glyph every font has", () => {
    const out = plain("plan");
    expect(out).toContain("PLAN · deepseek/deepseek-flash · project/AiCoder");
    expect(out).not.toMatch(/[⏸⌕]/);
  });

  it("keeps the welcome box until something was said — a mode switch is not that", () => {
    // what Shift+Tab does: the slash command goes to the backend, which answers
    // with an empty stream
    useChatStore.getState().clearChat();
    applyNotification("stream/token", { text: "" } as never);
    applyNotification("stream/finalize", { text: "" } as never);
    const out = render(100, 14).replace(ANSI, "");
    expect(out).toContain("✻ Welcome to AiCoder");
  });

  it("asks a question above the box, with the keys that answer it", () => {
    const screen = plain("approval").split("\n");
    const at = screen.findIndex((l) => l.includes("⚠ Run shell command: mvn -B test"));
    // a line of air between the run's lines and the question
    expect(screen[at - 1]).toBe("");
    expect(screen.slice(at).join("\n")).toContain("❯ 1. Yes (y)");
    expect(screen.slice(at).join("\n")).toContain("2. No (n)");
    expect(screen.slice(at).join("\n")).toContain("Esc rejects");
    expect(screen.join("\n")).toContain("waiting for your answer…");
  });

  it("shows a run in progress with a spinner line, without a box of its own", () => {
    const out = plain("running");
    expect(out).toContain("Thinking… (0s · esc to interrupt)");
    expect(out).toContain("◐ run_shell mvn -B test");
    // where the run is, without its id; the edit is done, the checks have not begun
    expect(out).toContain("▸ tool — edit_file ✓ Tool 'edit_file' succeeded.");
    expect(out).toContain("1 file changed: calc.py");
    expect(out).toContain("model 1/12 · tools 1/60 · 0:00/15:00 · 1 call, 1 tool, ~77 in / ~28 out (est.)");
    expect(out).not.toContain("syntax_check");
    expect(out).toContain("streaming… (Esc to cancel)");
    expect(out).not.toContain("■ succeeded");
  });

  it("starts with a welcome box and nothing else", () => {
    const out = plain("empty", 14);
    expect(out).toContain("✻ Welcome to AiCoder");
    expect(out).toContain("/help for commands · /plan, /act, /sniff switch the mode · shift+tab cycles it");
    expect(out).toContain("D:\\project\\AiCoder");
    expect(out.split("╭").length - 1).toBe(2);   // the welcome box and the input box
    expect(out).not.toContain("■ succeeded");
    expect(out).not.toContain("⚠");
  });

  it("keeps the input box at the bottom of the screen, and never cuts a line", () => {
    const screen = plain("long", 24).replace(/\n+$/, "").split("\n");
    // taller than the screen: the layout grows, and the terminal scrolls — nothing is cut
    expect(screen.length).toBeGreaterThan(24);
    const text = screen.join("\n");
    expect(text).toContain("按状态分页查询订单");
    expect(text).toContain("第 30 轮：我再看一处代码。");
    expect(text).toContain("⎿  Updated src/main/java/com/example/orders/OrderService.java (2502 bytes)");
    // the bottom is the run's three lines, the input box and the hint line, in that order
    expect(screen.slice(-4, -1).join("\n")).toMatch(/^╭─+╮\n│ ❯ ▎ +│\n╰─+╯$/);
    expect(screen.at(-1)).toMatch(/^ +\/help for commands · shift\+tab mode +ACT · deepseek\/deepseek-flash · project\/AiCoder$/);
    expect(screen.slice(-7, -4).join("\n")).toMatch(/■ succeeded \(checks_passed\)[\s\S]*1 file changed: calc\.py[\s\S]*model 2\/12 · tools 1\/60/);
  });

  it("on an empty screen the welcome box is at the top and the input box at the bottom", () => {
    const screen = plain("empty", 24).replace(/\n+$/, "").split("\n");
    expect(screen).toHaveLength(24);
    // one row of air above the box, then the box itself
    expect(screen[0]).toBe("");
    expect(screen[1]).toMatch(/^╭─+╮$/);
    expect(screen[2]).toContain("✻ Welcome to AiCoder");
    expect(screen.slice(-4, -1).join("\n")).toMatch(/^╭─+╮\n│ ❯ ▎ +│\n╰─+╯$/);
    expect(screen[23]).toMatch(/project\/AiCoder$/);
  });

  it("prints nothing under a plain answer", () => {
    useRunStore.getState().clear();
    applyNotification("run/finished", {
      run_id: "run-answered", seq: 3,
      result: {
        run_id: "run-answered", status: "succeeded", finish_reason: "answered",
        reason: "模型说明这次请求不需要改动代码；没有文件被改。", changed_files: {}, checks: [], usage: {},
        unmet: [], rejected: [], repair_rounds: 0, budget: null, commit: "", commit_skipped: "",
        final_response: "你好！", unresolved_changes: 0, preexisting_failures: [], duration_ms: 1200,
        phase: "done", error: "",
      },
    });
    const out = render(100, 14).replace(ANSI, "");
    expect(useRunStore.getState().current?.finishReason).toBe("answered");
    expect(out).not.toContain("answered");
    expect(out).not.toContain("没有文件被改");
  });
});

describe("what a tool call shows of itself", () => {
  it("names the argument that says what the call is about", () => {
    expect(argsSummary({ path: "a.py", content: "x = 1\n" })).toBe("a.py");
    expect(argsSummary({ command: "mvn  -B\ntest" })).toBe("mvn -B test");
    expect(argsSummary({ file_path: "b.ts", old: "a", new: "b" })).toBe("b.ts");
    expect(argsSummary({ pattern: "def g", path: "." })).toBe("def g");
    expect(argsSummary({ limit: 5, name: "x" })).toBe("limit=5, name=x");
    expect(argsSummary({ nested: { a: 1 }, k: "v" })).toBe("k=v");
    expect(argsSummary(undefined)).toBe("");
  });

  it("shows a few lines of the result and says how many are hidden", () => {
    expect(resultLines("")).toEqual({ lines: [], hidden: 0 });
    expect(resultLines("one\ntwo")).toEqual({ lines: ["one", "two"], hidden: 0 });
    const ten = resultLines(Array.from({ length: 10 }, (_, i) => `line ${i + 1}`).join("\n"));
    expect(ten.lines).toHaveLength(6);
    expect(ten.hidden).toBe(4);
    const wide = resultLines(Array.from({ length: 3 }, () => "x".repeat(200)).join("\n"));
    expect(wide.lines).toHaveLength(1);
    expect(wide.lines[0].length).toBeLessThanOrEqual(300);
    expect(wide.hidden).toBe(2);
  });

  it("diffs an edit by its lines: what both sides have is context", () => {
    const diff = lineDiff(
      ["a", "b", "c", "d"],
      ["a", "B", "c", "d", "e"],
    );
    expect(diff).toEqual([{ sign: "-", text: "b" }, { sign: "+", text: "B" }, { sign: "+", text: "e" }]);
    expect(lineDiff([], [])).toEqual([]);
    expect(lineDiff(["x"], ["x"])).toEqual([]);
  });

  it("shows an edit's change, a new file's first lines, and nothing for other tools", () => {
    const edit = changeView("edit_file", { path: "p", search: "keep\nold", replace: "keep\nnew" });
    expect(edit).toEqual({ lines: [{ sign: "-", text: "old" }, { sign: "+", text: "new" }], hidden: 0, whole: false });
    const written = changeView("write_file", { path: "p", content: "one\n\n two\nthree\nfour\n" });
    expect(written).toEqual({
      lines: [{ sign: "+", text: "one" }, { sign: "+", text: " two" }, { sign: "+", text: "three" }],
      hidden: 1, whole: true,
    });
    const long = changeView("edit_file", { search: "a", replace: "a\nb\nc\nd\ne\nf\ng\nh" });
    expect(long?.lines).toHaveLength(6);
    expect(long?.hidden).toBe(1);
    expect(changeView("edit_file", { search: "same", replace: "same" })).toBeNull();
    expect(changeView("write_file", { path: "p", content: "\n\n" })).toBeNull();
    expect(changeView("read_file", { path: "p", content: "x" })).toBeNull();
    expect(changeView("write_file")).toBeNull();
  });
});

describe("the compact run lines", () => {
  const views: Record<string, RunView> = {};
  for (const name of ["success", "failed", "budget", "unknown-usage"]) {
    useRunStore.getState().clear();
    for (const note of notes(`w4-run-${name}.jsonl`)) {
      if (["run/started", "run/progress", "verification/result", "run/finished"].includes(note.method)) {
        applyNotification(note.method as "run/progress", note.params);
      }
    }
    views[name] = useRunStore.getState().current!;
  }

  it("joins what a run changed, what the checks said and what it used", () => {
    const lines = compactRunLines(views.success);
    expect(lines.map((l) => l.kind)).toEqual(["heading", "summary", "figures"]);
    expect(lines[1].text).toBe("1 file changed: calc.py · ✓ syntax_check");
    expect(lines[2].text).toMatch(/^model 2\/12 · tools 1\/60 · \d+:\d\d\/15:00 · 2 calls, 1 tool, ~\d+ in \/ ~\d+ out \(est\.\)$/);
  });

  it("says what was not met, one item a line", () => {
    const lines = compactRunLines(views.failed);
    expect(lines[0].text).toMatch(/^■ failed \(/);
    expect(lines.some((l) => l.kind === "unmet")).toBe(true);
    expect(lines.at(-1)?.kind).toBe("figures");
  });

  it("keeps an unknown figure unknown", () => {
    const figures = compactRunLines(views["unknown-usage"]).at(-1)?.text ?? "";
    expect(figures).toMatch(/tokens unknown/);
    expect(figures).not.toMatch(/~0 in|0 out/);
  });
});

describe("backend chatter", () => {
  it("is not shown as conversation", () => {
    for (const line of [
      "AiCoder v0.10.0",
      "Model: deepseek/deepseek-flash [whole]  Mode: ACT",
      "[run] blocked — missing: 要求修改代码，但没有任何有效变更",
      "usage: 1 model call, 0 tool calls, ~5361 in / ~0 out (estimated), $0.0000",
      "model: scripted (turns.json)",
      "approve: edit   budget: model_calls=12",
      "workspace: D:\\project",
      "stop file: C:\\tmp\\x.stop",
      "scripted run: no provider module was loaded",
    ]) {
      expect(isChatter(line), line).toBe(true);
    }
    for (const line of [
      "Interrupted task still open: “你好” (run run-1). A plain message starts a new task",
      "Compacting conversation context...",
      "Session resumed — 12 messages restored",
      "Available commands:",
    ]) {
      expect(isChatter(line), line).toBe(false);
    }
  });
});
