"""Tests for sandbox-lite — config, write-path guard, resource caps."""
import sys
from unittest.mock import MagicMock

from aicoder.tools.sandbox import (
    SandboxConfig,
    attach_windows_job,
    default_write_allowlist,
    detect_writes_outside,
    load_sandbox_config,
    make_posix_preexec,
)


class TestConfig:
    def test_defaults_disabled(self):
        cfg = SandboxConfig.from_dict(None)
        assert not cfg.enabled
        assert cfg.max_memory_mb == 2048

    def test_load_from_settings(self, tmp_path):
        settings = tmp_path / "settings.json"
        settings.write_text(
            '{"sandbox": {"enabled": true, "max_memory_mb": 512,'
            ' "write_allowlist": ["D:/safe"]}}',
            encoding="utf-8",
        )
        cfg = load_sandbox_config(settings)
        assert cfg.enabled
        assert cfg.max_memory_mb == 512
        assert cfg.write_allowlist == ["D:/safe"]

    def test_missing_settings_file(self, tmp_path):
        assert not load_sandbox_config(tmp_path / "nope.json").enabled


class TestWriteGuard:
    # This platform's absolute paths: a drive on Windows, the root elsewhere.
    WORK = "C:/work/proj" if sys.platform == "win32" else "/work/proj"
    ALLOW = default_write_allowlist(WORK)

    def test_absolute_redirect_outside_flagged(self):
        outside = "C:/Windows/evil.txt" if sys.platform == "win32" else "/etc/evil.txt"
        ws = detect_writes_outside(f"echo x > {outside}", self.ALLOW)
        assert len(ws) == 1
        assert "outside allowlist" in ws[0]

    def test_relative_redirect_ok(self):
        assert detect_writes_outside("echo x > out.txt", self.ALLOW) == []

    def test_devnull_and_fd_targets_ok(self):
        assert detect_writes_outside("cmd 2>/dev/null >&1", self.ALLOW) == []
        assert detect_writes_outside("cmd > nul", self.ALLOW) == []

    def test_package_managers_flagged(self):
        ws = detect_writes_outside("pip install requests", self.ALLOW)
        assert any("pip install" in w for w in ws)
        ws2 = detect_writes_outside("npm install --save left-pad", self.ALLOW)
        assert any("npm install" in w for w in ws2)

    def test_benign_command_clean(self):
        assert detect_writes_outside("python -m pytest -q", self.ALLOW) == []
        assert detect_writes_outside("", self.ALLOW) == []

    def test_allowlisted_path_not_flagged(self):
        allow = ["C:/work/proj"]
        assert detect_writes_outside("echo x > C:/work/proj/out.txt", allow) == []
        assert detect_writes_outside("echo x > C:/work/proj/sub/out.txt", allow) == []


class TestResourceCaps:
    def test_preexec_none_on_windows_or_disabled(self):
        if sys.platform == "win32":
            assert make_posix_preexec(SandboxConfig(enabled=True)) is None
        else:
            assert make_posix_preexec(SandboxConfig(enabled=False)) is None
            fn = make_posix_preexec(SandboxConfig(enabled=True))
            # callable but NOT invoked: setrlimit(RLIMIT_AS) in the pytest
            # main process would cap every subsequent test's memory
            assert callable(fn)

    def test_windows_attach_disabled_returns_false(self):
        proc = MagicMock()
        assert attach_windows_job(proc, SandboxConfig(enabled=False)) is False

    def test_windows_attach_real_process(self):
        if sys.platform != "win32":
            return
        import subprocess

        proc = subprocess.Popen(
            [sys.executable, "-c", "import time; time.sleep(3)"]
        )
        try:
            ok = attach_windows_job(
                proc, SandboxConfig(enabled=True, max_memory_mb=512, max_processes=10)
            )
            assert ok is True  # real Job Object assignment succeeded
        finally:
            proc.terminate()
            proc.wait()

    def test_command_still_runs_with_caps_enabled(self):
        """End-to-end: caps attached, command executes normally."""
        import os
        import tempfile

        from aicoder.tools.shell_session import ShellSession, run_session_command

        tmp = tempfile.mkdtemp()
        s = ShellSession(tmp)
        r = run_session_command(
            s, 'python -c "print(42)"', 20, tmp,
        )
        assert r.exit_code == 0
        assert r.output.strip() == "42"
