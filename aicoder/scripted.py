"""A scripted model — the answers come from a file, nothing reaches a provider.

``aicoder exec --script FILE`` and ``aicoder benchmark --script`` put this in
place of :class:`aicoder.models.Model`.  Everything else is the real thing —
tools, graph, verifier, event store, completion judge — so the whole of a run
can be exercised, and repeated bit for bit, with no key and no network (W6 /
H17: the no-key regression; W8: the scripted demo).

A script is a list of turns, each ``{"text": str, "calls": [{"tool": str,
"params": dict}]}``; ``calls`` are played back the way a provider streams
them, so the run takes the Function Calling path a real model takes.  A
request after the last turn is answered with :data:`SCRIPT_ENDED` and no
tool call — the run then ends the way any run ends when the model stops.

Scripted runs never call a model API: :func:`forbid_provider_calls` makes
``litellm.completion`` raise, so a code path that bypassed the model object
would fail the run loudly instead of quietly spending money.  Their token
figures are estimates and their cost is unknown, and they are never counted
as a model's results.
"""
from __future__ import annotations

import json
from pathlib import Path
from types import SimpleNamespace
from typing import Any, Callable

from .models import CONTEXT_SAFETY_MARGIN, DEFAULT_TOKEN_LIMITS, ModelCapabilities

#: What the model says when the script has no turn left.
SCRIPT_ENDED = "(the script ended: no more turns)"

SCRIPTED_MODEL_NAME = "scripted"


def load_script(path: str | Path) -> list[dict]:
    """Read a script file (JSON: a list of turns) and check its shape."""
    turns = json.loads(Path(path).read_text(encoding="utf-8-sig"))
    if not isinstance(turns, list):
        raise ValueError(f"script must be a JSON list of turns, got {type(turns).__name__}")
    for index, turn in enumerate(turns):
        if not isinstance(turn, dict) or not isinstance(turn.get("text", ""), str):
            raise ValueError(f"turn {index}: expected an object with a \"text\" string")
        for call in turn.get("calls") or []:
            if (not isinstance(call, dict) or not isinstance(call.get("tool"), str)
                    or not isinstance(call.get("params", {}), dict)):
                raise ValueError(f"turn {index}: each call is {{\"tool\": str, \"params\": object}}")
    return turns


def write_script(path: str | Path, turns: list[dict]) -> None:
    Path(path).write_text(json.dumps(list(turns), ensure_ascii=False, indent=1), encoding="utf-8")


def say(text: str, *calls: tuple[str, dict]) -> dict:
    """One turn: some text and tool calls as ``(tool, params)`` pairs."""
    return {"text": text, "calls": [{"tool": tool, "params": dict(params)} for tool, params in calls]}


