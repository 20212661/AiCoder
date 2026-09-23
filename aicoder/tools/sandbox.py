"""Sandbox-lite: resource caps + write-path analysis for shell children.

Two honest layers, explicitly NOT filesystem isolation:

1. Resource caps (hard enforcement):
   - Windows: Job Object via ctypes — per-process memory cap, active-process
     cap, kill-on-job-close (children die with the agent). Attached after
     the direct child spawns (late assignment: caps the direct child; the
     job's kill-on-close still reaps everything in the job).
   - POSIX: rlimits applied in the child before exec (RLIMIT_AS memory,
     RLIMIT_NPROC processes, RLIMIT_CPU seconds) — inherited by
     grandchildren.
2. Write-path guard (analysis layer): regex detection of redirection
   targets and known outside-workspace writers in the command string;
   findings are surfaced in the approval prompt so the user decides with
   full information. Real filesystem isolation needs platform sandboxes
   (planned: sandbox-exec / landlock / AppContainer).

Config in ``~/.aicoder/settings.json`` (raw JSON read, independent of the
pydantic Settings schema):

    "sandbox": {
      "enabled": true,
      "max_memory_mb": 2048,
      "max_processes": 100,
      "cpu_seconds": 600,
      "write_allowlist": []
    }

Default write allowlist: the workspace root and the system temp dir.
"""
from __future__ import annotations

import json
import os
import re
import sys
import tempfile
from dataclasses import dataclass, field
from pathlib import Path


@dataclass
class SandboxConfig:
    enabled: bool = False
    max_memory_mb: int = 2048
    max_processes: int = 100
    cpu_seconds: int = 600
    write_allowlist: list[str] = field(default_factory=list)
    filesystem: bool = False  # opt-in: real FS sandbox where the platform provides one

    @classmethod
    def from_dict(cls, data: dict) -> "SandboxConfig":
        if not isinstance(data, dict):
            return cls()
        return cls(
            enabled=bool(data.get("enabled", False)),
            max_memory_mb=int(data.get("max_memory_mb", 2048)),
            max_processes=int(data.get("max_processes", 100)),
            cpu_seconds=int(data.get("cpu_seconds", 600)),
            write_allowlist=[str(p) for p in data.get("write_allowlist", [])],
            filesystem=bool(data.get("filesystem", False)),
        )


def load_sandbox_config(settings_path: Path | None = None) -> SandboxConfig:
    path = settings_path or Path.home() / ".aicoder" / "settings.json"
    try:
        data = json.loads(path.read_text(encoding="utf-8"))
    except (OSError, json.JSONDecodeError):
        return SandboxConfig()
    return SandboxConfig.from_dict(data.get("sandbox"))


def default_write_allowlist(workspace_root: str) -> list[str]:
    allow = [str(Path(workspace_root).resolve()) if workspace_root else ""]
    allow.append(tempfile.gettempdir())
    return [p for p in allow if p]


# ---------------------------------------------------------------------------
# Write-path guard (analysis layer)
# ---------------------------------------------------------------------------

# Redirect targets: > file, >> file, 2> file — capture the path token
_REDIRECT_RE = re.compile(r"(?:\d)?>>?\s*([^\s;&|]+)")
# Commands that write outside the workspace by nature
_OUTSIDE_WRITERS = {
    "pip": ("install", "uninstall"),
    "pip3": ("install", "uninstall"),
    "npm": ("install", "i", "uninstall", "update"),
    "pnpm": ("install", "i", "add", "remove"),
    "yarn": ("add", "remove", "install"),
    "cargo": ("install",),
    "go": ("install",),
    "apt": ("install", "remove"),
    "apt-get": ("install", "remove"),
    "choco": ("install", "uninstall"),
    "brew": ("install", "uninstall"),
}


def detect_writes_outside(command: str, allowlist: list[str]) -> list[str]:
    """Human-readable warnings for writes the command may make outside *allowlist*.

    Best-effort static analysis of one shell command string; never claims
    completeness — it informs the approval prompt, it does not block.
    """
    warnings: list[str] = []
    allowed = [str(Path(p).resolve()) for p in allowlist if p]

    for match in _REDIRECT_RE.finditer(command or ""):
        target = match.group(1).strip("\"'")
        if not target or target in ("&1", "&2", "/dev/null", "nul"):
            continue
        expanded = os.path.expanduser(target)
        if not os.path.isabs(expanded):
            continue  # relative writes land inside the session cwd (workspace)
        resolved = str(Path(expanded).resolve())
        if not any(resolved == a or resolved.startswith(a.rstrip("\\/") + os.sep) for a in allowed):
            warnings.append(f"writes to {resolved} (outside allowlist)")

    tokens = re.split(r"\s+", (command or "").strip())
    for i, tok in enumerate(tokens):
        base = os.path.basename(tok).lower()
        if base in _OUTSIDE_WRITERS:
            sub = tokens[i + 1] if i + 1 < len(tokens) else ""
            if sub.strip("-").lower() in _OUTSIDE_WRITERS[base]:
                warnings.append(f"'{base} {sub}' writes to package/system directories")
                break

    return warnings


