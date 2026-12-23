import React from "react";
import { Box, Text, useInput } from "ink";
import { useApprovalStore } from "../../stores/approvalStore.js";
import { getBackendApi } from "../../hooks/useBackend.js";
import { theme } from "../theme.js";

/**
 * A question the run is waiting for, right above the input box: what it
 * wants, then the choices. `y` approves, `n` or Escape rejects — the keys
 * are what they always were.
 */
export function ApprovalPanel() {
  const pending = useApprovalStore((s) => s.pending);
  const respond = useApprovalStore((s) => s.respond);
  const palette = theme.colors;

  useInput((ch, key) => {
    if (!pending) return;

    if (ch === "y" || ch === "Y") {
      getBackendApi()?.approvalRespond(pending.id, true);
      respond(pending.id, true);
    } else if (ch === "n" || ch === "N" || key.escape) {
      getBackendApi()?.approvalRespond(pending.id, false);
      respond(pending.id, false);
    }
  });

  if (!pending) return null;

  const [first, ...rest] = pending.question.split("\n");

  return (
    <Box flexDirection="column" flexShrink={0} paddingX={1} marginTop={1}>
      <Box>
        <Text color={palette.warning}>⚠ </Text>
        <Text bold>{first}</Text>
      </Box>
      {rest.map((line, i) => (
        <Text key={i} color="gray">
          {"    "}
          {line.trim()}
        </Text>
      ))}
      {pending.diff && (
        <Box flexDirection="column" paddingLeft={2}>
          <Text color="gray">
            {pending.diff.length > 300
              ? `${pending.diff.slice(0, 300)}...`
              : pending.diff}
          </Text>
        </Box>
      )}
      <Box paddingLeft={2} flexDirection="column">
        <Box>
          <Text color={palette.accent}>❯ 1. </Text>
          <Text>Yes </Text>
          <Text color="gray">(y)</Text>
        </Box>
        <Box>
          <Text color="gray">  2. </Text>
          <Text>No </Text>
          <Text color="gray">(n)</Text>
        </Box>
      </Box>
      <Text dimColor>    Esc rejects</Text>
    </Box>
  );
}
