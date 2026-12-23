"""Session trace — render the persisted event log as a human-readable timeline.

Reads ``<root>/.aicoder/events/<session_id>.jsonl`` and prints, per iteration:
model calls (tokens / duration), tool calls (name / outcome), verification
results, and recovery decisions. Ends with aggregate metrics.
"""
from __future__ import annotations

import json
import os
from dataclasses import dataclass, field
from pathlib import Path


def events_dir(root: str) -> Path:
    return Path(root) / ".aicoder" / "events"


def list_traceable_sessions(root: str) -> list[dict]:
    """Sessions with persisted event files, newest first."""
    d = events_dir(root)
    if not d.is_dir():
        return []
    out = []
    for f in sorted(d.glob("*.jsonl")):
        try:
            stat = f.stat()
        except OSError:
            continue
        out.append({
            "session_id": f.stem,
            "events_file": str(f),
            "size_bytes": stat.st_size,
            "updated_at": stat.st_mtime,
        })
    out.sort(key=lambda s: -s["updated_at"])
    return out


def load_events(events_file: str) -> list[dict]:
    """Load raw event dicts from a JSONL file (skip corrupt lines)."""
    records: list[dict] = []
    try:
        with open(events_file, "r", encoding="utf-8") as f:
            for line in f:
                line = line.strip()
                if not line:
                    continue
                try:
                    records.append(json.loads(line))
                except json.JSONDecodeError:
                    continue
    except OSError:
        return []
    return records


@dataclass
class TraceSummary:
    """Aggregates across all iterations of one session."""

    iterations: int = 0
    model_calls: int = 0
    input_tokens: int = 0
    output_tokens: int = 0
    model_ms: int = 0
    estimated_model_calls: int = 0
    cache_read_tokens: int = 0
    total_cost_usd: float | None = None
    tool_calls: int = 0
    tool_failures: int = 0
    verification_failed: int = 0
    recovery_decisions: int = 0
    unknown_tools: int = 0
    files_touched: set[str] = field(default_factory=set)
    # W4 / H10: where the token figures come from
    model_attempts: int = 0  # requests sent, retries included
    unknown_model_calls: int = 0  # requests that reported no usage
    token_quality: str = "unknown"  # measured | estimated | unknown

    def to_dict(self) -> dict:
        d = {k: v for k, v in self.__dict__.items() if k != "files_touched"}
        d["files_touched"] = sorted(self.files_touched)
        return d


def summarize(events: list[dict]) -> TraceSummary:
    s = TraceSummary()
    iterations: set[int] = set()
    seen: set = set()  # an event counts once, however often it is replayed
    has_figures = False
    for e in events:
        event_id = e.get("event_id")
        if event_id:
            if event_id in seen:
                continue
            seen.add(event_id)
        iterations.add(e.get("iteration", 0))
        kind = e.get("kind", "")
        payload = e.get("payload", {}) or {}
        if kind == "model_call":
            s.model_calls += 1
            tries = int(payload.get("attempts") or 1)
            s.model_attempts += tries
            tokens_in, tokens_out = payload.get("input_tokens"), payload.get("output_tokens")
            if isinstance(tokens_in, int) and isinstance(tokens_out, int):
                s.input_tokens += tokens_in
                s.output_tokens += tokens_out
                s.unknown_model_calls += tries - 1  # the attempts that failed first
                has_figures = True
            else:
                s.unknown_model_calls += tries  # nothing was reported: not zero
            s.model_ms += int(payload.get("duration_ms", 0) or 0)
            s.cache_read_tokens += int(payload.get("cache_read_tokens", 0) or 0)
            if payload.get("cost_usd") is not None:
                s.total_cost_usd = round(
                    (s.total_cost_usd or 0.0) + float(payload["cost_usd"]), 6
                )
            if payload.get("estimated"):
                s.estimated_model_calls += 1
        elif kind == "tool_call":
            s.tool_calls += 1
            name = payload.get("tool_name", "")
            if str(payload.get("tool_input", "")).startswith("Unknown tool") or not name:
                s.unknown_tools += 1
        elif kind == "tool_error":
            s.tool_failures += 1
        elif kind == "verification_result":
            if payload.get("status") in ("failed", "error"):
                s.verification_failed += 1
        elif kind == "recovery_decision":
            s.recovery_decisions += 1
        for f in payload.get("files", []) or []:
            if isinstance(f, str) and f:
                s.files_touched.add(f.replace("\\", "/"))
    s.iterations = len(iterations)
    if s.unknown_model_calls or not has_figures:
        s.token_quality = "unknown"
    else:
        s.token_quality = "estimated" if s.estimated_model_calls else "measured"
    return s


def _fmt_tokens(n: int) -> str:
    if n >= 1000:
        return f"{n / 1000:.1f}k"
    return str(n)


def _quality_note(summary: TraceSummary) -> str:
    """W4: say where the token figures come from — never pass a missing one
    off as a real 0."""
    if summary.token_quality == "estimated":
        return " (estimated)"
    if summary.token_quality == "unknown":
        if summary.unknown_model_calls:
            return f" ({summary.unknown_model_calls} request(s) without usage data)"
        return " (no usage reported)" if summary.model_calls else ""
    return ""


