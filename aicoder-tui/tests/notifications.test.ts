import { describe, it, expect, beforeEach } from "vitest";
import { readFileSync } from "node:fs";
import { dirname, resolve } from "node:path";
import { fileURLToPath } from "node:url";
import { applyNotification, shownText } from "../src/hooks/notifications.js";
import { useChatStore } from "../src/stores/chatStore.js";
import { useApprovalStore } from "../src/stores/approvalStore.js";
import { useRunStore } from "../src/stores/runStore.js";

/**
 * What the backend's notifications do to the stores — with the sequences
 * the real backend sent through the TUI on 2026-12-22, the first day a real
 * model was used with it. `run/started` and `run/finished` come from a
 * recording of a real run; the rest is what a turn looks like around them.
 */

type Note = { method: string; params: unknown };

function notes(name: string): Note[] {
  const path = resolve(dirname(fileURLToPath(import.meta.url)), "fixtures", name);
  return readFileSync(path, "utf8").split("\n").filter((l) => l.trim()).map((l) => JSON.parse(l) as Note);
}

const FAILED_RUN = notes("w4-run-failed.jsonl");
const started = FAILED_RUN.find((n) => n.method === "run/started")!.params;
const finished = FAILED_RUN.filter((n) => n.method === "run/finished").pop()!.params;

function send(method: "status/update" | "approval/request" | "approval/expired" | "stream/finalize" | "stream/token"
  | "assistant/output" | "tool/call_started" | "run/started" | "run/finished", params: unknown): void {
  applyNotification(method, params as never);
}

beforeEach(() => {
  useChatStore.getState().clearChat();
  useRunStore.getState().clear();
  useApprovalStore.getState().clear();
});

describe("a turn that ends with an expired approval", () => {
  it("does not stay 'streaming…' once the run has ended", () => {
    send("status/update", { phase: "acting" });
    send("run/started", started);
    send("stream/token", { text: "你好！有什么可以帮你的吗？" });
    send("stream/finalize", { text: "你好！有什么可以帮你的吗？", is_intermediate: false });
    // the judge asked for a change; the model narrates and goes looking with tools
    send("stream/token", { text: "我先搜索一下仓库里与问候语相关的代码。" });
    send("stream/finalize", { text: "(used tools)", is_intermediate: true });
    expect(useChatStore.getState().isStreaming).toBe(true);
    send("tool/call_started", { tool: "run_shell", args: { command: "git status --short" } });
    send("approval/request", { id: "a1", question: "Run shell command: git status --short", diff: "" });
    expect(useApprovalStore.getState().pending?.id).toBe("a1");
    // five minutes, no answer
    send("approval/expired", { id: "a1", reason: "expired", question: "Run shell command: git status --short" });
    expect(useApprovalStore.getState().pending).toBeNull();

    send("run/finished", finished);

    expect(useChatStore.getState().isStreaming, "the input box was stuck on 'streaming…'").toBe(false);
    expect(useRunStore.getState().current?.status).toBe("failed");
    // the answer that was given, and the narration before the tool call, are
    // still there — not replaced by the placeholder — and the expiry was said
    const texts = useChatStore.getState().messages.flatMap((m) => m.blocks.flatMap((b) => (b.type === "text" ? [b.content] : [])));
    expect(texts).toContain("你好！有什么可以帮你的吗？");
    expect(texts).toContain("我先搜索一下仓库里与问候语相关的代码。");
    expect(texts).not.toContain("(used tools)");
    expect(useChatStore.getState().messages.some((m) => m.blocks.some((b) => b.type === "error" && b.content.includes("expired")))).toBe(true);
  });

  it("keeps streaming through the run's own tool calls", () => {
    send("run/started", started);
    send("stream/token", { text: "I will look." });
    send("stream/finalize", { text: "(used tools)", is_intermediate: true });
    send("status/update", { phase: "acting" });
    expect(useChatStore.getState().isStreaming).toBe(true);
  });
});

describe("`idle` from the backend", () => {
  it("closes a streaming message that nobody closed", () => {
    useChatStore.getState().startAssistantMessage();
    send("status/update", { phase: "idle" });
    expect(useChatStore.getState().isStreaming).toBe(false);
  });

  it("is not taken for a run's end", () => {
    send("run/started", started);
    send("status/update", { phase: "idle" });
    expect(useRunStore.getState().current?.status).toBe("running");
  });
});

describe("a `run/finished` the store drops", () => {
  it("does not cut off the next run's stream", () => {
    send("run/started", started);
    send("run/finished", finished);
    useChatStore.getState().startAssistantMessage();   // the next run is already talking
    send("run/finished", finished);                   // the same line again: a replay
    expect(useChatStore.getState().isStreaming).toBe(true);
  });
});

