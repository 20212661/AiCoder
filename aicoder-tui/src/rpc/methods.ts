import type { RpcClient } from "./client.js";
import type { SessionSummary } from "./protocol.js";

export interface ModelListResponse {
  models: string[];
  currentModel: string;
}

export function createBackendApi(rpc: RpcClient) {
  return {
    submitInput(text: string) {
      return rpc.request("input/submit", { text });
    },

    cancelGeneration() {
      return rpc.request("cancel/generation", {});
    },

    listModels() {
      return rpc.request<ModelListResponse>("model/list", {});
    },

    approvalRespond(id: string, approved: boolean) {
      return rpc.request("approval/respond", { id, approved });
    },

    confirmRespond(id: string, confirmed: boolean) {
      return rpc.request("confirm/respond", { id, confirmed });
    },

    listSessions() {
      return rpc.request<SessionSummary[]>("session/list", {});
    },

    resumeSession(id: string) {
      return rpc.request("session/resume", { id });
    },

    newSession() {
      return rpc.request("session/new");
    },

    switchModel(model: string) {
      return rpc.request("model/switch", { model });
    },
  };
}

export type BackendApi = ReturnType<typeof createBackendApi>;