def render_trace(events: list[dict], session_id: str) -> str:
    """Render events as the text timeline shown by ``aicoder trace``."""
    lines: list[str] = []
    summary = summarize(events)

    lines.append(f"Session {session_id}")
    cache_note = (
        f" · cache hit {_fmt_tokens(summary.cache_read_tokens)}"
        if summary.cache_read_tokens
        else ""
    )
    cost_note = (
        f" · ${summary.total_cost_usd:.4f}"
        if summary.total_cost_usd is not None
        else ""
    )
    lines.append(
        f"  iterations {summary.iterations} · model calls {summary.model_calls} "
        f"· tokens in {_fmt_tokens(summary.input_tokens)} / out {_fmt_tokens(summary.output_tokens)}"
        f"{_quality_note(summary)}{cache_note}{cost_note} · tools {summary.tool_calls} ({summary.tool_failures} failed)"
    )
    lines.append("")

    by_iter: dict[int, list[dict]] = {}
    for e in events:
        by_iter.setdefault(e.get("iteration", 0), []).append(e)

    for it in sorted(by_iter):
        evs = by_iter[it]
        mode = ""
        for e in evs:
            if e.get("kind") == "step_started":
                mode = f"{(e.get('payload') or {}).get('mode', '')} / {(e.get('payload') or {}).get('runner_type', '')}"
                break
        lines.append(f"ITERATION {it}" + (f"  [{mode}]" if mode else ""))

        for e in evs:
            kind = e.get("kind", "")
            p = e.get("payload", {}) or {}
            if kind == "model_call":
                seconds = f"{(int(p.get('duration_ms', 0) or 0) / 1000):.2f}s"
                retried = f" · {p['attempts']} requests" if p.get("attempts", 1) > 1 else ""
                if not isinstance(p.get("input_tokens"), int):
                    # W4: a call that reported no usage says so — "0" would be a lie
                    note = " · no usage reported" if p.get("outcome") == "error" else ""
                    lines.append(f"  model   {p.get('model', '?')}  in ?  out ?  {seconds}{retried}{note}")
                else:
                    est = " (estimated)" if p.get("estimated") else ""
                    lines.append(
                        f"  model   {p.get('model', '?')}  in {_fmt_tokens(int(p.get('input_tokens', 0) or 0))}"
                        f"  out {_fmt_tokens(int(p.get('output_tokens', 0) or 0))}"
                        f"  {seconds}{retried}{est}"
                    )
            elif kind == "tool_call":
                lines.append(f"  tool    {p.get('tool_name', '?')}")
            elif kind == "tool_result":
                meta = p.get("tool_meta", {}) or {}
                name = meta.get("tool_name", "")
                ok = meta.get("success")
                mark = "✓" if ok else "✗"
                detail = ""
                if not ok:
                    detail = "  " + str(meta.get("summary", ""))[:80]
                lines.append(f"  result  {mark} {name}{detail}" if name else f"  result  {mark}")
            elif kind == "tool_error":
                meta = p.get("tool_meta", {}) or {}
                lines.append(f"  error   ✗ {meta.get('tool_name', '?')}  {str(meta.get('summary', ''))[:80]}")
            elif kind == "verification_result":
                status = p.get("status", "?")
                mark = {"passed": "✓", "failed": "✗", "error": "✗", "skipped": "-"}.get(status, "?")
                lines.append(f"  verify  {mark} {p.get('task_id', '?')} [{status}]")
            elif kind == "recovery_decision":
                lines.append(f"  recover {p.get('action', '?')}  {str(p.get('reason', ''))[:60]}")
            elif kind == "summary_inserted":
                lines.append("  context summary inserted")
            elif kind == "compaction_applied":
                lines.append("  context compacted")
        lines.append("")

    return "\n".join(lines)


def run_trace(session_id: str | None, root: str, as_json: bool = False) -> int:
    """Entry point behind ``aicoder trace``. Returns process exit code."""
    sessions = list_traceable_sessions(root)
    if not sessions:
        print(f"No persisted events under {events_dir(root)} — run the agent first.")
        return 1

    if session_id is None:
        session_id = sessions[0]["session_id"]
        print(f"(latest session: {session_id})\n")

    target = next((s for s in sessions if s["session_id"] == session_id), None)
    if target is None:
        print(f"Session '{session_id}' not found. Available:")
        for s in sessions[:10]:
            print(f"  {s['session_id']}")
        return 1

    events = load_events(target["events_file"])
    if not events:
        print(f"No readable events in {target['events_file']}")
        return 1

    if as_json:
        print(json.dumps({
            "session_id": session_id,
            "events_file": target["events_file"],
            "event_count": len(events),
            "summary": summarize(events).to_dict(),
        }, ensure_ascii=False, indent=2))
        return 0

    print(render_trace(events, session_id))
    return 0
