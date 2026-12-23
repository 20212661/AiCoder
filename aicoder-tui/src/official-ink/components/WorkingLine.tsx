import React, { useEffect, useState } from "react";
import { Box, Text } from "ink";
import { theme } from "../theme.js";

const FRAMES = ["⠋", "⠙", "⠹", "⠸", "⠼", "⠴", "⠦", "⠧", "⠇", "⠏"];

/** A braille spinner in the accent colour; its first frame when nothing animates. */
function Spinner({ interval = 110 }: { interval?: number }) {
  const [frame, setFrame] = useState(0);
  useEffect(() => {
    const timer = setInterval(() => setFrame((f) => (f + 1) % FRAMES.length), interval);
    return () => clearInterval(timer);
  }, [interval]);
  return <Text color={theme.colors.accent}>{FRAMES[frame]} </Text>;
}

/**
 * "⠋ Thinking… (12s · esc to interrupt)" — shown while the model works and
 * has said nothing yet (or is between tool calls). The spinner moves; the
 * seconds count from the moment this line appears.
 */
export function WorkingLine() {
  const [seconds, setSeconds] = useState(0);
  useEffect(() => {
    const timer = setInterval(() => setSeconds((s) => s + 1), 1000);
    return () => clearInterval(timer);
  }, []);

  return (
    <Box>
      <Spinner />
      <Text dimColor>Thinking… ({seconds}s · esc to interrupt)</Text>
    </Box>
  );
}

/**
 * The cursor in the input box: a block that blinks, the way a terminal's
 * own cursor does — and stops blinking as soon as something was typed, so
 * it never hides the character being edited.
 */
export function Cursor({ blink = true }: { blink?: boolean }) {
  const [on, setOn] = useState(true);
  useEffect(() => {
    if (!blink) {
      setOn(true);
      return;
    }
    const timer = setInterval(() => setOn((shown) => !shown), 530);
    return () => clearInterval(timer);
  }, [blink]);
  return <Text color={theme.colors.accent}>{on ? "▎" : " "}</Text>;
}
