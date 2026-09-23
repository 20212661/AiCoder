import { describe, it, expect, beforeEach, afterEach, vi } from "vitest";
import { useChatStore } from "../src/stores/chatStore.js";

function lastMessageBlocks() {
  const messages = useChatStore.getState().messages;
  return messages.at(-1)?.blocks ?? [];
}

function toolCallBlocks() {
  return lastMessageBlocks().filter((b) => b.type === "tool_call");
}

describe("chatStore", () => {
  beforeEach(() => {
    vi.useFakeTimers();
    useChatStore.getState().clearChat();
  });

  afterEach(() => {
    vi.useRealTimers();
  });

  it("batches stream tokens and flushes on the 50ms interval", () => {
    const store = useChatStore.getState();
    store.startAssistantMessage();
    store.appendStreamToken("Hel");
    store.appendStreamToken("lo");
    expect(useChatStore.getState().streamingText).toBe("");
    vi.advanceTimersByTime(60);
    expect(useChatStore.getState().streamingText).toBe("Hello");
  });

  it("finalizeStream flushes buffered tokens before closing", () => {
    const store = useChatStore.getState();
    store.startAssistantMessage();
    store.appendStreamToken("par");
    store.appendStreamToken("tial");
    store.finalizeStream("final text");
    const state = useChatStore.getState();
    expect(state.isStreaming).toBe(false);
    expect(state.currentAssistantId).toBeNull();
    const blocks = lastMessageBlocks();
    expect(blocks.at(-1)).toMatchObject({ type: "text", content: "final text" });
  });

  it("finalizeStream(intermediate) keeps streaming for multi-round tool calls", () => {
    const store = useChatStore.getState();
    store.startAssistantMessage();
    const id = useChatStore.getState().currentAssistantId;
    store.finalizeStream("first round", true);

    const mid = useChatStore.getState();
    expect(mid.isStreaming).toBe(true);
    expect(mid.currentAssistantId).toBe(id);

    store.appendStreamToken("round two");
    vi.advanceTimersByTime(60);
    store.finalizeStream("done");
    const msg = useChatStore.getState().messages.find((m) => m.id === id);
    const texts = msg?.blocks.filter((b) => b.type === "text");
    expect(texts?.map((b) => (b as { content: string }).content)).toEqual([
      "first round",
      "done",
    ]);
  });

  it("pairs tool results by call_id — concurrent same-name calls stay separate", () => {
    const store = useChatStore.getState();
    store.startAssistantMessage();
    store.addToolCall("read_file", { path: "a.py" }, "call-1");
    store.addToolCall("read_file", { path: "b.py" }, "call-2");

    store.updateToolResult("read_file", "A result", true, "call-1");
    let blocks = toolCallBlocks();
    expect(blocks[0]).toMatchObject({ status: "done", result: "A result" });
    expect(blocks[1]).toMatchObject({ status: "running" });

    store.updateToolResult("read_file", "B failed", false, "call-2");
    blocks = toolCallBlocks();
    expect(blocks[1]).toMatchObject({ status: "error", result: "B failed" });
  });

  it("legacy fallback (no call_id) updates only the first running same-name call", () => {
    const store = useChatStore.getState();
    store.startAssistantMessage();
    store.addToolCall("read_file", { path: "a.py" });
    store.addToolCall("read_file", { path: "b.py" });

    store.updateToolResult("read_file", "first", true);
    const blocks = toolCallBlocks();
    expect(blocks[0]).toMatchObject({ status: "done", result: "first" });
    expect(blocks[1]).toMatchObject({ status: "running" });
  });

  it("addToolCall without an assistant message attaches to the last message", () => {
    const store = useChatStore.getState();
    store.addUserMessage("hello");
    store.addToolCall("run_shell", { command: "ls" });
    const blocks = toolCallBlocks();
    expect(blocks).toHaveLength(1);
  });

  it("clearChat resets conversation and pending stream state", () => {
    const store = useChatStore.getState();
    store.addUserMessage("hi");
    store.startAssistantMessage();
    store.appendStreamToken("x");
    vi.advanceTimersByTime(60);
    store.clearChat();
    const state = useChatStore.getState();
    expect(state.messages).toEqual([]);
    expect(state.isStreaming).toBe(false);
    expect(state.streamingText).toBe("");
    expect(state.currentAssistantId).toBeNull();
  });
});
