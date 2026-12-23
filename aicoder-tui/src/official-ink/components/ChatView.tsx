import React, { useMemo } from "react";
import { Box, Text } from "ink";
import { useChatStore } from "../../stores/chatStore.js";
import { useConfigStore } from "../../stores/configStore.js";
import { MessageBlock } from "./MessageBlock.js";
import { WorkingLine } from "./WorkingLine.js";
import { theme } from "../theme.js";

const MAX_STREAMING_LINES = 20;
const MAX_STREAMING_CHARS = 2000;
const MAX_MESSAGES_DISPLAY = 200;

/**
 * Truncate streaming text to prevent terminal flooding
 */
function truncateStreamingText(text: string): {
  display: string;
  truncated: boolean;
} {
  let truncated = false;
  let display = text;

  const lines = display.split("\n");
  if (lines.length > MAX_STREAMING_LINES) {
    display = lines.slice(-MAX_STREAMING_LINES).join("\n");
    truncated = true;
  }

  if (display.length > MAX_STREAMING_CHARS) {
    display = display.slice(-MAX_STREAMING_CHARS);
    truncated = true;
  }

  return { display, truncated };
}

/**
 * The box at the top of an empty session: what this is, how to get help and
 * to switch the mode, and which directory it is working in. The one frame
 * besides the input box, and only until the first message.
 */
function Welcome() {
  const root = useConfigStore((s) => s.workspaceRoot);
  return (
    <Box flexDirection="column" width="100%" borderStyle="round" borderColor={theme.colors.accent} paddingX={1} marginY={1}>
      <Text>
        <Text color={theme.colors.accent}>✻ </Text>
        <Text bold>Welcome to AiCoder</Text>
      </Text>
      <Text> </Text>
      <Text dimColor>{"  "}/help for commands · /plan, /act, /sniff switch the mode · shift+tab cycles it</Text>
      {root && <Text dimColor>{"  "}{root}</Text>}
    </Box>
  );
}

/**
 * The conversation the way a transcript reads: the user's lines start with a
 * grey `>` and stand out in bold, the assistant's text is plain, a tool
 * call is a `⏺` line with what it changes and its result under a `⎿` (see
 * ToolCallCard). While the model works, a spinner counts the seconds.
 */
export function ChatView() {
  const messages = useChatStore((s) => s.messages);
  const isStreaming = useChatStore((s) => s.isStreaming);
  const streamingText = useChatStore((s) => s.streamingText);

  // Only render last N messages for performance
  const visibleMessages = useMemo(
    () =>
      messages.length > MAX_MESSAGES_DISPLAY
        ? messages.slice(-MAX_MESSAGES_DISPLAY)
        : messages,
    [messages],
  );

  // The welcome box stays until something was actually said: a slash command
  // (a mode switch) leaves an empty assistant message behind, which is not a
  // conversation.
  const saidSomething = messages.some((m) => m.blocks.length > 0);

  const hasSkipped = messages.length > MAX_MESSAGES_DISPLAY;

  // Truncate streaming text
  const { display: displayStream, truncated: streamTruncated } = useMemo(
    () => (streamingText ? truncateStreamingText(streamingText) : { display: "", truncated: false }),
    [streamingText],
  );

  return (
    <Box flexDirection="column">
      {!saidSomething && !isStreaming && <Welcome />}

      <Box flexDirection="column" paddingX={1}>
        {hasSkipped && (
          <Box marginBottom={1}>
            <Text dimColor>
              ... ({messages.length - MAX_MESSAGES_DISPLAY} earlier messages hidden)
            </Text>
          </Box>
        )}

        {visibleMessages.map((msg) =>
          // an assistant message that never got a block (a run that ended
          // before the model said anything) takes no room
          msg.role === "assistant" && msg.blocks.length === 0 ? null : (
          <Box key={msg.id} flexDirection="column" marginBottom={1}>
            {msg.role === "user"
              ? // the user's turn: a grey `>` in front of the first block only
                msg.blocks.map((block, i) => (
                  <Box key={`${msg.id}-${i}`} flexDirection="row">
                    <Text color={theme.colors.dim}>{i === 0 ? "> " : "  "}</Text>
                    {block.type === "text"
                      ? <Text bold>{block.content}</Text>
                      : <MessageBlock block={block} />}
                  </Box>
                ))
              : msg.blocks.map((block, i) => <MessageBlock key={`${msg.id}-${i}`} block={block} />)}
          </Box>
        ))}

        {isStreaming && streamingText && (
          <Box flexDirection="column" marginBottom={1}>
            {streamTruncated && (
              <Text dimColor>  ... (earlier output truncated)</Text>
            )}
            <Text>{displayStream}</Text>
            <Text color={theme.colors.dim}>▎</Text>
          </Box>
        )}

        {isStreaming && !streamingText && (
          <Box marginBottom={1}>
            <WorkingLine />
          </Box>
        )}
      </Box>
    </Box>
  );
}
