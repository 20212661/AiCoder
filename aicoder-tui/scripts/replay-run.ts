/**
 * Replay a file of JSON-RPC notifications (one per line — what the backend
 * sent for a run) through the TUI's real run store, and print what the run
 * panel shows.
 *
 *   node node_modules/tsx/dist/cli.mjs scripts/replay-run.ts <file.jsonl> [--all]
 *
 * `--all` prints the panel after every applied notification (the transcript
 * of the demo); the default prints it once, for the final state.  Used by
 * docs/stages/evidence/W4/w4_evidence.py to compare CLI, RPC and TUI on the
 * same run (W4-4 / W4-5); nothing here touches a terminal or a backend.
 */
import { readFileSync } from "node:fs";
import { useRunStore } from "../src/stores/runStore.js";
import { runPanelLines } from "../src/stores/runView.js";
import type { RunStatus } from "../src/stores/runStore.js";

type Note = { method: string; params: unknown };

const HANDLERS = {
  "run/started": "onRunStarted",
  "run/progress": "onRunProgress",
  "verification/result": "onVerificationResult",
  "run/finished": "onRunFinished",
} as const;

const [file, ...flags] = process.argv.slice(2);
if (!file) {
  console.error("usage: replay-run.ts <notifications.jsonl> [--all]");
  process.exit(2);
}
const every = flags.includes("--all");
const notes = readFileSync(file, "utf8")
  .split("\n")
  .filter((line) => line.trim())
  .map((line) => JSON.parse(line) as Note);

const store = useRunStore.getState();
let applied = 0;
const frames: string[] = [];
for (const note of notes) {
  const handler = HANDLERS[note.method as keyof typeof HANDLERS];
  if (!handler) continue;
  if ((store[handler] as (p: never) => boolean)(note.params as never)) {
    applied++;
    if (every) {
      const run = useRunStore.getState().current!;
      frames.push(`--- ${note.method} (seq ${(note.params as { seq: number }).seq}) ---`);
      frames.push(...runPanelLines(run));
    }
  }
}

const run = useRunStore.getState().current;
if (every) {
  console.log(frames.join("\n"));
}
if (run) {
  if (!every) console.log(runPanelLines(run).join("\n"));
  console.log(JSON.stringify({
    applied,
    status: run.status as RunStatus,
    finishReason: run.finishReason,
    reason: run.reason,
    modelCalls: run.modelCalls,
    toolCalls: run.toolCalls,
    changedFiles: run.changedFiles,
    usage: run.usage,
    budget: run.budget,
  }));
}
