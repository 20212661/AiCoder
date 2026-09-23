import { create } from "zustand";
import type { PlanStepPayload } from "../rpc/protocol.js";

interface PlanState {
  steps: PlanStepPayload[];
  setPlan: (steps: PlanStepPayload[]) => void;
  clearPlan: () => void;
}

/** Normalizes a step defensively (backend data must not crash rendering). */
function normalizeStep(raw: unknown): PlanStepPayload | null {
  if (typeof raw !== "object" || raw === null) return null;
  const s = raw as Record<string, unknown>;
  const status = s.status;
  return {
    id: typeof s.id === "string" ? s.id : "",
    description: typeof s.description === "string" ? s.description : "",
    status:
      status === "running" || status === "completed" || status === "failed"
        ? status
        : "pending",
  };
}

export const usePlanStore = create<PlanState>((set) => ({
  steps: [],

  setPlan(rawSteps) {
    const steps = rawSteps.map(normalizeStep).filter((s): s is PlanStepPayload => s !== null);
    set({ steps });
  },

  clearPlan() {
    set({ steps: [] });
  },
}));
