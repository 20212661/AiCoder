import React, { useState, useEffect } from "react";
import { Box, Text, useInput } from "ink";
import { getBackendApi } from "../../hooks/useBackend.js";
import { useChatStore } from "../../stores/chatStore.js";
import type { SessionSummary } from "../../rpc/protocol.js";
import { theme } from "../theme.js";

interface SessionPickerProps {
  visible: boolean;
  onClose: () => void;
}

const MAX_SHOWN = 8;

/** Backend timestamps are unix seconds. */
function formatRelative(ts: number): string {
  const diffMs = Date.now() - ts * 1000;
  if (diffMs < 60_000) return "just now";
  if (diffMs < 3_600_000) return `${Math.floor(diffMs / 60_000)}m ago`;
  if (diffMs < 86_400_000) return `${Math.floor(diffMs / 3_600_000)}h ago`;
  return new Date(ts * 1000).toISOString().slice(0, 10);
}

function truncate(text: string, max: number): string {
  const clean = text.replace(/\s+/g, " ").trim();
  return clean.length > max ? clean.slice(0, max - 1) + "…" : clean;
}

export function SessionPicker({ visible, onClose }: SessionPickerProps) {
  const [sessions, setSessions] = useState<SessionSummary[]>([]);
  const [selectedIdx, setSelectedIdx] = useState(0);
  const [loading, setLoading] = useState(false);
  const [error, setError] = useState("");

  useEffect(() => {
    if (!visible) {
      setError("");
      return;
    }
    setSelectedIdx(0);
    setError("");

    const fetchSessions = async () => {
      const api = getBackendApi();
      if (!api) return;
      setLoading(true);
      try {
        const result = await api.listSessions();
        setSessions(Array.isArray(result) ? result : []);
      } catch (err) {
        setError(err instanceof Error ? err.message : "Failed to load sessions");
      } finally {
        setLoading(false);
      }
    };
    fetchSessions();
  }, [visible]);

  useEffect(() => {
    if (selectedIdx >= sessions.length && sessions.length > 0) {
      setSelectedIdx(sessions.length - 1);
    }
  }, [sessions.length, selectedIdx]);

  useInput((_ch, key) => {
    if (!visible) return;

    if (key.escape) {
      onClose();
      return;
    }

    if (key.upArrow) {
      setSelectedIdx((prev) => (prev > 0 ? prev - 1 : Math.max(sessions.length - 1, 0)));
      return;
    }

    if (key.downArrow) {
      setSelectedIdx((prev) => (prev < sessions.length - 1 ? prev + 1 : 0));
      return;
    }

    if (key.return && sessions.length > 0) {
      const session = sessions[selectedIdx];
      if (session) {
        const api = getBackendApi();
        const count = session.message_count ?? 0;
        api
          ?.resumeSession(session.session_id)
          .then(() => {
            const store = useChatStore.getState();
            store.clearChat();
            store.addUserMessage(`(resumed session: ${truncate(session.first_message, 60)})`);
            store.addToolOutput(
              `Session resumed — ${count} message${count === 1 ? "" : "s"} restored to model context.`,
            );
          })
          .catch(() => {});
      }
      onClose();
      return;
    }
  });

  if (!visible) return null;

  return (
    <Box flexDirection="column" borderStyle="round" borderColor={theme.colors.accent} paddingX={1}>
      <Text bold color={theme.colors.accent}>
        Resume Session
      </Text>
      {loading ? (
        <Text dimColor>Loading sessions...</Text>
      ) : error ? (
        <Text color="red">{error}</Text>
      ) : sessions.length === 0 ? (
        <Text dimColor>No saved sessions found</Text>
      ) : (
        sessions.slice(0, MAX_SHOWN).map((s, i) => (
          <Box key={s.session_id}>
            <Text color={i === selectedIdx ? theme.colors.accent : undefined}>
              {i === selectedIdx ? "❯ " : "  "}
              {truncate(s.first_message || s.session_id, 44)}
            </Text>
            <Text dimColor>
              {" "}
              · {formatRelative(s.updated_at)} · {s.message_count ?? 0} msg ·{" "}
              {s.model_name || "?"}
            </Text>
          </Box>
        ))
      )}
      <Text dimColor>↑↓ select · Enter resume · Esc cancel</Text>
    </Box>
  );
}