describe("a turn that only called tools", () => {
  it("does not show the backend's placeholder as the answer", () => {
    send("run/started", started);
    send("assistant/output", { text: "(used tools)" });
    const last = useChatStore.getState().messages.at(-1)!;
    expect(last.blocks.filter((b) => b.type === "text")).toEqual([]);
    expect(useChatStore.getState().isStreaming).toBe(false);
  });
});

describe("the reply the model writes to the judge's reminder", () => {
  const answer = "Hi! What can I help you with?";
  const toTheJudge = '"hello" is a conversation, no change needed.';
  const afterAWhile = () => new Promise((resolve) => setTimeout(resolve, 80));   // the store flushes tokens every 50 ms

  it("is not shown: it was for the judge, and the answer above it stands", () => {
    send("run/started", started);
    send("stream/finalize", { text: answer, is_intermediate: false });
    send("assistant/output", {
      text: 'The user said "hithere" — casual conversation. No change needed.\nNO_CHANGE_NEEDED',
    });
    const messages = useChatStore.getState().messages;
    expect(messages.at(-2)!.blocks).toEqual([{ type: "text", content: answer }]);
    expect(messages.at(-1)!.blocks).toEqual([]);
  });

  it("is not on screen while it streams either — the marker is only at its end", () => {
    send("run/started", started);
    send("stream/token", { text: answer });
    send("stream/finalize", { text: answer, is_intermediate: false });
    // the judge reminds; the model answers it, token by token, and glues the marker to its last sentence
    send("stream/token", { text: toTheJudge });
    expect(useChatStore.getState().streamingText).toBe("");
    expect(useChatStore.getState().isStreaming).toBe(true);   // the working line stands in
    send("stream/token", { text: "NO_CHANGE_NEEDED" });
    send("stream/finalize", { text: toTheJudge + "NO_CHANGE_NEEDED", is_intermediate: false });
    const messages = useChatStore.getState().messages;
    expect(messages.at(-2)!.blocks).toEqual([{ type: "text", content: answer }]);
    expect(messages.at(-1)!.blocks).toEqual([]);
    expect(useChatStore.getState().isStreaming).toBe(false);
  });

  it("is hidden at the end even where no finalize came before it, so it streamed", () => {
    // the sequence of 2026-12-22: the second word streams into the open reply
    send("run/started", started);
    send("stream/token", { text: answer });
    send("stream/token", { text: `\n\n${toTheJudge}` });
    send("stream/token", { text: "NO_CHANGE_NEEDED" });
    send("stream/finalize", { text: `${answer}\n\n${toTheJudge}NO_CHANGE_NEEDED`, is_intermediate: false });
    expect(useChatStore.getState().messages.at(-1)!.blocks).toEqual([]);
    expect(useChatStore.getState().isStreaming).toBe(false);
  });

  it("is shown when it turns out to be for the user — the model went on working", () => {
    send("run/started", started);
    send("stream/finalize", { text: "Fixed, I think.", is_intermediate: false });
    send("stream/token", { text: "The tests fail; " });
    send("stream/token", { text: "fixing." });
    expect(useChatStore.getState().streamingText).toBe("");
    // the reply ends in a tool call: the backend's text for it is its placeholder
    send("stream/finalize", { text: "(used tools)", is_intermediate: true });
    expect(useChatStore.getState().messages.at(-1)!.blocks).toEqual([{ type: "text", content: "The tests fail; fixing." }]);
    expect(useChatStore.getState().isStreaming).toBe(true);
  });

  it("does not hold back the replies that follow tool calls, or the first reply of the next run", async () => {
    send("run/started", started);
    send("stream/finalize", { text: "Fixed, I think.", is_intermediate: false });
    send("run/started", { ...(started as { run_id: string }), run_id: "run-next" });
    send("stream/token", { text: "Looking " });
    send("stream/finalize", { text: "(used tools)", is_intermediate: true });
    send("stream/token", { text: "again." });
    await afterAWhile();
    // `Looking` was the first reply of the new run, shown as it came; what follows the tool call streams the same way
    expect(useChatStore.getState().messages.at(-1)!.blocks).toEqual([{ type: "text", content: "Looking" }]);
    expect(useChatStore.getState().streamingText).toBe("again.");
  });

  it("is found even where a model glues it to the last sentence", () => {
    expect(shownText("No change needed.NO_CHANGE_NEEDED")).toBe("");
    expect(shownText("NO_CHANGE_NEEDED")).toBe("");
  });
});
