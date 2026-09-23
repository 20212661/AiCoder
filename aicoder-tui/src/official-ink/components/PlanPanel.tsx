import React from "react";
import { Box, Text } from "ink";
import { usePlanStore } from "../../stores/planStore.js";
import type { PlanStepPayload } from "../../rpc/protocol.js";
import { theme } from "../theme.js";

const MARKS: Record<PlanStepPayload["status"], { mark: string; color: string }> = {
  pending: { mark: "○", color: palette().dim },
  running: { mark: "◐", color: palette().warning },
  completed: { mark: "✓", color: palette().success },
  failed: { mark: "✗", color: palette().error },
};

function palette() {
  return theme.colors;
}

export function PlanPanel() {
  const steps = usePlanStore((s) => s.steps);
  if (steps.length === 0) return null;

  const done = steps.filter((s) => s.status === "completed").length;

  return (
    <Box flexDirection="column" borderStyle="round" borderColor={palette().primary} paddingX={1} marginBottom={0}>
      <Text bold color={palette().primary}>
        Plan ({done}/{steps.length})
      </Text>
      {steps.slice(0, 10).map((step) => {
        const { mark, color } = MARKS[step.status];
        return (
          <Box key={step.id || step.description}>
            <Text color={color}>{mark} </Text>
            <Text
              color={step.status === "completed" ? palette().dim : undefined}
              strikethrough={step.status === "completed"}
            >
              {step.description}
            </Text>
          </Box>
        );
      })}
      {steps.length > 10 && (
        <Text dimColor>  +{steps.length - 10} more</Text>
      )}
    </Box>
  );
}
