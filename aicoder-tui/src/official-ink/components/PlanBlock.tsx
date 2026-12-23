import React from "react";
import { Box, Text } from "ink";
import { theme } from "../theme.js";

interface PlanBlockProps {
  content: string;
}

/** A plan or a findings report inside the conversation: headings in the
 * read-only modes' colour, the rest plain — no frame. */
export function PlanBlock({ content }: PlanBlockProps) {
  const lines = content.split("\n");
  const palette = theme.colors;

  return (
    <Box flexDirection="column">
      {lines.map((line, i) => {
        const trimmed = line.trim();
        if (!trimmed) return null;

        const isHeading =
          trimmed.startsWith("Plan:") ||
          trimmed.startsWith("Findings:") ||
          trimmed.startsWith("Next step:");

        return (
          <Text key={i} color={isHeading ? palette.plan : undefined} bold={isHeading}>
            {trimmed}
          </Text>
        );
      })}
    </Box>
  );
}

/**
 * Check if text contains plan-like content
 */
export function isPlanContent(text: string): boolean {
  return (
    text.includes("Plan:") ||
    text.includes("Findings:") ||
    text.includes("Next step:")
  );
}
