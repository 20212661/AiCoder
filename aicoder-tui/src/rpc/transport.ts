import { spawn, type ChildProcess } from "node:child_process";
import { EventEmitter } from "node:events";
import { existsSync } from "node:fs";
import { resolve, dirname, join } from "node:path";
import { fileURLToPath } from "node:url";
import type { JsonRpcResponse, JsonRpcNotification } from "./protocol.js";

const __dirname = dirname(fileURLToPath(import.meta.url));

/**
 * Resolve the directory containing the Python `aicoder` package.
 *
 * Priority:
 *  1. AICODER_BACKEND_PATH env var (explicit override for global installs)
 *  2. Bundled layout: aicoder-tui/dist/index.js        -> two levels up
 *  3. Source layout:  aicoder-tui/src/rpc/transport.ts  -> three levels up
 *
 * Candidates are validated by the presence of aicoder/__init__.py so the
 * layout is detected instead of assumed.
 */
function resolveBackendRoot(): string {
  const explicit = process.env.AICODER_BACKEND_PATH;
  if (explicit) return resolve(explicit);

  const candidates = [
    resolve(__dirname, "..", ".."), // bundled: aicoder-tui/dist/
    resolve(__dirname, "..", "..", ".."), // source: aicoder-tui/src/rpc/
  ];
  for (const candidate of candidates) {
    if (existsSync(join(candidate, "aicoder", "__init__.py"))) {
      return candidate;
    }
  }
  // Fallback: source layout (previous dev behavior)
  return candidates[1];
}

const projectRoot = resolveBackendRoot();

export class StdioTransport extends EventEmitter {
  private proc: ChildProcess | null = null;
  private buffer = "";
  /** True when disconnect() was called intentionally — close is expected. */
  private _intentional = false;

  async connect(
    command: string = "python",
    args: string[] = ["-m", "aicoder", "--serve"],
  ): Promise<void> {
    return new Promise((resolve, reject) => {
      this.proc = spawn(command, args, {
        stdio: ["pipe", "pipe", "pipe"],
        cwd: projectRoot,
        env: { ...process.env, PYTHONIOENCODING: "utf-8" },
      });

      let settled = false;

      this.proc.on("error", (err) => {
        if (!settled) { settled = true; reject(err); }
        this.emit("error", err);
      });

      this.proc.on("exit", (code) => {
        if (!settled && code !== null && code !== 0) {
          settled = true;
          reject(new Error(`Python process exited with code ${code}`));
        }
      });

      this.proc.stdout!.on("data", (data: Buffer) => {
        this.buffer += data.toString();
        this.processBuffer();
      });

      this.proc.stderr!.on("data", (data: Buffer) => {
        this.emit("stderr", data.toString());
      });

      this.proc.on("close", (code) => {
        if (!settled) {
          settled = true;
          reject(new Error(`Python process closed unexpectedly with code ${code}`));
        }
        this.proc = null;
        // Emit close with intentional flag so consumers can distinguish
        // expected shutdown from unexpected crash.
        if (code !== null) {
          this.emit("close", code, this._intentional);
        }
      });

      // Wait for first stdout data or a short timeout
      const onFirstData = () => {
        if (!settled) {
          settled = true;
          resolve();
        }
      };
      this.proc.stdout!.once("data", onFirstData);

      // Fallback timeout: resolve anyway after 5s so the UI can show errors
      setTimeout(() => {
        if (!settled) {
          settled = true;
          resolve();
        }
      }, 5000);
    });
  }

  send(data: string): void {
    if (!this.proc?.stdin?.writable) {
      throw new Error("Transport not connected");
    }
    this.proc.stdin.write(data + "\n");
  }

  private processBuffer(): void {
    const lines = this.buffer.split("\n");
    this.buffer = lines.pop()!;

    for (const line of lines) {
      if (!line.trim()) continue;
      try {
        const msg = JSON.parse(line) as
          | JsonRpcResponse
          | JsonRpcNotification;
        this.emit("message", msg);
      } catch {
        this.emit("raw", line);
      }
    }
  }

  async disconnect(): Promise<void> {
    if (this.proc) {
      this._intentional = true;
      this.proc.kill("SIGTERM");
      this.proc = null;
    }
  }

  get connected(): boolean {
    return this.proc !== null && !this.proc.killed;
  }
}
