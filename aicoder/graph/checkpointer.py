"""SQLite-backed LangGraph checkpointer for session state persistence."""
from __future__ import annotations

import sqlite3
from pathlib import Path
from typing import Any

DEFAULT_DB_DIR = Path.home() / ".aicoder" / "langgraph"
DEFAULT_DB_NAME = "checkpoints.sqlite"


def get_checkpointer(db_path: str | Path | None = None):
    """Create or return a SqliteSaver checkpointer.

    Args:
        db_path: Path to the SQLite database file. Defaults to
                 ``~/.aicoder/langgraph/checkpoints.sqlite``.

    Returns:
        A ``SqliteSaver`` instance ready to pass to ``graph.compile()``.
    """
    from langgraph.checkpoint.sqlite import SqliteSaver

    if db_path is None:
        db_path = DEFAULT_DB_DIR / DEFAULT_DB_NAME

    db_path = Path(db_path)
    db_path.parent.mkdir(parents=True, exist_ok=True)

    conn = sqlite3.connect(str(db_path), check_same_thread=False)
    return SqliteSaver(conn)


def get_thread_config(session_id: str, run_id: str = "") -> dict[str, Any]:
    """Build a LangGraph thread config for one attempt of a session.

    W5 / H14: the thread is the ATTEMPT (``<session>:<run_id>``), not the
    session.  Recovery is done from the session's event log
    (``recovery/journal.py``), never by resuming an old thread — a thread
    shared by a session would carry a pending approval of an earlier attempt
    into the next message.  Without *run_id* the thread is the session
    (legacy behaviour, for readers of old state).
    """
    thread_id = f"{session_id}:{run_id}" if run_id else session_id
    return {"configurable": {"thread_id": thread_id}}
