"""Filesystem sandbox providers — real OS-level write isolation where available.

Provider architecture with graceful degradation:

- **Linux**: bubblewrap (``bwrap``) — read-only bind of /, writable binds
  only for the allowlisted paths, fresh /tmp and /dev. Requires the bwrap
  binary (standard on most distros; flatpak-based systems have it).
- **macOS**: ``sandbox-exec`` with a generated profile — allow default,
  deny file-write* outside the allowlist. Deprecated by Apple but
  functional and used by mainstream tools.
- **Windows**: no blind-implementable process-filesystem sandbox without
  AppContainer (deliberately not attempted — half-implemented isolation
  is worse than none). Returns unavailable; Job Object resource caps and
  the write-path guard from ``sandbox.py`` remain the Windows story.

All providers fail CLOSED at the availability check (missing binary →
unavailable → children run unsandboxed, with the resource caps and write
guard still active) and never claim isolation they cannot enforce.
"""
from __future__ import annotations

import shutil
import sys


def provider_status(config) -> tuple[str, str]:
    """(provider_name, reason) for the current platform."""
    if sys.platform.startswith("linux"):
        if shutil.which("bwrap"):
            return "bwrap", "bubblewrap available"
        return "none", "bwrap binary not found"
    if sys.platform == "darwin":
        if shutil.which("sandbox-exec"):
            return "sandbox-exec", "available"
        return "none", "sandbox-exec not found"
    return "none", "filesystem sandbox not implemented on Windows (AppContainer is the planned path)"


def build_bwrap_argv(script: str, allowlist: list[str], shell: str = "/bin/sh") -> list[str]:
    """Argv running *script* under bubblewrap: read-only root, writable allowlist.

    The allowlist paths (and /dev, /proc, /tmp tmpfs) are writable;
    everything else is a read-only bind of the host.
    """
    argv = ["bwrap", "--ro-bind", "/", "/", "--dev", "/dev", "--proc", "/proc", "--tmpfs", "/tmp"]
    for path in allowlist:
        resolved = str(path)
        argv += ["--bind", resolved, resolved]
    argv += ["--", shell, "-c", script]
    return argv


def build_sandboxexec_profile(allowlist: list[str]) -> str:
    """macOS sandbox-exec profile: default allow, deny writes outside allowlist."""
    allowed = " ".join(f'(subpath "{p}")' for p in allowlist)
    return (
        "(version 1)\n"
        "(allow default)\n"
        "(allow file-write*\n"
        f"  (require-any {allowed})\n"
        ")\n"
        "(deny file-write*)\n"
    )


def wrap_for_platform(script: str, config, allowlist: list[str]):
    """(argv, cleanup_fn) for the platform, or None when unavailable/disabled.

    cleanup_fn releases temp resources (always safe to call).
    """
    if not getattr(config, "enabled", False) or not getattr(config, "filesystem", False):
        return None

    name, _reason = provider_status(config)
    if name == "bwrap":
        return build_bwrap_argv(script, allowlist), lambda: None

    if name == "sandbox-exec":
        import tempfile

        profile_file = tempfile.NamedTemporaryFile(
            mode="w", suffix=".sb", delete=False, encoding="utf-8"
        )
        profile_file.write(build_sandboxexec_profile(allowlist))
        profile_file.close()

        def cleanup():
            try:
                import os

                os.unlink(profile_file.name)
            except OSError:
                pass

        argv = ["/usr/bin/sandbox-exec", "-f", profile_file.name, "/bin/sh", "-c", script]
        return argv, cleanup

    return None
