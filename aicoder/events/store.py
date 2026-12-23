"""Event store — composes a backend to store and query AgentEventRecords.

v1.4: Refactored to compose an EventBackend instead of holding _events directly.
Default backend is InMemoryEventBackend — zero behavioral change for existing callers.
"""

from __future__ import annotations

import uuid
from typing import TYPE_CHECKING

from aicoder.events.types import AgentEventRecord, EventKind
from aicoder.events.types import DURABLE_KINDS

if TYPE_CHECKING:
    from .backend import EventBackend


class AgentEventStore:
    """Lightweight event store backed by a pluggable EventBackend.

    Designed as a drop-in companion to AgentStepStore, recording fine-grained
    structured events at every step lifecycle point.

    The backend parameter defaults to InMemoryEventBackend, preserving
    the original behavior for all existing callers.
    """

    def __init__(
        self,
        session_id: str,
        *,
        backend: "EventBackend | None" = None,
    ) -> None:
        self._session_id = session_id
        # W2: the run every appended event belongs to ("" outside a run).
        self.run_id = ""
        # W4: listeners called with every appended record (the RPC IO
        # forwards them to the TUI); none may break the run.
        self._listeners: list = []
        #: Kinds that are flushed to disk before ``append`` returns.
        self.DURABLE_KINDS = DURABLE_KINDS
        if backend is not None:
            self._backend = backend
        else:
            from .backend import InMemoryEventBackend
            self._backend = InMemoryEventBackend()
        # W4: sequence number of the next event — (run_id, seq) is what a
        # consumer deduplicates on; the first event of a store is 1.  W5: a
        # store opened on a log that already has events (a new process on
        # the same session) continues the numbering, so a session file counts
        # upwards from beginning to end.
        self._seq = max(0, self._last_seq())

    def _last_seq(self) -> int:
        last = getattr(self._backend, "last_seq", None)
        if not callable(last):
            return -1
        try:
            return max(-1, int(last()))
        except (TypeError, ValueError):
            return -1

    @property
    def session_id(self) -> str:
        return self._session_id

    @property
    def backend(self) -> "EventBackend":
        return self._backend

    # -- Observation (W4 / H12) ---------------------------------------------

    def subscribe(self, listener) -> None:
        """Call ``listener(record)`` for every event appended from now on."""
        self._listeners.append(listener)

    # -- Mutation -----------------------------------------------------------

    def append(
        self,
        *,
        iteration: int,
        kind: EventKind,
        payload: dict | None = None,
        durable: bool | None = None,
    ) -> AgentEventRecord:
        """Append one event.  ``durable`` forces or forbids the flush; by
        default the kinds a recovery depends on (``DURABLE_KINDS``) are on
        disk before this returns — an ``op_started`` that is still in a
        buffer would let a crash repeat a write (W5 / H14)."""
        self._seq += 1
        record = AgentEventRecord(
            event_id=str(uuid.uuid4()),
            session_id=self._session_id,
            iteration=iteration,
            kind=kind,
            payload=payload or {},
            run_id=self.run_id,
            seq=self._seq,
        )
        flush = self.DURABLE_KINDS if durable is None else durable
        sink = getattr(self._backend, "append_durable", None) if flush else None
        if sink is not None:
            sink(record)
        else:
            self._backend.append(record)
        for listener in list(self._listeners):
            try:
                listener(record)
            except Exception:
                pass  # an observer must never break the run
        return record

    def append_many(
        self,
        records: list[AgentEventRecord],
    ) -> None:
        for record in records:  # records without a number get one, in order
            if getattr(record, "seq", -1) is None or record.seq < 0:
                self._seq += 1
                record.seq = self._seq
        self._backend.append_many(records)

    # -- Queries ------------------------------------------------------------

    def list_events(
        self,
        *,
        kind: EventKind | None = None,
        iteration: int | None = None,
        limit: int | None = None,
    ) -> list[AgentEventRecord]:
        return self._backend.list_events(kind=kind, iteration=iteration, limit=limit)

    def events_for_iteration(self, iteration: int) -> list[AgentEventRecord]:
        return self._backend.list_events(iteration=iteration)

    def last_event(
        self,
        kind: EventKind | None = None,
    ) -> AgentEventRecord | None:
        return self._backend.last_event(kind=kind)

    def all_events(self) -> list[AgentEventRecord]:
        return self._backend.all_events()

    # -- Factory --------------------------------------------------------------

    @classmethod
    def for_session(
        cls,
        session_id: str,
        *,
        persist: bool = False,
        root: str = "",
    ) -> "AgentEventStore":
        """Create an AgentEventStore, optionally with file persistence.

        Args:
            session_id: Session identifier.
            persist: If True, use FileEventBackend for JSONL persistence.
            root: Project root directory (required for persist=True).
        """
        if persist and root:
            from .file_store import FileEventBackend
            backend = FileEventBackend(session_id=session_id, root=root)
            return cls(session_id, backend=backend)
        return cls(session_id)
