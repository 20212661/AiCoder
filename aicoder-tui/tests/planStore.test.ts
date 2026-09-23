import { describe, it, expect, beforeEach } from "vitest";
import { usePlanStore } from "../src/stores/planStore.js";

describe("planStore", () => {
  beforeEach(() => {
    usePlanStore.getState().clearPlan();
  });

  it("stores well-formed steps", () => {
    usePlanStore.getState().setPlan([
      { id: "plan-1", description: "read config", status: "completed" },
      { id: "plan-2", description: "fix bug", status: "running" },
    ]);
    const steps = usePlanStore.getState().steps;
    expect(steps).toHaveLength(2);
    expect(steps[0].status).toBe("completed");
    expect(steps[1].description).toBe("fix bug");
  });

  it("normalizes garbage defensively", () => {
    usePlanStore.getState().setPlan([
      { id: "a", description: "ok", status: "running" },
      { id: "b", description: "bad-status", status: "nonsense" },
      "not an object",
      null,
      { description: "no-id" },
    ]);
    const steps = usePlanStore.getState().steps;
    expect(steps).toHaveLength(3);
    expect(steps[1].status).toBe("pending"); // invalid status → pending
    expect(steps[2].id).toBe("");
  });

  it("replacement semantics — later setPlan wins entirely", () => {
    usePlanStore.getState().setPlan([
      { id: "plan-1", description: "a", status: "pending" },
      { id: "plan-2", description: "b", status: "pending" },
    ]);
    usePlanStore.getState().setPlan([
      { id: "plan-1", description: "only", status: "running" },
    ]);
    expect(usePlanStore.getState().steps).toHaveLength(1);
    expect(usePlanStore.getState().steps[0].description).toBe("only");
  });

  it("clearPlan empties state", () => {
    usePlanStore.getState().setPlan([{ id: "x", description: "y", status: "pending" }]);
    usePlanStore.getState().clearPlan();
    expect(usePlanStore.getState().steps).toEqual([]);
  });
});
