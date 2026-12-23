/**
 * Render the TUI's main layout to a string with representative state, so the
 * interface can be reviewed — and asserted — without a terminal.
 *
 *   node node_modules/tsx/dist/cli.mjs scripts/snapshot-tui.ts [width] [height] [scenario]
 *
 * scenario: finished (default) | running | approval | empty | plan | long
 *
 * The run panel is fed with what the real backend sent for one run
 * (tests/fixtures/w4-run-success.jsonl), through the same store handlers the
 * replay script uses; the conversation is a short scripted exchange. ANSI
 * colours are kept: pipe through `sed -E 's/\x1b\[[0-9;?]*[A-Za-z]//g'` for
 * plain text. Nothing here touches a terminal or a backend.
 */
import { readFileSync } from "node:fs";
import { renderToString } from "ink";
import React from "react";
import { MainLayout } from "../src/official-ink/layout/MainLayout.js";
import { useRunStore } from "../src/stores/runStore.js";
import { useConfigStore } from "../src/stores/configStore.js";
import { useChatStore } from "../src/stores/chatStore.js";
import { useApprovalStore } from "../src/stores/approvalStore.js";

type Note = { method: string; params: unknown };
const HANDLERS = {
  "run/started": "onRunStarted",
  "run/progress": "onRunProgress",
  "verification/result": "onVerificationResult",
  "run/finished": "onRunFinished",
} as const;

export type Scenario = "finished" | "running" | "approval" | "empty" | "plan" | "long";

/** Put the stores into the state of one scenario. */
export function stage(scenario: Scenario): void {
  useRunStore.getState().clear();
  useChatStore.getState().clearChat();
  useApprovalStore.getState().clear();
  if (scenario === "long") {
    // a conversation taller than the screen: only its end may be visible
    stage("finished");
    const chat = useChatStore.getState();
    for (let i = 1; i <= 30; i++) {
      chat.startAssistantMessage();
      chat.finalizeStream(`第 ${i} 轮：我再看一处代码。\n这一轮没有改动文件。`);
    }
    return;
  }

  if (scenario === "approval") {
    // the run of `running`, stopped where it needs the user to allow a command
    stage("running");
    useApprovalStore.getState().addRequest({ id: "approval-1", question: "Run shell command: mvn -B test" });
    return;
  }

  const notes = scenario === "empty" ? [] : readFileSync(new URL("../tests/fixtures/w4-run-success.jsonl", import.meta.url), "utf8")
    .split("\n").filter((l) => l.trim()).map((l) => JSON.parse(l) as Note);
  const store = useRunStore.getState();
  for (const note of notes) {
    const handler = HANDLERS[note.method as keyof typeof HANDLERS];
    if (!handler) continue;
    // running: the run is stopped where the edit is done and the checks have not begun
    const step = (note.params as { step?: string } | undefined)?.step;
    if (scenario === "running" && (note.method === "run/finished" || step === "verifying")) break;
    (store[handler] as (p: never) => boolean)(note.params as never);
  }

  useConfigStore.setState({
    model: "deepseek/deepseek-flash",
    mode: scenario === "plan" ? "plan" : "act",
    phase: "idle",
    yolo: false,
    workspaceRoot: "D:\\project\\AiCoder",
    commands: ["/act", "/plan", "/help"],
  });
  if (scenario === "empty") return;

  const chat = useChatStore.getState();
  chat.addUserMessage("按状态分页查询订单，保留旧接口兼容性（需求见 README.md）。");
  chat.startAssistantMessage();
  chat.finalizeStream("我先看一下订单服务的现有代码，然后加上按状态分页的接口。");
  chat.addToolCall("read_file", { path: "src/main/java/com/example/orders/OrderService.java" }, "call-1");
  chat.updateToolResult(
    "read_file",
    "  1 | package com.example.orders;\n  2 | public class OrderService {\n  3 |     public List<Order> listAll() { return orders; }\n  4 | }",
    true,
    "call-1",
  );
  chat.addToolCall("edit_file", {
    path: "src/main/java/com/example/orders/OrderService.java",
    search: "        int from = page * size;\n        return matched.subList(from, to);",
    replace: "        int from = page * size;\n        int end = Math.min(to, matched.size());\n        return matched.subList(from, end);",
  }, "call-2");
  chat.updateToolResult("edit_file", "Updated src/main/java/com/example/orders/OrderService.java (2502 bytes)", true, "call-2");
  chat.addToolCall("write_file", {
    path: "src/main/java/com/example/orders/OrderPage.java",
    content: "package com.example.orders;\n\nimport java.util.List;\n\npublic record OrderPage(List<Order> items, int page, int size, long total) {\n}\n",
  }, "call-3");
  chat.updateToolResult("write_file", "Created src/main/java/com/example/orders/OrderPage.java (388 bytes)", true, "call-3");
  chat.startAssistantMessage();
  chat.finalizeStream("已加上 `GET /api/orders?status=&page=&size=`，旧接口保持不变。");

  if (scenario === "running") {
    // the model is working on its next step: nothing said yet, a call under way
    chat.startAssistantMessage();
    chat.addToolCall("run_shell", { command: "mvn -B test" }, "call-4");
  }

}

export function snapshot(scenario: Scenario = "finished", columns = 100, rows = 30): string {
  stage(scenario);
  return render(columns, rows);
}

/** The layout as it stands in the stores right now — no staging; *rows* is
 * the terminal's height, which a static render has no way of knowing. */
export function render(columns = 100, rows = 30): string {
  return renderToString(<MainLayout rows={rows} />, { columns, patchConsole: false } as never);
}

if (process.argv[1] && import.meta.url.endsWith(process.argv[1].replace(/\\/g, "/").split("/").pop() ?? "")) {
  const [widthArg, heightArg, scenario = "finished"] = process.argv.slice(2);
  process.stdout.write(snapshot(scenario as Scenario, Number(widthArg ?? 100), Number(heightArg ?? 30)) + "\n");
}
