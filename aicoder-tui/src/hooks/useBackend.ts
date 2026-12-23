import { useRef, useCallback } from "react";
import { RpcClient } from "../rpc/client.js";
import { createBackendApi } from "../rpc/methods.js";
import { useChatStore } from "../stores/chatStore.js";
import { useConfigStore } from "../stores/configStore.js";
import { useRunStore } from "../stores/runStore.js";
import { applyNotification, NOTIFICATION_METHODS } from "./notifications.js";
import type { BackendApi } from "../rpc/methods.js";

let rpcInstance: RpcClient | null = null;
let apiInstance: BackendApi | null = null;

/**
 * Connects the RPC client to the backend and wires what comes back to the
 * stores. What each notification does is `notifications.ts` — plain
 * functions, tested without this hook; here only the transport is bound.
 */
export function useBackend() {
  const rpcRef = useRef<RpcClient | null>(null);
  const apiRef = useRef<BackendApi | null>(null);

  const connect = useCallback(async () => {
    const rpc = new RpcClient();
    rpcRef.current = rpc;
    rpcInstance = rpc;
    apiInstance = createBackendApi(rpc);
    apiRef.current = apiInstance;

    // Backend notifications -> stores (types come from protocol.ts)
    for (const method of NOTIFICATION_METHODS) {
      rpc.onNotification(method, (params) => applyNotification(method, params));
    }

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
      // Unexpected close (backend crash) — surface error to user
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
      // A run that was still going did not end — it was cut off.  Say so;
      // never let an unfinished run look finished (W4 / H12).
      useRunStore.getState().onBackendLost();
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
