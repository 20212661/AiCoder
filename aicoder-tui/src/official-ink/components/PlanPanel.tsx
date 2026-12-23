import React from "react";
import { Box, Text } from "ink";
import { usePlanStore } from "../../stores/planStore.js";
import type { PlanStepPayload } from "../../rpc/protocol.js";
import { theme } from "../theme.js";

const MARKS: Record<PlanStepPayload["status"], { mark: string; color: string }> = {
  pending: { mark: "○", color: theme.colors.dim },
  running: { mark: "◐", color: theme.colors.warning },
  completed: { mark: "✓", color: theme.colors.success },
  failed: { mark: "✗", color: theme.colors.error },
};

/** The task list above the input box: a heading and the steps, no frame. */
export function PlanPanel() {
  const steps = usePlanStore((s) => s.steps);
  if (steps.length === 0) return null;

  const done = steps.filter((s) => s.status === "completed").length;
  const palette = theme.colors;

  return (
    <Box flexDirection="column" flexShrink={0} paddingX={1}>
      <Text bold color={palette.plan}>
        Plan ({done}/{steps.length})
      </Text>
      {steps.slice(0, 10).map((step) => {
        const { mark, color } = MARKS[step.status];
        return (
          <Box key={step.id || step.description} paddingLeft={2}>
            <Text color={color}>{mark} </Text>
            <Text
              color={step.status === "completed" ? palette.dim : undefined}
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
