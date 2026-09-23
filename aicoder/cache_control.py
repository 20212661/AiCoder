"""Prompt-cache support — stable prefixes and Anthropic cache breakpoints.

Caching strategy by provider family:
- OpenAI / DeepSeek / most OpenAI-compatible providers cache the longest
  stable message prefix automatically — no request markers needed. AiCoder
  keeps the prefix stable by ordering the packed system section with
  volatile content (runtime state, mode attachments) last.
- Anthropic requires explicit ``cache_control`` breakpoints. This module
  adds the standard two-breakpoint layout: the last stable system block
  and the final message (the growing history re-uses the cached prefix).

Cache hit/miss token counts are surfaced through ``model_call`` events
(see observability.usage) and rendered by ``aicoder trace``.
"""
from __future__ import annotations

import copy

_ANTHROPIC_MARKERS = ("anthropic", "claude")


def supports_cache_control(model_name: str) -> bool:
    lowered = (model_name or "").lower()
    return any(m in lowered for m in _ANTHROPIC_MARKERS)


def apply_cache_control(messages: list[dict], model_name: str) -> list[dict]:
    """Return messages with Anthropic ephemeral cache breakpoints applied.

    Non-Anthropic models get the input back untouched (their caches are
    prefix-based and marker-free). Never mutates the caller's list.
    """
    if not messages or not supports_cache_control(model_name):
        return messages

    out = copy.deepcopy(messages)

    # Breakpoint 1: last system-role message (the stable prefix boundary)
    for msg in reversed(out):
        if msg.get("role") == "system":
            msg["content"] = _as_cached_blocks(msg.get("content"))
            break

    # Breakpoint 2: final message (covers the growing conversation prefix)
    if out:
        out[-1]["content"] = _as_cached_blocks(out[-1].get("content"))

    return out


def _as_cached_blocks(content) -> list[dict]:
    """Content as Anthropic blocks with an ephemeral cache_control marker."""
    blocks: list[dict]
    if isinstance(content, str):
        blocks = [{"type": "text", "text": content}]
    elif isinstance(content, list):
        blocks = [copy.deepcopy(b) for b in content if isinstance(b, dict)]
    else:
        blocks = [{"type": "text", "text": str(content)}]

    if blocks and isinstance(blocks[-1].get("text"), str):
        blocks[-1]["cache_control"] = {"type": "ephemeral"}
    return blocks
