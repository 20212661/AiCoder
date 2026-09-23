import { describe, it, expect } from "vitest";
import { useConfigStore, isReadOnlyMode } from "../src/stores/configStore.js";
import { filterCommands } from "../src/official-ink/components/SlashCommandMenu.js";

describe("configStore", () => {
  it("updateFromBackend normalizes known fields and ignores garbage", () => {
    const store = useConfigStore.getState();
    store.updateFromBackend({
      model: "deepseek-chat",
      mode: "plan",
      yolo: true,
      phase: "acting",
      session_id: "sess-123",
      // garbage that must be ignored
      tokens: "not-a-number",
      planMode: false, // derived field — backend copy must not win
    });

    const state = useConfigStore.getState();
    expect(state.model).toBe("deepseek-chat");
    expect(state.mode).toBe("plan");
    expect(state.planMode).toBe(true); // derived from mode
    expect(state.yolo).toBe(true);
    expect(state.phase).toBe("acting");
    expect(state.sessionId).toBe("sess-123");
  });

  it("updateFromBackend ignores invalid mode values", () => {
    const store = useConfigStore.getState();
    store.setMode("act");
    store.updateFromBackend({ mode: "yolo-mode" });
    expect(useConfigStore.getState().mode).toBe("act");
  });

  it("isReadOnlyMode treats sniff/plan as read-only", () => {
    expect(isReadOnlyMode("sniff")).toBe(true);
    expect(isReadOnlyMode("plan")).toBe(true);
    expect(isReadOnlyMode("act")).toBe(false);
  });
});

describe("filterCommands", () => {
  it("merges known commands with backend commands, deduped", () => {
    const result = filterCommands(["/custom", "/plan"], "/");

    const names = result.map((c) => c.name);
    expect(names).toContain("/custom");
    expect(names).toContain("/plan");
    expect(names).toContain("/sessions");
    expect(names.filter((n) => n === "/plan")).toHaveLength(1);
  });

  it("filters by prefix case-insensitively", () => {
    const result = filterCommands([], "/SE");
    expect(result.map((c) => c.name)).toContain("/sessions");
  });

  it("returns nothing for non-slash input", () => {
    expect(filterCommands([], "hello")).toEqual([]);
  });
});
