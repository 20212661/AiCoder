import React, { useEffect, useState } from "react";
import { Box, useStdout } from "ink";
import { ChatView } from "../components/ChatView.js";
import { ApprovalPanel } from "../components/ApprovalPanel.js";
import { InputBox } from "../components/InputBox.js";
import { StatusBar } from "../components/StatusBar.js";
import { PlanPanel } from "../components/PlanPanel.js";
import { RunPanel } from "../components/RunPanel.js";

/** The terminal's height in rows, kept up to date when it is resized. */
function useTerminalRows(): number | undefined {
  const { stdout } = useStdout();
  const [rows, setRows] = useState<number | undefined>(stdout.rows);
  useEffect(() => {
    if (typeof stdout.on !== "function") return;   // no terminal (a static render)
    const update = () => setRows(stdout.rows);
    stdout.on("resize", update);
    return () => {
      stdout.off("resize", update);
    };
  }, [stdout]);
  return rows;
}

/**
 * The screen. Ink sizes its root by the terminal's WIDTH only, so a layout
 * meant to fill the screen takes the terminal's rows itself — as a MINIMUM,
 * not a fixed height. Up to one screen the elastic space keeps the run view,
 * the input box and the hint line at the bottom while the conversation grows
 * down from the top; past one screen the layout simply grows and the terminal
 * scrolls, so the newest lines and the input box are what is in view and no
 * line is ever cut. (Cutting a too-tall column to its newest lines with
 * `overflow="hidden"` is not an option: this Ink version drops lines from
 * the middle then.)
 */
export function MainLayout({ rows: fixedRows }: { rows?: number } = {}) {
  const terminalRows = useTerminalRows();
  const rows = fixedRows ?? terminalRows;

  return (
    <Box flexDirection="column" minHeight={rows}>
      <ChatView />
      <Box flexGrow={1} />
      <RunPanel />
      <PlanPanel />
      <ApprovalPanel />
      <InputBox />
      <StatusBar />
    </Box>
  );
}
