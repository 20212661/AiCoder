/**
 * What the backend's notifications do to the stores — plain functions, so
 * they can be driven without a React tree, an RPC client or a backend
 * (`useBackend` only wires the client to them).
 *
 * Two invariants live here:
 *
 * - `idle` only means the backend is not busy (W4 / H12). How a run ended is
 *   `run/finished`'s to say — nothing in `status/update` touches the run.
 * - When the run is over, nothing is still streaming. The backend ends a
 *   turn of tool calls with `stream/finalize {is_intermediate: true}` and
 *   sends no closing finalize if the run then ends (a rejected approval, a
 *   failed check); the input box stayed "streaming…" for good (seen in the
 *   TUI, 2026-12-22). `run/finished` and `idle` both close what is open.
 * - The reply that follows a finished one within a run answers the judge's
 *   reminder, not the user. Its tokens are held back while it streams (see
 *   `heldForJudge`); what is shown of a reply once it is complete is
 *   `shownText`'s to say.
 */
import type { BackendNotifications, NotificationMethod } from "../rpc/protocol.js";
import { useChatStore } from "../stores/chatStore.js";
import { useApprovalStore } from "../stores/approvalStore.js";
import { useConfigStore } from "../stores/configStore.js";
import { usePlanStore } from "../stores/planStore.js";
import { useRunStore } from "../stores/runStore.js";

export { DECLINE_MARKER, shownText } from "../stores/shownText.js";

/**
 * Tokens of the reply after a finished one (`stream/finalize` with
 * `is_intermediate` false) are not put on screen while it streams. What the
 * model says then is its answer to the judge's reminder — "The user said hi
 * — casual conversation. No change needed. NO_CHANGE_NEEDED" — and it only
 * falls silent when the marker at its end is seen: streamed, it was on
 * screen for the better part of a minute and vanished at the end (seen
 * live, 2026-12-24). While it streams the working line stands in for it;
 * when it is complete it is shown unless it carries the marker. A reply
 * after tool results (`is_intermediate` true) streams as ever.
 */
let heldForJudge = "";
let holdNextReply = false;

/** Hand the held tokens to the open reply; the store decides what is shown of them. */
function releaseHeld(): void {
  const text = heldForJudge;
  heldForJudge = "";
  if (!text) return;
  const store = useChatStore.getState();
  if (!store.isStreaming) store.startAssistantMessage();
  store.appendStreamToken(text);
}

type Handler<K extends NotificationMethod> = (params: BackendNotifications[K]) => void;
/** Close the streaming message, keeping what was streamed so far. */
export function endStreamingIfOpen(): boolean {
  releaseHeld();
  const chat = useChatStore.getState();
  if (!chat.isStreaming) return false;
  chat.finalizeStream("");
  return true;
}

/** What the backend prints for a person at a terminal, and this interface
 * shows another way: the banner (the model is in the hint line), the
 * `[run]` verdict and the usage line (the run view above the input box has
 * both). Printed as chat they read as grey noise after every turn. */
export function isChatter(message: string): boolean {
  const first = message.trim();
  return (
    /^AiCoder v\d/.test(first) ||
    /^Model: .*\[.*\]\s+Mode:/.test(first) ||
    /^\[run\] /.test(first) ||
    /^usage: /.test(first) ||
    /^(model|approve|workspace|stop file): /.test(first) ||
    /^scripted run: /.test(first)
  );
}

