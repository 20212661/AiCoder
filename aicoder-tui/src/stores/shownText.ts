/**
 * What the user is shown of a piece of model text — one rule for the store
 * that ends a reply and for the code that reads the backend's notifications.
 */

/** The line the judge asks the model to end a reply with when the request
 * needs no change (`aicoder/harness/completion.py`, DECLINE_MARKER). */
export const DECLINE_MARKER = "NO_CHANGE_NEEDED";

/**
 * What the user sees of a piece of model text:
 *
 * - The reply that carries the judge's marker is not shown at all — it was
 *   for the judge, and it is the model's second word on a request that
 *   needed none ("The user said hi — casual conversation. No change
 *   needed."). The first answer above it stands. The marker is looked for
 *   anywhere in the text: a model may glue it to the last sentence without
 *   a newline (seen live, 2026-12-24).
 * - The backend's placeholder for a turn that only called tools (`(used
 *   tools)`, on a line of its own) read like an answer; the tool calls
 *   below it already say what happened.
 */
export function shownText(text: string): string {
  if (text.includes(DECLINE_MARKER)) return "";
  const lines = text.replace(/\r\n/g, "\n").split("\n");
  const kept = lines.filter((line) => line.trim() !== "(used tools)");
  return kept.length === lines.length ? text : kept.join("\n").replace(/\n+$/, "");
}