class ScriptedModel:
    """Answers requests from a script.  Stands in for ``Model``.

    ``complete`` is what the Function Calling runner calls instead of
    ``litellm.completion``; ``send_completion`` / ``simple_send`` serve the
    text-protocol runner and the summarizer.  ``requests`` keeps the messages
    of every request — what the model was shown, for tests and evidence.
    """

    scripted = True

    def __init__(self, turns: list[dict] | None = None, *, name: str = SCRIPTED_MODEL_NAME):
        self._turns: list[dict] = list(turns or [])
        self.name = name
        self.edit_format = "whole"
        self.info = dict(DEFAULT_TOKEN_LIMITS)
        self.capabilities = ModelCapabilities(
            supports_vision=False, supports_tools=True, supports_streaming=True,
            supports_system_messages=True, supports_parallel_calls=True,
        )
        self.streaming = True
        self.weak_model = self
        self.calls = 0  # requests answered
        self.requests: list[list[dict]] = []

    # -- what a runner reads -------------------------------------------------
    @property
    def backend_model(self) -> str:
        return self.name

    @property
    def max_input_tokens(self) -> int:
        return max(0, self.info["max_input_tokens"] - CONTEXT_SAFETY_MARGIN)

    @property
    def max_output_tokens(self) -> int:
        return self.info["max_output_tokens"]

    def token_count(self, messages) -> int:
        if isinstance(messages, str):
            return len(messages) // 4
        if isinstance(messages, dict):
            messages = [messages]
        total = 0
        for message in messages or []:
            content = message.get("content", "") if isinstance(message, dict) else str(message)
            if isinstance(content, list):  # multimodal blocks
                content = " ".join(str(b.get("text", "")) if isinstance(b, dict) else str(b) for b in content)
            total += len(content)
        return total // 4

    def __repr__(self) -> str:
        return f"ScriptedModel(turns left: {len(self._turns)})"

    # -- the script ------------------------------------------------------------
    @property
    def turns_left(self) -> int:
        return len(self._turns)

    def next_turn(self) -> tuple[str, list[tuple[str, dict]]]:
        turn = self._turns.pop(0) if self._turns else {"text": SCRIPT_ENDED, "calls": []}
        calls = [(call["tool"], dict(call.get("params") or {})) for call in turn.get("calls") or []]
        return turn.get("text", ""), calls

    # -- the two protocols -----------------------------------------------------
    def complete(self, *, stream: bool = False, **kwargs: Any):
        """``litellm.completion(**kwargs)`` for this model: the next turn,
        as a provider would deliver it."""
        self.calls += 1
        self.requests.append(kwargs.get("messages") or [])
        text, calls = self.next_turn()
        ids = [f"call{self.calls}_{index}" for index in range(len(calls))]
        arguments = [json.dumps(params) for _, params in calls]
        if not stream:
            tool_calls = [
                SimpleNamespace(id=call_id, function=SimpleNamespace(name=name, arguments=args))
                for call_id, (name, _), args in zip(ids, calls, arguments)
            ] or None
            message = SimpleNamespace(content=text or None, reasoning_content=None, tool_calls=tool_calls)
            return SimpleNamespace(choices=[SimpleNamespace(message=message, finish_reason=None)], usage=None)
        chunks: list = []
        if text:
            chunks.append(_chunk(content=text))
        for index, ((name, _), args, call_id) in enumerate(zip(calls, arguments, ids)):
            chunks.append(_chunk(tool_calls=[_delta(index, call_id, name=name)]))
            half = len(args) // 2  # argument fragments, as streamed
            chunks.append(_chunk(tool_calls=[_delta(index, call_id, arguments=args[:half])]))
            chunks.append(_chunk(tool_calls=[_delta(index, call_id, arguments=args[half:])]))
        chunks.append(SimpleNamespace(choices=[], usage=None))
        return iter(chunks)

    def send_completion(self, messages, functions=None, stream=False, temperature=None):
        """The text protocol (``CotAgentRunner``): one chunk, calls in XML."""
        self.calls += 1
        self.requests.append(messages)
        text, calls = self.next_turn()
        return iter([_chunk(content=text + xml_calls(calls))])

    def simple_send(self, messages):
        self.calls += 1
        self.requests.append(messages)
        return self.next_turn()[0]


def xml_calls(calls: list[tuple[str, dict]]) -> str:
    """Tool calls in the text protocol the CoT runner parses."""
    return "".join(
        f"<{tool}>" + "".join(f"<{key}>{value}</{key}>" for key, value in params.items()) + f"</{tool}>"
        for tool, params in calls
    )


def _chunk(content=None, tool_calls=None):
    delta = SimpleNamespace(content=content, reasoning_content=None, tool_calls=tool_calls or [])
    return SimpleNamespace(choices=[SimpleNamespace(delta=delta, finish_reason=None)], usage=None)


def _delta(index: int, call_id: str, *, name=None, arguments=None):
    return SimpleNamespace(index=index, id=call_id, function=SimpleNamespace(name=name, arguments=arguments))


class _NoProvider:
    """On ``sys.meta_path``: for the rest of a scripted run, ``import litellm``
    raises instead of loading it."""

    def find_spec(self, name, path=None, target=None):
        if name == "litellm" or name.startswith("litellm."):
            raise RuntimeError(
                "a scripted run does not call a model provider — litellm was requested"
            )
        return None


def forbid_provider_calls() -> Callable[[], None]:
    """No provider can be reached for the rest of this process; returns the
    function that lifts the guard.

    ``litellm`` is deliberately NOT imported for this: it is thousands of
    modules and a scripted run has no use for them.  While the guard is on,
    importing it raises.  If it is already loaded, its ``completion`` raises
    instead — a code path that bypassed the model object fails the run loudly
    rather than quietly spending money.
    """
    import sys

    loaded = sys.modules.get("litellm")
    if loaded is not None:
        previous = loaded.completion

        def refused(*args: Any, **kwargs: Any):
            raise RuntimeError(
                "a scripted run does not call a model provider — litellm.completion was requested"
            )

        loaded.completion = refused

        def restore() -> None:
            loaded.completion = previous

        return restore

    guard = _NoProvider()
    sys.meta_path.insert(0, guard)

    def restore() -> None:
        if guard in sys.meta_path:
            sys.meta_path.remove(guard)

    return restore


def is_scripted(model: Any) -> bool:
    """Is *model* a scripted one?  Read off the class, so a test double that
    answers every attribute does not count as scripted."""
    return bool(getattr(type(model), "scripted", False))