# ---------------------------------------------------------------------------
# POSIX resource caps (preexec — applied in the child before exec)
# ---------------------------------------------------------------------------

def make_posix_preexec(config: SandboxConfig):
    """preexec_fn imposing rlimits; returns None on non-POSIX / bad config."""
    if sys.platform == "win32" or not config.enabled:
        return None

    def _apply():
        import resource

        if config.max_memory_mb > 0:
            bytes_cap = config.max_memory_mb * 1024 * 1024
            try:
                resource.setrlimit(resource.RLIMIT_AS, (bytes_cap, bytes_cap))
            except (ValueError, OSError):
                pass
        if config.max_processes > 0:
            try:
                resource.setrlimit(resource.RLIMIT_NPROC, (config.max_processes, config.max_processes))
            except (ValueError, OSError):
                pass
        if config.cpu_seconds > 0:
            try:
                resource.setrlimit(resource.RLIMIT_CPU, (config.cpu_seconds, config.cpu_seconds))
            except (ValueError, OSError):
                pass

    return _apply


# ---------------------------------------------------------------------------
# Windows Job Object resource caps
# ---------------------------------------------------------------------------

_jobs_created: list = []  # keep handles alive for the process lifetime

JobObjectExtendedLimitInformation = 9
JOB_OBJECT_LIMIT_ACTIVE_PROCESS = 0x00000008
JOB_OBJECT_LIMIT_PROCESS_MEMORY = 0x00000100
JOB_OBJECT_LIMIT_KILL_ON_JOB_CLOSE = 0x00002000


def attach_windows_job(proc, config: SandboxConfig) -> bool:
    """Attach a spawned child to a Job Object with resource caps.

    Returns True when attached. Kill-on-job-close means the child dies when
    this process exits — handles are kept alive module-level.
    """
    if sys.platform != "win32" or not config.enabled:
        return False
    try:
        import ctypes
        import ctypes.wintypes as wt
    except ImportError:
        return False

    class IO_COUNTERS(ctypes.Structure):
        _fields_ = [(name, ctypes.c_ulonglong) for name in (
            "ReadOperationCount", "WriteOperationCount", "OtherOperationCount",
            "ReadTransferCount", "WriteTransferCount", "OtherTransferCount",
        )]

    class BASIC_LIMITS(ctypes.Structure):
        _fields_ = [
            ("PerProcessUserTimeLimit", wt.LARGE_INTEGER),
            ("PerJobUserTimeLimit", wt.LARGE_INTEGER),
            ("LimitFlags", wt.DWORD),
            ("MinimumWorkingSetSize", ctypes.c_size_t),
            ("MaximumWorkingSetSize", ctypes.c_size_t),
            ("ActiveProcessLimit", wt.DWORD),
            ("Affinity", ctypes.POINTER(wt.ULONG)),
            ("PriorityClass", wt.WORD),
            ("SchedulingClass", wt.WORD),
        ]

    class EXTENDED_LIMITS(ctypes.Structure):
        _fields_ = [
            ("BasicLimitInformation", BASIC_LIMITS),
            ("IoInfo", IO_COUNTERS),
            ("ProcessMemoryLimit", ctypes.c_size_t),
            ("JobMemoryLimit", ctypes.c_size_t),
            ("PeakProcessMemoryUsed", ctypes.c_size_t),
            ("PeakJobMemoryUsed", ctypes.c_size_t),
        ]

    try:
        kernel32 = ctypes.windll.kernel32
        job = kernel32.CreateJobObjectW(None, None)
        if not job:
            return False

        flags = JOB_OBJECT_LIMIT_KILL_ON_JOB_CLOSE
        if config.max_processes > 0:
            flags |= JOB_OBJECT_LIMIT_ACTIVE_PROCESS
        if config.max_memory_mb > 0:
            flags |= JOB_OBJECT_LIMIT_PROCESS_MEMORY

        info = EXTENDED_LIMITS()
        info.BasicLimitInformation.LimitFlags = flags
        info.BasicLimitInformation.ActiveProcessLimit = max(config.max_processes, 1)
        info.ProcessMemoryLimit = max(config.max_memory_mb, 1) * 1024 * 1024

        if not kernel32.SetInformationJobObject(
            job, JobObjectExtendedLimitInformation,
            ctypes.byref(info), ctypes.sizeof(info),
        ):
            kernel32.CloseHandle(job)
            return False

        if not kernel32.AssignProcessToJobObject(job, int(proc._handle)):
            kernel32.CloseHandle(job)
            return False

        _jobs_created.append(job)  # keep alive; closing would kill children
        return True
    except (OSError, AttributeError, ValueError):
        return False
