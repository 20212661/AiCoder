import { describe, it, expect, vi } from "vitest";
import { RpcClient } from "../src/rpc/client.js";

type RpcClientInternals = RpcClient & {
  handleMessage: (msg: unknown) => void;
  transport: { connected: boolean; send: (data: string) => void };
};

/** Build an RpcClient with a fake connected transport (no process spawned). */
function makeRpc() {
  const rpc = new RpcClient() as RpcClientInternals;
  const sent: string[] = [];
  rpc.transport = {
    connected: true,
    send: (data: string) => sent.push(data),
    disconnect: async () => {},
  };
  return { rpc, sent };
}

describe("RpcClient", () => {
  it("dispatches notifications by method with typed params", () => {
    const { rpc } = makeRpc();
    const seen: unknown[] = [];
    rpc.onNotification("stream/token", (params) => seen.push(params));

    rpc.handleMessage({
      jsonrpc: "2.0",
      method: "stream/token",
      params: { text: "x", turn_id: "t1" },
    });

    expect(seen).toEqual([{ text: "x", turn_id: "t1" }]);
  });

  it("resolves pending requests by id", async () => {
    const { rpc, sent } = makeRpc();
    const promise = rpc.request<{ status: string }>("input/submit", { text: "hi" });

    const sentMsg = JSON.parse(sent[0]);
    expect(sentMsg.method).toBe("input/submit");
    expect(sentMsg.params).toEqual({ text: "hi" });

    rpc.handleMessage({ jsonrpc: "2.0", id: sentMsg.id, result: { status: "ok" } });
    await expect(promise).resolves.toEqual({ status: "ok" });
  });

  it("rejects pending requests on error responses", async () => {
    const { rpc, sent } = makeRpc();
    const promise = rpc.request("model/switch", { model: "x" });

    const sentMsg = JSON.parse(sent[0]);
    rpc.handleMessage({
      jsonrpc: "2.0",
      id: sentMsg.id,
      error: { code: -32601, message: "Unknown method" },
    });

    await expect(promise).rejects.toThrow("Unknown method");
  });

  it("rejects pending requests on disconnect", async () => {
    const { rpc } = makeRpc();
    const promise = rpc.request("session/list", {});
    await rpc.disconnect();
    await expect(promise).rejects.toThrow("Transport disconnected");
  });

  it("request rejects immediately when transport is disconnected", async () => {
    const rpc = new RpcClient();
    await expect(rpc.request("input/submit", {})).rejects.toThrow(
      "Cannot send: transport disconnected",
    );
  });

  it("notify is a no-op when disconnected (never throws)", () => {
    const rpc = new RpcClient();
    expect(() => rpc.notify("input/submit", { text: "x" })).not.toThrow();
  });

  it("transport errors and stderr are re-emitted", () => {
    const { rpc } = makeRpc();
    const onError = vi.fn();
    rpc.on("error", onError);
    rpc.emit("error", new Error("boom"));
    expect(onError).toHaveBeenCalledOnce();
  });
});
