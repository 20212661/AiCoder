import { describe, it, expect, beforeEach } from "vitest";
import { useApprovalStore } from "../src/stores/approvalStore.js";

describe("approvalStore", () => {
  beforeEach(() => {
    useApprovalStore.getState().clear();
  });

  it("queues requests while one is pending", () => {
    const store = useApprovalStore.getState();
    store.addRequest({ id: "a", question: "first?" });
    store.addRequest({ id: "b", question: "second?" });

    const state = useApprovalStore.getState();
    expect(state.pending).toMatchObject({ id: "a" });
    expect(state.queue.map((r) => r.id)).toEqual(["b"]);
  });

  it("respond dequeues the next request", () => {
    const store = useApprovalStore.getState();
    store.addRequest({ id: "a", question: "first?" });
    store.addRequest({ id: "b", question: "second?" });

    store.respond("a", true);
    let state = useApprovalStore.getState();
    expect(state.pending).toMatchObject({ id: "b" });
    expect(state.queue).toEqual([]);

    store.respond("b", false);
    state = useApprovalStore.getState();
    expect(state.pending).toBeNull();
  });

  it("respond for a non-pending id is a no-op", () => {
    const store = useApprovalStore.getState();
    store.addRequest({ id: "a", question: "first?" });
    store.addRequest({ id: "b", question: "second?" });

    store.respond("stale-id", true);
    const state = useApprovalStore.getState();
    expect(state.pending).toMatchObject({ id: "a" });
    expect(state.queue.map((r) => r.id)).toEqual(["b"]);
  });

  it("expire retires the pending panel and dequeues the next", () => {
    const store = useApprovalStore.getState();
    store.addRequest({ id: "a", question: "npm install?" });
    store.addRequest({ id: "b", question: "second?" });

    store.expire("a");
    const state = useApprovalStore.getState();
    expect(state.pending).toMatchObject({ id: "b" });
    expect(state.queue).toEqual([]);

    store.expire("b");
    expect(useApprovalStore.getState().pending).toBeNull();
  });

  it("expire for a non-pending id is a no-op", () => {
    const store = useApprovalStore.getState();
    store.addRequest({ id: "a", question: "first?" });

    store.expire("stale-id");
    expect(useApprovalStore.getState().pending).toMatchObject({ id: "a" });
  });
});
