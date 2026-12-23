import React from "react";
import { Box, Text } from "ink";
import { useConfigStore } from "../../stores/configStore.js";
import { theme } from "../theme.js";

/**
 * The line under the input box: how to get help on the left, and on the
 * right what this session is — the mode, the model, the workspace. Grey,
 * no frame; what the run is doing is shown by the run panel above the box.
 */
export function StatusBar() {
  const model = useConfigStore((s) => s.model);
  const mode = useConfigStore((s) => s.mode);
  const yolo = useConfigStore((s) => s.yolo);
  const workspaceRoot = useConfigStore((s) => s.workspaceRoot);
  const palette = theme.colors;

  const displayMode = mode.toUpperCase();
  const modeColor = mode === "act" ? palette.act : mode === "plan" ? palette.plan : palette.sniff;
  const shortPath = workspaceRoot
    ? workspaceRoot.split(/[/\\]/).slice(-2).join("/")
    : "";

  return (
    <Box justifyContent="space-between" flexShrink={0} paddingX={1}>
      <Text dimColor>/help for commands · shift+tab mode</Text>
      <Text>
        {/* the read-only modes are told apart by colour alone: the pause and
            search marks are missing from common terminal fonts */}
        <Text color={modeColor} bold>
          {displayMode}
        </Text>
        <Text dimColor>
          {" "}
          · {model}
          {shortPath ? ` · ${shortPath}` : ""}
        </Text>
        {yolo && <Text color={palette.warning}> · ⚡YOLO</Text>}
      </Text>
    </Box>
  );
}