const HANDLERS = {
  "stream/token": (params) => {
    const store = useChatStore.getState();
    if (!store.isStreaming) {
      store.startAssistantMessage();
    }
    if (holdNextReply) {
      heldForJudge += params.text;
      return;
    }
    store.appendStreamToken(params.text);
  },

  "stream/finalize": (params) => {
    releaseHeld();
    const intermediate = params.is_intermediate ?? false;
    useChatStore.getState().finalizeStream(params.text, intermediate);
    // what comes next answers the judge — or nothing does
    holdNextReply = !intermediate;
  },

  "assistant/output": (params) => {
    releaseHeld();
    const store = useChatStore.getState();
    if (!store.isStreaming) {
      store.startAssistantMessage();
    }
    store.finalizeStream(params.text);
    holdNextReply = true;
  },

  "tool/call_started": (params) => {
    releaseHeld();
    const store = useChatStore.getState();
    if (store.isStreaming && store.streamingText) {
      useChatStore.setState({ streamingText: "" });
    }
    store.addToolCall(params.tool, params.args, params.call_id ?? undefined);
  },

  "tool/call_finished": (params) => {
    useChatStore
      .getState()
      .updateToolResult(params.tool, params.result, params.success, params.call_id ?? undefined);
  },

  "approval/request": (params) => {
    useApprovalStore.getState().addRequest(params);
  },

  "approval/expired": (params) => {
    // Fail-closed backend state machine: the request expired or was
    // cancelled without user input — retire the panel and say so.
    useApprovalStore.getState().expire(params.id);
    const store = useChatStore.getState();
    const verb = params.reason === "cancelled" ? "cancelled" : "expired";
    store.addErrorMessage(
      `⚠ Permission request ${verb} — no action was taken.\n\n${params.question}`,
    );
  },

  "status/update": (params) => {
    useConfigStore.getState().updateFromBackend(params);
    // `idle` only means the backend is not busy (W4 / H12).  How a run
    // ended is `run/finished`'s to say — nothing here touches the run.
    if (params.phase === "idle") endStreamingIfOpen();
  },

  // The run as the backend sees it.  The store drops replays (same
  // run_id + seq), late arrivals of an earlier run, and anything that
  // would change a run that already ended.
  "run/started": (params) => {
    if (useRunStore.getState().onRunStarted(params)) {
      // a new run: its first reply is the user's to read as it comes
      heldForJudge = "";
      holdNextReply = false;
      // The run has begun: show the working line at once, not at the first
      // token — with a reasoning model that first token can be a minute out.
      const chat = useChatStore.getState();
      if (!chat.isStreaming) chat.startAssistantMessage();
    }
  },
  "run/progress": (params) => {
    useRunStore.getState().onRunProgress(params);
  },
  "verification/result": (params) => {
    useRunStore.getState().onVerificationResult(params);
  },
  "run/finished": (params) => {
    if (useRunStore.getState().onRunFinished(params)) endStreamingIfOpen();
  },

  ready: (params) => {
    useConfigStore.getState().updateFromBackend(params);
  },

  "input/request": (params) => {
    const config = useConfigStore.getState();
    if (Array.isArray(params.commands)) {
      config.setCommands(params.commands);
    }
    if (typeof params.root === "string") {
      config.setWorkspaceRoot(params.root);
    }
  },

  error: (params) => {
    releaseHeld();
    const store = useChatStore.getState();
    if (store.isStreaming) {
      store.finalizeStream("");
    }
    store.addErrorMessage(params.message);
  },

  "tool/error": (params) => {
    useChatStore.getState().addErrorMessage(params.message);
  },

  "tool/output": (params) => {
    if (params.message && !isChatter(params.message)) {
      useChatStore.getState().addToolOutput(params.message);
    }
  },

  "tool/warning": (params) => {
    if (params.message) {
      useChatStore.getState().addToolOutput(params.message);
    }
  },

  "plan/update": (params) => {
    const { setPlan } = usePlanStore.getState();
    if (Array.isArray(params.steps)) {
      setPlan(params.steps);
    }
  },
} satisfies Partial<{ [K in NotificationMethod]: Handler<K> }>;

/** The methods handled here; the others (`confirm/ask`, `parse_error`, …)
 * are not subscribed to, as before. */
export type HandledMethod = keyof typeof HANDLERS;

export const NOTIFICATION_METHODS = Object.keys(HANDLERS) as HandledMethod[];

/** Apply one notification from the backend. */
export function applyNotification<K extends HandledMethod>(
  method: K,
  params: BackendNotifications[K],
): void {
  (HANDLERS[method] as Handler<K>)(params);
}
