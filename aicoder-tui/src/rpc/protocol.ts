// JSON-RPC 2.0 protocol types

export interface JsonRpcRequest {
  jsonrpc: "2.0";
  id: number;
  method: string;
  params?: unknown;
}

export interface JsonRpcNotification {
  jsonrpc: "2.0";
  method: string;
  params?: unknown;
}

export interface JsonRpcResponse {
  jsonrpc: "2.0";
  id: number;
  result?: unknown;
  error?: JsonRpcError;
}

export interface JsonRpcError {
  code: number;
  message: string;
  data?: unknown;
}

/**
 * Envelope fields the backend injects into turn-scoped notifications.
 * `turn_id` identifies the current user turn; `session_id` the session.
 */
export interface TurnEnvelope {
  turn_id?: string;
}

// Backend → TUI notifications
export interface BackendNotifications {
  "ready": {
    model?: string;
    planMode?: boolean;
    mode?: "sniff" | "plan" | "act";
    yolo?: boolean;
    phase?: string;
    session_id?: string;
  };
  "input/request": {
    root: string;
    commands?: string[];
    inchat_files?: string[];
    addable_files?: string[];
  };
  "stream/token": { text: string } & TurnEnvelope;
  "stream/finalize": { text: string; is_intermediate?: boolean } & TurnEnvelope;
  "assistant/output": { text: string } & TurnEnvelope;
  "tool/call_started": {
    tool: string;
    args: Record<string, unknown>;
    call_id?: string | null;
  } & TurnEnvelope;
  "tool/call_finished": {
    tool: string;
    result: string;
    success: boolean;
    call_id?: string | null;
  } & TurnEnvelope;
  "tool/output": { message: string; bold?: boolean } & TurnEnvelope;
  "tool/error": { message: string } & TurnEnvelope;
  "tool/warning": { message: string } & TurnEnvelope;
  "plan/update": { steps: PlanStepPayload[] } & TurnEnvelope;
  "approval/request": { id: string; question: string; diff?: string } & TurnEnvelope;
  "confirm/ask": { id: string; question: string; default?: string } & TurnEnvelope;
  "status/update": {
    model?: string;
    tokens?: number;
    cost?: number;
    planMode?: boolean;
    mode?: "sniff" | "plan" | "act";
    yolo?: boolean;
    phase?: string;
    session_id?: string;
  };
  "generation_cancelled": Record<string, never>;
  "parse_error": { raw: string };
  "error": { message: string };
  "shutdown": Record<string, never>;
  "user_input": { message: string };
}

// TUI → Backend requests
export interface BackendRequests {
  "approval/respond": { id: string; approved: boolean };
  "confirm/respond": { id: string; confirmed: boolean };
  "input/submit": { text: string };
  "cancel/generation": Record<string, never>;
  "model/list": Record<string, never>;
  "model/switch": { model: string };
  "session/list": Record<string, never>;
  "session/resume": { id: string };
  "session/new": Record<string, never>;
}

export type NotificationMethod = keyof BackendNotifications;
export type RequestMethod = keyof BackendRequests;

/** One structured plan step (update_plan tool / plan-update notification). */
export interface PlanStepPayload {
  id: string;
  description: string;
  status: "pending" | "running" | "completed" | "failed";
}

/** Session index entry returned by `session/list` (SessionMeta.to_dict()). */
export interface SessionSummary {
  session_id: string;
  created_at: number;
  updated_at: number;
  first_message: string;
  model_name: string;
  edit_format: string;
  token_in?: number;
  token_out?: number;
  message_count?: number;
  root?: string;
}
