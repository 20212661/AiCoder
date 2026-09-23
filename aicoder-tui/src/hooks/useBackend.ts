import { useRef, useCallback } from "react";
import { RpcClient } from "../rpc/client.js";
import { createBackendApi } from "../rpc/methods.js";
import { useChatStore } from "../stores/chatStore.js";
import { useApprovalStore } from "../stores/approvalStore.js";
import { useConfigStore } from "../stores/configStore.js";
import { usePlanStore } from "../stores/planStore.js";
import type { BackendApi } from "../rpc/methods.js";

let rpcInstance: RpcClient | null = null;
let apiInstance: BackendApi | null = null;

export function useBackend() {
  const rpcRef = useRef<RpcClient | null>(null);
  const apiRef = useRef<BackendApi | null>(null);

  const connect = useCallback(async () => {
    const rpc = new RpcClient();
    rpcRef.current = rpc;
    rpcInstance = rpc;
    apiInstance = createBackendApi(rpc);
    apiRef.current = apiInstance;

    // Wire backend notifications to stores (types come from protocol.ts)
    rpc.onNotification("stream/token", (params) => {
      const store = useChatStore.getState();
      if (!store.isStreaming) {
        store.startAssistantMessage();
      }
      store.appendStreamToken(params.text);
    });

    rpc.onNotification("stream/finalize", (params) => {
      useChatStore.getState().finalizeStream(params.text, params.is_intermediate ?? false);
    });

    rpc.onNotification("assistant/output", (params) => {
      const store = useChatStore.getState();
      store.startAssistantMessage();
      store.finalizeStream(params.text);
    });

    rpc.onNotification("tool/call_started", (params) => {
      const store = useChatStore.getState();
      if (store.isStreaming && store.streamingText) {
        useChatStore.setState({ streamingText: "" });
      }
      store.addToolCall(params.tool, params.args, params.call_id ?? undefined);
    });

    rpc.onNotification("tool/call_finished", (params) => {
      useChatStore
        .getState()
        .updateToolResult(params.tool, params.result, params.success, params.call_id ?? undefined);
    });

    rpc.onNotification("approval/request", (params) => {
      useApprovalStore.getState().addRequest(params);
    });

    rpc.onNotification("status/update", (params) => {
      useConfigStore.getState().updateFromBackend(params);
    });

    rpc.onNotification("ready", (params) => {
      useConfigStore.getState().updateFromBackend(params);
    });

    rpc.onNotification("input/request", (params) => {
      const config = useConfigStore.getState();
      if (Array.isArray(params.commands)) {
        config.setCommands(params.commands);
      }
      if (typeof params.root === "string") {
        config.setWorkspaceRoot(params.root);
      }
    });

    rpc.onNotification("error", (params) => {
      const store = useChatStore.getState();
      if (store.isStreaming) {
        store.finalizeStream("");
      }
      store.addErrorMessage(params.message);
    });

    rpc.onNotification("tool/error", (params) => {
      useChatStore.getState().addErrorMessage(params.message);
    });

    rpc.onNotification("tool/output", (params) => {
      if (params.message) {
        useChatStore.getState().addToolOutput(params.message);
      }
    });

    rpc.onNotification("tool/warning", (params) => {
      if (params.message) {
        useChatStore.getState().addToolOutput(params.message);
      }
    });

    rpc.onNotification("plan/update", (params) => {
      const { setPlan } = usePlanStore.getState();
      if (Array.isArray(params.steps)) {
        setPlan(params.steps);
      }
    });

    rpc.on("stderr", (data: string) => {
      const line = data.trim();
      if (line) {
        if (
          line.includes("[rpc] recv:") ||
          line.includes("[DBG]") ||
          line.includes("[rpc] read_loop") ||
          line.includes("[rpc] serve") ||
          line.includes("[rpc] got input") ||
          line.includes("[rpc] calling") ||
          line.includes("[rpc] coder.run")
        ) {
          return;
        }
        if (line.startsWith("✗") || line.includes("CRASHED") || line.includes("ERROR")) {
          useChatStore.getState().addErrorMessage(line);
        }
      }
    });

    rpc.on("close", (_code: number, intentional: boolean) => {
      // Intentional disconnect (user quit) — clean up silently.
      // Unexpected close (backend crash) — surface error to user.
      if (intentional) {
        rpcRef.current = null;
        rpcInstance = null;
        apiRef.current = null;
        apiInstance = null;
        return;
      }
      const store = useChatStore.getState();
      if (store.isStreaming) {
        store.finalizeStream("");
      }
      store.addErrorMessage("Backend process exited unexpectedly. Restart to continue.");
      useConfigStore.getState().updateFromBackend({ phase: "disconnected" });
      rpcRef.current = null;
      rpcInstance = null;
      apiRef.current = null;
      apiInstance = null;
    });

    await rpc.connect();
  }, []);

  const disconnect = useCallback(async () => {
    await rpcRef.current?.disconnect();
    rpcRef.current = null;
    rpcInstance = null;
    apiInstance = null;
    apiRef.current = null;
  }, []);

  const getApi = useCallback(() => apiRef.current, []);

  return { connect, disconnect, getApi };
}

export function getBackendApi(): BackendApi | null {
  if (apiInstance) return apiInstance;
  return rpcInstance ? createBackendApi(rpcInstance) : null;
}
