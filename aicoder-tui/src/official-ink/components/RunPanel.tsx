import React from "react";
import { Box, Text } from "ink";
import { useRunStore } from "../../stores/runStore.js";
import { compactRunLines, statusColor } from "../../stores/runView.js";

/**
 * The single-task run view (W4 / H12) in three lines above the input box:
 * the outcome and why it ended, the files and the checks, what it used — the
 * outcome coloured by how the run ended, everything else grey, no frame.
 *
 * A run only ends here through `run/finished` — or, if the backend goes away
 * first, as `interrupted`. A plain answer (`succeeded / answered`: nothing
 * was changed, nothing was checked) prints nothing: the answer above it is
 * the whole of it.
 */
export function RunPanel() {
  const run = useRunStore((s) => s.current);
  if (!run) return null;
  if (run.status === "succeeded" && run.finishReason === "answered") return null;

  const color = statusColor(run.status);
  const lines = compactRunLines(run);
  const [status, why] = splitHeading(lines[0].text);

  return (
    <Box flexDirection="column" flexShrink={0} paddingX={1}>
      <Text>
        <Text color={color} bold>
          {status}
        </Text>
        {why && <Text color="gray"> — {why}</Text>}
      </Text>
      {lines.slice(1).map((line, i) => (
        // the facts stay back in grey; what was not met is said plainly
        <Text key={i} color={line.kind === "unmet" ? undefined : "gray"}>
          {"  "}{line.text}
        </Text>
      ))}
    </Box>
  );
}

/** `■ status (reason) — why` → the status part and the why. */
function splitHeading(text: string): [string, string] {
  const index = text.indexOf(" — ");
  return index === -1 ? [text, ""] : [text.slice(0, index), text.slice(index + 3)];
}
